"""The phone, over adb.

One class talks to the real phone (`AdbPhone`); one stands in for it in tests (`FakePhone`, in fake.py). Both
implement `Phone`, and every phone method asks the `WindowGuard` first, so the 06:00-10:00 rule holds for every
caller â€” a job, the CLI, or a test that forgot to check.

adb output is kept short on purpose (Â§11: "keep adb output short"): helpers return what the caller needs, not
whole UI dumps.
"""

from __future__ import annotations

import logging
import os
import random
import re
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol

from .log import short
from .window import OutsideWindow, WindowGuard

log = logging.getLogger("robotapp")

ADB_TIMEOUT = 60
DEFAULT_ADB_HOST = "127.0.0.1"
DEFAULT_ADB_PORT = 5037
LINK_DEAD_LIMIT_S = 120.0  # 2 minutes without any working transport -> stop sitting cleanly and alert

# System windows that sit on top of a space and block uiautomator2 (seen on the Infinix, 2026-11-30).
SYSTEM_POPUP = re.compile(
    r"UsbModeChooser|UsbResolver|usb.*Chooser|Application Not Responding|Application Error|NotificationShade"
    r"|StatusBar/.*Expanded|ChooserActivity|ResolverActivity|com\.hoffnung",
    re.I,
)
XOS_LAUNCHER_PACKAGE = "com.transsion.XOSLauncher"


class AdbError(RuntimeError):
    """An adb command failed. The message carries the command and a short tail of its output."""

    def __init__(self, command: list[str], code: int, output: str) -> None:
        self.command = command
        self.code = code
        self.output = output
        super().__init__(f"adb failed ({code}): {' '.join(command[1:])} -> {short(output, 240)}")


class AdbLinkLostError(AdbError):
    """All ADB transports stayed offline past `LINK_DEAD_LIMIT_S` (2 min): stop the sitting cleanly."""

    def __init__(self, command: list[str], code: int, output: str, *, dead_s: float = 0.0) -> None:
        self.dead_s = float(dead_s)
        super().__init__(command, code, output)


MAX_TEMP_C = 45.0
ABORT_TEMP_C = 46.5


@dataclass
class Battery:
    level: int
    temperature_c: float
    status: str

    @property
    def ok(self) -> bool:
        """PLAN §6.4 step 0: at least 30 % and below 45 °C before a sitting."""
        return self.level >= 30 and self.temperature_c < MAX_TEMP_C


@dataclass
class AndroidUser:
    id: int
    name: str
    running: bool

    @property
    def owner(self) -> bool:
        return self.id == 0


def parse_users(output: str) -> list[AndroidUser]:
    """`cmd user list` prints `UserInfo{<id>:<name>:<flags>} running`, one per line."""
    users: list[AndroidUser] = []
    for line in output.splitlines():
        match = re.search(r"UserInfo\{(\d+):([^:}]*):[^}]*\}(.*)$", line)
        if match:
            users.append(AndroidUser(int(match.group(1)), match.group(2).strip(), "running" in match.group(3)))
            continue
        match = re.match(r"\s*(\d+):\s*([^:]*):?\s*(running|not running)?\s*$", line)
        if match:
            users.append(AndroidUser(int(match.group(1)), match.group(2).strip(), match.group(3) == "running"))
    return users


class Phone(Protocol):
    serial: str

    def online(self) -> bool: ...
    def shell(self, command: str, timeout: int = ADB_TIMEOUT) -> str: ...
    def prop(self, name: str) -> str: ...
    def push(self, local: Path, remote: str) -> None: ...
    def pull(self, remote: str, local: Path) -> None: ...
    def reverse_port(self, device_port: int, host_port: int) -> str: ...
    def screencap(self, local: Path) -> None: ...
    def screencap_bytes(self, timeout: int = ADB_TIMEOUT) -> bytes: ...
    def users(self) -> list[AndroidUser]: ...
    def battery(self) -> Battery: ...
    def current_user(self) -> int: ...
    def max_users(self) -> int: ...
    def timezone(self) -> str: ...
    def package_version(self, package: str) -> str | None: ...
    def packages(self, user: int) -> list[str]: ...


PUSH_SLOW_BPS = 40_000   # the slowest Wi-Fi adb measured (2026-12-11: 19.2 MB took 187 s, one try timed out)


def push_timeout_s(local: Path) -> float:
    """`adb push` time limit sized to the file: 300 s minimum, else 60 s + size at 40 KB/s."""
    try:
        size = Path(local).stat().st_size
    except OSError:
        return 300.0
    return max(300.0, 60.0 + size / PUSH_SLOW_BPS)


def _link_lost(text: str) -> bool:
    """adb's own words for "the phone is not there" (nothing was sent to it)."""
    t = text.lower()
    return (
        "device offline" in t
        or ("device '" in t and "not found" in t)
        or "device not found" in t
        or "error: closed" in t
        or "no devices/emulators found" in t
        or "device unauthorized" in t
        or "protocol fault" in t
        or "device still authorizing" in t
        or "broken pipe" in t
        or "connection reset" in t
        or "daemon not running" in t
        or "cannot connect to daemon" in t
        or "remote end closed" in t
    )


class _AdbSocketFail(RuntimeError):
    """ADB server returned FAIL with an explicit message (e.g. device offline / not found)."""


def _adb_send_pkt(sock: socket.socket, payload: str) -> None:
    raw = payload.encode("utf-8")
    sock.sendall(f"{len(raw):04x}".encode("ascii") + raw)


def _adb_read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("unexpected EOF from adb server socket")
        buf.extend(chunk)
    return bytes(buf)


def _adb_read_status(sock: socket.socket) -> None:
    status = _adb_read_exact(sock, 4)
    if status == b"OKAY":
        return
    if status == b"FAIL":
        length = int(_adb_read_exact(sock, 4).decode("ascii"), 16)
        msg = _adb_read_exact(sock, length).decode("utf-8", "replace") if length > 0 else "adb FAIL"
        raise _AdbSocketFail(msg)
    raise OSError(f"unexpected adb status bytes: {status!r}")


def _adb_read_all(sock: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        chunk = sock.recv(16384)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _adb_read_shell_v2(sock: socket.socket) -> tuple[bytes, bytes, int]:
    """Read framed `shell,v2` stdout (id=1), stderr (id=2), and exit code (id=3)."""
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    exit_code = 0
    saw_exit = False
    while True:
        try:
            hdr = _adb_read_exact(sock, 5)
        except EOFError:
            break
        pkt_id, pkt_len = hdr[0], int.from_bytes(hdr[1:5], "little")
        data = _adb_read_exact(sock, pkt_len) if pkt_len > 0 else b""
        if pkt_id == 1:
            stdout_chunks.append(data)
        elif pkt_id == 2:
            stderr_chunks.append(data)
        elif pkt_id == 3:
            exit_code = data[0] if data else 0
            saw_exit = True
            break
    if not saw_exit:
        raise EOFError("shell,v2 stream closed before exit packet")
    return b"".join(stdout_chunks), b"".join(stderr_chunks), exit_code


def _is_fatal_adb_guard(exc: BaseException) -> bool:
    """True for control/safety/window/link-loss exceptions that ADB helpers must never swallow."""
    from .errors import NeedsHuman, NonRecoverableStop
    from .window import LockHeld, OutsideWindow

    if isinstance(exc, (KeyboardInterrupt, SystemExit, OutsideWindow, LockHeld, NeedsHuman, NonRecoverableStop, AdbLinkLostError)):
        return True
    return bool(getattr(exc, "reason_code", ""))


_MUTATING_ADB_SHELL_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:"
    r"input|am|pm|wm|svc|rm|mv|cp|mkdir|chmod|chown|monkey|reboot|appops|setprop|kill|pkill|"
    r"sh\s+-c|"
    r"cmd\s+(?:wifi|vpn|appops|notification|deviceidle|alarm|connectivity|statusbar|overlay|package\s+install)|"
    r"settings\s+(?:--user\s+\d+\s+)?(?:put|delete)|"
    r"content\s+(?:insert|update|delete|call)"
    r")\b|(?:^|[^0-9&])>\s*[^&]",
    re.I,
)


def _is_mutating_shell_cmd(command: str) -> bool:
    return bool(_MUTATING_ADB_SHELL_RE.search((command or "").strip()))


class _AdbCommandDispatchedError(OSError):
    """Raised when a persistent ADB socket breaks AFTER shell command bytes were sent."""


def _phone_supports_batch_shell(phone) -> bool:
    """True when `phone.shell()` executes `;`-separated shell subcommands and `echo` markers."""
    cached = getattr(phone, "_batch_shell_supported", None)
    if cached is not None:
        return bool(cached)
    declared = getattr(phone, "SUPPORTS_SHELL_BATCH", None)
    if declared is not None:
        supported = bool(declared)
        try:
            setattr(phone, "_batch_shell_supported", supported)
        except Exception:  # noqa: BLE001
            pass
        return supported
    if isinstance(phone, AdbPhone):
        try:
            setattr(phone, "_batch_shell_supported", True)
        except Exception:  # noqa: BLE001
            pass
        return True
    supported = False
    try:
        probe_out = phone.shell("echo __RB_PROBE_A__ ; echo __RB_PROBE_B__", timeout=10) or ""
        supported = "__RB_PROBE_A__" in probe_out and "__RB_PROBE_B__" in probe_out
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        supported = False
    try:
        setattr(phone, "_batch_shell_supported", supported)
    except Exception:  # noqa: BLE001
        pass
    return supported


def _read_active_user(phone) -> int | None:
    """Read active foreground Android user without falling back to Owner (0) on unreadable ADB output."""
    if phone is None:
        return None
    inst_dict = getattr(phone, "__dict__", {})
    if "read_current_user" in inst_dict or (
        hasattr(phone, "read_current_user") and "current_user" not in inst_dict
    ):
        val = phone.read_current_user()
        return int(val) if isinstance(val, int) and not isinstance(val, bool) else None
    if hasattr(phone, "current_user"):
        val = phone.current_user()
        return int(val) if isinstance(val, int) and not isinstance(val, bool) else None
    return None


def batch_shell(phone, commands: list[str], timeout: int = 20) -> list[str] | None:
    """Run multiple shell commands in ONE ADB round-trip delimited by markers, or None if unsupported."""
    if phone is None or not commands or not _phone_supports_batch_shell(phone):
        return None
    if len(commands) == 1:
        try:
            return [phone.shell(commands[0], timeout=timeout) or ""]
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            return None
    markers = [f"__RB_BSEP_{i}__" for i in range(len(commands))]
    joined = " ; ".join(p for cmd, m in zip(commands, markers) for p in (cmd, f"echo {m}:$?"))
    try:
        raw = phone.shell(joined, timeout=timeout) or ""
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        return None
    out: list[str] = []
    rest = raw
    for cmd, marker in zip(commands, markers):
        # Match marker only on its own line so a command like `top`/`ps` printing the parent
        # `sh -c "... echo __RB_BSEP_i__:$? ..."` command line cannot split output mid-row.
        match = re.search(rf"(?:^|\r?\n){re.escape(marker)}(?::([^\r\n]*))?(?:\r?\n|$)", rest)
        if match is None:
            return None
        chunk = rest[:match.start()].strip()
        rc_tok = match.group(1)
        if rc_tok is not None and rc_tok != "$?":
            rc_clean = rc_tok.strip()
            if not rc_clean.isdigit():
                return None
            rc = int(rc_clean)
            if rc != 0:
                is_empty_grep = rc == 1 and bool(re.search(r"\bgrep\b", cmd)) and not chunk
                if not is_empty_grep:
                    return None
        out.append(chunk)
        rest = rest[match.end():]
    return out


class AdbPhone:
    """The real phone. `serial` is `host:port` for Wi-Fi adb or a USB serial."""

    SUPPORTS_PERSISTENT_TRANSPORT = True
    SUPPORTS_COMPONENT_CACHE = True
    SUPPORTS_SHELL_BATCH = True

    def __init__(
        self,
        adb: Path,
        serial: str,
        guard: WindowGuard | None = None,
        *,
        usb_serial: str = "",
        configured_serial: str = "",
        expected_model: str = "",
        transports: Iterable[str] = (),
        transport_cache: Path | None = None,
        link_dead_limit_s: float = LINK_DEAD_LIMIT_S,
        clock=time.monotonic,
        sleep=time.sleep,
        adb_host: str = DEFAULT_ADB_HOST,
        adb_port: int | None = None,
        persistent_socket: bool = False,
    ) -> None:
        from .reconnect import _tcp_5555_candidate

        self.adb = Path(adb)
        self.serial = serial
        self.guard = guard or WindowGuard()
        self.usb_serial = usb_serial
        self.configured_serial = configured_serial
        self.expected_model = (expected_model or "").strip()
        self.transport_cache = transport_cache
        self.link_dead_limit_s = max(1.0, float(link_dead_limit_s))
        self._clock = clock
        self._sleep = sleep
        self._link_lost_since: float | None = None
        self._last_wifi_sync_at: float = 0.0
        self._in_wifi_sync: bool = False
        self._adb_host = adb_host
        self._adb_port = int(adb_port) if adb_port is not None else DEFAULT_ADB_PORT
        self.adb_persistent_socket = bool(persistent_socket)
        self._component_cache: dict[tuple[int, str], str] = {}
        self._ro_prop_cache: dict[str, str] = {}
        self._shell_lock = threading.Lock()
        self._persistent_sock: socket.socket | None = None
        self._persistent_v2: bool = False
        self._persistent_buf = bytearray()
        self._persistent_seq = 0
        self.transports: list[str] = []
        for cand in (
            serial,
            usb_serial,
            configured_serial,
            _tcp_5555_candidate(configured_serial),
            *transports,
        ):
            self.register_transport(cand)

    def _close_persistent(self) -> None:
        sock = self._persistent_sock
        self._persistent_sock = None
        self._persistent_v2 = False
        self._persistent_buf.clear()
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def close(self) -> None:
        """Close the persistent ADB shell socket cleanly."""
        with self._shell_lock:
            self._close_persistent()

    def _open_persistent_shell_locked(self, timeout: float) -> socket.socket:
        if self._persistent_sock is not None:
            return self._persistent_sock
        # Prefer `shell,v2,raw:` (raw non-PTY pipe: zero echo, zero prompt, zero CRLF, separate stdout/stderr).
        v2_sock: socket.socket | None = None
        try:
            v2_sock = self._socket_connect(min(timeout, 2.0))
            _adb_send_pkt(v2_sock, f"host:transport:{self.serial}")
            _adb_read_status(v2_sock)
            _adb_send_pkt(v2_sock, "shell,v2,raw:")
            _adb_read_status(v2_sock)
            v2_sock.settimeout(timeout)
            self._persistent_sock = v2_sock
            self._persistent_v2 = True
            self._persistent_buf.clear()
            return v2_sock
        except _AdbSocketFail as exc:
            if v2_sock is not None:
                try:
                    v2_sock.close()
                except OSError:
                    pass
            if _link_lost(str(exc)):
                raise
        except (OSError, EOFError):
            if v2_sock is not None:
                try:
                    v2_sock.close()
                except OSError:
                    pass

        # Fallback for older adbd / mock servers that only support legacy `shell:`.
        sock = self._socket_connect(timeout)
        try:
            _adb_send_pkt(sock, f"host:transport:{self.serial}")
            _adb_read_status(sock)
            _adb_send_pkt(sock, "shell:")
            _adb_read_status(sock)
            self._persistent_sock = sock
            self._persistent_v2 = False
            self._persistent_buf.clear()
            self._persistent_run_raw_locked("stty -echo 2>/dev/null; true", min(timeout, 5.0), check_exit=False)
            return sock
        except BaseException:
            self._close_persistent()
            try:
                sock.close()
            except OSError:
                pass
            raise

    @staticmethod
    def _read_exact_deadline(sock: socket.socket, n: int, deadline: float, timeout_s: float) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"persistent adb shell timed out after {timeout_s:.0f}s")
            sock.settimeout(rem)
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("persistent adb shell closed by peer")
            buf.extend(chunk)
        return bytes(buf)

    def _persistent_run_v2_locked(self, command: str, timeout: float, *, check_exit: bool = True) -> str:
        sock = self._persistent_sock
        if sock is None:
            raise EOFError("persistent shell closed")
        self._persistent_seq += 1
        sentinel = f"__ROBOT_DONE_{os.getpid()}_{self._persistent_seq}__"
        sentinel_b = f"\n{sentinel}:".encode("ascii")
        # Use a newline between command and printf so trailing comments or subshells still run the sentinel.
        wire = f"{command}\nprintf '\\n{sentinel}:%d\\n' $?\n".encode("utf-8")
        sock.settimeout(timeout)
        sent = False
        try:
            for off in range(0, len(wire), 32768):
                chunk = wire[off:off + 32768]
                sent = True
                sock.sendall(b"\x00" + len(chunk).to_bytes(4, "little") + chunk)
            deadline = time.monotonic() + timeout
            stderr_buf = bytearray()
            while True:
                idx = self._persistent_buf.find(sentinel_b)
                if idx >= 0:
                    nl = self._persistent_buf.find(b"\n", idx + len(sentinel_b))
                    if nl >= 0:
                        payload = bytes(self._persistent_buf[:idx])
                        code_raw = bytes(self._persistent_buf[idx + len(sentinel_b):nl]).strip()
                        del self._persistent_buf[:nl + 1]
                        text = payload.decode("utf-8", "replace")
                        code = int(code_raw) if code_raw.isdigit() else 0
                        if check_exit and code != 0:
                            err_text = bytes(stderr_buf).decode("utf-8", "replace")
                            combined = (text + "\n" + err_text).strip() if err_text else text.strip()
                            raise AdbError([str(self.adb), "-s", self.serial, "shell", command], code, combined)
                        return text
                hdr = self._read_exact_deadline(sock, 5, deadline, timeout)
                pkt_id, pkt_len = hdr[0], int.from_bytes(hdr[1:5], "little")
                data = self._read_exact_deadline(sock, pkt_len, deadline, timeout) if pkt_len > 0 else b""
                if pkt_id == 1:
                    self._persistent_buf.extend(data)
                elif pkt_id == 2:
                    stderr_buf.extend(data)
                elif pkt_id == 3:
                    raise EOFError("persistent adb shell exited")
        except (OSError, EOFError) as exc:
            if sent and _is_mutating_shell_cmd(command) and not isinstance(exc, (TimeoutError, socket.timeout)):
                raise _AdbCommandDispatchedError(f"persistent adb shell dropped after command dispatch: {exc}") from exc
            raise

    def _persistent_run_raw_locked(self, command: str, timeout: float, *, check_exit: bool = True) -> str:
        if self._persistent_v2:
            return self._persistent_run_v2_locked(command, timeout, check_exit=check_exit)
        sock = self._persistent_sock
        if sock is None:
            raise EOFError("persistent shell closed")
        sock.settimeout(timeout)
        self._persistent_seq += 1
        sentinel = f"__ROBOT_DONE_{os.getpid()}_{self._persistent_seq}__"
        sentinel_b = f"\n{sentinel}:".encode("ascii")
        sent = False
        try:
            sent = True
            sock.sendall(f"{command}; printf '\\n{sentinel}:%d\\n' $?\n".encode("utf-8"))
            deadline = time.monotonic() + timeout
            while True:
                idx = self._persistent_buf.find(sentinel_b)
                if idx >= 0:
                    nl = self._persistent_buf.find(b"\n", idx + len(sentinel_b))
                    if nl >= 0:
                        payload = bytes(self._persistent_buf[:idx]).rstrip(b"\r")
                        code_raw = bytes(self._persistent_buf[idx + len(sentinel_b):nl]).strip()
                        del self._persistent_buf[:nl + 1]
                        text = payload.decode("utf-8", "replace").replace("\r\n", "\n")
                        if text and self._persistent_seq > 1:
                            lines = text.splitlines()
                            if lines and (lines[0].endswith(":/ $ ") or lines[0].endswith(":/ # ")):
                                text = "\n".join(lines[1:])
                        code = int(code_raw) if code_raw.isdigit() else 0
                        if check_exit and code != 0:
                            raise AdbError([str(self.adb), "-s", self.serial, "shell", command], code, text.strip())
                        return text
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise TimeoutError(f"persistent adb shell timed out after {timeout:.0f}s")
                sock.settimeout(rem)
                chunk = sock.recv(16384)
                if not chunk:
                    raise EOFError("persistent adb shell closed by peer")
                self._persistent_buf.extend(chunk)
        except (OSError, EOFError) as exc:
            if sent and _is_mutating_shell_cmd(command) and not isinstance(exc, (TimeoutError, socket.timeout)):
                raise _AdbCommandDispatchedError(f"persistent adb shell dropped after command dispatch: {exc}") from exc
            raise

    def _shell_via_persistent(self, command: str, timeout: float) -> str | None:
        if "\n" in command or "\r" in command:
            return None
        with self._shell_lock:
            was_open = self._persistent_sock is not None
            for attempt in range(2):
                try:
                    self._open_persistent_shell_locked(timeout)
                    return self._persistent_run_raw_locked(command, timeout)
                except AdbError:
                    raise
                except _AdbSocketFail:
                    self._close_persistent()
                    raise
                except (TimeoutError, socket.timeout) as exc:
                    # Never re-execute a timed-out command: it may already have run on the phone.
                    self._close_persistent()
                    cmd = [str(self.adb), "-s", self.serial, "shell", command]
                    dead_s = self._mark_link_lost()
                    if dead_s >= self.link_dead_limit_s:
                        raise AdbLinkLostError(cmd, -1, f"timed out after {timeout}s", dead_s=dead_s) from exc
                    raise subprocess.TimeoutExpired(cmd, timeout) from exc
                except _AdbCommandDispatchedError as exc:
                    # Never re-execute a command whose bytes were already flushed to the shell socket.
                    self._close_persistent()
                    cmd = [str(self.adb), "-s", self.serial, "shell", command]
                    dead_s = self._mark_link_lost()
                    if dead_s >= self.link_dead_limit_s:
                        raise AdbLinkLostError(cmd, 1, str(exc), dead_s=dead_s) from exc
                    raise AdbError(cmd, 1, str(exc)) from exc
                except (OSError, EOFError):
                    self._close_persistent()
                    if attempt == 0 and was_open:
                        was_open = False
                        continue
                    return None
            return None

    def _should_use_socket(self) -> bool:
        """Use the persistent ADB server TCP socket only when explicitly enabled (`adb_persistent_socket`)."""
        return self.adb_persistent_socket

    def _socket_connect(self, timeout: float) -> socket.socket:
        sock = socket.create_connection((self._adb_host, self._adb_port), timeout=min(timeout, 5.0))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(timeout)
        return sock

    def _shell_via_socket_once(self, command: str, timeout: float) -> str:
        sent = False
        try:
            with self._socket_connect(timeout) as sock:
                _adb_send_pkt(sock, f"host:transport:{self.serial}")
                _adb_read_status(sock)
                try:
                    sent = True
                    _adb_send_pkt(sock, f"shell,v2:{command}")
                    _adb_read_status(sock)
                    out_b, err_b, code = _adb_read_shell_v2(sock)
                    out, err = out_b.decode("utf-8", "replace"), err_b.decode("utf-8", "replace")
                    if code != 0:
                        raise AdbError([str(self.adb), "-s", self.serial, "shell", command], code, (out + "\n" + err).strip())
                    return out
                except _AdbSocketFail as exc:
                    sent = False
                    if "unknown" not in str(exc).lower() and "unsupported" not in str(exc).lower():
                        raise
            with self._socket_connect(timeout) as sock:
                _adb_send_pkt(sock, f"host:transport:{self.serial}")
                _adb_read_status(sock)
                sent = True
                _adb_send_pkt(sock, f"shell:{command}")
                _adb_read_status(sock)
                return _adb_read_all(sock).decode("utf-8", "replace")
        except (TimeoutError, socket.timeout) as exc:
            cmd = [str(self.adb), "-s", self.serial, "shell", command]
            dead_s = self._mark_link_lost()
            if dead_s >= self.link_dead_limit_s:
                raise AdbLinkLostError(cmd, -1, f"timed out after {timeout}s", dead_s=dead_s) from exc
            raise subprocess.TimeoutExpired(cmd, timeout) from exc
        except (OSError, EOFError) as exc:
            if sent and _is_mutating_shell_cmd(command):
                raise _AdbCommandDispatchedError(
                    f"adb socket dropped after mutating command dispatch: {exc}"
                ) from exc
            raise

    def _shell_via_socket(self, command: str, timeout: int = ADB_TIMEOUT) -> str | None:
        """Execute `command` over persistent ADB shell socket (fallback: `shell,v2`, then subprocess)."""
        try:
            pers = self._shell_via_persistent(command, float(timeout))
            out = pers if pers is not None else self._shell_via_socket_once(command, float(timeout))
            self._mark_link_ok()
            return out
        except _AdbCommandDispatchedError as exc:
            cmd = [str(self.adb), "-s", self.serial, "shell", command]
            dead_s = self._mark_link_lost()
            if dead_s >= self.link_dead_limit_s:
                raise AdbLinkLostError(cmd, 1, str(exc), dead_s=dead_s) from exc
            raise AdbError(cmd, 1, str(exc)) from exc
        except _AdbSocketFail as exc:
            msg = str(exc)
            cmd = [str(self.adb), "-s", self.serial, "shell", command]
            if _link_lost(msg):
                self._mark_link_lost()
                if self._relink_rounds():
                    try:
                        pers = self._shell_via_persistent(command, float(timeout))
                        out = pers if pers is not None else self._shell_via_socket_once(command, float(timeout))
                        self._mark_link_ok()
                        return out
                    except _AdbCommandDispatchedError as exc2:
                        dead_s = self._mark_link_lost()
                        if dead_s >= self.link_dead_limit_s:
                            raise AdbLinkLostError(cmd, 1, str(exc2), dead_s=dead_s) from exc2
                        raise AdbError(cmd, 1, str(exc2)) from exc2
                    except _AdbSocketFail as exc2:
                        msg2 = str(exc2)
                        if _link_lost(msg2):
                            dead_s = self._mark_link_lost()
                            if dead_s >= self.link_dead_limit_s:
                                raise AdbLinkLostError(cmd, 1, msg2, dead_s=dead_s) from exc2
                        raise AdbError(cmd, 1, msg2) from exc2
                    except OSError:
                        return None
                dead_s = self._mark_link_lost()
                if dead_s >= self.link_dead_limit_s:
                    raise AdbLinkLostError(cmd, 1, msg, dead_s=dead_s) from exc
            raise AdbError(cmd, 1, msg) from exc
        except (OSError, EOFError):
            return None

    def _online_via_socket(self, timeout: float = 10.0) -> bool | None:
        try:
            with self._socket_connect(timeout) as sock:
                _adb_send_pkt(sock, f"host-serial:{self.serial}:get-state")
                _adb_read_status(sock)
                length = int(_adb_read_exact(sock, 4).decode("ascii"), 16)
                state = _adb_read_exact(sock, length).decode("utf-8", "replace").strip() if length > 0 else ""
                return state == "device"
        except _AdbSocketFail:
            return False
        except (OSError, EOFError, ValueError):
            return None

    def register_transport(self, serial: str) -> None:
        """Remember a known/working transport for this phone in `self.transports`."""
        s = (serial or "").strip()
        if s and s not in self.transports:
            self.transports.append(s)

    def link_dead_seconds(self) -> float:
        """How long all ADB transports have been unreachable (0.0 when healthy)."""
        if self._link_lost_since is None:
            return 0.0
        return max(0.0, float(self._clock() - self._link_lost_since))

    def link_dead_exceeded(self) -> bool:
        """True once no transport has worked for `link_dead_limit_s` (default 2 minutes)."""
        return self._link_lost_since is not None and self.link_dead_seconds() >= self.link_dead_limit_s

    def _mark_link_ok(self) -> None:
        self._link_lost_since = None
        self.register_transport(self.serial)

    def _mark_link_lost(self) -> float:
        now = float(self._clock())
        if self._link_lost_since is None:
            self._link_lost_since = now
        return max(0.0, now - self._link_lost_since)

    # -- plumbing ----------------------------------------------------------------------------------
    def _run(self, args: list[str], timeout: int = ADB_TIMEOUT, binary_path: Path | None = None) -> str:
        def _run_subproc(cmd: list[str], *, out_fh=None):
            try:
                if out_fh is not None:
                    return subprocess.run(cmd, stdout=out_fh, stderr=subprocess.PIPE, timeout=timeout)
                return subprocess.run(cmd, capture_output=True, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                dead_s = self._mark_link_lost()
                if dead_s >= self.link_dead_limit_s:
                    raise AdbLinkLostError(cmd, -1, f"timed out after {timeout}s", dead_s=dead_s) from exc
                raise

        command = [str(self.adb), "-s", self.serial, *args]
        if binary_path is not None:  # screencap: write the bytes straight to the file
            with binary_path.open("wb") as fh:
                done = _run_subproc(command, out_fh=fh)
            err_text = done.stderr.decode("utf-8", "replace")
            if done.returncode != 0 and _link_lost(err_text):
                self._mark_link_lost()
                if self._relink_rounds():
                    command = [str(self.adb), "-s", self.serial, *args]
                    with binary_path.open("wb") as fh:
                        done = _run_subproc(command, out_fh=fh)
                    err_text = done.stderr.decode("utf-8", "replace")
            if done.returncode != 0:
                if _link_lost(err_text):
                    dead_s = self._mark_link_lost()
                    if dead_s >= self.link_dead_limit_s:
                        raise AdbLinkLostError(command, done.returncode, err_text, dead_s=dead_s)
                raise AdbError(command, done.returncode, err_text)
            self._mark_link_ok()
            return ""
        done = _run_subproc(command)
        out = done.stdout.decode("utf-8", "replace")
        err = done.stderr.decode("utf-8", "replace")
        if done.returncode != 0 and _link_lost(out + err):
            # "device offline" / "not found" / "closed" means the command never reached the phone,
            # so one retry cannot repeat an action. Rebuild `command` in case `_relink` switched
            # `self.serial` (e.g. dead Wi-Fi port -> USB, :5555, or mDNS).
            self._mark_link_lost()
            if self._relink_rounds():
                command = [str(self.adb), "-s", self.serial, *args]
                done = _run_subproc(command)
                out = done.stdout.decode("utf-8", "replace")
                err = done.stderr.decode("utf-8", "replace")
        if done.returncode != 0:
            combined = (out + "\n" + err).strip()
            if _link_lost(combined):
                dead_s = self._mark_link_lost()
                if dead_s >= self.link_dead_limit_s:
                    raise AdbLinkLostError(command, done.returncode, combined, dead_s=dead_s)
            raise AdbError(command, done.returncode, combined)
        self._mark_link_ok()
        return out

    RELINK_ROUNDS = 3

    def _relink_rounds(self) -> bool:
        """`_relink` again while the link stays down but the 2-minute limit is not reached.

        2026-12-12 08:52: one 9 s round failed, the link came back 10 s later and the Instagram link read had
        already given up ("device not found"). A command that failed with "not found" never reached the
        phone, so trying again after another round cannot repeat an action.
        """
        for round_idx in range(self.RELINK_ROUNDS):
            t0 = float(self._clock())
            if self._relink():
                return True
            if self.link_dead_exceeded():
                break
            if round_idx + 1 < self.RELINK_ROUNDS and (float(self._clock()) - t0) < 1.0:
                self._sleep(min(1.0, 0.4 * (round_idx + 1)))
        return False

    def _relink(self, wait_s: float = 9.0) -> bool:
        """Recover a dropped adb link within ~10 s across the full transport pool (USB <-> Wi-Fi <-> mDNS).

        2026-12-10: previously hung 20+ s running `adb connect <dead_wifi>` before checking already-online
        transports. Now checks live alternatives first via `Reconnector.switch_transport` within `wait_s`
        and logs every switch.
        """
        from .reconnect import Reconnector, is_wifi_serial

        self.close()
        has_wifi = is_wifi_serial(self.serial)
        fallback_target = self.configured_serial or (self.serial if has_wifi else "")
        other_transports = [t for t in self.transports if t != self.serial]
        has_fallback = bool(
            (self.usb_serial and self.usb_serial != self.serial)
            or (fallback_target and fallback_target != self.serial)
            or other_transports
            or has_wifi
        )
        if not has_fallback:
            return False

        started = float(self._clock())
        self._mark_link_lost()
        old_serial = self.serial
        log.warning("adb link to %s lost: switching/reconnecting (pool=%s)", old_serial, self.transports)
        try:
            from . import reconnect as rec_mod

            rec = Reconnector(
                self.adb,
                clock=self._clock,
                cache_path=self.transport_cache,
                lan_scan=bool(self.transport_cache is not None),
                expected_model=self.expected_model,
            )
            if rec_mod.Reconnector.reconnect is not rec_mod._DEFAULT_RECONNECT:
                # Preserve tests that monkeypatch Reconnector.reconnect directly.
                found = rec.reconnect(
                    fallback_target or old_serial,
                    cable_fallback=bool(self.usb_serial),
                    usb_serial=self.usb_serial,
                )
                new_pool = list(self.transports)
            else:
                found, new_pool = rec.switch_transport(
                    old_serial,
                    configured_serial=fallback_target,
                    usb_serial=self.usb_serial,
                    pool=self.transports,
                    budget_s=min(float(wait_s), 9.5),
                    cable_fallback=bool(self.usb_serial),
                )
            for item in new_pool:
                self.register_transport(item)
            if found:
                elapsed = max(0.0, float(self._clock()) - started)
                self.serial = found
                self._mark_link_ok()
                if self.transport_cache is not None and is_wifi_serial(found):
                    rec.remember([found])
                if found != old_serial:
                    log.warning("adb link switched from %s to %s in %.1fs", old_serial, found, elapsed)
                else:
                    log.info("adb link to %s is back in %.1fs", found, elapsed)
                return True
        except Exception as exc:  # noqa: BLE001
            log.warning("adb fallback reconnect failed: %s", exc)
        dead_s = self._mark_link_lost()
        log.warning(
            "adb link to %s did not come back (dead %.0fs / %.0fs)",
            old_serial,
            dead_s,
            self.link_dead_limit_s,
        )
        return False

    def sync_wifi_if_needed(
        self,
        *,
        force: bool = False,
        min_interval_s: float = 60.0,
        allow_ui_switch: bool = True,
    ) -> dict[str, object]:
        """Keep the phone on this laptop's Wi-Fi network (zero passwords) and prime `<ip>:5555` in the pool."""
        if self._in_wifi_sync:
            return {"ok": True, "action": "busy"}
        now = float(self._clock())
        if not force and self._last_wifi_sync_at > 0 and (now - self._last_wifi_sync_at) < min_interval_s:
            return {"ok": True, "action": "throttled"}
        try:
            self.guard.check("sync phone Wi-Fi with laptop")
        except OutsideWindow:
            return {"ok": True, "action": "outside_window"}
        if not self.online():
            return {"ok": False, "action": "phone_offline"}
        self._in_wifi_sync = True
        try:
            # Never launch Android Wi-Fi Settings UI on top of a secondary space.
            can_ui = allow_ui_switch
            if can_ui:
                try:
                    can_ui = self.current_user() == 0
                except Exception:  # noqa: BLE001
                    can_ui = False
            from .reconnect import Reconnector
            from .wifi_sync import sync_phone_wifi_to_laptop

            rec = Reconnector(
                self.adb,
                clock=self._clock,
                cache_path=self.transport_cache,
                lan_scan=bool(self.transport_cache is not None),
                expected_model=self.expected_model,
            )
            res = sync_phone_wifi_to_laptop(
                self,
                reconnector=rec,
                allow_ui_switch=can_ui,
                sleep=self._sleep,
                clock=self._clock,
            )
            self._last_wifi_sync_at = float(self._clock())
            return res
        except Exception as exc:  # noqa: BLE001 - best effort; must not block phone startup
            log.warning("wifi sync skipped (%s)", exc)
            return {"ok": False, "action": "error", "reason": str(exc)}
        finally:
            self._in_wifi_sync = False

    def online(self) -> bool:
        self.guard.check("check the phone")
        if self._should_use_socket():
            sock_ans = self._online_via_socket(timeout=10.0)
            if sock_ans is not None:
                if sock_ans:
                    self._mark_link_ok()
                else:
                    self._mark_link_lost()
                return sock_ans
        try:
            ok = self._run(["get-state"], timeout=20).strip() == "device"
            if ok:
                self._mark_link_ok()
            else:
                self._mark_link_lost()
            return ok
        except (subprocess.TimeoutExpired, AdbError, FileNotFoundError):
            self._mark_link_lost()
            return False

    def shell(self, command: str, timeout: int = ADB_TIMEOUT) -> str:
        self.guard.check("run a shell command")
        if self._should_use_socket():
            sock_out = self._shell_via_socket(command, timeout=timeout)
            if sock_out is not None:
                return sock_out
        return self._run(["shell", command], timeout=timeout)

    def prop(self, name: str) -> str:
        if name.startswith("ro."):
            cached = self._ro_prop_cache.get(name)
            if cached is not None:
                return cached
        val = self.shell(f"getprop {name}").strip()
        if name.startswith("ro.") and val:
            self._ro_prop_cache[name] = val
        return val

    def push(self, local: Path, remote: str) -> None:
        self.guard.check("copy a file to the phone")
        self._run(["push", str(local), remote], timeout=push_timeout_s(local))

    def pull(self, remote: str, local: Path) -> None:
        self.guard.check("copy a file from the phone")
        local.parent.mkdir(parents=True, exist_ok=True)
        self._run(["pull", remote, str(local)], timeout=300)

    def reverse_port(self, device_port: int, host_port: int) -> str:
        """`adb reverse`: a port on the phone that reaches this laptop.

        The space's browser uses it to download a clip from the laptop. A LAN address would go
        through the space's VPN (the proxy cannot reach 192.168.x.x); device loopback does not.
        """
        self.guard.check("open a port back to the laptop")
        return self._run(["reverse", f"tcp:{device_port}", f"tcp:{host_port}"], timeout=30)

    def _run_bytes(self, args: list[str], timeout: int = ADB_TIMEOUT) -> bytes:
        """Run one binary ADB command with no internal relink/retry (fail closed on link loss)."""
        command = [str(self.adb), "-s", self.serial, *args]
        done = subprocess.run(command, capture_output=True, timeout=timeout)
        if done.returncode != 0:
            err_text = done.stderr.decode("utf-8", "replace")
            if _link_lost(err_text):
                dead_s = self._mark_link_lost()
                if dead_s >= self.link_dead_limit_s:
                    raise AdbLinkLostError(command, done.returncode, err_text, dead_s=dead_s)
            raise AdbError(command, done.returncode, err_text)
        self._mark_link_ok()
        return bytes(done.stdout)

    def screencap(self, local: Path) -> None:
        self.guard.check("take a screenshot")
        local.parent.mkdir(parents=True, exist_ok=True)
        self._run(["exec-out", "screencap", "-p"], binary_path=local)

    def screencap_bytes(self, timeout: int = ADB_TIMEOUT) -> bytes:
        """Capture PNG screenshot bytes in memory through the existing guarded ADB transport."""
        self.guard.check("take a screenshot")
        return self._run_bytes(["exec-out", "screencap", "-p"], timeout=timeout)

    # -- facts -------------------------------------------------------------------------------------
    def users(self) -> list[AndroidUser]:
        """`cmd user list` gives one line per user; the running ones are marked after the braces."""
        return parse_users(self.shell("cmd user list"))

    def battery(self) -> Battery:
        out = self.shell("dumpsys battery")
        level = re.search(r"level:\s*(\d+)", out)
        temp = re.search(r"temperature:\s*(\d+)", out)
        status = re.search(r"status:\s*(\d+)", out)
        if not level or not temp:
            raise AdbError(["dumpsys", "battery"], 1, out)
        return Battery(int(level.group(1)), int(temp.group(1)) / 10.0, status.group(1) if status else "?")

    def read_current_user(self, *, timeout: float = 15.0) -> int | None:
        """Return the active foreground Android user id, or None if ADB output is unreadable."""
        out = (self.shell("am get-current-user", timeout=timeout) or "").strip()
        return int(out) if out.isdigit() else None

    def current_user(self) -> int:
        parsed = self.read_current_user()
        return parsed if parsed is not None else 0

    def max_users(self) -> int:
        out = self.shell("pm get-max-users").strip()
        m = re.search(r"(\d+)", out)
        return int(m.group(1)) if m else 0

    def timezone(self) -> str:
        return self.prop("persist.sys.timezone")

    def fore_app(self) -> tuple[str, int]:
        """(package, Android user) of the app actually in front - from the display, not a cached value.

        `dumpsys activity activities | grep` exits 1 when no line matches (screen locked, build without
        topResumedActivity); catch AdbError and fall back cleanly instead of crashing callers (P9).
        """
        out = ""
        for cmd in (
            "dumpsys activity activities | grep -m1 topResumedActivity",
            "dumpsys activity activities | grep -m1 -E 'mResumedActivity|ResumedActivity'",
        ):
            try:
                out = self.shell(cmd, timeout=20)
            except AdbLinkLostError:
                raise
            except AdbError:
                out = ""
            m = re.search(r"u(\d+)\s+([\w.]+)/", out)
            if m:
                return m.group(2), int(m.group(1))
        focus = self.focused_window()
        m = re.search(r"u(\d+)\s+([\w.]+)/", focus)
        if m:
            return m.group(2), int(m.group(1))
        return "", self.current_user()

    def package_version(self, package: str) -> str | None:
        """None when the app is not installed: `grep` finds nothing and adb exits 1, which is an answer too."""
        try:
            out = self.shell(f"dumpsys package {package} | grep -m1 versionName")
        except AdbLinkLostError:
            raise
        except AdbError:
            return None
        m = re.search(r"versionName=(\S+)", out)
        return m.group(1) if m else None

    def packages(self, user: int) -> list[str]:
        out = self.shell(f"pm list packages --user {user}")
        return sorted(line.split(":", 1)[1].strip() for line in out.splitlines() if ":" in line)

    # -- actions -----------------------------------------------------------------------------------
    def create_user(self, name: str) -> int:
        self.guard.check("create a user")
        out = self.shell(f'pm create-user --user-type android.os.usertype.full.SECONDARY "{name}"')
        m = re.search(r"id (\d+)", out)
        if not m:
            raise AdbError(["pm", "create-user"], 1, out)
        return int(m.group(1))

    def remove_user(self, user_id: int) -> str:
        self.guard.check("remove a user")
        return self.shell(f"pm remove-user {user_id}").strip()

    def start_user(self, user_id: int) -> str:
        self.guard.check("start a user")
        return self.shell(f"am start-user {user_id}").strip()

    def stop_user(self, user_id: int) -> str:
        self.guard.check("stop a user")
        return self.shell(f"am stop-user -f {user_id}").strip()

    def switch_user(self, user_id: int) -> str:
        self.guard.check("switch the foreground user")
        return self.shell(f"am switch-user {user_id}").strip()

    def focused_window(self) -> str:
        """The window in front (`mCurrentFocus`), read with plain adb: works when uiautomator2 cannot."""
        try:
            out = self.shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'", timeout=20)
        except AdbLinkLostError:
            raise
        except AdbError:
            return ""
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if not lines:
            return ""
        for ln in lines:
            if not ln.lower().endswith("=null"):
                return ln
        return lines[0]

    def close_system_dialogs(self) -> str:
        """Close system pop-ups (USB chooser, ANR box, notification shade) with adb only.

        2026-11-30: a "Use USB for" chooser and an "XOS Launcher isn't responding" box sat on top
        of the space, and uiautomator2's attach then hung for 10+ minutes. Plain adb still works,
        so this runs before every attach. BACK only closes a dialog; it never presses Post.
        2026-12-10: dropped deprecated `ACTION_CLOSE_SYSTEM_DIALOGS` broadcast (restricted since
        Android 12; timed out after 20 s on Android 13 and prevented KEYCODE_BACK from running).
        """
        self.guard.check("close system pop-ups")
        from .health import is_system_anr_focus, tap_anr_wait

        closed: list[str] = []
        for _ in range(4):
            focus = self.focused_window()
            sys_anr = is_system_anr_focus(focus)
            if not (SYSTEM_POPUP.search(focus) or sys_anr):
                break
            closed.append(focus[:120])
            low_focus = focus.lower()
            if "xoslauncher" in low_focus and not sys_anr:
                try:
                    cur_user = _read_active_user(self)
                    if cur_user is not None and cur_user > 0 and cur_user != 999:
                        self.shell(f"am force-stop --user {cur_user} {XOS_LAUNCHER_PACKAGE}", timeout=15)
                except Exception as exc:  # noqa: BLE001 - best effort; still send dialog dismiss below
                    if _is_fatal_adb_guard(exc):
                        raise
            if "notificationshade" in low_focus or "statusbar" in low_focus:
                try:
                    self.shell("cmd statusbar collapse", timeout=5)
                except Exception as exc:  # noqa: BLE001 - best effort; KEYCODE_BACK follows
                    if _is_fatal_adb_guard(exc):
                        raise
            try:
                if not (sys_anr and tap_anr_wait(self)):
                    self.shell("input keyevent KEYCODE_BACK", timeout=10)
            except Exception as exc:  # noqa: BLE001 - keep checking on the next iteration
                if _is_fatal_adb_guard(exc):
                    raise
            time.sleep(1.0)
            if sys_anr:
                health_guard = getattr(self, "health_guard", None)
                recorder = getattr(health_guard, "record_system_anr", None)
                if callable(recorder):
                    recorder("adb_focus", focus[:120])
        return "; ".join(closed)

    def force_stop(self, package: str, user: int = 0) -> str:
        self.guard.check("force-stop an app")
        return self.shell(f"am force-stop --user {user} {package}").strip()

    def start_app(self, package: str, user: int = 0) -> str:
        """Launch an app in a user. `monkey` has no --user on this build, so resolve the activity and `am start`.

        The component is quoted: YouTube's is `com.google.android.youtube/.app.honeycomb.Shell$HomeActivity`,
        and this phone's shell expands `$HomeActivity` away, so `am start` answered "Activity class ...
        Shell does not exist" and the app never opened (measured 2026-11-21).

        A user that has just been switched to has no activities registered for a second or two, so
        `resolve-activity` answers nothing and the app looked "not installed" (a login in a fresh space
        failed that way, 2026-11-21). Wait for it, nudging with `pm install-existing`.
        """
        def _am_start_ok(raw_out: str) -> bool:
            low = (raw_out or "").strip().lower()
            if not low:
                return False
            return not any(
                bad in low
                for bad in ("error:", "does not exist", "unable to resolve", "not running", "securityexception")
            )

        self.guard.check("open an app")
        cache_key = (int(user), package)
        component = self._component_cache.get(cache_key, "")
        if component:
            try:
                out = self.shell(f"am start --user {user} -n '{component}'", timeout=30).strip()
                if _am_start_ok(out):
                    return out
            except Exception as exc:  # noqa: BLE001 - invalidate cache and re-resolve below
                if _is_fatal_adb_guard(exc):
                    raise
            self._component_cache.pop(cache_key, None)
            component = ""

        def _parse_component(raw_out: str) -> str:
            prefix = f"{package}/"
            for line in (raw_out or "").splitlines():
                val = line.strip()
                if val.startswith(prefix) and " " not in val and len(val) > len(prefix):
                    return val
            return ""

        last_adb_error: AdbError | None = None
        start_adb_error: AdbError | None = None
        saw_clean_shell = False

        def _try_resolve(cmd: str) -> str:
            nonlocal last_adb_error, saw_clean_shell
            try:
                raw = self.shell(cmd, timeout=30)
                saw_clean_shell = True
                return _parse_component(raw)
            except AdbLinkLostError:
                raise
            except AdbError as exc:
                last_adb_error = exc
                return ""

        deadline = time.monotonic() + 25
        delay = 0.25
        while time.monotonic() < deadline and not component:
            for resolve_cmd in (
                f"cmd package resolve-activity --brief --user {user} {package}",
                f"cmd package resolve-activity --brief --user {user} -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {package}",
            ):
                component = _try_resolve(resolve_cmd)
                if component:
                    break
            if not component:
                if int(user) != 0:
                    try:
                        self.shell(f"pm install-existing --user {user} {package}", timeout=30)
                    except Exception as exc:  # noqa: BLE001 - the nudge is best effort
                        if _is_fatal_adb_guard(exc):
                            raise
                time.sleep(delay)
                delay = min(1.5, delay * 1.8)

        verified_installed_cold = False
        if not component and int(user) != 0:
            # Cold secondary users can fail resolve-activity briefly even when active Packages confirms installed=true.
            try:
                pkg_dump = self.shell(f"dumpsys package {package}", timeout=30)
                saw_clean_shell = True
            except AdbLinkLostError:
                raise
            except AdbError as exc:
                last_adb_error = exc
                pkg_dump = ""
            active_dump = pkg_dump.split("Hidden system packages:", 1)[0]
            user_line_re = re.compile(rf"^\s*User\s+{int(user)}:[^\n]*$", re.M | re.I)
            for match in user_line_re.finditer(active_dump):
                line = match.group(0)
                if re.search(r"\binstalled=true\b", line, re.I) and not re.search(r"\bhidden=true\b", line, re.I):
                    verified_installed_cold = True
                    break
            if not verified_installed_cold:
                try:
                    listed = self.shell(f"pm list packages --user {user} {package}", timeout=20)
                    saw_clean_shell = True
                    if any(line.strip() == f"package:{package}" for line in listed.splitlines()):
                        verified_installed_cold = True
                except AdbLinkLostError:
                    raise
                except AdbError as exc:
                    last_adb_error = exc
            if verified_installed_cold:
                component = _try_resolve(f"cmd package resolve-activity --brief --user 0 {package}")

        if component:
            try:
                out = self.shell(f"am start --user {user} -n '{component}'", timeout=30).strip()
                saw_clean_shell = True
            except AdbLinkLostError:
                raise
            except AdbError as exc:
                last_adb_error = exc
                start_adb_error = exc
                out = ""
            if _am_start_ok(out):
                self._component_cache[cache_key] = component
                return out
            self._component_cache.pop(cache_key, None)
            verified_installed_cold = True

        if verified_installed_cold:
            for attempt in range(2):
                try:
                    out = self.shell(
                        f"am start --user {user} -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p {package}",
                        timeout=30,
                    ).strip()
                    saw_clean_shell = True
                except AdbLinkLostError:
                    raise
                except AdbError as exc:
                    last_adb_error = exc
                    start_adb_error = exc
                    out = ""
                if _am_start_ok(out):
                    return out
                if attempt == 0:
                    time.sleep(1.0)
        if start_adb_error is not None:
            raise start_adb_error
        if not saw_clean_shell and last_adb_error is not None:
            raise last_adb_error
        raise RuntimeError(f"{package} is not installed in user {user}")

    def install_existing(self, package: str, user: int) -> str:
        self.guard.check("install an app into a user")
        return self.shell(f"pm install-existing --user {user} {package}").strip()

    def install_apk(self, path: Path) -> str:
        self.guard.check("install an app")
        return self._run(["install", "-r", str(path)], timeout=600)

    def install_multiple(self, paths: list[Path]) -> str:
        self.guard.check("install an app")
        return self._run(["install-multiple", "-r", *[str(p) for p in paths]], timeout=900)

    def uninstall_for_user(self, package: str, user: int) -> str:
        self.guard.check("uninstall an app for a user")
        return self.shell(f"pm uninstall --user {user} {package}").strip()

    def grant(self, package: str, permission: str, user: int) -> str:
        self.guard.check("grant a permission")
        return self.shell(f"pm grant --user {user} {package} {permission}").strip()

    def appops(self, package: str, op: str, mode: str, user: int) -> str:
        self.guard.check("set an app-op")
        return self.shell(f"appops set --user {user} {package} {op} {mode}").strip()

    def settings_put(self, namespace: str, key: str, value: str, user: int) -> str:
        self.guard.check("change a setting")
        return self.shell(f"settings --user {user} put {namespace} {key} {value}").strip()

    def settings_get(self, namespace: str, key: str, user: int) -> str:
        return self.shell(f"settings --user {user} get {namespace} {key}").strip()

    def set_timezone(self, zone: str) -> str:
        self.guard.check("change the time zone")
        return self.shell(f"cmd alarm set-timezone {zone}").strip()

    def tap(self, x: int, y: int) -> None:
        self.guard.check("tap the screen")
        jx = max(1, int(round(x + max(-4.0, min(4.0, random.gauss(0.0, 1.5))))))
        jy = max(1, int(round(y + max(-4.0, min(4.0, random.gauss(0.0, 1.5))))))
        press_ms = max(45, min(105, int(round(random.gauss(68.0, 14.0)))))
        self.shell(f"input swipe {jx} {jy} {jx} {jy} {press_ms}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.guard.check("swipe the screen")
        self.shell(f"input swipe {x1} {y1} {x2} {y2} {ms}")

    def scan_media(self, remote_path: str, timeout: int = 10) -> str:
        """Ask the media scanner to index a file. On some builds the broadcast never returns: short timeout."""
        self.guard.check("index a video")
        return self.shell(
            f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote_path}", timeout=timeout
        ).strip()

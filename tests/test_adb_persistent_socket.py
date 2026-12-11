"""Unit tests for persistent ADB daemon TCP shell socket, shell batching, and metadata caches."""

from __future__ import annotations

import re
import socket
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli
from robotapp.adb import AdbLinkLostError, AdbPhone, batch_shell
from robotapp.config import Settings
from robotapp.fake import FakePhone, fake_guard


def _start_fake_adb_server(
    *,
    drop_on_call: int = 0,
    offline_serial: str = "",
    support_v2_raw: bool = True,
    stall_cmd: str = "",
) -> tuple[int, dict[str, int], callable]:
    stats = {"connections": 0, "persistent_sessions": 0, "v2_raw_sessions": 0, "shell_v2_calls": 0, "cmds": 0, "stalled_seen": 0}
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def recv_exact(conn: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf.extend(chunk)
        return bytes(buf)

    def send_v2(conn: socket.socket, pkt_id: int, payload: bytes) -> None:
        conn.sendall(bytes([pkt_id]) + len(payload).to_bytes(4, "little") + payload)

    def handle(conn: socket.socket) -> None:
        stats["connections"] += 1
        serial = ""
        try:
            with conn:
                while True:
                    length = int(recv_exact(conn, 4).decode("ascii"), 16)
                    pkt = recv_exact(conn, length).decode("utf-8", "replace")
                    if pkt.startswith("host:transport:"):
                        serial = pkt.split("host:transport:", 1)[1]
                        if offline_serial and serial == offline_serial:
                            msg = b"device offline"
                            conn.sendall(b"FAIL" + f"{len(msg):04x}".encode("ascii") + msg)
                            return
                        conn.sendall(b"OKAY")
                        continue
                    if pkt == "shell,v2,raw:":
                        if not support_v2_raw:
                            msg = b"unknown service"
                            conn.sendall(b"FAIL" + f"{len(msg):04x}".encode("ascii") + msg)
                            return
                        stats["persistent_sessions"] += 1
                        stats["v2_raw_sessions"] += 1
                        conn.sendall(b"OKAY")
                        buf = ""
                        while True:
                            hdr = recv_exact(conn, 5)
                            pid, plen = hdr[0], int.from_bytes(hdr[1:5], "little")
                            data = recv_exact(conn, plen) if plen > 0 else b""
                            if pid != 0:
                                continue
                            buf += data.decode("utf-8", "replace")
                            while "\n" in buf:
                                m = re.search(r"^(.*?)\nprintf '\\n(__ROBOT_DONE_[^:]+):%d\\n' \$\?\n", buf, re.DOTALL)
                                if not m:
                                    break
                                cmd = m.group(1).strip()
                                sent = m.group(2)
                                buf = buf[m.end():]
                                stats["cmds"] += 1
                                if stall_cmd and cmd == stall_cmd:
                                    stats["stalled_seen"] += 1
                                    stop.wait(timeout=3.0)
                                    return
                                if drop_on_call and stats["cmds"] == drop_on_call:
                                    return
                                if cmd == "emit_stderr_ok":
                                    send_v2(conn, 2, b"stderr noise\n")
                                    send_v2(conn, 1, f"clean_stdout\n\n{sent}:0\n".encode("utf-8"))
                                elif cmd == "fail_with_stderr":
                                    send_v2(conn, 2, b"boom detail\n")
                                    send_v2(conn, 1, f"\n{sent}:7\n".encode("utf-8"))
                                else:
                                    send_v2(conn, 1, f"echo:{serial}:{cmd}\n\n{sent}:0\n".encode("utf-8"))
                        return
                    if pkt == "shell:":
                        stats["persistent_sessions"] += 1
                        conn.sendall(b"OKAY")
                        buf = ""
                        while True:
                            chunk = conn.recv(8192)
                            if not chunk:
                                return
                            buf += chunk.decode("utf-8", "replace")
                            while "\n" in buf:
                                line, buf = buf.split("\n", 1)
                                m = re.search(r"printf '\\n(__ROBOT_DONE_[^:]+):%d\\n'", line)
                                if not m:
                                    continue
                                cmd = line.split("; printf", 1)[0].strip()
                                if "stty -echo" not in cmd:
                                    stats["cmds"] += 1
                                    if drop_on_call and stats["cmds"] == drop_on_call:
                                        return
                                out = "ok" if "stty -echo" in cmd else f"echo:{serial}:{cmd}"
                                conn.sendall(f"{out}\r\n{m.group(1)}:0\r\n".encode("utf-8"))
                        return
                    if pkt.startswith("shell,v2:"):
                        stats["shell_v2_calls"] += 1
                        conn.sendall(b"OKAY")
                        return
                    msg = b"unknown service"
                    conn.sendall(b"FAIL" + f"{len(msg):04x}".encode("ascii") + msg)
                    return
        except (EOFError, OSError, ValueError):
            return

    def serve() -> None:
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return port, stats, lambda: (stop.set(), srv.close(), t.join(timeout=2.0))


def test_adb_persistent_socket_setting_defaults_off_and_forwards_from_cli(tmp_path: Path, monkeypatch) -> None:
    empty_env = tmp_path / ".env"
    monkeypatch.delenv("ROBOTAPP_ADB_PERSISTENT_SOCKET", raising=False)
    assert Settings().adb_persistent_socket is False
    assert Settings.load(empty_env).adb_persistent_socket is False

    monkeypatch.setenv("ROBOTAPP_ADB_PERSISTENT_SOCKET", "1")
    assert Settings.load(empty_env).adb_persistent_socket is True
    monkeypatch.setenv("ROBOTAPP_ADB_PERSISTENT_SOCKET", "0")
    assert Settings.load(empty_env).adb_persistent_socket is False

    monkeypatch.setattr(cli, "resolve_transports", lambda settings, emit_event=True: ("127.0.0.1:5555", ["127.0.0.1:5555"]))
    monkeypatch.setattr(AdbPhone, "sync_wifi_if_needed", lambda self, **kw: {"ok": True})
    args = SimpleNamespace(fake=False, json=True)
    p_off, _ = cli.build(args, Settings(adb=Path("adb"), serial="127.0.0.1:5555", data_dir=tmp_path))
    p_on, _ = cli.build(
        args,
        Settings(adb=Path("adb"), serial="127.0.0.1:5555", data_dir=tmp_path, adb_persistent_socket=True),
    )
    assert p_off.adb_persistent_socket is False
    assert p_on.adb_persistent_socket is True


def test_adb_persistent_socket_default_off_uses_subprocess_not_socket(monkeypatch) -> None:
    port, stats, shutdown = _start_fake_adb_server()
    spawns: list[list[str]] = []

    def fake_run(cmd, capture_output=True, timeout=None, **kw):
        spawns.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout=b"subproc:ok\n", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    phone = AdbPhone(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), adb_port=port)
    try:
        assert phone.adb_persistent_socket is False
        assert phone.shell("id").strip() == "subproc:ok"
        assert len(spawns) == 1
        assert stats["connections"] == 0
        assert stats["persistent_sessions"] == 0
    finally:
        phone.close()
        shutdown()


def test_adb_persistent_shell_zero_spawns_and_self_heals_on_drop(monkeypatch) -> None:
    port, stats, shutdown = _start_fake_adb_server(drop_on_call=4)
    spawns = [0]
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: (spawns.__setitem__(0, spawns[0] + 1), None)[1])
    phone = AdbPhone(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), adb_port=port, persistent_socket=True)
    try:
        assert phone.adb_persistent_socket is True
        for i in range(6):
            assert phone.shell(f"cmd_{i}").strip() == f"echo:127.0.0.1:5555:cmd_{i}"
        assert spawns[0] == 0
        assert stats["persistent_sessions"] == 2
        assert stats["shell_v2_calls"] == 0
    finally:
        phone.close()
        shutdown()


def test_adb_component_and_ro_prop_caches_and_batch_shell() -> None:
    calls: list[str] = []

    class StubAdb(AdbPhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            calls.append(command)
            if command.startswith("getprop "):
                return "33\n"
            if "resolve-activity" in command:
                return "com.zhiliaoapp.musically/.MainActivity\n"
            if "__RB_BSEP_0__" in command:
                return "one\n__RB_BSEP_0__\ntwo\n__RB_BSEP_1__\n"
            return "Starting: Intent\n"

    phone = StubAdb(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), persistent_socket=False)
    assert phone.prop("ro.build.version.sdk") == "33"
    assert phone.prop("ro.build.version.sdk") == "33"
    assert calls.count("getprop ro.build.version.sdk") == 1
    phone.start_app("com.zhiliaoapp.musically", 10)
    phone.start_app("com.zhiliaoapp.musically", 10)
    assert sum("resolve-activity" in c for c in calls) == 1
    assert batch_shell(phone, ["echo one", "echo two"]) == ["one", "two"]
    assert batch_shell(FakePhone(), ["echo one", "echo two"]) is None


def test_adb_socket_offline_relinks_and_enforces_link_dead_limit() -> None:
    port, _stats, shutdown = _start_fake_adb_server(offline_serial="dead:5555")
    now = [0.0]
    phone = AdbPhone(
        Path("adb"), "dead:5555", guard=fake_guard(), adb_port=port, persistent_socket=True,
        link_dead_limit_s=120.0, clock=lambda: now[0],
    )
    try:
        switched = [False]
        def fake_relink(wait_s: float = 9.0) -> bool:
            if not switched[0]:
                switched[0] = True
                phone.close()
                phone.serial = "live:5555"
                return True
            now[0] += 130.0
            return False
        phone._relink = fake_relink  # type: ignore[method-assign]
        assert phone.shell("id").strip() == "echo:live:5555:id"
        phone.close()
        phone.serial = "dead:5555"
        with pytest.raises(AdbLinkLostError):
            phone.shell("id")
    finally:
        phone.close()
        shutdown()


def test_adb_persistent_v2_raw_separates_stderr_and_legacy_fallback_strips_cr(monkeypatch) -> None:
    from robotapp.adb import AdbError

    port, stats, shutdown = _start_fake_adb_server(support_v2_raw=True)
    phone = AdbPhone(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), adb_port=port, persistent_socket=True)
    try:
        out = phone.shell("emit_stderr_ok")
        assert out == "clean_stdout\n"
        assert "\r" not in out
        assert "stderr noise" not in out
        assert stats["v2_raw_sessions"] == 1
        with pytest.raises(AdbError) as exc_info:
            phone.shell("fail_with_stderr")
        assert exc_info.value.code == 7
        assert "boom detail" in str(exc_info.value)
    finally:
        phone.close()
        shutdown()

    port2, stats2, shutdown2 = _start_fake_adb_server(support_v2_raw=False)
    phone2 = AdbPhone(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), adb_port=port2, persistent_socket=True)
    try:
        out2 = phone2.shell("legacy_cmd")
        assert out2 == "echo:127.0.0.1:5555:legacy_cmd"
        assert "\r" not in out2
        assert stats2["v2_raw_sessions"] == 0
        assert stats2["persistent_sessions"] == 1
    finally:
        phone2.close()
        shutdown2()


def test_adb_persistent_timeout_never_retries_command_and_recovers_cleanly(monkeypatch) -> None:
    port, stats, shutdown = _start_fake_adb_server(support_v2_raw=True, stall_cmd="slow_tap")
    spawns = [0]
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: (spawns.__setitem__(0, spawns[0] + 1), None)[1])
    phone = AdbPhone(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), adb_port=port, persistent_socket=True)
    try:
        assert phone.shell("warmup").strip() == "echo:127.0.0.1:5555:warmup"
        with pytest.raises(subprocess.TimeoutExpired):
            phone.shell("slow_tap", timeout=0.25)
        assert stats["stalled_seen"] == 1
        assert spawns[0] == 0
        assert stats["shell_v2_calls"] == 0
        # Next command opens a fresh persistent shell cleanly with zero desync.
        assert phone.shell("after_timeout").strip() == "echo:127.0.0.1:5555:after_timeout"
        assert stats["persistent_sessions"] == 2
    finally:
        phone.close()
        shutdown()

"""The phone, over adb.

One class talks to the real phone (`AdbPhone`); one stands in for it in tests (`FakePhone`, in fake.py). Both
implement `Phone`, and every phone method asks the `WindowGuard` first, so the 06:00-10:00 rule holds for every
caller â€” a job, the CLI, or a test that forgot to check.

adb output is kept short on purpose (Â§11: "keep adb output short"): helpers return what the caller needs, not
whole UI dumps.
"""

from __future__ import annotations

import logging
import random
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol

from .log import short
from .window import OutsideWindow, WindowGuard

log = logging.getLogger("robotapp")

ADB_TIMEOUT = 60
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
        or "error: closed" in t
        or "no devices/emulators found" in t
        or "device unauthorized" in t
        or "protocol fault" in t
        or "device still authorizing" in t
    )


class AdbPhone:
    """The real phone. `serial` is `host:port` for Wi-Fi adb or a USB serial."""

    def __init__(
        self,
        adb: Path,
        serial: str,
        guard: WindowGuard | None = None,
        *,
        usb_serial: str = "",
        configured_serial: str = "",
        transports: Iterable[str] = (),
        transport_cache: Path | None = None,
        link_dead_limit_s: float = LINK_DEAD_LIMIT_S,
        clock=time.monotonic,
        sleep=time.sleep,
    ) -> None:
        from .reconnect import _tcp_5555_candidate

        self.adb = Path(adb)
        self.serial = serial
        self.guard = guard or WindowGuard()
        self.usb_serial = usb_serial
        self.configured_serial = configured_serial
        self.transport_cache = transport_cache
        self.link_dead_limit_s = max(1.0, float(link_dead_limit_s))
        self._clock = clock
        self._sleep = sleep
        self._link_lost_since: float | None = None
        self._last_wifi_sync_at: float = 0.0
        self._in_wifi_sync: bool = False
        self.transports: list[str] = []
        for cand in (
            serial,
            usb_serial,
            configured_serial,
            _tcp_5555_candidate(configured_serial),
            *transports,
        ):
            self.register_transport(cand)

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
        command = [str(self.adb), "-s", self.serial, *args]
        if binary_path is not None:  # screencap: write the bytes straight to the file
            with binary_path.open("wb") as fh:
                done = subprocess.run(command, stdout=fh, stderr=subprocess.PIPE, timeout=timeout)
            err_text = done.stderr.decode("utf-8", "replace")
            if done.returncode != 0 and _link_lost(err_text):
                self._mark_link_lost()
                if self._relink_rounds():
                    command = [str(self.adb), "-s", self.serial, *args]
                    with binary_path.open("wb") as fh:
                        done = subprocess.run(command, stdout=fh, stderr=subprocess.PIPE, timeout=timeout)
                    err_text = done.stderr.decode("utf-8", "replace")
            if done.returncode != 0:
                if _link_lost(err_text):
                    dead_s = self._mark_link_lost()
                    if dead_s >= self.link_dead_limit_s:
                        raise AdbLinkLostError(command, done.returncode, err_text, dead_s=dead_s)
                raise AdbError(command, done.returncode, err_text)
            self._mark_link_ok()
            return ""
        done = subprocess.run(command, capture_output=True, timeout=timeout)
        out = done.stdout.decode("utf-8", "replace")
        err = done.stderr.decode("utf-8", "replace")
        if done.returncode != 0 and _link_lost(out + err):
            # "device offline" / "not found" / "closed" means the command never reached the phone,
            # so one retry cannot repeat an action. Rebuild `command` in case `_relink` switched
            # `self.serial` (e.g. dead Wi-Fi port -> USB, :5555, or mDNS).
            self._mark_link_lost()
            if self._relink_rounds():
                command = [str(self.adb), "-s", self.serial, *args]
                done = subprocess.run(command, capture_output=True, timeout=timeout)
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
        for _ in range(self.RELINK_ROUNDS):
            if self._relink():
                return True
            if self.link_dead_exceeded():
                break
        return False

    def _relink(self, wait_s: float = 9.0) -> bool:
        """Recover a dropped adb link within ~10 s across the full transport pool (USB <-> Wi-Fi <-> mDNS).

        2026-12-10: previously hung 20+ s running `adb connect <dead_wifi>` before checking already-online
        transports. Now checks live alternatives first via `Reconnector.switch_transport` within `wait_s`
        and logs every switch.
        """
        from .reconnect import Reconnector, is_wifi_serial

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
        return self._run(["shell", command], timeout=timeout)

    def prop(self, name: str) -> str:
        return self.shell(f"getprop {name}").strip()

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

    def screencap(self, local: Path) -> None:
        self.guard.check("take a screenshot")
        local.parent.mkdir(parents=True, exist_ok=True)
        self._run(["exec-out", "screencap", "-p"], binary_path=local)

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

    def current_user(self) -> int:
        out = self.shell("am get-current-user").strip()
        return int(out) if out.isdigit() else 0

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
        except AdbError:
            return ""
        return out.strip().splitlines()[0] if out.strip() else ""

    def close_system_dialogs(self) -> str:
        """Close system pop-ups (USB chooser, ANR box, notification shade) with adb only.

        2026-11-30: a "Use USB for" chooser and an "XOS Launcher isn't responding" box sat on top
        of the space, and uiautomator2's attach then hung for 10+ minutes. Plain adb still works,
        so this runs before every attach. BACK only closes a dialog; it never presses Post.
        2026-12-10: dropped deprecated `ACTION_CLOSE_SYSTEM_DIALOGS` broadcast (restricted since
        Android 12; timed out after 20 s on Android 13 and prevented KEYCODE_BACK from running).
        """
        self.guard.check("close system pop-ups")
        closed: list[str] = []
        for _ in range(4):
            focus = self.focused_window()
            if not SYSTEM_POPUP.search(focus):
                break
            closed.append(focus[:120])
            low_focus = focus.lower()
            if "xoslauncher" in low_focus:
                try:
                    cur_user = self.current_user()
                    self.shell(f"am force-stop --user {cur_user} {XOS_LAUNCHER_PACKAGE}", timeout=15)
                except Exception:  # noqa: BLE001 - best effort; still send dialog dismiss below
                    pass
            if "notificationshade" in low_focus or "statusbar" in low_focus:
                try:
                    self.shell("cmd statusbar collapse", timeout=5)
                except Exception:  # noqa: BLE001 - best effort; KEYCODE_BACK follows
                    pass
            try:
                self.shell("input keyevent KEYCODE_BACK", timeout=10)
            except Exception:  # noqa: BLE001 - keep checking on the next iteration
                pass
            time.sleep(1.0)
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
        self.guard.check("open an app")
        component = ""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not component:
            out = self.shell(f"cmd package resolve-activity --brief --user {user} {package}", timeout=30)
            component = next((line.strip() for line in out.splitlines() if "/" in line and " " not in line.strip()), "")
            if not component:
                try:
                    self.shell(f"pm install-existing --user {user} {package}", timeout=30)
                except Exception:  # noqa: BLE001 - the nudge is best effort
                    pass
                time.sleep(2.0)
        if not component:
            raise RuntimeError(f"{package} is not installed in user {user}")
        return self.shell(f"am start --user {user} -n '{component}'", timeout=30).strip()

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

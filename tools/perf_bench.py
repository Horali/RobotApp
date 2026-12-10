"""Repeatable performance and reliability benchmark for RobotApp (`--fake` ONLY).

NEVER touches a real phone, NEVER runs real `adb` against any physical device, and NEVER reads `.env`
or real secrets. Uses instrumented `FakePhone` / multi-platform scripted `Screen` and a 100% local
loopback fake ADB transport microbenchmark.

Measures:
1. Real-clock `--fake` reference run (2 full sittings: US 3-app Space 10 + G2G 2-app User 0) with zero
   orchestration sleep mocking (only passive `engage()` feed dwell is stubbed and accounted separately).
2. 10-sitting multi-platform stress & fault suite (26 posts across TikTok, Instagram, YouTube, User 0
   and secondary spaces 10/11/12, covering VPN wake, popups/ANRs, keyboard focus, disabled Next,
   transient ADB drop, screen reconnect, Wi-Fi ADB noise, TikTok LIVE escape, Meta saved chooser,
   own-Reel viewer, YouTube Private->Public flip, multi-video MediaStore staging, slow UI settling,
   and journal publish-latch safety).
3. Realistic real-phone projected sitting time separating machine/orchestration overhead from
   intentional stealth humanizer dwell.
4. Local loopback `AdbPhone` transport microbenchmark (subprocess spawns vs persistent transport).
5. Cold startup microbenchmark (`TouchSynthesizer` template load + `popups.load_rules`).
6. Upload Sandwich stealth dwell audit (verifies intentional dwell vs accidental double-engage).
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import logging
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robotapp import cli, clip as clip_mod, engage as engage_mod, g2g as g2g_mod, leakcheck, media, popups
from robotapp import recovery, sitting as sitting_mod, spaces, timezone as tz_mod, touch_model, ui, upload_watch, vpn
from robotapp.adb import AdbError, AdbPhone
from robotapp.config import Settings
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import POSTED, UNSURE, Journal
from robotapp.post import base as post_base, instagram as ig_mod, tiktok as tt_mod, youtube as yt_mod
from robotapp.sitting import Sitting
from robotapp.ui import Element
from robotapp.window import WIB

# Suppress noisy INFO logs during benchmark runs unless --verbose is passed.
logging.getLogger("robotapp").setLevel(logging.ERROR)
logging.getLogger("robotapp.ui").setLevel(logging.ERROR)


# ==============================================================================
# Shared Swarm Benchmark Lock (%TEMP%\perf-swarm-bench.lock)
# ==============================================================================
def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _lock_paths() -> list[Path]:
    """Shared cross-repo swarm lock (fixed Windows LocalAppData Temp path so all agents share one lock)."""
    if os.name == "nt":
        fixed = Path(r"C:\Users\child\AppData\Local\Temp\perf-swarm-bench.lock")
        if fixed.parent.exists():
            return [fixed]
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return [Path(local_app) / "Temp" / "perf-swarm-bench.lock"]
    return [Path(tempfile.gettempdir()) / "perf-swarm-bench.lock"]


class SharedBenchLock:
    """Atomic directory lock shared across the 3-repo optimization swarm."""

    STALE_SECONDS = 15 * 60.0

    def __init__(self, timeout_s: float = 900.0) -> None:
        self.paths = _lock_paths()
        self.timeout_s = timeout_s
        self._acquired: list[Path] = []

    def _acquire_one(self, lock_dir: Path) -> None:
        lock_dir.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_s
        while True:
            try:
                os.mkdir(lock_dir)
                meta = {"pid": os.getpid(), "ts": time.time(), "repo": "RobotApp"}
                (lock_dir / "owner.json").write_text(json.dumps(meta), encoding="utf-8")
                return
            except FileExistsError:
                owner_file = lock_dir / "owner.json"
                # Brief grace window in case another process just called os.mkdir.
                if not owner_file.exists():
                    time.sleep(0.25)
                stale = False
                try:
                    if owner_file.exists():
                        data = json.loads(owner_file.read_text(encoding="utf-8"))
                        pid = int(data.get("pid") or 0)
                        ts = float(data.get("ts") or 0.0)
                        age = time.time() - ts
                        if age > self.STALE_SECONDS or (pid > 0 and not _pid_alive(pid)):
                            stale = True
                    else:
                        age = time.time() - lock_dir.stat().st_mtime
                        if age > self.STALE_SECONDS:
                            stale = True
                except OSError:
                    stale = False
                if stale:
                    shutil.rmtree(lock_dir, ignore_errors=True)
                    continue
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out waiting for shared benchmark lock {lock_dir}")
                time.sleep(1.0)

    def __enter__(self) -> "SharedBenchLock":
        try:
            for p in self.paths:
                self._acquire_one(p)
                self._acquired.append(p)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc) -> bool:
        for p in reversed(self._acquired):
            shutil.rmtree(p, ignore_errors=True)
        self._acquired.clear()
        return False


# ==============================================================================
# Honest Real-Phone Cost Model (empirically grounded on Infinix X6815D Wi-Fi ADB)
# ==============================================================================
# All values in milliseconds, documented against HANDOFF.md / codebase measurements.
REAL_PHONE_MODEL = {
    "adb_subprocess_spawn_ms": 45.0,    # Windows CreateProcess(adb.exe) + teardown overhead
    "adb_persistent_rpc_ms": 3.0,       # Localhost TCP socket (127.0.0.1:5037) framing overhead
    "shell_light_ms": 90.0,             # getprop / settings / am get-current-user / rm / pm grant
    "shell_medium_ms": 180.0,           # dumpsys battery/window/activity/connectivity/netstats, pm list, content query
    "shell_heavy_ms": 350.0,            # dumpsys notification --noredact, dumpsys package, dumpsys window policy
    "batched_subcmd_ms": 22.0,          # incremental cost per extra `;`-chained command inside 1 shell roundtrip
    "ui_dump_ms": 650.0,                # uiautomator2 dump_hierarchy (or VisionScreen capture+OCR) over Wi-Fi
    "push_20mb_ms": 4000.0,             # physical Wi-Fi transfer for a typical ~20 MB short clip (invariant)
    "ui_action_ms": 85.0,               # tap / back / set_text RPC latency
    "app_cold_start_floor_s": 3.2,      # honest physical cold-start render time for TT/IG/YT on Infinix X6815D
}


def _classify_shell_cmd(cmd: str) -> tuple[str, int]:
    """Return `(tier, subcmd_count)` for honest real-phone latency projection."""
    # Count chained subcommands (`;` or `&&`), ignoring redirections.
    parts = [p.strip() for p in re.split(r";|&&", cmd) if p.strip()]
    n_sub = max(1, len(parts))
    low = cmd.lower()
    if (
        "dumpsys notification" in low
        or "dumpsys package" in low
        or "dumpsys window policy" in low
        or "content write" in low
    ):
        return "heavy", n_sub
    if (
        "dumpsys " in low
        or "pm list" in low
        or "content query" in low
        or "content insert" in low
        or "content delete" in low
        or "content call" in low
        or "cmd package resolve-activity" in low
        or "am start " in low
        or "am switch-user" in low
        or "am stop-user" in low
        or "am start-user" in low
        or "ps -a" in low
        or "ime list" in low
    ):
        return "medium", n_sub
    return "light", n_sub


def _adb_uses_persistent_transport() -> bool:
    """Detect whether production `AdbPhone` supports a persistent socket/shell transport."""
    return bool(
        getattr(AdbPhone, "SUPPORTS_PERSISTENT_TRANSPORT", False)
        or hasattr(AdbPhone, "_shell_via_socket")
        or hasattr(AdbPhone, "_persistent_shell")
    )


def _fresh_ig_shortcode(now_ts: float | None = None) -> str:
    """Encode a fresh Instagram shortcode whose `shortcode_time()` equals `now_ts`."""
    b64 = ig_mod._B64
    ms = int(((now_ts or time.time()) * 1000.0) - ig_mod._IG_EPOCH_MS)
    n = (max(1, ms) << 23) + 12345
    chars: list[str] = []
    for _ in range(11):
        chars.append(b64[n % 64])
        n //= 64
    return "".join(reversed(chars))


# ==============================================================================
# Stage & Sleep Accounting
# ==============================================================================
@dataclass
class SittingMetrics:
    name: str
    user: int
    platforms: list[str]
    wall_s: float = 0.0
    cpu_s: float = 0.0
    orch_sleep_s: float = 0.0
    human_sleep_s: float = 0.0
    adb_commands: int = 0
    adb_shell_light: int = 0
    adb_shell_medium: int = 0
    adb_shell_heavy: int = 0
    adb_batched_extra_ops: int = 0
    adb_pushes: int = 0
    subprocess_spawns: int = 0
    ui_dumps: int = 0
    ui_actions: int = 0
    cold_starts: int = 0
    stage_s: dict[str, float] = field(default_factory=dict)
    stage_adb: dict[str, int] = field(default_factory=dict)
    stage_ui: dict[str, int] = field(default_factory=dict)
    posts_expected: int = 0
    posts_ok: int = 0
    failures: list[str] = field(default_factory=list)
    projected_real_phone_s: float = 0.0
    projected_adb_s: float = 0.0
    projected_ui_s: float = 0.0
    projected_sleep_s: float = 0.0
    projected_push_s: float = 0.0
    projected_spawn_s: float = 0.0


class StageTracker:
    """Tracks per-stage wall/virtual time, ADB commands, UI dumps, and categorized sleeps."""

    def __init__(self, *, virtual_sleep: bool) -> None:
        self.virtual_sleep = virtual_sleep
        self.current_stage = "startup_tz"
        self.stage_s: dict[str, float] = {}
        self.stage_adb: dict[str, int] = {}
        self.stage_ui: dict[str, int] = {}
        self.orch_sleep_s = 0.0
        self.human_sleep_s = 0.0
        self._vclock_offset = 0.0
        self._real_monotonic = time.monotonic
        self._real_sleep = time.sleep
        self._stage_started_v = self._real_monotonic()
        self._stage_started_cpu = time.perf_counter()

    def now(self) -> float:
        return self._real_monotonic() + self._vclock_offset

    def set_stage(self, stage: str) -> None:
        cur = self.now()
        dt = max(0.0, cur - self._stage_started_v)
        self.stage_s[self.current_stage] = self.stage_s.get(self.current_stage, 0.0) + dt
        self.current_stage = stage
        self._stage_started_v = cur

    def flush(self) -> None:
        cur = self.now()
        dt = max(0.0, cur - self._stage_started_v)
        self.stage_s[self.current_stage] = self.stage_s.get(self.current_stage, 0.0) + dt
        self._stage_started_v = cur

    def note_adb(self) -> None:
        self.stage_adb[self.current_stage] = self.stage_adb.get(self.current_stage, 0) + 1

    def note_ui(self) -> None:
        self.stage_ui[self.current_stage] = self.stage_ui.get(self.current_stage, 0) + 1

    def sleep(self, seconds: float, *, kind: str = "orch") -> None:
        sec = max(0.0, float(seconds))
        if kind == "human":
            self.human_sleep_s += sec
        else:
            self.orch_sleep_s += sec
        if self.virtual_sleep:
            self._vclock_offset += sec
        else:
            self._real_sleep(sec)


# ==============================================================================
# Instrumented BenchPhone & Multi-Platform SittingFakeScreen
# ==============================================================================
def _el(
    text: str = "",
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (0, 0, 100, 100),
    clickable: bool = False,
    enabled: bool = True,
) -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=bounds, clickable=clickable, enabled=enabled)


@dataclass
class SittingScenario:
    name: str
    user: int
    brand: str
    time_zone: str
    platforms: list[str]
    same_video: bool = True
    vpn_wake_polls: int = 0
    popups: set[str] = field(default_factory=set)
    keyboard_sticky: bool = False
    yt_disabled_next: bool = False
    upload_ticks: int = 2
    sticky_100_tiktok: bool = False
    adb_drop_on_call: int = 0
    screen_drop_on_call: int = 0
    wifi_adb_serial: bool = False
    ig_saved_chooser: bool = False
    ig_own_reel_viewer: bool = False
    yt_private_flip: bool = False
    slow_settle_polls: int = 0
    stale_ig_clipboard: bool = False
    use_paste_in_chrome: bool = False
    check_duplicate_latch: bool = False
    release_hold_after_s: float = 0.0


class BenchPhone(FakePhone):
    """FakePhone with exact real-phone ADB command accounting, MediaStore staging, and fault injection."""

    def __init__(self, scenario: SittingScenario, tracker: StageTracker, screen: "SittingFakeScreen") -> None:
        super().__init__(guard=fake_guard())
        self.scenario = scenario
        self.tracker = tracker
        self.screen = screen
        self.serial = "fake-wifi:5555" if scenario.wifi_adb_serial else "fake-usb-001"
        self.battery_level = 84
        self.battery_temp = 385  # 38.5 C (safe, below cool trigger)
        self.current = 0
        self.zone = "Asia/Jakarta"
        self.user_rows = [
            "Users:",
            "\tUserInfo{0:Owner:13} running",
            "\tUserInfo{10:Speed:10} ",
            "\tUserInfo{11:Vtubers:10} ",
            "\tUserInfo{12:Timmy:10} ",
        ]

        # Counters
        self.adb_commands = 0
        self.adb_shell_light = 0
        self.adb_shell_medium = 0
        self.adb_shell_heavy = 0
        self.adb_batched_extra_ops = 0
        self.adb_pushes = 0
        self.subprocess_spawns = 0
        self.cold_starts = 0
        self._persistent = _adb_uses_persistent_transport()

        # Dynamic state for VPN, MediaStore, keyboard, upload notifications, per-UID TX
        self._vpn_poll_count = 0
        self._vpn_up = scenario.vpn_wake_polls == 0 and scenario.user != 0
        self._keyboard_up = False
        self._mediastore_rows: dict[str, tuple[int, int]] = {}  # name -> (id, size)
        self._next_media_id = 300
        self._staged_tmp_sizes: dict[str, int] = {}
        self._upload_state: dict[str, dict[str, Any]] = {}
        self._tx_counter: dict[int, int] = {10200: 1_000_000, 10201: 1_000_000, 10202: 1_000_000}
        self._wlan_noise = 50_000_000
        self._adb_drop_fired = False
        self._shell_call_idx = 0
        self._relink_calls = 0

    def _account_cmd(self, cmd: str, *, is_push: bool = False) -> None:
        self.adb_commands += 1
        self.tracker.note_adb()
        if is_push:
            self.adb_pushes += 1
            self.subprocess_spawns += 1
            return
        tier, n_sub = _classify_shell_cmd(cmd)
        if tier == "heavy":
            self.adb_shell_heavy += 1
        elif tier == "medium":
            self.adb_shell_medium += 1
        else:
            self.adb_shell_light += 1
        if n_sub > 1:
            self.adb_batched_extra_ops += n_sub - 1
        if not self._persistent:
            self.subprocess_spawns += 1

    def _relink(self, wait_s: float = 15.0) -> bool:
        self._relink_calls += 1
        return True

    def start_upload(self, package: str) -> None:
        self._upload_state[package] = {
            "ticks_left": self.scenario.upload_ticks,
            "tick": 0,
            "done": self.scenario.upload_ticks <= 0,
            "sticky_100": self.scenario.sticky_100_tiktok and ("tiktok" in package or "trill" in package or "musically" in package),
        }

    def _advance_upload(self, package: str) -> tuple[str, int]:
        st = self._upload_state.get(package)
        if not st:
            return "", 0
        uid = {"com.instagram.android": 10200, "com.zhiliaoapp.musically": 10201, "com.ss.android.ugc.trill": 10201, "com.google.android.youtube": 10202}.get(package, 10201)
        if st["done"]:
            if st["sticky_100"]:
                return (
                    f"NotificationRecord(0x1 pkg={package} user=UserHandle{{{self.current}}})\n"
                    f"  android.title=String (Uploading... 100%)\n"
                    f"  android.progress=100\n"
                    f"  android.progressMax=100\n"
                ), 0
            return (
                f"NotificationRecord(0x1 pkg={package} user=UserHandle{{{self.current}}})\n"
                f"  android.title=String (Upload complete)\n"
            ), 0
        st["tick"] += 1
        remaining = st["ticks_left"] - st["tick"]
        if remaining <= 0:
            st["done"] = True
            self.screen.mark_upload_finished(package)
            if st["sticky_100"]:
                return (
                    f"NotificationRecord(0x1 pkg={package} user=UserHandle{{{self.current}}})\n"
                    f"  android.title=String (Uploading... 100%)\n"
                    f"  android.progress=100\n"
                    f"  android.progressMax=100\n"
                ), 0
            return (
                f"NotificationRecord(0x1 pkg={package} user=UserHandle{{{self.current}}})\n"
                f"  android.title=String (Upload complete)\n"
            ), 500_000
        pct = min(90, int(round(100.0 * st["tick"] / max(1, st["ticks_left"] + 1))))
        self._tx_counter[uid] = self._tx_counter.get(uid, 1_000_000) + 450_000
        return (
            f"NotificationRecord(0x1 pkg={package} user=UserHandle{{{self.current}}})\n"
            f"  android.title=String (Uploading {pct}%)\n"
            f"  android.progress={pct}\n"
            f"  android.progressMax=100\n"
        ), 450_000

    # -- Phone overrides for realistic command handling & accounting --------------------------------
    def online(self) -> bool:
        self._account_cmd("get-state")
        return super().online()

    def push(self, local: Path, remote: str) -> None:
        self._account_cmd(f"push {remote}", is_push=True)
        super().push(local, remote)
        size = local.stat().st_size if local.exists() else 0
        if remote.startswith("/data/local/tmp/"):
            self._staged_tmp_sizes[remote] = size

    def reverse_port(self, device_port: int, host_port: int) -> str:
        self._account_cmd(f"reverse tcp:{device_port} tcp:{host_port}")
        return super().reverse_port(device_port, host_port)

    def screencap(self, local: Path) -> None:
        self._account_cmd("exec-out screencap -p")
        super().screencap(local)

    def timezone(self) -> str:
        return self.prop("persist.sys.timezone")

    def fore_app(self) -> tuple[str, int]:
        self._account_cmd("dumpsys activity activities | grep -m1 topResumedActivity")
        return (self.screen.active_package, self.current)

    def focused_window(self) -> str:
        self._account_cmd("dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'")
        pkg = self.screen.active_package
        return f"mCurrentFocus=Window{{123 u{self.current} {pkg}/{pkg}.MainActivity}}" if pkg else ""

    def close_system_dialogs(self) -> str:
        self.guard.check("close system pop-ups")
        self.focused_window()
        return ""

    def force_stop(self, package: str, user: int = 0) -> str:
        self._account_cmd(f"am force-stop --user {user} {package}")
        if package == self.screen.active_package and user == self.current:
            self.screen.on_force_stop(package)
        return super().force_stop(package, user)

    def start_app(self, package: str, user: int = 0) -> str:
        # Real AdbPhone runs resolve-activity (unless cached) + am start!
        # Account accurately: if AdbPhone caches component resolution, only first call pays resolve-activity.
        cache_supported = getattr(AdbPhone, "SUPPORTS_COMPONENT_CACHE", False)
        key = (user, package)
        if not hasattr(self, "_resolved_components"):
            self._resolved_components: set[tuple[int, str]] = set()
        if not cache_supported or key not in self._resolved_components:
            self._account_cmd(f"cmd package resolve-activity --brief --user {user} {package}")
            self._resolved_components.add(key)
        self._account_cmd(f"am start --user {user} -n '{package}/.MainActivity'")
        if package in ("com.instagram.android", "com.zhiliaoapp.musically", "com.ss.android.ugc.trill", "com.google.android.youtube"):
            if self.screen.active_package != package:
                self.cold_starts += 1
        self.screen.on_start_app(package)
        return super().start_app(package, user)

    def start_user(self, user_id: int) -> str:
        self._account_cmd(f"am start-user {user_id}")
        return super().start_user(user_id)

    def stop_user(self, user_id: int) -> str:
        self._account_cmd(f"am stop-user -f {user_id}")
        return super().stop_user(user_id)

    def switch_user(self, user_id: int) -> str:
        self._account_cmd(f"am switch-user {user_id}")
        return super().switch_user(user_id)

    def settings_put(self, namespace: str, key: str, value: str, user: int) -> str:
        self._account_cmd(f"settings --user {user} put {namespace} {key} {value}")
        return super().settings_put(namespace, key, value, user)

    def settings_get(self, namespace: str, key: str, user: int) -> str:
        self._account_cmd(f"settings --user {user} get {namespace} {key}")
        if key == "always_on_vpn_app":
            return "io.nekohasekai.sfa" if user != 0 else "null"
        if key == "always_on_vpn_lockdown":
            return "1" if user != 0 else "0"
        if key == "screen_off_timeout":
            return "60000"
        if key == "zen_mode":
            return "0"
        if key == "location_mode":
            return "0"
        return super().settings_get(namespace, key, user)

    def set_timezone(self, zone: str) -> str:
        self._account_cmd(f"cmd alarm set-timezone {zone}")
        return super().set_timezone(zone)

    def grant(self, package: str, permission: str, user: int) -> str:
        self._account_cmd(f"pm grant --user {user} {package} {permission}")
        return super().grant(package, permission, user)

    def appops(self, package: str, op: str, mode: str, user: int) -> str:
        self._account_cmd(f"appops set --user {user} {package} {op} {mode}")
        return super().appops(package, op, mode, user)

    def tap(self, x: int, y: int) -> None:
        self._account_cmd(f"input swipe {x} {y} {x} {y} 68")
        super().tap(x, y)
        self.screen.tap_point(x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self._account_cmd(f"input swipe {x1} {y1} {x2} {y2} {ms}")
        super().swipe(x1, y1, x2, y2, ms)

    def scan_media(self, remote_path: str) -> str:
        self._account_cmd(f"am broadcast -d file://{remote_path}")
        return super().scan_media(remote_path)

    def _eval_single_shell(self, command: str) -> str:
        cmd = command.strip()
        if not cmd:
            return ""
        # Strip echo markers / shell wrappers used in batched commands.
        if cmd.startswith("echo "):
            val = cmd[5:].strip().strip("'\"")
            return val
        if cmd.startswith("getprop gsm.sim.state"):
            return "ABSENT"
        if cmd.startswith("getprop ro.build.version.sdk"):
            return "33"
        if cmd.startswith("getprop persist.sys.timezone"):
            return self.zone
        if "settings get global http_proxy" in cmd or "settings get global global_http_proxy_host" in cmd:
            return "null"
        if cmd.startswith("settings ") and " get " in cmd:
            parts = cmd.split()
            key = parts[-1]
            uid = 0
            if "--user" in parts:
                try:
                    uid = int(parts[parts.index("--user") + 1])
                except (ValueError, IndexError):
                    uid = 0
            if key == "always_on_vpn_app":
                return "io.nekohasekai.sfa" if uid != 0 else "null"
            if key == "always_on_vpn_lockdown":
                return "1" if uid != 0 else "0"
            if key == "screen_off_timeout":
                return "60000"
            if key == "zen_mode":
                return "0"
            if key == "location_mode":
                return "0"
            return "null"
        if cmd.startswith("dumpsys connectivity"):
            if self.current == 0 and self.scenario.user == 0:
                return ""
            self._vpn_poll_count += 1
            if self._vpn_poll_count > self.scenario.vpn_wake_polls:
                self._vpn_up = True
            if self._vpn_up and self.scenario.user != 0:
                uid_base = self.scenario.user * 100000
                return f"NetworkAgentInfo [VPN CONNECTED] OwnerUid: {uid_base + 101} Uids: <{uid_base}-{uid_base + 99999}> TRANSPORT_VPN"
            return ""
        if cmd.startswith("ps -A"):
            if self.scenario.user != 0:
                uid = self.scenario.user * 100000 + 101
                return f"UID ARGS\n{uid} io.nekohasekai.sfa\n"
            return "UID ARGS\n"
        if cmd.startswith("ip -o link") or cmd.startswith("ip addr"):
            if self._vpn_up and self.scenario.user != 0:
                return "1: lo: <LOOPBACK,UP>\n8: wlan0: <UP>\n12: tun0: <POINTOPOINT,UP>\n"
            return "1: lo: <LOOPBACK,UP>\n8: wlan0: <UP>\n"
        if cmd.startswith("dumpsys window policy"):
            return "mShowingLockscreen=false\nisStatusBarKeyguard=false\n"
        if cmd.startswith("dumpsys window"):
            pkg = self.screen.active_package
            return f"mCurrentFocus=Window{{123 u{self.current} {pkg}/{pkg}.MainActivity}}" if pkg else ""
        if cmd.startswith("dumpsys activity activities"):
            pkg = self.screen.active_package
            return f"topResumedActivity=ActivityRecord{{abc u{self.current} {pkg}/.MainActivity}}" if pkg else ""
        if cmd.startswith("dumpsys input_method"):
            return f"mInputShown={'true' if self._keyboard_up else 'false'}"
        if cmd.startswith("dumpsys notification"):
            blocks: list[str] = []
            for pkg in list(self._upload_state):
                txt, _ = self._advance_upload(pkg)
                if txt:
                    blocks.append(txt)
            return "\n".join(blocks)
        if cmd.startswith("pm list packages -U"):
            return (
                "package:com.instagram.android uid:10200\n"
                "package:com.zhiliaoapp.musically uid:10201\n"
                "package:com.ss.android.ugc.trill uid:10201\n"
                "package:com.google.android.youtube uid:10202\n"
            )
        if cmd.startswith("dumpsys netstats"):
            u_base = self.current * 100000
            self._wlan_noise += 1_500_000
            lines = [
                "  mAppUidStatsMap:",
                "    uid rxBytes rxPackets txBytes txPackets",
                f"    2000 1000000 100 {self._wlan_noise} 500",
            ]
            for base_uid, tx in self._tx_counter.items():
                lines.append(f"    {u_base + base_uid} 50000 50 {tx} 200")
            lines.append("  mStatsMapA:")
            return "\n".join(lines)
        if cmd.startswith("cat /proc/net/dev"):
            self._wlan_noise += 1_500_000
            out = f"Inter-| Receive | Transmit\n  wlan0: 100 1 0 0 0 0 0 0 {self._wlan_noise} 1 0 0 0 0 0 0\n"
            if self.scenario.user != 0 and self._vpn_up:
                out += f"  tun0: 100 1 0 0 0 0 0 0 {sum(self._tx_counter.values())} 1 0 0 0 0 0 0\n"
            return out
        if cmd.startswith("content insert "):
            m = re.search(r"_display_name:s:([^\s]+)", cmd)
            if m:
                fname = m.group(1)
                self._next_media_id += 1
                self._mediastore_rows[fname] = (self._next_media_id, 0)
            return "Row: 0"
        if cmd.startswith("content write "):
            m_uri = re.search(r"video/media/(\d+)", cmd)
            m_tmp = re.search(r"<\s*(\S+)", cmd)
            if m_uri and m_tmp:
                mid = int(m_uri.group(1))
                sz = self._staged_tmp_sizes.get(m_tmp.group(1), 0)
                for fname, (row_id, _) in list(self._mediastore_rows.items()):
                    if row_id == mid:
                        self._mediastore_rows[fname] = (row_id, sz)
                        break
            return ""
        if cmd.startswith("content query "):
            m_id = re.search(r"video/media/(\d+)", cmd)
            if m_id:
                mid = int(m_id.group(1))
                for fname, (row_id, sz) in self._mediastore_rows.items():
                    if row_id == mid:
                        return f"Row: 0 _id={row_id}, _size={sz}, duration=45000"
            m_name = re.search(r"_display_name='([^']+)'", cmd)
            if m_name:
                fname = m_name.group(1)
                if fname in self._mediastore_rows:
                    row_id, sz = self._mediastore_rows[fname]
                    return f"Row: 0 _id={row_id}, _display_name={fname}, _size={sz}, duration=45000, date_added=1765080000"
                for _, remote in self.pushes:
                    if remote.endswith("/" + fname) or remote == fname:
                        return f"Row: 0 _id=201, _display_name={fname}, date_added=1765080000"
            return "No result found."
        if cmd.startswith("am start ") and "SystemShareActivity" in cmd:
            self.screen.on_tiktok_share_intent()
            return "Starting: Intent"
        if cmd.startswith("am start ") and "com.android.chrome" in cmd:
            m_url = re.search(r'-d\s+"([^"]+)"', cmd)
            url = m_url.group(1) if m_url else ""
            self.screen.on_chrome_open(url)
            return "Starting: Intent"
        if "input keyevent 279" in cmd:
            self.screen.on_paste_keycode()
            return ""
        if "input keyevent KEYCODE_BACK" in cmd:
            self.screen.press_back()
            return ""
        if cmd.startswith("cmd user list"):
            return "\n".join(self.user_rows)
        if cmd.startswith("dumpsys battery"):
            return f"Current Battery Service state:\n  level: {self.battery_level}\n  temperature: {self.battery_temp}\n  status: 2"
        if cmd.startswith("am get-current-user"):
            return str(self.current)
        if cmd.startswith("pm grant ") or cmd.startswith("appops set ") or cmd.startswith("pm disable-user") or cmd.startswith("pm enable"):
            return ""
        if cmd.startswith("am force-stop "):
            parts = cmd.split()
            pkg = parts[-1]
            if pkg == self.screen.active_package:
                self.screen.on_force_stop(pkg)
            return ""
        if cmd.startswith("am stop-user"):
            parts = cmd.split()
            if parts[-1].isdigit():
                uid = int(parts[-1])
                self.user_rows = [re.sub(r"\s+running\b", "", r) if f"{{{uid}:" in r else r for r in self.user_rows]
            return "Success: user stopped"
        if cmd.startswith("am switch-user"):
            parts = cmd.split()
            if parts[-1].isdigit():
                self.current = int(parts[-1])
            return "Success: switched"
        if cmd.startswith("am start-user"):
            parts = cmd.split()
            if parts[-1].isdigit():
                uid = int(parts[-1])
                self.user_rows = [
                    (r if "running" in r else f"{r.rstrip()} running") if f"{{{uid}:" in r else r
                    for r in self.user_rows
                ]
            return "Success: user started"
        if cmd.startswith("cmd alarm set-timezone"):
            self.zone = cmd.split()[-1]
            return ""
        return self._answer(cmd)

    def shell(self, command: str, timeout: int = 60) -> str:
        self.guard.check("run a shell command")
        self._shell_call_idx += 1
        self._account_cmd(command)
        self.commands.append(command)

        # Optional transient ADB transport drop injection (tests self-healing without touching publish).
        if (
            self.scenario.adb_drop_on_call > 0
            and not self._adb_drop_fired
            and self._shell_call_idx == self.scenario.adb_drop_on_call
        ):
            self._adb_drop_fired = True
            # Emulate AdbPhone._run auto-relink retry when transport drops mid-command!
            if self._relink():
                pass
            else:
                raise AdbError(["adb", "-s", self.serial, "shell", command], 1, "error: device offline")

        # Support batched `;`-separated commands cleanly so batching optimizations work identically in --fake!
        if " ; " in command or "; " in command:
            # Avoid splitting quoted strings or SQL/where clauses.
            if "--where" not in command and "for " not in command:
                outputs = [self._eval_single_shell(part) for part in command.split(";")]
                return "\n".join(o for o in outputs if o is not None)
        return self._eval_single_shell(command)


class SittingFakeScreen:
    """Realistic multi-platform stateful fake screen for Instagram, TikTok, YouTube, and Chrome."""

    def __init__(self, scenario: SittingScenario, tracker: StageTracker) -> None:
        self.scenario = scenario
        self.tracker = tracker
        self.phone: BenchPhone | None = None
        self.active_package = ""
        self.state = "launcher"
        self.prev_state = "home"
        self.ui_dumps = 0
        self.ui_actions = 0
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.last_xml = ""
        self._clipboard: str | None = (
            "https://www.instagram.com/reel/StaleOld123/" if scenario.stale_ig_clipboard else None
        )
        self._space_clipboard: str | None = None
        self._chrome_pasted = ""
        self._chrome_url = ""
        self._popups_pending = set(scenario.popups)
        self._ig_chooser_pending = scenario.ig_saved_chooser
        self._yt_next_enabled = not scenario.yt_disabled_next
        self._yt_tile_taps = 0
        self._yt_private = scenario.yt_private_flip
        self._settle_countdown = 0
        self._settle_target = ""
        self._screen_drop_fired = False
        self._ig_fresh_url = f"https://www.instagram.com/reel/{_fresh_ig_shortcode()}/"
        self._tt_url = f"https://www.tiktok.com/@{scenario.brand.lower()}_tt/video/7410000000000000001"
        self._yt_url = "https://youtube.com/shorts/BenchShort1"

    def _transition(self, target: str) -> None:
        if self.scenario.slow_settle_polls > 0 and target not in ("launcher", "uploading"):
            self._settle_countdown = self.scenario.slow_settle_polls
            self._settle_target = target
        else:
            self.state = target
            self._settle_countdown = 0
            self._settle_target = ""

    def on_force_stop(self, package: str) -> None:
        if package == self.active_package:
            self.active_package = ""
            self.state = "launcher"

    def on_start_app(self, package: str) -> None:
        self.active_package = package
        if package == "com.instagram.android":
            if self._ig_chooser_pending:
                self._ig_chooser_pending = False
                self.state = "ig_chooser"
            else:
                self._transition("ig_home")
        elif package in ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"):
            if "tt_play_sheet" in self._popups_pending:
                self._popups_pending.discard("tt_play_sheet")
                self.active_package = "com.android.vending"
                self.state = "tt_play_sheet"
            elif "xos_anr" in self._popups_pending:
                self._popups_pending.discard("xos_anr")
                self.state = "xos_anr"
            elif "tt_live_preview" in self._popups_pending:
                self._popups_pending.discard("tt_live_preview")
                self.state = "tt_live_preview"
            else:
                self._transition("tt_home")
        elif package == "com.google.android.youtube":
            self._transition("yt_home")
        elif package == "io.nekohasekai.sfa":
            self.state = "sfa_dashboard"

    def on_tiktok_share_intent(self) -> None:
        self.active_package = "com.ss.android.ugc.trill"
        self.state = "tt_share_on_tiktok"

    def on_chrome_open(self, url: str) -> None:
        self.active_package = "com.android.chrome"
        self._chrome_url = url
        self._chrome_pasted = ""
        if "1.1.1.1/cdn-cgi/trace" in url:
            self.state = "chrome_trace"
        else:
            self.state = "chrome_blank"

    def on_paste_keycode(self) -> None:
        self._chrome_pasted = self._space_clipboard or self._clipboard or ""

    def mark_upload_finished(self, package: str) -> None:
        if package == "com.instagram.android":
            self.state = "ig_own_reel" if self.scenario.ig_own_reel_viewer else "ig_shared"
        elif package in ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"):
            self.state = "tt_home"
        elif package == "com.google.android.youtube":
            self.state = "yt_uploaded"

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def dump_xml(self) -> str:
        return self.last_xml or "<hierarchy/>"

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG fake")

    def clipboard(self) -> str | None:
        if self.scenario.use_paste_in_chrome and self.scenario.user != 0:
            return None
        return self._clipboard

    def focused_text(self) -> str | None:
        return self.typed[-1] if self.typed else None

    def clear_field(self) -> None:
        self.typed.clear()

    def set_text(self, text: str) -> None:
        self.ui_actions += 1
        self.typed.append(text)
        if self.scenario.keyboard_sticky and self.state == "tt_post" and self.phone is not None:
            self.phone._keyboard_up = True

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.ui_actions += 1
        self.typed.append(text)

    def type_secret(self, secret, index: int = 1) -> None:
        self.ui_actions += 1
        self.typed.append(secret.reveal())

    def hide_keyboard(self) -> None:
        self.ui_actions += 1
        self.taps.append("hide_keyboard")
        if not self.scenario.keyboard_sticky and self.phone is not None:
            self.phone._keyboard_up = False

    def swipe_up(self) -> None:
        self.ui_actions += 1
        self.taps.append("swipe_up")
        if self.state == "tt_live_preview":
            self.state = "tt_home"

    def swipe_curve(self, plan) -> None:
        self.swipe_up()

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.ui_actions += 1
        self.taps.append("drag")

    def long_press(self, element: Element) -> None:
        self.ui_actions += 1
        self.taps.append(f"long:{element.text or element.desc}")

    def elements(self) -> list[Element]:
        self.ui_dumps += 1
        self.tracker.note_ui()

        if (
            self.scenario.screen_drop_on_call > 0
            and not self._screen_drop_fired
            and self.ui_dumps == self.scenario.screen_drop_on_call
        ):
            self._screen_drop_fired = True
            raise RuntimeError("uiautomator2 server disconnected (transient bench fault)")

        if self._settle_countdown > 0:
            self._settle_countdown -= 1
            if self._settle_countdown == 0 and self._settle_target:
                self.state = self._settle_target
                self._settle_target = ""

        # Auto-heal OS ANR on U2Screen parity: if XOS ANR is shown, popups handles it in recovery/open.
        return self._elements_for_state(self.state)

    def _elements_for_state(self, st: str) -> list[Element]:
        ig_nav = [
            _el(desc="Home", bounds=(0, 2193, 216, 2340), clickable=True),
            _el(desc="Search", bounds=(216, 2193, 432, 2340), clickable=True),
            _el(desc="Create", bounds=(432, 2193, 648, 2340), clickable=True),
            _el(desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
        ]
        tt_nav = [
            _el("Home", desc="Home", bounds=(0, 2200, 216, 2320), clickable=True),
            _el(desc="Create", bounds=(480, 2200, 600, 2320), clickable=True),
            _el(desc="Profile", bounds=(900, 2200, 1080, 2320), clickable=True),
            _el(desc="Search", bounds=(700, 2200, 800, 2320), clickable=True),
        ]
        yt_nav = [
            _el("Home", desc="Home", bounds=(0, 2316, 270, 2460), clickable=True),
            _el("Shorts", desc="Shorts", bounds=(270, 2316, 540, 2460), clickable=True),
            _el("", desc="Create", bounds=(540, 2316, 810, 2460), clickable=True),
            _el("You", desc="You", bounds=(810, 2316, 1080, 2460), clickable=True),
        ]
        brand_handle = f"@{self.scenario.brand.lower()}_tt"

        if st == "xos_anr":
            return [
                _el("XOS Launcher isn't responding", bounds=(100, 1000, 980, 1100)),
                _el("Close app", bounds=(100, 1200, 980, 1300), clickable=True),
                _el("Wait", bounds=(100, 1320, 980, 1420), clickable=True),
            ]
        if st == "sfa_dashboard":
            return [_el("Dashboard"), _el("Start", bounds=(400, 1200, 680, 1320), clickable=True)]
        if st == "chrome_trace":
            return [_el(f"ip=114.10.22.33\nloc=ID\nts={int(time.time())}", bounds=(40, 300, 900, 800))]
        if st == "chrome_blank":
            return [
                _el(
                    self._chrome_pasted or "Search or type web address",
                    rid="com.android.chrome:id/url_bar",
                    bounds=(100, 120, 980, 220),
                    clickable=True,
                ),
            ]

        # ---- Instagram ----
        if st == "ig_chooser":
            return [
                _el(f"{self.scenario.brand.lower()}clips", bounds=(200, 1200, 800, 1280)),
                _el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
                _el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
                _el("Create new account", bounds=(100, 2000, 980, 2120), clickable=True),
            ]
        if st == "ig_home":
            return [_el("For you"), _el("Your story"), *ig_nav]
        if st == "ig_profile":
            return [
                _el("Edit profile"),
                _el("Followers"),
                _el(f"@{self.scenario.brand.lower()}clips"),
                _el("Reels", bounds=(300, 900, 600, 1000), clickable=True),
                _el("", desc="Reel by brand", bounds=(0, 1050, 350, 1650), clickable=True),
                *ig_nav,
            ]
        if st == "ig_draft":
            return [
                _el("Keep editing your draft?"),
                _el("Start new video", bounds=(100, 1500, 980, 1600), clickable=True),
                _el("Keep editing", bounds=(100, 1650, 980, 1750), clickable=True),
            ]
        if st == "ig_new_post":
            return [
                _el("Cancel", bounds=(20, 60, 140, 200), clickable=True),
                _el("New post", bounds=(300, 60, 700, 200)),
                _el("Next", bounds=(900, 60, 1050, 200), clickable=True),
                _el("Recents", bounds=(40, 1300, 300, 1400), clickable=True),
                _el("Select", bounds=(40, 600, 300, 700), clickable=True),
                _el("0:45", bounds=(40, 1680, 200, 1740)),
                _el("", desc="Selected Video thumbnail created today 0:45", bounds=(0, 1450, 353, 1750), clickable=True),
            ]
        if st == "ig_editor":
            return [_el("Next", bounds=(900, 2200, 1050, 2320), clickable=True), _el("Edit"), _el("Audio")]
        if st == "ig_play_edits":
            return [
                _el("Google Play"),
                _el("Edits: Video Editor"),
                _el("Install", bounds=(40, 1200, 1040, 1320), clickable=True),
                _el("About this app"),
            ]
        if st == "ig_info_sheet":
            return [
                _el("Video posts are now shared as reels"),
                _el("OK", bounds=(300, 1600, 780, 1720), clickable=True),
            ]
        if st == "ig_caption":
            return [
                _el("Write a caption", bounds=(100, 1800, 900, 1900), clickable=True),
                _el("Share", bounds=(900, 2200, 1050, 2320), clickable=True),
            ]
        if st == "ig_uploading":
            return [_el("Reel uploading..."), _el("For you"), *ig_nav]
        if st == "ig_shared":
            return [_el("Your reel has been shared", bounds=(300, 1200, 800, 1300)), *ig_nav]
        if st == "ig_own_reel":
            return [
                _el("Boost reel", bounds=(100, 1900, 400, 2000), clickable=True),
                _el("View insights", bounds=(500, 1900, 900, 2000), clickable=True),
                _el("\u2026", desc="\u2026", bounds=(920, 1700, 1040, 1820), clickable=True),
            ]
        if st == "ig_reel":
            return [_el(desc="More options", bounds=(900, 150, 1050, 300), clickable=True), _el("Like")]
        if st == "ig_share_sheet":
            return [_el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True), _el("Share to")]

        # ---- TikTok ----
        if st == "tt_play_sheet":
            return [
                _el("TikTok needs to download additional files from Google Play"),
                _el("Dismiss update dialog", desc="Dismiss update dialog", bounds=(200, 1500, 880, 1620), clickable=True),
            ]
        if st == "tt_live_preview":
            return [_el("Tap to watch LIVE"), _el("For You", bounds=(0, 2200, 200, 2300)), *tt_nav]
        if st == "tt_home":
            return [_el("For You", bounds=(0, 2200, 200, 2300)), _el("Following", bounds=(200, 2200, 400, 2300)), *tt_nav]
        if st == "tt_profile":
            return [
                _el("Edit profile", bounds=(100, 300, 400, 350)),
                _el("Followers", bounds=(100, 400, 300, 450)),
                _el(brand_handle, bounds=(100, 500, 400, 550)),
                _el("", desc="video tile", bounds=(370, 900, 730, 1400), clickable=True),
                *tt_nav,
            ]
        if st == "tt_share_on_tiktok":
            return [
                _el("Share on TikTok"),
                _el("Video", bounds=(300, 1800, 780, 1920), clickable=True),
            ]
        if st == "tt_camera":
            return [
                _el("Upload", bounds=(900, 2100, 1050, 2200), clickable=True),
                _el("Record", bounds=(480, 2100, 600, 2200)),
                _el("Flip", bounds=(900, 200, 1050, 300)),
            ]
        if st == "tt_gallery":
            return [
                _el("Videos", bounds=(0, 200, 200, 300), clickable=True),
                _el("Photos", bounds=(220, 200, 420, 300), clickable=True),
                _el("0:45", bounds=(100, 750, 200, 800)),
                _el("", desc="video thumbnail", bounds=(0, 500, 540, 900), clickable=True),
            ]
        if st == "tt_editor":
            return [
                _el("Next", bounds=(900, 2200, 1050, 2320), clickable=True),
                _el("Add sound", bounds=(100, 2100, 300, 2200)),
                _el("Edit", bounds=(900, 600, 1040, 700)),
            ]
        if st == "tt_post":
            return [
                _el("Add description", bounds=(100, 1800, 900, 1900), clickable=True),
                _el("Everyone can view", bounds=(100, 1700, 500, 1750)),
                _el("Post", bounds=(900, 2200, 1050, 2320), clickable=True),
            ]
        if st == "tt_uploading":
            return [_el("Uploading 45%"), _el("For You"), *tt_nav]
        if st == "tt_video":
            return [_el(desc="Share video. 1 shares", bounds=(900, 1200, 1050, 1300), clickable=True), _el(desc="Like")]
        if st == "tt_share_sheet":
            return [_el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True), _el("Save video")]

        # ---- YouTube ----
        if st == "yt_home":
            return [_el("Home", bounds=(48, 292, 192, 357)), _el("Shorts", bounds=(270, 292, 540, 357)), *yt_nav]
        if st == "yt_you":
            return [
                _el("View channel", bounds=(24, 300, 500, 360), clickable=True),
                _el(f"{self.scenario.brand} Channel", bounds=(24, 360, 500, 420)),
                _el("Get Premium"),
                *yt_nav,
            ]
        if st == "yt_draft_picker":
            return [
                _el("", desc="Import video from photo library", bounds=(0, 1662, 216, 1926), clickable=True),
                _el("Close draft picker", desc="Close draft picker", bounds=(40, 80, 140, 180), clickable=True),
            ]
        if st == "yt_camera":
            return [
                _el("", desc="Import video from photo library", bounds=(0, 1662, 216, 1926), clickable=True),
                _el("", desc="Record button", bounds=(431, 1681, 647, 1897), clickable=True),
                _el("", desc="Close camera", bounds=(0, 60, 120, 180), clickable=True),
            ]
        if st == "yt_picker":
            return [
                _el("Create from gallery", bounds=(300, 200, 700, 300)),
                _el("Recents", bounds=(700, 200, 900, 300), clickable=True),
                _el("0:45", bounds=(10, 600, 120, 640)),
                _el("", desc="", bounds=(3, 641, 357, 1270), clickable=True),
                _el("Next", bounds=(552, 2272, 1032, 2419), clickable=True, enabled=self._yt_next_enabled),
            ]
        if st == "yt_consent":
            return [
                _el("Create Shorts"),
                _el("I agree", bounds=(300, 1800, 780, 1920), clickable=True),
            ]
        if st == "yt_editor":
            return [
                _el("Swipe up to edit", bounds=(0, 300, 1080, 400)),
                _el("More tools", bounds=(400, 2100, 700, 2200)),
                _el("Next", bounds=(558, 2310, 1032, 2430), clickable=True),
            ]
        if st == "yt_details":
            return [
                _el("Add details", bounds=(216, 139, 520, 220)),
                _el("Caption your Short", bounds=(300, 260, 780, 320), clickable=True),
                _el("Public", bounds=(100, 900, 400, 980), clickable=True),
                _el("No, it's not made for kids", bounds=(100, 1100, 700, 1180), clickable=True),
                _el("Show more", bounds=(36, 1518, 1044, 1662), clickable=True),
                _el("Save draft", bounds=(36, 2170, 520, 2290), clickable=True),
                _el("Upload Short", bounds=(540, 2170, 1044, 2290), clickable=True),
            ]
        if st == "yt_uploading":
            return [_el("Uploading 50%"), _el("Home"), _el("Shorts"), *yt_nav]
        if st == "yt_uploaded":
            return [_el("Upload complete"), _el("Home"), _el("Shorts"), _el("You"), *yt_nav]
        if st == "yt_channel_shorts":
            items = [
                _el("Shorts", bounds=(40, 400, 300, 460)),
                _el("More actions", desc="More actions", bounds=(920, 700, 1040, 800), clickable=True),
            ]
            if self._yt_private:
                items.append(_el("Private", bounds=(500, 720, 700, 780), clickable=False))
            return items
        if st == "yt_more_menu":
            items = [_el("Share", bounds=(100, 1700, 900, 1800), clickable=True)]
            if self._yt_private:
                items.insert(0, _el("Edit", bounds=(100, 1550, 900, 1650), clickable=True))
            return items
        if st == "yt_edit_video":
            return [
                _el("Edit video", bounds=(200, 100, 600, 180)),
                _el("Visibility", bounds=(100, 600, 900, 720), clickable=True),
                _el("Save", rid="com.google.android.youtube:id/upload_menu_button", bounds=(860, 100, 1040, 180), clickable=True),
            ]
        if st == "yt_set_vis":
            return [
                _el("Public", bounds=(100, 400, 900, 520), clickable=True),
                _el("Private", bounds=(100, 560, 900, 680), clickable=True),
            ]
        if st == "yt_share_sheet":
            return [_el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True), _el("Share to")]

        return [_el("Home")]

    def tap(self, element: Element) -> None:
        self.ui_actions += 1
        label = (element.text or element.desc or "").strip()
        self.taps.append(label or "tile")

        if self.state == "xos_anr" and label in ("Close app", "Wait"):
            self.state = "tt_home"
            return
        if self.state == "sfa_dashboard" and label == "Start":
            if self.phone is not None:
                self.phone._vpn_up = True
            return

        # ---- Instagram transitions ----
        if self.state == "ig_chooser" and label == "Continue":
            self._transition("ig_home")
            return
        if self.state == "ig_home" and label == "Profile":
            self._transition("ig_profile")
            return
        if self.state == "ig_profile" and label == "Home":
            self._transition("ig_home")
            return
        if self.state == "ig_home" and label == "Create":
            if "ig_draft" in self._popups_pending:
                self._popups_pending.discard("ig_draft")
                self._transition("ig_draft")
            else:
                self._transition("ig_new_post")
            return
        if self.state == "ig_draft" and label == "Start new video":
            self._transition("ig_new_post")
            return
        if self.state == "ig_new_post" and label == "Next":
            self._transition("ig_editor")
            return
        if self.state == "ig_editor" and label == "Next":
            if "ig_play_edits" in self._popups_pending:
                self._popups_pending.discard("ig_play_edits")
                self.state = "ig_play_edits"
            elif "ig_info_sheet" in self._popups_pending:
                self._popups_pending.discard("ig_info_sheet")
                self.state = "ig_info_sheet"
            else:
                self._transition("ig_caption")
            return
        if self.state == "ig_info_sheet" and label == "OK":
            self._transition("ig_caption")
            return
        if self.state == "ig_caption" and label == "Share":
            if self.phone is not None:
                self.phone.start_upload("com.instagram.android")
            if self.scenario.upload_ticks > 0:
                self.state = "ig_uploading"
            else:
                self.state = "ig_own_reel" if self.scenario.ig_own_reel_viewer else "ig_shared"
            return
        if self.state == "ig_shared" and label == "Profile":
            self._transition("ig_profile")
            return
        if self.state == "ig_profile" and label == "Reel by brand":
            self._transition("ig_reel")
            return
        if self.state == "ig_own_reel" and label == "\u2026":
            self._transition("ig_share_sheet")
            return
        if self.state == "ig_reel" and label == "More options":
            self._transition("ig_share_sheet")
            return
        if self.state == "ig_share_sheet" and label == "Copy link":
            self._clipboard = self._ig_fresh_url
            self._space_clipboard = self._ig_fresh_url
            return

        # ---- TikTok transitions ----
        if self.state == "tt_play_sheet" and "dismiss" in label.lower():
            self.active_package = self.scenario.user and "com.zhiliaoapp.musically" or "com.ss.android.ugc.trill"
            self.state = "tt_home"
            return
        if self.state == "tt_home" and label == "Profile":
            self._transition("tt_profile")
            return
        if self.state == "tt_profile" and label == "Home":
            self._transition("tt_home")
            return
        if self.state in ("tt_home", "tt_profile") and label == "Create":
            self._transition("tt_camera")
            return
        if self.state == "tt_share_on_tiktok" and label == "Video":
            self._transition("tt_editor")
            return
        if self.state == "tt_camera" and label == "Upload":
            self._transition("tt_gallery")
            return
        if self.state == "tt_gallery" and label == "video thumbnail":
            self._transition("tt_editor")
            return
        if self.state == "tt_editor" and label == "Next":
            self._transition("tt_post")
            return
        if self.state == "tt_post" and label == "Post":
            pkg = "com.ss.android.ugc.trill" if self.scenario.user == 0 else "com.zhiliaoapp.musically"
            if self.phone is not None:
                self.phone.start_upload(pkg)
            if self.scenario.upload_ticks > 0:
                self.state = "tt_uploading"
            else:
                self.state = "tt_home"
            return
        if self.state == "tt_profile" and label == "video tile":
            self._transition("tt_video")
            return
        if self.state == "tt_video" and label.lower().startswith("share"):
            self._transition("tt_share_sheet")
            return
        if self.state == "tt_share_sheet" and label == "Copy link":
            self._clipboard = self._tt_url
            self._space_clipboard = self._tt_url
            return

        # ---- YouTube transitions ----
        if self.state == "yt_home" and label == "You":
            self._transition("yt_you")
            return
        if self.state == "yt_you" and label == "Home":
            self._transition("yt_home")
            return
        if self.state == "yt_home" and label == "Create":
            if "yt_draft_picker" in self._popups_pending:
                self._popups_pending.discard("yt_draft_picker")
                self._transition("yt_draft_picker")
            else:
                self._transition("yt_camera")
            return
        if self.state == "yt_draft_picker" and label == "Close draft picker":
            self._transition("yt_camera")
            return
        if self.state == "yt_camera" and label == "Import video from photo library":
            self._transition("yt_picker")
            return
        if self.state == "yt_picker" and label == "":
            self._yt_tile_taps += 1
            if not self._yt_next_enabled and self._yt_tile_taps >= 2:
                self._yt_next_enabled = True
            return
        if self.state == "yt_picker" and label == "Next" and self._yt_next_enabled:
            if "yt_consent" in self._popups_pending:
                self._popups_pending.discard("yt_consent")
                self._transition("yt_consent")
            else:
                self._transition("yt_editor")
            return
        if self.state == "yt_consent" and label == "I agree":
            self._transition("yt_editor")
            return
        if self.state == "yt_editor" and label == "Next":
            self._transition("yt_details")
            return
        if self.state == "yt_details" and label == "Upload Short":
            if self.phone is not None:
                self.phone.start_upload("com.google.android.youtube")
            if self.scenario.upload_ticks > 0:
                self.state = "yt_uploading"
            else:
                self.state = "yt_uploaded"
            return
        if self.state == "yt_uploaded" and label == "You":
            self._transition("yt_you")
            return
        if self.state == "yt_you" and label == "View channel":
            self._transition("yt_channel_shorts")
            return
        if self.state == "yt_channel_shorts" and label == "More actions":
            self._transition("yt_more_menu")
            return
        if self.state == "yt_more_menu" and label == "Edit":
            self._transition("yt_edit_video")
            return
        if self.state == "yt_edit_video" and label == "Visibility":
            self._transition("yt_set_vis")
            return
        if self.state == "yt_set_vis" and label == "Public":
            self._yt_private = False
            self._transition("yt_edit_video")
            return
        if self.state == "yt_edit_video" and label == "Save":
            self._transition("yt_channel_shorts")
            return
        if self.state == "yt_more_menu" and label == "Share":
            self._transition("yt_share_sheet")
            return
        if self.state == "yt_share_sheet" and label == "Copy link":
            self._clipboard = self._yt_url
            self._space_clipboard = self._yt_url
            return

    def tap_point(self, x: int, y: int) -> None:
        self.ui_actions += 1
        self.taps.append(f"point:{x},{y}")
        if self.state == "ig_profile":
            self._transition("ig_reel")
        elif self.state == "tt_profile":
            self._transition("tt_video")

    def press_back(self) -> None:
        self.ui_actions += 1
        self.taps.append("back")
        if self.phone is not None and self.phone._keyboard_up:
            self.phone._keyboard_up = False
            return
        if self.state == "ig_play_edits":
            self._transition("ig_caption")
        elif self.state == "ig_profile":
            self._transition("ig_home")
        elif self.state in ("ig_own_reel", "ig_reel", "ig_share_sheet"):
            self._transition("ig_home")
        elif self.state in ("tt_profile", "tt_video", "tt_share_sheet", "tt_live_preview"):
            self._transition("tt_home")
        elif self.state == "tt_play_sheet":
            self.active_package = "com.zhiliaoapp.musically" if self.scenario.user != 0 else "com.ss.android.ugc.trill"
            self.state = "tt_home"
        elif self.state in ("yt_you", "yt_channel_shorts", "yt_more_menu", "yt_share_sheet"):
            self._transition("yt_home")


# ==============================================================================
# Build the 10-Sitting Realistic Benchmark Suite
# ==============================================================================
def build_scenarios() -> list[SittingScenario]:
    return [
        SittingScenario(
            name="01_us_clean_3app",
            user=10,
            brand="Speed",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=True,
            upload_ticks=2,
        ),
        SittingScenario(
            name="02_g2g_clean_2app",
            user=0,
            brand="G2G",
            time_zone="Asia/Jakarta",
            platforms=["tiktok", "youtube"],
            same_video=True,
            upload_ticks=2,
        ),
        SittingScenario(
            name="03_us_vpn_wake_and_popups",
            user=11,
            brand="Vtubers",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=True,
            vpn_wake_polls=2,
            popups={"ig_draft", "ig_info_sheet", "tt_play_sheet", "yt_draft_picker", "yt_consent"},
            upload_ticks=2,
        ),
        SittingScenario(
            name="04_us_focus_play_disabled_next",
            user=12,
            brand="Timmy",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=True,
            popups={"ig_play_edits"},
            keyboard_sticky=True,
            yt_disabled_next=True,
            upload_ticks=3,
        ),
        SittingScenario(
            name="05_us_adb_drop_screen_reconnect",
            user=10,
            brand="Speed",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=True,
            adb_drop_on_call=12,
            screen_drop_on_call=18,
            upload_ticks=2,
        ),
        SittingScenario(
            name="06_g2g_wifi_noise_live_escape",
            user=0,
            brand="G2G",
            time_zone="Asia/Jakarta",
            platforms=["tiktok", "youtube"],
            same_video=True,
            wifi_adb_serial=True,
            popups={"tt_live_preview"},
            upload_ticks=2,
        ),
        SittingScenario(
            name="07_us_chooser_ownreel_private_flip",
            user=11,
            brand="Vtubers",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=True,
            ig_saved_chooser=True,
            ig_own_reel_viewer=True,
            yt_private_flip=True,
            stale_ig_clipboard=True,
            upload_ticks=2,
        ),
        SittingScenario(
            name="08_us_multi_video_chrome_paste",
            user=12,
            brand="Timmy",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=False,
            use_paste_in_chrome=True,
            upload_ticks=2,
        ),
        SittingScenario(
            name="09_us_slow_ui_settle",
            user=10,
            brand="Speed",
            time_zone="America/New_York",
            platforms=["instagram", "tiktok", "youtube"],
            same_video=True,
            slow_settle_polls=2,
            upload_ticks=2,
        ),
        SittingScenario(
            name="10_g2g_repeat_and_publish_latch",
            user=0,
            brand="G2G",
            time_zone="Asia/Jakarta",
            platforms=["tiktok", "youtube"],
            same_video=True,
            check_duplicate_latch=True,
            upload_ticks=2,
        ),
    ]


# ==============================================================================
# Run One Sitting Through Real Production Code Paths
# ==============================================================================
@contextlib.contextmanager
def _instrument_time_and_engage(tracker: StageTracker):
    """Instrument `time.sleep` and `time.monotonic` across robotapp modules cleanly and restore in finally."""
    modules = [
        cli, clip_mod, g2g_mod, leakcheck, media, popups, recovery,
        sitting_mod, spaces, ui, upload_watch, vpn,
        post_base, ig_mod, tt_mod, yt_mod,
    ]

    class _ClockProxy:
        def __init__(self, orig_time) -> None:
            self._orig = orig_time

        def monotonic(self) -> float:
            return tracker.now()

        def sleep(self, seconds: float) -> None:
            tracker.sleep(seconds, kind="orch")

        def time(self) -> float:
            return self._orig.time() + tracker._vclock_offset

        def perf_counter(self) -> float:
            return self._orig.perf_counter()

        def __getattr__(self, name: str):
            return getattr(self._orig, name)

    orig_time_map = {}
    orig_engage_map = {}
    orig_post_allowed = sitting_mod.post_allowed
    orig_build_mode = sitting_mod.build_mode
    orig_staged_manifest = media.STAGED_MANIFEST

    proxy = _ClockProxy(time)
    try:
        for mod in modules:
            if hasattr(mod, "time"):
                orig_time_map[mod] = mod.time
                mod.time = proxy
        # Stub engage() passive feed watching ONLY (intentional stealth dwell accounted separately).
        for mod in (tt_mod, ig_mod, yt_mod, sitting_mod):
            if hasattr(mod, "engage"):
                orig_engage_map[mod] = mod.engage
                mod.engage = lambda *a, **kw: 0.0
        # Allow bench to run outside 06:00-10:00 WIB using fake_guard (never touches real phone).
        sitting_mod.post_allowed = lambda *a, **kw: True
        sitting_mod.build_mode = lambda *a, **kw: True
        yield
    finally:
        for mod, orig in orig_time_map.items():
            mod.time = orig
        for mod, orig in orig_engage_map.items():
            mod.engage = orig
        sitting_mod.post_allowed = orig_post_allowed
        sitting_mod.build_mode = orig_build_mode
        media.STAGED_MANIFEST = orig_staged_manifest


def _project_real_phone_s(m: SittingMetrics) -> tuple[float, float, float, float, float, float]:
    """Compute honest real-phone projected sitting time (excluding passive stealth engage dwell)."""
    mod = REAL_PHONE_MODEL
    adb_ms = (
        m.adb_shell_light * mod["shell_light_ms"]
        + m.adb_shell_medium * mod["shell_medium_ms"]
        + m.adb_shell_heavy * mod["shell_heavy_ms"]
        + m.adb_batched_extra_ops * mod["batched_subcmd_ms"]
    )
    persistent = _adb_uses_persistent_transport()
    if persistent:
        spawn_ms = m.subprocess_spawns * mod["adb_subprocess_spawn_ms"] + (
            max(0, m.adb_commands - m.subprocess_spawns) * mod["adb_persistent_rpc_ms"]
        )
    else:
        spawn_ms = m.subprocess_spawns * mod["adb_subprocess_spawn_ms"]
    ui_ms = m.ui_dumps * mod["ui_dump_ms"] + m.ui_actions * mod["ui_action_ms"]
    push_ms = m.adb_pushes * mod["push_20mb_ms"]
    # Honest physical cold-start render floor: even if code stops sleeping 8s blindly, a real cold start
    # still takes ~3.2s on Infinix X6815D; take max(measured_orch_sleep, cold_starts * floor_s) ONLY for the
    # cold-start portion, while keeping all non-cold-start orchestration sleeps verbatim!
    cold_floor_s = m.cold_starts * mod["app_cold_start_floor_s"]
    sleep_s = max(m.orch_sleep_s, cold_floor_s)
    total_s = (adb_ms + spawn_ms + ui_ms + push_ms) / 1000.0 + sleep_s + m.cpu_s
    return total_s, adb_ms / 1000.0, ui_ms / 1000.0, sleep_s, push_ms / 1000.0, spawn_ms / 1000.0


def run_single_sitting(
    scenario: SittingScenario,
    work_dir: Path,
    *,
    virtual_sleep: bool,
    seed: int = 20261210,
) -> SittingMetrics:
    random.seed(seed)
    tracker = StageTracker(virtual_sleep=virtual_sleep)
    screen = SittingFakeScreen(scenario, tracker)
    phone = BenchPhone(scenario, tracker, screen)
    screen.phone = phone

    job_dir = work_dir / scenario.name
    job_dir.mkdir(parents=True, exist_ok=True)
    clips: list[Path] = []
    for idx, plat in enumerate(scenario.platforms):
        cname = "clip_shared.mp4" if scenario.same_video else f"clip_{idx}_{plat}.mp4"
        cpath = job_dir / cname
        if not cpath.exists():
            # Keep < MIN_SANITIZE_BYTES (1024) in core bench so FFmpeg is not invoked on synthetic blobs.
            cpath.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes([idx + 1]) * 500)
        clips.append(cpath)

    posts_json = []
    for idx, (plat, cpath) in enumerate(zip(scenario.platforms, clips), start=1):
        row: dict[str, Any] = {
            "upload_id": f"{scenario.name}-u{idx}",
            "platform": plat,
            "video": str(cpath),
            "length_s": 45.0,
            "caption": f"{scenario.brand} highlight #{idx}",
            "hashtags": ["#shorts", "#viral"],
            "title": f"{scenario.brand} highlight #{idx} #shorts",
            "account_handle": f"@{scenario.brand.lower()}_tt" if plat == "tiktok" else f"@{scenario.brand.lower()}clips",
        }
        posts_json.append(row)

    sitting = Sitting.from_json({
        "proto": 1,
        "job_id": f"bench-{scenario.name}",
        "brand": scenario.brand,
        "user": scenario.user,
        "time_zone": scenario.time_zone,
        "posts": posts_json,
        "upload_sandwich": False,
    })

    journal = Journal(job_dir / "robot.db")
    settings = Settings(data_dir=job_dir / "data")
    events: list[dict[str, Any]] = []

    def emit(ev: dict[str, Any]) -> None:
        events.append(ev)
        # Update stage tracker based on live sitting/poster events.
        name = str(ev.get("name") or "")
        if ev.get("t") == "info" and name == "pushing video":
            tracker.set_stage("media_prep")
        elif ev.get("t") == "step":
            if name in ("wait for upload", "wait for shared", "holding"):
                tracker.set_stage("upload_watch")
            elif name == "g2g check":
                tracker.set_stage("vpn_leakcheck")
            elif ev.get("post"):
                # Step start of a post: switch stage when poster opens.
                pass

    # Hook poster._step and sitting_mod.push_video to attribute time accurately per platform stage.
    orig_tt_step = tt_mod.TikTokPoster._step
    orig_ig_step = ig_mod.InstagramPoster._step
    orig_yt_step = yt_mod.YouTubePoster._step

    def _wrap_step(orig_fn, plat_stage: str):
        def _wrapped(self, n: int, name: str) -> None:
            if name in ("wait for upload", "wait for shared"):
                tracker.set_stage("upload_watch")
            else:
                tracker.set_stage(plat_stage)
            return orig_fn(self, n, name)
        return _wrapped

    metrics = SittingMetrics(
        name=scenario.name,
        user=scenario.user,
        platforms=list(scenario.platforms),
        posts_expected=len(scenario.platforms),
    )

    t0_wall = time.perf_counter()
    with _instrument_time_and_engage(tracker):
        media.STAGED_MANIFEST = job_dir / "data" / "staged_media.json"
        tt_mod.TikTokPoster._step = _wrap_step(orig_tt_step, "post_tiktok")
        ig_mod.InstagramPoster._step = _wrap_step(orig_ig_step, "post_instagram")
        yt_mod.YouTubePoster._step = _wrap_step(orig_yt_step, "post_youtube")
        try:
            # 1. Startup + Timezone (mirrors cli.cmd_sitting)
            tracker.set_stage("startup_tz")
            cli._wake_screen(phone)
            if sitting.user != 0:
                for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
                    phone.force_stop(pkg, 0)
                tz_mod.to_us(phone, sitting.time_zone)

            # 2. Space switch
            tracker.set_stage("space_switch")
            cli.enter_space(phone, sitting.user)

            def reattach():
                return screen

            # 3. VPN check / G2G check + Sitting posts
            if sitting.user == 0:
                tracker.set_stage("vpn_leakcheck")
                leak, results = g2g_mod.G2GSitting(
                    phone, screen, journal, chameleon=None, emit=emit,
                    shots_dir=job_dir / "shots",
                    incidents_dir=job_dir / "incidents",
                    reconnect_screen=reattach,
                ).run(sitting, dry_run=False)
                if leak is None or not leak.ok:
                    metrics.failures.append(f"g2g leakcheck failed: {getattr(leak, 'problems', [])}")
            else:
                tracker.set_stage("vpn_leakcheck")
                vpn_ready = cli.ensure_vpn(
                    phone, screen, chameleon=None, settings=settings,
                    user=sitting.user, proxy_id="", emit=emit,
                )
                if not vpn_ready:
                    metrics.failures.append("ensure_vpn returned False")
                    results = []
                else:
                    results = sitting_mod.run(
                        sitting, phone, screen, journal, chameleon=None, emit=emit,
                        shots_dir=job_dir / "shots", dry_run=False,
                        vpn_ok=lambda: cli.ensure_vpn(phone, screen, None, settings, sitting.user, "", emit),
                        incidents_dir=job_dir / "incidents",
                        reconnect_screen=reattach,
                    )

            # Optional publish-latch safety assertion on Scenario 10
            if scenario.check_duplicate_latch and results:
                dup_spec = sitting.posts[0]
                dup_poster = tt_mod.TikTokPoster(phone, screen, journal, f"dup-{sitting.job_id}", user=0)
                taps_before = screen.taps.count("Post")
                dup_res = dup_poster.post(dup_spec)
                taps_after = screen.taps.count("Post")
                if dup_res.outcome != UNSURE or taps_after != taps_before:
                    metrics.failures.append(
                        f"publish_latch violation: outcome={dup_res.outcome}, post_taps={taps_before}->{taps_after}"
                    )

            # 4. Cleanup back to User 0 + Jakarta TZ
            tracker.set_stage("cleanup")
            cli._cleanup_space(phone, screen=screen, restore_tz=(sitting.user != 0))

            for r in results:
                if r.outcome == POSTED and r.url:
                    metrics.posts_ok += 1
                else:
                    metrics.failures.append(f"{r.platform}({r.upload_id}): {r.outcome} ({r.reason})")
        except Exception as exc:  # noqa: BLE001
            metrics.failures.append(f"exception: {type(exc).__name__}: {exc}")
        finally:
            tt_mod.TikTokPoster._step = orig_tt_step
            ig_mod.InstagramPoster._step = orig_ig_step
            yt_mod.YouTubePoster._step = orig_yt_step
            journal.close()

    tracker.flush()
    real_wall = time.perf_counter() - t0_wall
    metrics.cpu_s = real_wall if virtual_sleep else max(0.0, real_wall - tracker.orch_sleep_s - tracker.human_sleep_s)
    metrics.wall_s = (real_wall + tracker.orch_sleep_s + tracker.human_sleep_s) if virtual_sleep else real_wall
    metrics.orch_sleep_s = tracker.orch_sleep_s
    metrics.human_sleep_s = tracker.human_sleep_s
    metrics.adb_commands = phone.adb_commands
    metrics.adb_shell_light = phone.adb_shell_light
    metrics.adb_shell_medium = phone.adb_shell_medium
    metrics.adb_shell_heavy = phone.adb_shell_heavy
    metrics.adb_batched_extra_ops = phone.adb_batched_extra_ops
    metrics.adb_pushes = phone.adb_pushes
    metrics.subprocess_spawns = phone.subprocess_spawns
    metrics.ui_dumps = screen.ui_dumps
    metrics.ui_actions = screen.ui_actions
    metrics.cold_starts = phone.cold_starts
    metrics.stage_s = dict(tracker.stage_s)
    metrics.stage_adb = dict(tracker.stage_adb)
    metrics.stage_ui = dict(tracker.stage_ui)

    (
        metrics.projected_real_phone_s,
        metrics.projected_adb_s,
        metrics.projected_ui_s,
        metrics.projected_sleep_s,
        metrics.projected_push_s,
        metrics.projected_spawn_s,
    ) = _project_real_phone_s(metrics)
    return metrics


# ==============================================================================
# Real AdbPhone Local Loopback Transport Microbenchmark (NEVER touches real phone)
# ==============================================================================
class _MockAdbServer:
    """Tiny local 127.0.0.1 ADB smart-socket server implementing host:transport + shell/shell,v2."""

    def __init__(self, serial: str = "fake-loopback:5555") -> None:
        self.serial = serial
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = int(self._sock.getsockname()[1])
        self._sock.listen(32)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self.requests = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    @staticmethod
    def _read_exact(conn: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    @staticmethod
    def _answer_shell(cmd: str) -> bytes:
        if "dumpsys battery" in cmd:
            return b"Current Battery Service state:\n  level: 85\n  temperature: 385\n  status: 2\n"
        if "am get-current-user" in cmd:
            return b"10\n"
        if "getprop persist.sys.timezone" in cmd:
            return b"America/New_York\n"
        if "dumpsys window" in cmd:
            return b"mCurrentFocus=Window{1 u10 com.instagram.android/.MainActivity}\n"
        return b"ok\n"

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5.0)
            while True:
                hdr = self._read_exact(conn, 4)
                if len(hdr) < 4:
                    return
                length = int(hdr.decode("ascii"), 16)
                payload = self._read_exact(conn, length).decode("utf-8", "replace")
                self.requests += 1
                if payload.startswith("host:transport:"):
                    conn.sendall(b"OKAY")
                    continue
                if payload == "host-serial:" + self.serial + ":get-state" or payload == "host:get-state":
                    conn.sendall(b"OKAY0006device")
                    return
                if payload.startswith("shell,v2"):
                    _, _, cmd = payload.partition(":")
                    conn.sendall(b"OKAY")
                    out = self._answer_shell(cmd)
                    # shell,v2 packet format: 1-byte id (1=stdout, 3=exit) + 4-byte LE length + data
                    conn.sendall(b"\x01" + len(out).to_bytes(4, "little") + out)
                    conn.sendall(b"\x03" + (1).to_bytes(4, "little") + b"\x00")
                    return
                if payload.startswith("shell:"):
                    cmd = payload[6:]
                    conn.sendall(b"OKAY")
                    if cmd:
                        conn.sendall(self._answer_shell(cmd))
                        return
                    # Interactive persistent shell mode (`shell:` with empty cmd)
                    buf = b""
                    while True:
                        chunk = conn.recv(4096)
                        if not chunk:
                            return
                        buf += chunk
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            text = line.decode("utf-8", "replace").strip()
                            if text == "exit":
                                return
                            # Handle sentinel-wrapped commands: `<cmd>; printf '\n<SENTINEL>:%d\n' $?`
                            m = re.search(r"printf\s+'[^']*?(__ROBOT_DONE_[A-Za-z0-9_]+__):%d", text)
                            if m:
                                sentinel = m.group(1)
                                base_cmd = text.split(";")[0]
                                out = self._answer_shell(base_cmd)
                                conn.sendall(out + f"\n{sentinel}:0\n".encode("utf-8"))
                            else:
                                conn.sendall(self._answer_shell(text))
                conn.sendall(b"FAIL000bunknown cmd")
                return
        except OSError:
            return
        finally:
            try:
                conn.close()
            except OSError:
                pass


def run_transport_microbench(work_dir: Path, n_commands: int = 40) -> dict[str, Any]:
    """Benchmark REAL `AdbPhone` transport against a local loopback mock ADB server/shim (never a real phone)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    server = _MockAdbServer("fake-loopback:5555")
    server.start()
    # Create a tiny local .cmd shim that answers shell commands synchronously (for baseline subprocess path).
    shim = work_dir / "fake_adb_shim.cmd"
    shim.write_text(
        "@echo off\r\n"
        "echo Current Battery Service state:\r\n"
        "echo   level: 85\r\n"
        "echo   temperature: 385\r\n"
        "echo   status: 2\r\n",
        encoding="ascii",
    )
    spawns = [0]
    orig_run = subprocess.run

    def _counting_run(*args, **kwargs):
        spawns[0] += 1
        return orig_run(*args, **kwargs)

    # Pass adb_port if AdbPhone supports persistent socket transport!
    phone_kwargs: dict[str, Any] = {"guard": fake_guard()}
    if "adb_port" in AdbPhone.__init__.__code__.co_varnames:
        phone_kwargs["adb_host"] = "127.0.0.1"
        phone_kwargs["adb_port"] = server.port

    phone = AdbPhone(shim, "fake-loopback:5555", **phone_kwargs)
    try:
        subprocess.run = _counting_run
        t0 = time.perf_counter()
        for _ in range(n_commands):
            out = phone.shell("dumpsys battery")
            assert "level: 85" in out
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        subprocess.run = orig_run
        closer = getattr(phone, "close", None)
        if callable(closer):
            closer()
        server.stop()

    return {
        "n_commands": n_commands,
        "total_ms": round(elapsed_ms, 2),
        "ms_per_cmd": round(elapsed_ms / max(1, n_commands), 2),
        "subprocess_spawns": spawns[0],
        "socket_requests": server.requests,
        "persistent_transport": _adb_uses_persistent_transport(),
    }


# ==============================================================================
# Cold Startup & Upload Sandwich Audits
# ==============================================================================
def run_startup_microbench() -> dict[str, Any]:
    # Clear template caches once to measure true cold load, then measure warm reuse.
    touch_model._TEMPLATE_CACHE.clear()
    touch_model._INFINIX_CACHE.clear()
    popups._CACHE.clear()

    t0 = time.perf_counter()
    _ = touch_model.TouchSynthesizer(seed=42, hardware_profile="infinix_mtk")
    _ = popups.load_rules()
    cold_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    _ = touch_model.TouchSynthesizer(seed=43, hardware_profile="infinix_mtk")
    _ = popups.load_rules()
    warm_ms = (time.perf_counter() - t1) * 1000.0
    return {"cold_ms": round(cold_ms, 2), "warm_ms": round(warm_ms, 2)}


def run_sandwich_audit(work_dir: Path) -> dict[str, Any]:
    """Audit how many times `engage()` and `force_stop()` run per post under live `upload_sandwich`."""
    audit_dir = work_dir / "sandwich_audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    clip = audit_dir / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x01" * 500)

    scenario = SittingScenario(
        name="sandwich_audit",
        user=10,
        brand="Speed",
        time_zone="America/New_York",
        platforms=["instagram", "tiktok", "youtube"],
        upload_ticks=0,
    )
    tracker = StageTracker(virtual_sleep=True)
    screen = SittingFakeScreen(scenario, tracker)
    phone = BenchPhone(scenario, tracker, screen)
    screen.phone = phone

    engage_calls: list[dict[str, Any]] = []
    sitting = Sitting.from_json({
        "proto": 1,
        "job_id": "audit-sandwich",
        "brand": "Speed",
        "user": 10,
        "time_zone": "America/New_York",
        "upload_sandwich": {
            "first_pre_browse_minutes": [3.0, 5.0],
            "pre_browse_minutes": [2.0, 4.0],
            "post_stay_minutes": [3.0, 5.0],
            "pre_browse_max_likes": 2,
            "post_stay_wait_upload": True,
        },
        "posts": [
            {"upload_id": f"aud-{i}", "platform": p, "video": str(clip), "length_s": 45.0, "caption": "cap", "title": "cap"}
            for i, p in enumerate(["instagram", "tiktok", "youtube"], start=1)
        ],
    })
    journal = Journal(audit_dir / "robot.db")

    def _record_engage(tag: str):
        def _fn(p, minutes=(3.0, 5.0), **kw):
            mid = (float(minutes[0]) + float(minutes[1])) / 2.0
            engage_calls.append({"source": tag, "platform": kw.get("platform", ""), "minutes": list(minutes), "mid_min": mid})
            return mid * 60.0
        return _fn

    with _instrument_time_and_engage(tracker):
        media.STAGED_MANIFEST = audit_dir / "staged_media.json"
        sitting_mod.engage = _record_engage("sitting")
        tt_mod.engage = _record_engage("poster_tiktok")
        ig_mod.engage = _record_engage("poster_instagram")
        yt_mod.engage = _record_engage("poster_youtube")
        try:
            cli.enter_space(phone, 10)
            sitting_mod.run(sitting, phone, screen, journal, chameleon=None, emit=lambda e: None, dry_run=False)
        finally:
            journal.close()

    sitting_calls = [c for c in engage_calls if c["source"] == "sitting"]
    poster_calls = [c for c in engage_calls if c["source"].startswith("poster_")]
    return {
        "total_engage_calls": len(engage_calls),
        "sitting_sandwich_calls": len(sitting_calls),
        "redundant_poster_engage_calls": len(poster_calls),
        "intended_stealth_dwell_min": round(sum(c["mid_min"] for c in sitting_calls), 1),
        "redundant_duplicate_dwell_min": round(sum(c["mid_min"] for c in poster_calls), 1),
        "force_stops_during_sitting": sum(1 for c in phone.commands if c.startswith("am force-stop")),
    }


# ==============================================================================
# Optional Pytest Summary Runner
# ==============================================================================
def run_pytest_summary(work_dir: Path) -> dict[str, Any]:
    tmp = work_dir / "pytest_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["TEMP"] = str(tmp)
    env["TMP"] = str(tmp)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    t0 = time.perf_counter()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed_s = time.perf_counter() - t0
    tail = [line.strip() for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()][-5:]
    summary_line = tail[-1] if tail else ""
    m_pass = re.search(r"(\d+)\s+passed", summary_line)
    m_fail = re.search(r"(\d+)\s+failed", summary_line)
    m_err = re.search(r"(\d+)\s+error", summary_line)
    return {
        "exit_code": done.returncode,
        "passed": int(m_pass.group(1)) if m_pass else 0,
        "failed": int(m_fail.group(1)) if m_fail else 0,
        "errors": int(m_err.group(1)) if m_err else 0,
        "wall_s": round(elapsed_s, 2),
        "summary": summary_line,
    }


# ==============================================================================
# CLI Entry & Report Formatting
# ==============================================================================
def main() -> int:
    ap = argparse.ArgumentParser(description="RobotApp Performance & Reliability Benchmark (--fake only)")
    ap.add_argument("--no-lock", action="store_true", help="skip shared swarm lock (debug only)")
    ap.add_argument("--skip-real-clock", action="store_true", help="skip the 2-sitting real-clock reference run")
    ap.add_argument("--with-pytest", action="store_true", help="also run full pytest suite and report counts")
    ap.add_argument("--json-out", default="", help="write full JSON report to this path")
    args = ap.parse_args()

    work_dir = REPO_ROOT / "tmp_bench" / f"run-{os.getpid()}"
    work_dir.mkdir(parents=True, exist_ok=True)

    lock_ctx = contextlib.nullcontext() if args.no_lock else SharedBenchLock()
    try:
        with lock_ctx:
            scenarios = build_scenarios()

            # 1. Real-Clock Reference Run (Sitting 01 US 3-app + Sitting 02 G2G 2-app, ZERO orchestration sleep mocking)
            real_clock_results: list[SittingMetrics] = []
            if not args.skip_real_clock:
                for sc in scenarios[:2]:
                    print(f"[bench] real-clock start: {sc.name}...", flush=True)
                    m = run_single_sitting(sc, work_dir / "real_clock", virtual_sleep=False)
                    print(f"[bench] real-clock done:  {sc.name} wall={m.wall_s:.2f}s posts={m.posts_ok}/{m.posts_expected}", flush=True)
                    real_clock_results.append(m)

            # 2. Full 10-Sitting Stress & Reliability Suite (exact virtual-sleep accounting + real CPU)
            stress_results: list[SittingMetrics] = []
            for sc in scenarios:
                m = run_single_sitting(sc, work_dir / "stress", virtual_sleep=True)
                stress_results.append(m)
            print(f"[bench] 10-sitting stress suite done.", flush=True)

            # 3. Real AdbPhone Loopback Transport Microbench
            transport = run_transport_microbench(work_dir / "transport", n_commands=40)

            # 4. Cold Startup & Touch Template Microbench
            startup = run_startup_microbench()

            # 5. Upload Sandwich Stealth Audit
            sandwich = run_sandwich_audit(work_dir / "sandwich")

            # 6. Optional full pytest run
            pytest_res = run_pytest_summary(work_dir) if args.with_pytest else None

        # Aggregate metrics across the 10-sitting stress suite
        n_sit = len(stress_results)
        total_posts = sum(m.posts_expected for m in stress_results)
        ok_posts = sum(m.posts_ok for m in stress_results)
        failed_sittings = sum(1 for m in stress_results if m.failures or m.posts_ok != m.posts_expected)
        avg_wall_s = sum(m.wall_s for m in stress_results) / n_sit
        avg_real_phone_s = sum(m.projected_real_phone_s for m in stress_results) / n_sit
        avg_adb = sum(m.adb_commands for m in stress_results) / n_sit
        avg_ui = sum(m.ui_dumps for m in stress_results) / n_sit
        avg_spawns = sum(m.subprocess_spawns for m in stress_results) / n_sit

        # Stage averages across 10 sittings
        all_stages = [
            "startup_tz", "space_switch", "vpn_leakcheck", "media_prep",
            "post_instagram", "post_tiktok", "post_youtube", "upload_watch", "cleanup",
        ]
        stage_avg_s = {st: round(sum(m.stage_s.get(st, 0.0) for m in stress_results) / n_sit, 3) for st in all_stages}
        stage_avg_adb = {st: round(sum(m.stage_adb.get(st, 0) for m in stress_results) / n_sit, 1) for st in all_stages}
        stage_avg_ui = {st: round(sum(m.stage_ui.get(st, 0) for m in stress_results) / n_sit, 1) for st in all_stages}

        real_clock_avg_s = (
            round(sum(m.wall_s for m in real_clock_results) / len(real_clock_results), 3)
            if real_clock_results
            else None
        )
        real_clock_total_s = round(sum(m.wall_s for m in real_clock_results), 3) if real_clock_results else None

        report: dict[str, Any] = {
            "timestamp": datetime.now(WIB).isoformat(timespec="seconds"),
            "real_clock_reference": {
                "sittings": len(real_clock_results),
                "total_wall_s": real_clock_total_s,
                "avg_sitting_wall_s": real_clock_avg_s,
                "per_sitting": [
                    {
                        "name": m.name,
                        "wall_s": round(m.wall_s, 3),
                        "orch_sleep_s": round(m.orch_sleep_s, 3),
                        "projected_real_phone_s": round(m.projected_real_phone_s, 2),
                        "adb_commands": m.adb_commands,
                        "ui_dumps": m.ui_dumps,
                        "posts_ok": f"{m.posts_ok}/{m.posts_expected}",
                        "failures": m.failures,
                    }
                    for m in real_clock_results
                ],
            },
            "stress_10_sittings": {
                "sittings": n_sit,
                "failed_sittings": failed_sittings,
                "posts_ok": ok_posts,
                "posts_total": total_posts,
                "failure_rate_pct": round(100.0 * failed_sittings / n_sit, 2),
                "avg_sitting_wall_s": round(avg_wall_s, 3),
                "avg_projected_real_phone_s": round(avg_real_phone_s, 2),
                "avg_projected_breakdown_s": {
                    "adb_roundtrip_s": round(sum(m.projected_adb_s for m in stress_results) / n_sit, 2),
                    "subprocess_spawn_s": round(sum(m.projected_spawn_s for m in stress_results) / n_sit, 2),
                    "ui_dump_and_actions_s": round(sum(m.projected_ui_s for m in stress_results) / n_sit, 2),
                    "orch_sleeps_and_cold_floor_s": round(sum(m.projected_sleep_s for m in stress_results) / n_sit, 2),
                    "media_push_s": round(sum(m.projected_push_s for m in stress_results) / n_sit, 2),
                },
                "avg_adb_commands": round(avg_adb, 1),
                "avg_ui_dumps": round(avg_ui, 1),
                "avg_subprocess_spawns": round(avg_spawns, 1),
                "stage_avg_s": stage_avg_s,
                "stage_avg_adb": stage_avg_adb,
                "stage_avg_ui": stage_avg_ui,
                "per_sitting": [
                    {
                        "name": m.name,
                        "user": m.user,
                        "wall_s": round(m.wall_s, 3),
                        "orch_sleep_s": round(m.orch_sleep_s, 3),
                        "projected_real_phone_s": round(m.projected_real_phone_s, 2),
                        "adb_commands": m.adb_commands,
                        "ui_dumps": m.ui_dumps,
                        "subprocess_spawns": m.subprocess_spawns,
                        "posts": f"{m.posts_ok}/{m.posts_expected}",
                        "failures": m.failures,
                    }
                    for m in stress_results
                ],
            },
            "transport_microbench": transport,
            "startup_microbench": startup,
            "sandwich_stealth_audit": sandwich,
            "pytest": pytest_res,
        }

        if args.json_out:
            out_p = Path(args.json_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(report, indent=2), encoding="utf-8")

        # Human-readable summary table
        print("=" * 78)
        print("RobotApp Performance & Reliability Benchmark (--fake ONLY)")
        print("=" * 78)
        if real_clock_results:
            print(f"\n[1] Real-Clock Reference (2 full sittings, NO orchestration sleep mocking):")
            for m in real_clock_results:
                status = "OK" if not m.failures else f"FAIL({len(m.failures)})"
                print(
                    f"  - {m.name:28s} wall={m.wall_s:6.2f}s  orch_sleep={m.orch_sleep_s:6.2f}s  "
                    f"real_proj={m.projected_real_phone_s:6.1f}s  adb={m.adb_commands:3d}  ui={m.ui_dumps:3d}  [{status}]"
                )
            print(f"  >> Total real-clock: {real_clock_total_s:.2f}s | Avg/sitting: {real_clock_avg_s:.2f}s")

        print(f"\n[2] 10-Sitting Multi-Platform Fault & Reliability Suite ({ok_posts}/{total_posts} posts, {failed_sittings}/{n_sit} failed sittings):")
        for m in stress_results:
            status = "OK" if not m.failures else f"FAIL: {'; '.join(m.failures)}"
            print(
                f"  - {m.name:34s} wall={m.wall_s:6.2f}s  proj={m.projected_real_phone_s:6.1f}s  "
                f"adb={m.adb_commands:3d}  ui={m.ui_dumps:3d}  spawns={m.subprocess_spawns:3d}  {m.posts_ok}/{m.posts_expected}  {status}"
            )
        print(f"\n  >> Avg/sitting (--fake wall):       {avg_wall_s:.2f}s")
        print(f"  >> Avg/sitting (real-phone proj):   {avg_real_phone_s:.2f}s")
        bd = report["stress_10_sittings"]["avg_projected_breakdown_s"]
        print(
            f"     Breakdown: ADB_rt={bd['adb_roundtrip_s']:.1f}s, Spawns={bd['subprocess_spawn_s']:.1f}s, "
            f"UI_dumps={bd['ui_dump_and_actions_s']:.1f}s, Sleeps/ColdFloor={bd['orch_sleeps_and_cold_floor_s']:.1f}s, "
            f"MediaPush={bd['media_push_s']:.1f}s"
        )
        print(f"  >> Avg counts/sitting:              ADB={avg_adb:.1f}, UI_dumps={avg_ui:.1f}, Spawns={avg_spawns:.1f}")

        print("\n[3] Per-Stage Averages (10-sitting suite):")
        for st in all_stages:
            print(f"  - {st:16s}  wall={stage_avg_s[st]:6.2f}s  adb={stage_avg_adb[st]:5.1f}  ui_dumps={stage_avg_ui[st]:5.1f}")

        print("\n[4] Real AdbPhone Loopback Transport Microbench (40 shell cmds):")
        print(
            f"  - total={transport['total_ms']:.1f}ms ({transport['ms_per_cmd']:.2f} ms/cmd) | "
            f"spawns={transport['subprocess_spawns']} | socket_reqs={transport['socket_requests']} | "
            f"persistent={transport['persistent_transport']}"
        )

        print("\n[5] Cold Startup & Template Decompression:")
        print(f"  - cold={startup['cold_ms']:.1f}ms | warm={startup['warm_ms']:.1f}ms")

        print("\n[6] Upload Sandwich Stealth Dwell Audit (3-app US sitting):")
        print(
            f"  - intended_stealth_dwell={sandwich['intended_stealth_dwell_min']:.1f} min ({sandwich['sitting_sandwich_calls']} calls) | "
            f"redundant_poster_engage={sandwich['redundant_duplicate_dwell_min']:.1f} min ({sandwich['redundant_poster_engage_calls']} calls) | "
            f"force_stops={sandwich['force_stops_during_sitting']}"
        )

        if pytest_res is not None:
            print(f"\n[7] Full Pytest Suite: {pytest_res['summary']} ({pytest_res['wall_s']}s)")

        print("=" * 78)
        return 0 if failed_sittings == 0 else 1
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

"""Adversarial red-team regression tests for RobotApp phone health guard (RT-064..RT-069)."""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli, doctor, engage, health, popups, sitting as sitting_module, ui, upload_watch
from robotapp.adb import AdbError, AdbLinkLostError, AdbPhone, Battery, XOS_LAUNCHER_PACKAGE, batch_shell
from robotapp.config import Settings
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_account_guard, fake_guard, fake_warmup_guard
from robotapp.health import (
    HealthConfig,
    InRunHealthGuard,
    evaluate_health,
    heal_robot_spaces,
    parse_loadavg,
    parse_top_cpu,
    parse_uptime,
    read_health_snapshot,
)
from robotapp.journal import POSTED, UNSURE, Journal
from robotapp.post.base import PostResult, safe_elements
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.window import WIB, LockHeld, OutsideWindow

HEALTHY_MEMINFO = (
    "MemTotal:        7938048 kB\n"
    "MemFree:          612352 kB\n"
    "MemAvailable:    3891200 kB\n"
    "SwapTotal:       3145724 kB\n"
    "SwapFree:        2621440 kB\n"
)
LOW_MEMINFO = (
    "MemTotal:        7938048 kB\n"
    "MemFree:           40000 kB\n"
    "MemAvailable:     512000 kB\n"
    "SwapTotal:       3145724 kB\n"
    "SwapFree:        1000000 kB\n"
)
HEALTHY_LOADAVG = "1.85 1.42 1.18 2/1120 14820\n"
HEALTHY_UPTIME = "43200.50 310200.12\n"
HEALTHY_BATTERY = Battery(85, 38.0, "2")


def _el(text: str = "", *, desc: str = "", rid: str = "", bounds=(10, 10, 200, 80), clickable=True, enabled=True) -> Element:
    return Element(text, desc, rid, bounds, clickable, enabled)


# ===========================================================================
# RT-064 (CRITICAL): Fail-open health evaluation, batch_shell exit masking, NaN/Inf bypasses
# ===========================================================================
def test_rt064_evaluate_health_fails_closed_when_core_telemetry_missing():
    # Completely empty snapshot must NEVER evaluate as healthy.
    empty = evaluate_health()
    assert empty.healthy is False
    assert any("missing core telemetry" in i for i in empty.issues)
    for field_name in ("mem_available_mb", "loadavg_1m", "temperature_c", "battery_level"):
        assert any(field_name in i for i in empty.issues)

    # Missing meminfo alone must fail closed.
    no_mem = evaluate_health(meminfo_raw="", loadavg_raw=HEALTHY_LOADAVG, battery=HEALTHY_BATTERY)
    assert no_mem.healthy is False
    assert any("mem_available_mb" in i for i in no_mem.issues)

    # Missing loadavg alone must fail closed.
    no_load = evaluate_health(meminfo_raw=HEALTHY_MEMINFO, loadavg_raw="", battery=HEALTHY_BATTERY)
    assert no_load.healthy is False
    assert any("loadavg_1m" in i for i in no_load.issues)

    # Missing battery alone must fail closed.
    no_bat = evaluate_health(meminfo_raw=HEALTHY_MEMINFO, loadavg_raw=HEALTHY_LOADAVG, battery=None)
    assert no_bat.healthy is False
    assert any("temperature_c" in i and "battery_level" in i for i in no_bat.issues)


def test_rt064_read_health_snapshot_adb_phone_empty_and_errors_fail_closed(monkeypatch):
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    monkeypatch.setattr(health, "batch_shell", lambda *a, **kw: None)
    monkeypatch.setattr(phone, "shell", lambda cmd, timeout=60: "")
    monkeypatch.setattr(phone, "focused_window", lambda: "")
    monkeypatch.setattr(phone, "users", lambda: [])
    monkeypatch.setattr(phone, "battery", lambda: (_ for _ in ()).throw(AdbError(["dumpsys", "battery"], 1, "dead")))

    snap = read_health_snapshot(phone, light=False)
    assert snap.healthy is False
    assert snap.battery_level is None
    assert snap.probe_errors, "battery/meminfo/loadavg failures must NEVER leave probe_errors empty"
    assert any("battery" in e for e in snap.probe_errors)
    assert any("meminfo" in e for e in snap.probe_errors)
    assert any("loadavg" in e for e in snap.probe_errors)


def test_rt064_read_health_snapshot_light_batched_unparseable_battery_falls_back_and_fails_closed(monkeypatch):
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    monkeypatch.setattr(
        health,
        "batch_shell",
        lambda _p, _cmds, timeout=15: [HEALTHY_MEMINFO, HEALTHY_LOADAVG, "", "unparseable garbage"],
    )
    # 1. When batched dumpsys battery is unparseable, light mode must fall back to phone.battery().
    called = [0]

    def _ok_battery():
        called[0] += 1
        return Battery(84, 37.5, "2")

    monkeypatch.setattr(phone, "battery", _ok_battery)
    snap_ok = read_health_snapshot(phone, light=True)
    assert called[0] == 1
    assert snap_ok.healthy is True
    assert snap_ok.battery_level == 84

    # 2. When phone.battery() ALSO fails, light mode must record probe_errors and fail closed!
    monkeypatch.setattr(phone, "battery", lambda: (_ for _ in ()).throw(AdbError(["dumpsys", "battery"], 1, "err")))
    snap_bad = read_health_snapshot(phone, light=True)
    assert snap_bad.healthy is False
    assert snap_bad.battery_level is None
    assert any("battery" in e for e in snap_bad.probe_errors)


def test_rt064_safe_shell_read_records_nonfatal_adb_and_runtime_errors():
    class _ErrPhone:
        def __init__(self, exc: Exception):
            self._exc = exc

        def shell(self, cmd: str, timeout: int = 10) -> str:
            raise self._exc

    errs1: list[str] = []
    health._safe_shell_read(_ErrPhone(AdbError(["grep"], 1, "")), "grep x /proc/meminfo", timeout=5, probe_errors=errs1, label="meminfo")
    assert any("meminfo" in e for e in errs1), "exit 1 on core meminfo probe must not be silently ignored"

    errs2: list[str] = []
    health._safe_shell_read(_ErrPhone(RuntimeError("socket reset")), "cat /proc/loadavg", timeout=5, probe_errors=errs2, label="loadavg")
    assert any("loadavg" in e for e in errs2), "non-fatal runtime errors must be recorded in probe_errors"

    errs3: list[str] = []
    health._safe_shell_read(
        _ErrPhone(AdbError(["grep"], 1, "")),
        "dumpsys activity | grep anr",
        timeout=5,
        probe_errors=errs3,
        label="dumpsys_activity",
        allow_empty_grep=True,
    )
    assert errs3 == []


def test_rt064_nan_inf_negative_rejected_in_env_and_parsers(monkeypatch):
    monkeypatch.setenv("ROBOTAPP_HEALTH_MAX_LOADAVG_1M", "inf")
    monkeypatch.setenv("ROBOTAPP_HEALTH_MAX_TEMP_C", "nan")
    monkeypatch.setenv("ROBOTAPP_HEALTH_MIN_MEM_AVAILABLE_MB", "-50")
    monkeypatch.setenv("ROBOTAPP_HEALTH_MAX_SWAP_USED_MB", "Infinity")
    monkeypatch.setenv("ROBOTAPP_HEALTH_COOLDOWN_WAIT_S", "-inf")

    cfg = HealthConfig.from_env()
    defaults = HealthConfig()
    assert cfg.max_loadavg_1m == defaults.max_loadavg_1m
    assert cfg.max_temp_c == defaults.max_temp_c
    assert cfg.min_mem_available_mb == defaults.min_mem_available_mb
    assert cfg.max_swap_used_mb == defaults.max_swap_used_mb
    assert cfg.cooldown_wait_s == defaults.cooldown_wait_s

    assert parse_loadavg("nan 1.0 1.0") == (None, None, None)
    assert parse_loadavg("inf 1.0 1.0") == (None, None, None)
    assert parse_loadavg("-1.5 1.0 1.0") == (None, None, None)
    assert parse_loadavg("1.0 -inf 1.0") == (None, None, None)

    assert parse_uptime("inf 100.0") == (None, None, None)
    assert parse_uptime("nan 100.0") == (None, None, None)
    assert parse_uptime("-12.0 100.0") == (None, None, None)

    poisoned_top = (
        "  PID USER         PR  NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\n"
        " 1423 system       18  -2  18G 312M 190M R   nan   4.0  15:12.34 system_server\n"
        " 1424 system       18  -2  18G 312M 190M R   inf   4.0  15:12.34 com.bad.inf\n"
        " 1425 system       18  -2  18G 312M 190M R  -9.5   4.0  15:12.34 com.bad.neg\n"
    )
    procs, sys_cpu = parse_top_cpu(poisoned_top)
    assert procs == []
    assert sys_cpu is None

    # NaN temperature must NEVER bypass max_temp_c check!
    nan_temp = evaluate_health(
        meminfo_raw=HEALTHY_MEMINFO,
        loadavg_raw=HEALTHY_LOADAVG,
        battery=Battery(85, float("nan"), "2"),
    )
    assert nan_temp.healthy is False


def test_rt064_batch_shell_does_not_mask_nonzero_subcommand_exit_codes():
    class _ExitCodePhone:
        SUPPORTS_SHELL_BATCH = True

        def __init__(self, reply: str):
            self.reply = reply
            self.seen_cmds: list[str] = []

        def shell(self, cmd: str, timeout: int = 20) -> str:
            self.seen_cmds.append(cmd)
            return self.reply

    # 1. Subcommand failing with exit 127 must cause batch_shell to return None (not mask failure).
    p_fail = _ExitCodePhone("ok\n__RB_BSEP_0__:0\n\n__RB_BSEP_1__:127\n")
    assert batch_shell(p_fail, ["cat /proc/loadavg", "dumpsys battery"]) is None
    assert any(":$?" in c for c in p_fail.seen_cmds)

    # 2. Non-grep subcommand failing with exit 1 must also return None.
    p_fail1 = _ExitCodePhone("\n__RB_BSEP_0__:1\nlevel: 85\n__RB_BSEP_1__:0\n")
    assert batch_shell(p_fail1, ["cat /proc/loadavg", "dumpsys battery"]) is None

    # 3. Grep subcommand exiting 1 with empty output (0 matches) is still allowed, but grep exit 2 fails.
    p_grep_ok = _ExitCodePhone("\n__RB_BSEP_0__:1\nlevel: 85\n__RB_BSEP_1__:0\n")
    assert batch_shell(p_grep_ok, ["dumpsys window | grep mCurrentFocus", "dumpsys battery"]) == ["", "level: 85"]

    p_grep_err = _ExitCodePhone("grep: /proc/meminfo: Permission denied\n__RB_BSEP_0__:2\nlevel: 85\n__RB_BSEP_1__:0\n")
    assert batch_shell(p_grep_err, ["grep MemAvailable /proc/meminfo", "dumpsys battery"]) is None


# ===========================================================================
# RT-065 (CRITICAL): System ANR vs XOS Launcher, "System/Android isn't responding", User 0 launcher kill
# ===========================================================================
def test_rt065_is_system_anr_screen_matches_system_and_android_anr_titles():
    assert popups.is_system_anr_screen([_el("System isn't responding"), _el("Close app"), _el("Wait")]) is True
    assert popups.is_system_anr_screen([_el("Android isn't responding"), _el("Close app"), _el("Wait")]) is True
    assert popups.is_system_anr_screen([_el("Process system isn't responding"), _el("Wait")]) is True
    assert popups.is_system_anr_screen([_el("System UI isn't responding"), _el("Close app")]) is True

    # Normal app ANR with unrelated "Android" text elsewhere must NOT false-positive.
    assert popups.is_system_anr_screen([_el("Android 13"), _el("Instagram isn't responding"), _el("Wait")]) is False
    assert popups.is_system_anr_screen([_el("XOS Launcher isn't responding"), _el("Close app"), _el("Wait")]) is False


def test_rt065_match_known_never_taps_close_app_when_xos_launcher_text_coexists_with_system_anr():
    # Case A: XOS Launcher text visible behind "Process system isn't responding" dialog.
    seen_xos_bg = [
        _el("XOS Launcher", clickable=False),
        _el("Process system isn't responding", rid="android:id/alertTitle", clickable=False),
        _el("Close app", rid="android:id/aerr_close"),
        _el("Wait", rid="android:id/aerr_wait"),
    ]
    m1 = popups.match_known(seen_xos_bg)
    assert m1 is not None
    assert m1.rule.id == "android_anr"
    assert m1.is_system_anr is True
    assert m1.action == "tap"
    assert m1.matched_label == "wait"

    # Case B: XOS Launcher text + "System isn't responding" with ONLY Close app visible -> MUST Back!
    seen_sys_only_close = [
        _el("XOS Launcher", clickable=False),
        _el("System isn't responding", rid="android:id/alertTitle", clickable=False),
        _el("Close app", rid="android:id/aerr_close"),
    ]
    m2 = popups.match_known(seen_sys_only_close)
    assert m2 is not None
    assert m2.rule.id == "android_anr"
    assert m2.is_system_anr is True
    assert m2.action == "back"

    # Case C: "Android isn't responding" + stale "keeps stopping" text must NEVER hit android_app_crash!
    seen_android_and_crash = [
        _el("Settings keeps stopping", clickable=False),
        _el("Android isn't responding", rid="android:id/alertTitle", clickable=False),
        _el("Close app", rid="android:id/aerr_close"),
        _el("Wait", rid="android:id/aerr_wait"),
    ]
    m3 = popups.match_known(seen_android_and_crash)
    assert m3 is not None
    assert m3.rule.id == "android_anr"
    assert m3.is_system_anr is True
    assert m3.matched_label == "wait"


def test_rt065_force_stop_xos_launcher_refuses_user0_user999_and_unreadable_user(monkeypatch):
    for user_reply, expect_stop in (("", False), ("error", False), ("0", False), ("999", False), ("11", True)):
        phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
        cmds: list[str] = []

        def _shell(cmd: str, timeout: int = 60, _reply: str = user_reply) -> str:
            cmds.append(cmd)
            if "am get-current-user" in cmd:
                return _reply
            return ""

        monkeypatch.setattr(phone, "shell", _shell)
        ui._force_stop_xos_launcher(phone.serial, phone=phone)
        stopped = [c for c in cmds if f"am force-stop --user" in c and XOS_LAUNCHER_PACKAGE in c]
        if expect_stop:
            assert stopped == [f"am force-stop --user 11 {XOS_LAUNCHER_PACKAGE}"]
        else:
            assert stopped == [], f"must NOT force-stop XOS Launcher when current user reply={user_reply!r}"


def test_rt065_adb_close_system_dialogs_refuses_xos_force_stop_in_user0_999_or_unreadable(monkeypatch):
    for user_reply in ("", "0", "999"):
        phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
        focuses = [
            "mCurrentFocus=Window{123 u0 Application Error: com.transsion.XOSLauncher}",
            "mCurrentFocus=Window{456 u0 com.transsion.XOSLauncher/Launcher}",
        ]
        cmds: list[str] = []

        def _shell(cmd: str, timeout: int = 60, _reply: str = user_reply) -> str:
            cmds.append(cmd)
            if "am get-current-user" in cmd:
                return _reply
            return ""

        monkeypatch.setattr(phone, "focused_window", lambda _f=focuses: _f.pop(0) if _f else "")
        monkeypatch.setattr(phone, "shell", _shell)
        monkeypatch.setattr("robotapp.adb.time.sleep", lambda _s: None)

        phone.close_system_dialogs()
        assert not any("am force-stop" in c for c in cmds), f"must NOT force-stop XOS Launcher for reply={user_reply!r}"
        assert "input keyevent KEYCODE_BACK" in cmds


# ===========================================================================
# RT-066 (CRITICAL): Dead fail-safe in _upload_active, current_user default 0, journal protection
# ===========================================================================
def test_rt066_read_upload_notifications_reraises_fatal_adb_guards():
    for exc in (
        OutsideWindow("past 10:00"),
        LockHeld("busy"),
        NeedsHuman("captcha"),
        NonRecoverableStop("stop", scope="phone", kind="system_anr_limit"),
        AdbLinkLostError(["adb"], 1, "offline", dead_s=125.0),
    ):
        class _BoomPhone:
            def shell(self, _cmd: str, timeout: int = 15, _e=exc) -> str:
                raise _e

        with pytest.raises(type(exc)):
            upload_watch.read_upload_notifications(_BoomPhone(), "com.instagram.android", 11)


def test_rt066_upload_active_fails_closed_on_adb_error_and_empty_dump(monkeypatch):
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())

    # 1. Non-fatal AdbError or TimeoutExpired from dumpsys notification must fail closed (return True!).
    monkeypatch.setattr(phone, "shell", lambda *a, **kw: (_ for _ in ()).throw(AdbError(["dumpsys"], 1, "timeout")))
    assert health._upload_active(phone, "com.instagram.android", 11) is True
    monkeypatch.setattr(phone, "shell", lambda *a, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired("dumpsys", 15)))
    assert health._upload_active(phone, "com.instagram.android", 11) is True

    # 2. Empty dump on real AdbPhone must fail closed (return True!).
    monkeypatch.setattr(phone, "shell", lambda *a, **kw: "   \n")
    assert health._upload_active(phone, "com.instagram.android", 11) is True

    # 3. Fatal guard exception must propagate immediately.
    monkeypatch.setattr(phone, "shell", lambda *a, **kw: (_ for _ in ()).throw(OutsideWindow("past 10:00")))
    with pytest.raises(OutsideWindow):
        health._upload_active(phone, "com.instagram.android", 11)


def test_rt066_heal_robot_spaces_refuses_stop_user_when_active_user_unreadable(monkeypatch):
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    stopped_users: list[int] = []
    monkeypatch.setattr(phone, "shell", lambda cmd, timeout=60: "" if "get-current-user" in cmd else "NotificationRecord(0x1 pkg=android user=UserHandle{0})\n")
    monkeypatch.setattr(phone, "stop_user", lambda uid: stopped_users.append(uid) or "")
    monkeypatch.setattr(phone, "force_stop", lambda pkg, uid=0: "")

    snap = evaluate_health(meminfo_raw=LOW_MEMINFO, loadavg_raw=HEALTHY_LOADAVG, battery=HEALTHY_BATTERY, running_users=[0, 10, 11, 12])
    actions = heal_robot_spaces(phone, snap, target_user=11, in_run=False, sleep=lambda _s: None)
    assert stopped_users == [], "must refuse to stop_user ANY space when am get-current-user is unreadable"
    assert not any(a.startswith("stop_user:") for a in actions)


def test_rt066_heal_robot_spaces_checks_upload_active_and_protected_packages_before_stop_user():
    # Case A: User 10 has an active TikTok upload notification -> must NOT stop_user(10), CAN stop_user(12).
    phone = FakePhone(guard=fake_guard())
    phone.current = 0
    phone.expect(
        r"dumpsys notification",
        "NotificationRecord(0x1 pkg=com.zhiliaoapp.musically user=UserHandle{10})\n"
        "  android.title=String (Uploading video...)\n"
        "  android.progress=60\n"
        "  android.progressMax=100\n",
    )
    snap = evaluate_health(meminfo_raw=LOW_MEMINFO, loadavg_raw=HEALTHY_LOADAVG, battery=HEALTHY_BATTERY, running_users=[0, 10, 11, 12])
    actions = heal_robot_spaces(phone, snap, target_user=11, in_run=False, sleep=lambda _s: None)
    assert "stop_user:10" not in actions
    assert "stop_user:12" in actions

    # Case B: Unscoped protected_packages -> must refuse stop_user on all idle spaces (fail closed).
    phone2 = FakePhone(guard=fake_guard())
    phone2.current = 0
    actions2 = heal_robot_spaces(
        phone2,
        snap,
        target_user=11,
        protected_packages=("com.instagram.android",),
        in_run=False,
        sleep=lambda _s: None,
    )
    assert not any(a.startswith("stop_user:") for a in actions2)

    # Case C: Scoped protected_users=(10,) -> refuses stop_user(10), allows stop_user(12).
    phone3 = FakePhone(guard=fake_guard())
    phone3.current = 0
    actions3 = heal_robot_spaces(
        phone3,
        snap,
        target_user=11,
        protected_packages=("com.instagram.android",),
        protected_users=(10,),
        in_run=False,
        sleep=lambda _s: None,
    )
    assert "stop_user:10" not in actions3
    assert "stop_user:12" in actions3


def test_rt066_cli_preflight_and_cmd_health_protect_journal_active_and_unsure_uploads(monkeypatch, tmp_path: Path):
    settings = Settings(data_dir=tmp_path, health=HealthConfig(cooldown_attempts=1, cooldown_wait_s=0.0))
    j = Journal(settings.db_path)
    # Earlier sitting in User 10 left an unsure_after_post YouTube upload; User 12 has an active running post job.
    j.start_job("sit-prev", "sitting", brand="speed", payload={"user": 10, "posts": 1})
    j.mark("sit-prev", UNSURE, "up-yt", "youtube", {"reason": "timeout"})
    j.start_job("post-active", "post", payload={"user": 12, "platform": "instagram"})
    j.close()

    def _make_unhealthy_phone() -> FakePhone:
        p = FakePhone(guard=fake_guard())
        p.current = 0
        p.user_rows = [
            "Users:",
            "\tUserInfo{0:Owner:13} running",
            "\tUserInfo{10:Speed:10} running",
            "\tUserInfo{11:vtubers:10} running",
            "\tUserInfo{12:Timmy:10} running",
        ]
        p.expect(r"/proc/meminfo", LOW_MEMINFO)
        p.expect(r"/proc/loadavg", HEALTHY_LOADAVG)
        p.expect(r"/proc/uptime", HEALTHY_UPTIME)
        return p

    # 1. _run_preflight_health must NOT stop User 10 or User 12, and must NOT force-stop YouTube or Instagram in target user 11.
    p1 = _make_unhealthy_phone()
    res1 = cli._run_preflight_health(p1, settings, target_user=11, emit_fn=lambda _e: None, is_fake=True)
    assert res1.ok is False
    assert "stop_user:10" not in res1.healed_actions
    assert "stop_user:12" not in res1.healed_actions
    assert "force_stop:u11:com.google.android.youtube" not in res1.healed_actions
    assert "force_stop:u11:com.instagram.android" not in res1.healed_actions

    # 2. cmd_health --heal must also honor journal protection!
    p2 = _make_unhealthy_phone()
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (p2, None))
    rc = cli.cmd_health(SimpleNamespace(fake=True, json=False, user=11, heal=True, warmup=False, account=False), settings)
    assert rc == cli.EXIT_NEEDS
    joined = "\n".join(p2.commands)
    assert "am stop-user -f 10" not in joined
    assert "am stop-user -f 12" not in joined
    assert "am force-stop --user 11 com.google.android.youtube" not in joined
    assert "am force-stop --user 11 com.instagram.android" not in joined


# ===========================================================================
# RT-067 (HIGH): Fatal stop swallowing across flows & popup wrappers
# ===========================================================================
@pytest.mark.parametrize(
    "exc",
    [
        OutsideWindow("past window"),
        LockHeld("lock held"),
        NeedsHuman("captcha"),
        NonRecoverableStop("anr limit", scope="phone", kind="system_anr_limit"),
        AdbLinkLostError(["adb"], 1, "offline", dead_s=130.0),
    ],
)
def test_rt067_cli_close_popups_reraises_fatal_stops(exc):
    class _Phone:
        def close_system_dialogs(self):
            raise exc

    with pytest.raises(type(exc)):
        cli._close_popups(_Phone())


def test_rt067_cli_ensure_vpn_up_reraises_fatal_stops_from_tap_start(monkeypatch):
    phone = FakePhone(guard=fake_guard())
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    monkeypatch.setattr(cli, "vpn_state", lambda _p, _u: {"up": False, "always_on_app": "io.nekohasekai.sfa", "lockdown": True})
    monkeypatch.setattr(
        cli,
        "_tap_start_if_present",
        lambda *_a, **_kw: (_ for _ in ()).throw(NonRecoverableStop("anr limit", scope="phone", kind="system_anr_limit")),
    )
    with pytest.raises(NonRecoverableStop):
        cli._ensure_vpn_up(phone, FakeScreen(), 11, lambda _e: None, wait_s=0.05)


def test_rt067_ui_close_popups_adb_and_force_stop_xos_reraise_fatal_stops():
    class _BoomClosePhone:
        def close_system_dialogs(self):
            raise NonRecoverableStop("anr limit", scope="phone", kind="system_anr_limit")

    with pytest.raises(NonRecoverableStop):
        ui._close_popups_adb("0953925324001286", phone=_BoomClosePhone())

    class _BoomUserPhone:
        def read_current_user(self):
            raise OutsideWindow("past 10:00")

    with pytest.raises(OutsideWindow):
        ui._force_stop_xos_launcher("0953925324001286", phone=_BoomUserPhone())


@pytest.mark.parametrize(
    "exc",
    [
        OutsideWindow("past window"),
        LockHeld("busy"),
        NeedsHuman("captcha"),
        NonRecoverableStop("anr limit", scope="phone", kind="system_anr_limit"),
        AdbLinkLostError(["adb"], 1, "offline", dead_s=130.0),
    ],
)
def test_rt067_post_base_safe_elements_reraises_fatal_stops_without_reconnect(exc):
    reconnected = [False]

    class _BoomScreen:
        def elements(self):
            raise exc

    def _reconnect():
        reconnected[0] = True
        return FakeScreen()

    with pytest.raises(type(exc)):
        safe_elements(_BoomScreen(), reconnect=_reconnect)
    assert reconnected[0] is False


def test_rt067_sitting_hold_reraises_fatal_stops_from_phone_online(tmp_path: Path):
    sitting = sitting_module.Sitting.from_json(
        {
            "proto": 1,
            "job_id": "j-hold-fatal",
            "brand": "vtubers",
            "user": 11,
            "posts": [],
            "hold": {"release_file": str(tmp_path / "never.release"), "max_minutes": 5},
        }
    )
    now = [0.0]

    def _adv_sleep(s: float) -> None:
        now[0] += max(1.0, float(s))

    class _WindowClosedPhone:
        def online(self) -> bool:
            raise OutsideWindow("past 10:00 WIB")

    with pytest.raises(OutsideWindow):
        sitting_module.hold(
            sitting,
            lambda _e: None,
            clock=lambda: now[0],
            sleep=_adv_sleep,
            phone=_WindowClosedPhone(),
        )


def test_rt067_engage_detailed_reraises_fatal_stops_from_focused_window(monkeypatch):
    phone = FakePhone(guard=fake_guard())
    monkeypatch.setattr(engage.time, "sleep", lambda _s: None)
    monkeypatch.setattr(engage, "build_mode", lambda: True)
    monkeypatch.setattr(phone, "focused_window", lambda: (_ for _ in ()).throw(OutsideWindow("past 10:00")))
    hg = InRunHealthGuard(phone, target_user=11, sleep=lambda _s: None)
    phone.health_guard = hg  # type: ignore[attr-defined]

    with pytest.raises(OutsideWindow):
        engage.engage_detailed(
            phone,
            minutes=(0.001, 0.001),
            screen_probe=lambda: (12345, "some app isn't responding", "", True),
        )


@pytest.mark.parametrize(
    "exc",
    [
        OutsideWindow("past 05:00"),
        LockHeld("lock held"),
        AdbLinkLostError(["adb"], 1, "offline", dead_s=130.0),
    ],
)
def test_rt067_warmup_tiktok_and_instagram_reraise_window_lock_and_link_lost(exc):
    for platform, worker_cls in (("tiktok", TikTokWarmup), ("instagram", InstagramWarmup)):
        phone = FakePhone(guard=fake_warmup_guard())
        spec = WarmupSpec.from_json(
            {
                "proto": 1,
                "job_id": f"wm-{platform}-fatal",
                "brand": "vtubers",
                "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
                "user": 11,
                "proxy_id": "p1",
                "profile_id": "prof1",
                "platform": platform,
                "day_index": 1,
                "targets": {"watch_time_s": 60},
            }
        )
        driver = WarmupSessionDriver(spec, phone, FakeScreen(), lambda _e: None, sleep=lambda _s: None)
        worker = worker_cls(driver)
        worker.poster._open = lambda _e=exc: (_ for _ in ()).throw(_e)  # type: ignore[method-assign]
        with pytest.raises(type(exc)):
            worker.run()


# ===========================================================================
# RT-068 (HIGH): InRunHealthGuard.check_periodic double-dismisses system ANR
# ===========================================================================
def test_rt068_check_periodic_dismisses_system_anr_only_once_no_rogue_back():
    phone = FakePhone(guard=fake_guard())
    phone.current = 11
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:13} running",
        "\tUserInfo{10:Speed:10} running",
        "\tUserInfo{11:vtubers:10} running",
    ]
    phone.focus = "mCurrentFocus=Window{cafe u0 android}"
    phone.expect(r"/proc/meminfo", LOW_MEMINFO)
    phone.expect(r"/proc/loadavg", HEALTHY_LOADAVG)

    now_t = [0.0]
    cfg = HealthConfig(in_run_check_interval_s=30.0, in_run_unhealthy_limit=3, max_system_anrs_per_run=3)
    hg = InRunHealthGuard(phone, target_user=11, config=cfg, clock=lambda: now_t[0], sleep=lambda _s: None)

    now_t[0] = 30.0
    hg.check_periodic()

    # KEYCODE_BACK must be sent ONCE (not twice — no rogue second Back into the app!).
    assert phone.commands.count("input keyevent KEYCODE_BACK") == 1
    assert sum(1 for a in hg.healed_actions if a.startswith("dismiss_system_anr:")) == 1
    assert "stop_user:10" in hg.healed_actions

    # Direct check: heal_robot_spaces(..., dismiss_anr=False) skips ANR dismissal.
    phone2 = FakePhone(guard=fake_guard())
    phone2.current = 11
    snap = evaluate_health(
        meminfo_raw=LOW_MEMINFO,
        loadavg_raw=HEALTHY_LOADAVG,
        battery=HEALTHY_BATTERY,
        focused_window="mCurrentFocus=Window{cafe u0 android}",
        running_users=[0, 10, 11],
    )
    actions = heal_robot_spaces(phone2, snap, target_user=11, in_run=True, dismiss_anr=False, sleep=lambda _s: None)
    assert "input keyevent KEYCODE_BACK" not in phone2.commands
    assert not any(a.startswith("dismiss_system_anr:") for a in actions)


# ===========================================================================
# RT-069 (HIGH): Mid-post_stay abort drops POSTED/UNSURE, cmd_post exit code, leaks, doctor env
# ===========================================================================
@pytest.mark.parametrize("outcome", [POSTED, UNSURE])
def test_rt069_sitting_post_stay_fatal_abort_emits_posted_event_and_updates_journal(monkeypatch, tmp_path: Path, outcome):
    phone = FakePhone(guard=fake_guard())
    phone.current = 11
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"video")
    sitting = sitting_module.Sitting.from_json(
        {
            "proto": 1,
            "job_id": f"sit-poststay-{outcome}",
            "brand": "vtubers",
            "user": 11,
            "post_stay_minutes": [1.0, 2.0],
            "posts": [{"upload_id": "up-1", "platform": "youtube", "video": str(clip)}],
        }
    )

    class _OkPoster:
        def __init__(self, *a, **kw):
            self.screen = FakeScreen()

        def post(self, spec, dry_run=False):
            return PostResult(
                spec.upload_id,
                spec.platform,
                outcome,
                url="https://youtube.com/shorts/abc123" if outcome == POSTED else None,
            )

    monkeypatch.setattr(sitting_module, "YouTubePoster", _OkPoster)
    monkeypatch.setattr(sitting_module, "push_video", lambda *a, **kw: "/sdcard/Movies/c.mp4")
    monkeypatch.setattr(sitting_module, "find_media_uri", lambda *a, **kw: "content://media/external/video/media/1")
    monkeypatch.setattr(sitting_module, "prune_robot_videos", lambda *a, **kw: None)
    monkeypatch.setattr(sitting_module, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_module, "bounded_sandwich_minutes", lambda *_a, **_kw: (1.0, 2.0))
    monkeypatch.setattr(sitting_module, "wake_screen_stealth", lambda *_a, **_kw: None)
    monkeypatch.setattr(sitting_module, "bring_app_to_front", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        sitting_module,
        "engage",
        lambda *_a, **_kw: (_ for _ in ()).throw(NonRecoverableStop("phone unhealthy", scope="phone", kind="phone_unhealthy")),
    )

    emitted: list[dict] = []
    with pytest.raises(NonRecoverableStop):
        sitting_module.run(sitting, phone, FakeScreen(), journal, None, emitted.append, dry_run=False, incidents_dir=tmp_path / "inc")

    done_events = [e for e in emitted if e.get("t") == "done" and e.get("post") == "up-1"]
    assert len(done_events) == 1, "ClipMaker MUST receive POSTED/UNSURE even when post_stay aborts fatally!"
    assert done_events[0]["outcome"] == outcome
    job_row = journal.job(sitting.job_id)
    assert job_row is not None and job_row["state"] == "needs_human"
    assert not any("am force-stop --user 11 com.google.android.youtube" in c for c in phone.commands)
    journal.close()


def test_rt069_cmd_post_handles_needs_human_from_enter_space_with_exit_needs(monkeypatch, tmp_path: Path):
    emitted: list[dict] = []
    cleaned = [False]
    phone = FakePhone(guard=fake_guard())
    clip = tmp_path / "v.mp4"
    clip.write_bytes(b"video")
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda phone, settings, **kw: FakeScreen())
    monkeypatch.setattr(cli, "emit", emitted.append)
    monkeypatch.setattr(
        cli,
        "enter_space",
        lambda _p, _u: (_ for _ in ()).throw(NonRecoverableStop("anr limit", scope="phone", kind="system_anr_limit")),
    )
    monkeypatch.setattr(cli, "_cleanup_space", lambda *_a, **_kw: cleaned.__setitem__(0, True))
    settings = Settings(data_dir=tmp_path)
    args = SimpleNamespace(
        platform="youtube",
        user=11,
        video=clip,
        caption="hi",
        caption_file="",
        hashtags="",
        length=10.0,
        sound=None,
        sound_required=False,
        package="",
        upload_id="u1",
        expected_ip="",
        leakcheck=False,
        dry_run=True,
        job="post-anr-enter",
        fake=True,
    )

    rc = cli.cmd_post(args, settings)
    assert rc == cli.EXIT_NEEDS
    assert cleaned[0] is True
    assert any(e.get("t") == "needs" and e.get("stop_kind") == "system_anr_limit" for e in emitted)
    j = Journal(settings.db_path)
    assert j.job("post-anr-enter")["state"] == "needs_human"
    j.close()


def test_rt069_preflight_failure_closes_screen_phone_and_journal_in_login_account_post(monkeypatch, tmp_path: Path):
    def _bad_phone(guard):
        p = FakePhone(guard=guard)
        p.expect(r"/proc/meminfo", LOW_MEMINFO)
        p.expect(r"/proc/loadavg", HEALTHY_LOADAVG)
        p.closed = False  # type: ignore[attr-defined]
        p.close = lambda: setattr(p, "closed", True)  # type: ignore[attr-defined]
        return p

    def _track_screen():
        sc = FakeScreen()
        sc.closed = False  # type: ignore[attr-defined]
        sc.close = lambda: setattr(sc, "closed", True)  # type: ignore[attr-defined]
        return sc

    settings = Settings(data_dir=tmp_path, health=HealthConfig(cooldown_attempts=0, cooldown_wait_s=0.0))
    monkeypatch.setattr(cli, "emit", lambda _e: None)

    # 1. cmd_post
    p_post, s_post = _bad_phone(fake_guard()), _track_screen()
    monkeypatch.setattr(cli, "build", lambda *a, **kw: (p_post, None))
    monkeypatch.setattr(cli, "screen_for", lambda *a, **kw: s_post)
    clip = tmp_path / "v.mp4"
    clip.write_bytes(b"video")
    post_args = SimpleNamespace(
        platform="youtube", user=11, video=clip, caption="hi", caption_file="", hashtags="",
        length=10.0, sound=None, sound_required=False, package="", upload_id="u1",
        expected_ip="", leakcheck=False, dry_run=True, job="post-leak", fake=True,
    )
    assert cli.cmd_post(post_args, settings) == cli.EXIT_NEEDS
    assert p_post.closed is True
    assert s_post.closed is True

    # 2. cmd_login
    p_login, s_login = _bad_phone(fake_guard()), _track_screen()
    monkeypatch.setattr(cli, "build", lambda *a, **kw: (p_login, None))
    monkeypatch.setattr(cli, "screen_for", lambda *a, **kw: s_login)
    monkeypatch.setattr(cli.Chameleon, "login_identity", lambda self, pid, plat: ("vt@example.com", "acct-1"))
    login_args = SimpleNamespace(
        platform="tiktok", user=11, profile_id="prof-1", email="vt@example.com", package="",
        code="", code_file="", job="login-leak", keep_space=False, force=False, fake=True,
    )
    assert cli.cmd_login(login_args, settings) == cli.EXIT_NEEDS
    assert p_login.closed is True
    assert s_login.closed is True

    # 3. cmd_account
    p_acct = _bad_phone(fake_account_guard())
    monkeypatch.setattr(cli, "build", lambda *a, **kw: (p_acct, None))
    acct_args = SimpleNamespace(
        account_action="logout", app="youtube", user=11, email="vt@example.com",
        profile_id="", dry_run=True, job="acct-leak", fake=True,
    )
    assert cli.cmd_account(acct_args, settings) == cli.EXIT_NEEDS
    assert p_acct.closed is True


def test_rt069_doctor_check_respects_health_env_overrides_and_cmd_doctor_settings(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ROBOTAPP_HEALTH_MAX_LOADAVG_1M", "10.0")
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"/proc/meminfo", HEALTHY_MEMINFO)
    phone.expect(r"/proc/loadavg", "15.00 12.00 10.00 1/800 100\n")
    phone.expect(r"/proc/uptime", HEALTHY_UPTIME)

    rep = doctor.check(phone, moment=datetime(2026, 11, 18, 9, 0, tzinfo=WIB))
    assert rep.ok is False
    assert rep.health["thresholds"]["max_loadavg_1m"] == 10.0
    assert any("loadavg 1m high" in p for p in rep.problems)

    # cmd_doctor must pass settings.health into doctor.check.
    monkeypatch.delenv("ROBOTAPP_HEALTH_MAX_LOADAVG_1M", raising=False)
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (phone, None))
    monkeypatch.setattr(cli, "emit", lambda _e: None)
    seen_cfg: list[HealthConfig | None] = []
    orig_check = doctor.check

    def _spy_check(p, apps=None, moment=None, *, mode="post", health_config=None):
        seen_cfg.append(health_config)
        return orig_check(p, apps, moment=datetime(2026, 11, 18, 9, 0, tzinfo=WIB), mode=mode, health_config=health_config)

    monkeypatch.setattr(doctor, "check", _spy_check)
    custom_cfg = HealthConfig(max_loadavg_1m=12.0)
    settings = Settings(data_dir=tmp_path, health=custom_cfg)
    rc = cli.cmd_doctor(SimpleNamespace(owner=False, warmup=False, json=True, fake=True), settings)
    assert rc == cli.EXIT_ERROR
    assert seen_cfg == [custom_cfg]

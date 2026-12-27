"""Offline unit and integration tests for the phone health guard (preflight + in-run + ANR safety)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli, doctor, engage, health, popups, sitting as sitting_module, ui
from robotapp.adb import AdbPhone, Battery
from robotapp.config import Settings
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_account_guard, fake_guard, fake_warmup_guard
from robotapp.health import (
    HealthConfig,
    InRunHealthGuard,
    attach_in_run_health_guard,
    evaluate_health,
    heal_robot_spaces,
    is_system_anr_focus,
    parse_android_user_id,
    parse_dumpsys_activity_anr,
    parse_loadavg,
    parse_meminfo,
    parse_top_cpu,
    parse_top_cpu_busy_pct,
    parse_uptime,
    preflight_health_check,
    read_health_snapshot,
)
from robotapp.journal import Journal
from robotapp.post.base import PostResult
from robotapp.ui import Element, U2Screen
from robotapp.vision_screen import _normalize_ocr_text
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec


# Realistic Infinix X6815D Android 13 healthy baseline outputs.
HEALTHY_MEMINFO = """\
MemTotal:        7938048 kB
MemFree:          612352 kB
MemAvailable:    3891200 kB
SwapTotal:       3145724 kB
SwapFree:        2621440 kB
"""
HEALTHY_LOADAVG = "1.85 1.42 1.18 2/1120 14820\n"
HEALTHY_UPTIME = "43200.50 310200.12\n"  # 12 hours
HEALTHY_TOP = """\
Tasks: 412 total,   1 running, 411 sleeping,   0 stopped,   0 zombie
Mem:  7752M total,  5400M used,  2352M free,    48M buffers
Swap: 3072M total,   512M used,  2560M free,  1600M cached
\x1b[7m  PID USER         PR  NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\x1b[0m
 1423 system       18  -2  18G 312M 190M S  18.2   4.0  15:12.34 system_server
 5102 u11_a201     20   0  15G 220M 110M S  12.4   2.8   1:02.11 com.google.android.youtube
 8840 shell        20   0  10M 3.2M 2.1M R   6.0   0.0   0:00.05 top -b -n 1
"""
HEALTHY_DUMPSYS_ANR = """\
    notResponding=false notRespondingReport=null
    mNotResponding=false
"""

# Exact 2026-12-16 yt_fx_26 failure snapshot: User 0 bloatware OOM, 1.9 GB swap, load 34, system_server 112% CPU, 2.8d uptime.
YT_FX_26_MEMINFO = """\
MemTotal:        7938048 kB
MemFree:           77824 kB
MemAvailable:    2631680 kB
SwapTotal:       3145724 kB
SwapFree:        1200128 kB
"""
YT_FX_26_LOADAVG = "34.12 28.45 21.03 5/1842 29104\n"
YT_FX_26_UPTIME = "241920.54 1894321.10\n"  # 2.80 days (67.2 hours)
YT_FX_26_TOP = """\
Tasks: 622 total,   6 running, 616 sleeping,   0 stopped,   0 zombie
\x1b[7m  PID USER         PR  NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\x1b[0m
 1423 system       18  -2  18G 412M 190M R 112.0   5.3  95:12.34 system_server
 9101 u0_a241      20   0  14G 380M 120M R  48.5   4.9  22:01.00 com.hoffnung
 9214 u0_a199      20   0  13G 290M  95M S  29.3   3.7  11:44.20 com.lenovo.anyshare.gps
 9320 u0_a215      20   0  12G 210M  80M S  19.1   2.7   8:10.05 com.ezscreen.translator
 9450 u11_a201     20   0  15G 240M 110M S  15.0   3.1   2:14.00 com.google.android.youtube
 9901 shell        20   0  10M 3.2M 2.1M R   8.0   0.0   0:00.03 top -b -n 1
"""
YT_FX_26_DUMPSYS_ANR = """\
  *APP* UID 1000 ProcessRecord{abc 1423:system/1000}
    notResponding=true notRespondingReport=ActivityManager$ProcessErrorStateInfo{system}
"""


def _configure_fake_phone(
    phone: FakePhone,
    *,
    meminfo: str = HEALTHY_MEMINFO,
    loadavg: str = HEALTHY_LOADAVG,
    uptime: str = HEALTHY_UPTIME,
    top: str = HEALTHY_TOP,
    dumpsys_anr: str = HEALTHY_DUMPSYS_ANR,
    focus: str = "mCurrentFocus=Window{abc u11 com.google.android.youtube/com.google.android.youtube.HomeActivity}",
    temp_tenths: int = 385,
    battery_level: int = 85,
) -> FakePhone:
    phone.battery_temp = temp_tenths
    phone.battery_level = battery_level
    phone.focus = focus
    phone.responses.clear()
    phone.expect(r"/proc/meminfo", meminfo)
    phone.expect(r"/proc/loadavg", loadavg)
    phone.expect(r"/proc/uptime", uptime)
    phone.expect(r"dumpsys activity", dumpsys_anr)
    phone.expect(r"top -b", top)
    return phone


# ---------------------------------------------------------------------------
# 1. Pure parser tests (Toybox Android 13 outputs)
# ---------------------------------------------------------------------------
def test_parsers_handle_infinix_android13_toybox_formats():
    mem = parse_meminfo(YT_FX_26_MEMINFO)
    assert mem["mem_total_mb"] == pytest.approx(7752.0, abs=0.2)
    assert mem["mem_free_mb"] == pytest.approx(76.0, abs=0.2)
    assert mem["mem_available_mb"] == pytest.approx(2570.0, abs=0.2)
    assert mem["swap_used_mb"] == pytest.approx(1900.0, abs=0.5)

    assert parse_loadavg(YT_FX_26_LOADAVG) == (34.12, 28.45, 21.03)
    up_s, up_h, up_d = parse_uptime(YT_FX_26_UPTIME)
    assert up_s == pytest.approx(241920.54)
    assert up_h == pytest.approx(67.2, abs=0.05)
    assert up_d == pytest.approx(2.8, abs=0.02)

    # Human uptime fallback
    _, up_h2, up_d2 = parse_uptime(" 19:00:01 up 2 days, 19:12,  0 users,  load average: 1.2, 1.1, 1.0")
    assert up_h2 == pytest.approx(67.2, abs=0.05)
    assert up_d2 == pytest.approx(2.8, abs=0.02)

    # Android user id mapping
    assert parse_android_user_id("u0_a241") == 0
    assert parse_android_user_id("u10_a112") == 10
    assert parse_android_user_id("u11_a201") == 11
    assert parse_android_user_id("u999_a50") == 999
    assert parse_android_user_id("system") == 0
    assert parse_android_user_id("root") == 0
    assert parse_android_user_id("1010215") == 10

    # Toybox glued `S[%CPU]` header + ANSI escape codes + probe self-exclusion
    procs, sys_cpu = parse_top_cpu(YT_FX_26_TOP, limit=5)
    assert sys_cpu == pytest.approx(112.0)
    assert [p.name for p in procs] == [
        "system_server",
        "com.hoffnung",
        "com.lenovo.anyshare.gps",
        "com.ezscreen.translator",
        "com.google.android.youtube",
    ]
    assert [p.android_user_id for p in procs] == [0, 0, 0, 0, 11]
    assert all(p.name != "top" for p in procs)

    # Fallback `ps -A -o USER,PID,PCPU,RSS,ARGS` parsing
    ps_raw = (
        "USER           PID  %CPU   RSS ARGS\n"
        "u0_a241       9101  42.5 307200 com.hoffnung\n"
        "system        1423  88.0 409600 system_server\n"
    )
    ps_procs, ps_sys = parse_top_cpu(ps_raw, limit=5)
    assert ps_sys == pytest.approx(88.0)
    assert ps_procs[0].name == "system_server" and ps_procs[0].res_mb == pytest.approx(400.0)
    assert ps_procs[1].name == "com.hoffnung" and ps_procs[1].android_user_id == 0


def test_system_anr_focus_and_dumpsys_activity_precision():
    # True positives
    assert is_system_anr_focus("mCurrentFocus=Window{a1b2c3d u0 android}") is True
    assert is_system_anr_focus("mCurrentFocus=Window{a1b2c3d u0 Application Not Responding: system}") is True
    assert is_system_anr_focus("mCurrentFocus=Window{a1b2c3d u0 Application Not Responding: com.android.systemui}") is True
    assert is_system_anr_focus("mFocusedWindow=Window{f00 u0 Process system isn't responding}") is True

    # True negatives (normal apps must NEVER false-match "u0 android")
    assert is_system_anr_focus("mCurrentFocus=Window{a1b2 u11 com.instagram.android/com.instagram.mainactivity.InstagramMainActivity}") is False
    assert is_system_anr_focus("mCurrentFocus=Window{a1b2 u0 com.android.launcher3/com.android.launcher3.Launcher}") is False
    assert is_system_anr_focus("mCurrentFocus=Window{a1b2 u0 android.process.media/MediaActivity}") is False
    assert is_system_anr_focus("") is False

    # Dumpsys activity: healthy `notResponding=false` / `null` ignored; active `true` caught
    assert parse_dumpsys_activity_anr(HEALTHY_DUMPSYS_ANR) == []
    hits = parse_dumpsys_activity_anr(YT_FX_26_DUMPSYS_ANR)
    assert len(hits) == 1
    assert "notResponding=true" in hits[0]


# ---------------------------------------------------------------------------
# 2. Single config place + env loading + report thresholds
# ---------------------------------------------------------------------------
def test_health_config_single_source_and_never_allows_user0_or_999(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ROBOTAPP_HEALTH_MIN_MEM_AVAILABLE_MB", "1800")
    monkeypatch.setenv("ROBOTAPP_HEALTH_MAX_SYSTEM_ANRS", "4")
    monkeypatch.setenv("ROBOTAPP_HEALTH_ROBOT_USERS", "0,10,11,999,12")

    settings = Settings.load(tmp_path / "missing.env")
    assert settings.health.min_mem_available_mb == 1800.0
    assert settings.health.max_system_anrs_per_run == 4
    assert settings.health.allowed_robot_users() == (10, 11, 12)
    assert 0 not in settings.health.allowed_robot_users()
    assert 999 not in settings.health.allowed_robot_users()
    desc = settings.describe()
    assert desc["health"]["min_mem_available_mb"] == 1800.0
    assert desc["health"]["max_system_anrs_per_run"] == 4


# ---------------------------------------------------------------------------
# 3. Preflight policy: 2026-12-16 yt_fx_26 incident, cool-down, robot-only heal, reboot hint
# ---------------------------------------------------------------------------
def test_preflight_catches_yt_fx_26_never_touches_user0_or_999_or_reboots():
    phone = FakePhone(guard=fake_guard())
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:13} running",
        "\tUserInfo{10:Speed:10} running",
        "\tUserInfo{11:vtubers:10} running",
        "\tUserInfo{12:Timmy:10} running",
        "\tUserInfo{999:Ruang Ganda:410} running",
    ]
    phone.current = 0
    _configure_fake_phone(
        phone,
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
        dumpsys_anr=YT_FX_26_DUMPSYS_ANR,
        focus="mCurrentFocus=Window{deadbeef u0 android}",
        temp_tenths=412,
    )
    sleeps: list[float] = []
    events: list[dict] = []
    cfg = HealthConfig(cooldown_attempts=2, cooldown_wait_s=15.0)

    res = preflight_health_check(
        phone,
        target_user=11,
        config=cfg,
        emit=events.append,
        sleep=sleeps.append,
    )

    assert res.ok is False
    assert res.attempts == 3  # 1 initial + 2 cool-downs
    assert sleeps.count(15.0) == 2
    assert res.reboot_suggested is True
    assert "2.8d" in res.reboot_note and "never reboots" in res.reboot_note
    assert "needs owner:" in res.needs_owner
    assert "u0 system_server" in res.needs_owner
    assert "u0 com.hoffnung" in res.needs_owner
    assert "u0 com.lenovo.anyshare.gps" in res.needs_owner
    assert res.thresholds["max_swap_used_mb"] == cfg.max_swap_used_mb
    assert res.thresholds["max_loadavg_1m"] == cfg.max_loadavg_1m

    # Allowed self-heal: idle robot spaces 10 and 12 stopped, target space 11 apps force-stopped.
    assert "stop_user:10" in res.healed_actions
    assert "stop_user:12" in res.healed_actions
    assert any(a.startswith("force_stop:u11:") for a in res.healed_actions)
    assert "dismiss_system_anr:back" in res.healed_actions

    # Hard safety boundaries: NEVER touch User 0, NEVER touch User 999, NEVER stop SFA VPN, NEVER reboot or uninstall.
    joined_cmds = "\n".join(phone.commands)
    assert "am force-stop --user 0" not in joined_cmds
    assert "am stop-user -f 0" not in joined_cmds
    assert "am stop-user -f 999" not in joined_cmds
    assert "am force-stop --user 999" not in joined_cmds
    assert "io.nekohasekai.sfa" not in joined_cmds
    assert "reboot" not in joined_cmds.lower()
    assert "pm uninstall" not in joined_cmds
    assert "pm clear" not in joined_cmds

    report_text = res.format_report()
    assert "UNHEALTHY" in report_text
    assert "needs owner:" in report_text
    assert "thresholds" in report_text
    assert "reboot" in report_text
    assert any(e["t"] == "health_preflight" and e["ok"] is False for e in events)
    assert sum(1 for e in events if e.get("name") == "health_cooldown") == 2


def test_preflight_recovers_after_stopping_idle_robot_spaces_and_no_reboot_when_healthy():
    phone = FakePhone(guard=fake_guard())
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:13} running",
        "\tUserInfo{10:Speed:10} running",
        "\tUserInfo{11:vtubers:10} ",
        "\tUserInfo{12:Timmy:10} running",
    ]
    phone.current = 0
    _configure_fake_phone(
        phone,
        meminfo="MemTotal: 7938048 kB\nMemFree: 90000 kB\nMemAvailable: 1024000 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n",
        loadavg=HEALTHY_LOADAVG,
        uptime="302400.0 100000.0\n",  # 3.5 days (> 2 days!)
        top=HEALTHY_TOP,
        dumpsys_anr=HEALTHY_DUMPSYS_ANR,
    )
    orig_stop = phone.stop_user

    def _stop_and_free_ram(uid: int) -> str:
        out = orig_stop(uid)
        # Stopping idle robot spaces frees RAM back to healthy levels.
        _configure_fake_phone(
            phone,
            meminfo=HEALTHY_MEMINFO,
            loadavg=HEALTHY_LOADAVG,
            uptime="302400.0 100000.0\n",
            top=HEALTHY_TOP,
            dumpsys_anr=HEALTHY_DUMPSYS_ANR,
        )
        return out

    phone.stop_user = _stop_and_free_ram  # type: ignore[method-assign]
    sleeps: list[float] = []
    res = preflight_health_check(phone, target_user=11, sleep=sleeps.append)
    assert res.ok is True
    assert res.attempts == 2
    assert "stop_user:10" in res.healed_actions
    assert "stop_user:12" in res.healed_actions
    assert res.needs_owner == ""
    # Uptime is 3.5 days, but health recovered to OK -> reboot must NOT be suggested.
    assert res.reboot_suggested is False
    assert res.reboot_note == ""


def test_heal_robot_spaces_protects_active_uploads_and_unsure_packages():
    phone = FakePhone(guard=fake_guard())
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:13} running",
        "\tUserInfo{11:vtubers:10} running",
    ]
    phone.current = 11
    # Simulate an active Instagram upload notification in User 11.
    phone.expect(
        r"dumpsys notification",
        "NotificationRecord(0x1 pkg=com.instagram.android user=UserHandle{11})\n"
        "  android.title=String (Posting to Reels...)\n"
        "  android.progress=45\n"
        "  android.progressMax=100\n",
    )
    snap = evaluate_health(meminfo_raw=YT_FX_26_MEMINFO, loadavg_raw=YT_FX_26_LOADAVG, running_users=[0, 11])
    actions = heal_robot_spaces(
        phone,
        snap,
        target_user=11,
        protected_packages=("com.zhiliaoapp.musically",),
        in_run=False,
        sleep=lambda _s: None,
    )
    # Neither protected TikTok nor actively-uploading Instagram nor SFA VPN may be force-stopped.
    assert "force_stop:u11:com.zhiliaoapp.musically" not in actions
    assert "force_stop:u11:com.instagram.android" not in actions
    assert "force_stop:u11:io.nekohasekai.sfa" not in actions
    # Safe non-protected apps (Chrome, YouTube) CAN be stopped in robot space 11.
    assert "force_stop:u11:com.android.chrome" in actions
    assert not any("user 0" in c for c in phone.commands)


# ---------------------------------------------------------------------------
# 4. System ANR popup handling: ALWAYS Wait (never Close app), count, abort past limit
# ---------------------------------------------------------------------------
def test_system_anr_popup_never_taps_close_app_and_aborts_at_limit():
    phone = FakePhone(guard=fake_guard())
    events: list[dict] = []
    cfg = HealthConfig(max_system_anrs_per_run=3)
    guard = InRunHealthGuard(phone, target_user=11, config=cfg, emit=events.append, sleep=lambda _s: None)

    # Case A: Normal "Process system isn't responding" with both Close app and Wait -> taps Wait.
    seen_normal = [
        Element("Process system isn't responding", "", "android:id/alertTitle", (96, 1112, 984, 1195), False, True),
        Element("Close app", "", "android:id/aerr_close", (48, 1240, 1032, 1384), True, True),
        Element("Wait", "", "android:id/aerr_wait", (48, 1384, 1032, 1528), True, True),
    ]
    screen = FakeScreen(seen_normal)
    screen.phone = phone  # type: ignore[attr-defined]
    guard.attach_screen(screen)

    assert popups.auto_dismiss_system_popup(screen, seen_normal, sleep=lambda _s: None, phone=phone) == "android_anr: wait"
    assert "input tap 540 1456" in phone.commands  # Wait bounds center
    assert "input tap 540 1312" not in phone.commands  # NEVER Close app!
    assert guard.system_anr_count == 1

    # Case B: System UI ANR where "Wait" text is missing/corrupted and ONLY "Close app" text is visible -> MUST press Back, NEVER Close app!
    seen_no_wait = [
        Element("System UI isn't responding", "", "android:id/alertTitle", (96, 1112, 984, 1195), False, True),
        Element("Close app", "", "android:id/aerr_close", (48, 1240, 1032, 1384), True, True),
    ]
    screen_no_wait = FakeScreen(seen_no_wait)
    guard.attach_screen(screen_no_wait)
    assert popups.auto_dismiss_system_popup(screen_no_wait, seen_no_wait, sleep=lambda _s: None, phone=phone) == "android_anr: back"
    assert screen_no_wait.taps == ["back"]
    assert "Close app" not in screen_no_wait.taps
    assert guard.system_anr_count == 2

    # Case C: Wait matched by resource_id `android:id/aerr_wait` even if text is blank, and 3rd system ANR aborts cleanly!
    seen_rid_wait = [
        Element("Process system isn't responding", "", "android:id/alertTitle", (96, 1112, 984, 1195), False, True),
        Element("Close app", "", "android:id/aerr_close", (48, 1240, 1032, 1384), True, True),
        Element("", "", "android:id/aerr_wait", (48, 1384, 1032, 1528), True, True),
    ]
    phone.commands.clear()
    screen_rid = FakeScreen(seen_rid_wait)
    guard.attach_screen(screen_rid)
    with pytest.raises(NonRecoverableStop) as exc_info:
        popups.auto_dismiss_system_popup(screen_rid, seen_rid_wait, sleep=lambda _s: None, phone=phone)
    assert exc_info.value.scope == "phone"
    assert exc_info.value.kind == "system_anr_limit"
    assert "input tap 540 1456" in phone.commands  # Still tapped Wait before aborting!
    assert guard.system_anr_count == 3
    assert sum(1 for e in events if e.get("name") == "system_anr") == 3


def test_vision_ocr_normalization_handles_glued_system_anr_text():
    assert _normalize_ocr_text("Processsystemisn'tresponding") == "Process system isn't responding"
    assert _normalize_ocr_text("SystemUIisn'tresponding") == "System UI isn't responding"


def test_u2screen_elements_propagates_system_anr_abort_after_tapping_wait(monkeypatch):
    phone = FakePhone(guard=fake_guard())
    anr_xml = (
        "<hierarchy>"
        '<node text="Process system isn\'t responding" content-desc="" resource-id="android:id/alertTitle" bounds="[96,1112][984,1195]" enabled="true" clickable="false" />'
        '<node text="Close app" content-desc="" resource-id="android:id/aerr_close" bounds="[48,1240][1032,1384]" enabled="true" clickable="true" />'
        '<node text="Wait" content-desc="" resource-id="android:id/aerr_wait" bounds="[48,1384][1032,1528]" enabled="true" clickable="true" />'
        "</hierarchy>"
    )

    class _LoopingAnrDevice:
        def dump_hierarchy(self):
            return anr_xml

    monkeypatch.setattr(popups.time, "sleep", lambda _s: None)
    screen = U2Screen(_LoopingAnrDevice(), guard=fake_guard(), serial="0953925324001286", phone=phone)
    cfg = HealthConfig(max_system_anrs_per_run=2)
    with attach_in_run_health_guard(phone, screen, target_user=11, config=cfg, sleep=lambda _s: None) as hg:
        with pytest.raises(NonRecoverableStop) as exc_info:
            screen.elements()
        assert exc_info.value.kind == "system_anr_limit"
        assert hg.system_anr_count == 2
        assert phone.commands.count("input tap 540 1456") == 2


# ---------------------------------------------------------------------------
# 5. In-run light periodic check: rate-limited, no double-count, streak abort
# ---------------------------------------------------------------------------
def test_in_run_periodic_check_rate_limit_anr_focus_and_unhealthy_streak():
    now_t = [0.0]
    phone = FakePhone(guard=fake_guard())
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:13} running",
        "\tUserInfo{10:Speed:10} running",
        "\tUserInfo{11:vtubers:10} running",
    ]
    phone.current = 11
    _configure_fake_phone(phone, meminfo=HEALTHY_MEMINFO, loadavg=HEALTHY_LOADAVG)

    events: list[dict] = []
    cfg = HealthConfig(
        in_run_check_interval_s=30.0,
        in_run_unhealthy_limit=3,
        max_system_anrs_per_run=3,
        in_run_min_mem_available_mb=1024.0,
    )
    hg = InRunHealthGuard(
        phone,
        target_user=11,
        config=cfg,
        emit=events.append,
        clock=lambda: now_t[0],
        sleep=lambda _s: None,
    )

    # Before 30s interval: no-op.
    now_t[0] = 10.0
    assert hg.check_periodic() is None
    assert hg.periodic_checks == 0

    # At 30s: healthy check passes.
    now_t[0] = 30.0
    snap1 = hg.check_periodic()
    assert snap1 is not None and snap1.healthy is True
    assert hg.consecutive_unhealthy == 0

    # At 60s: `u0 android` focus ANR detected -> dismissed safely without double-counting!
    now_t[0] = 60.0
    phone.focus = "mCurrentFocus=Window{cafe u0 android}"
    hg.check_periodic()
    assert hg.system_anr_count == 1
    assert "input keyevent KEYCODE_BACK" in phone.commands
    phone.focus = "mCurrentFocus=Window{123 u11 com.google.android.youtube/Home}"

    # Transient low RAM spike (streak 1), then healthy resets streak to 0.
    now_t[0] = 90.0
    _configure_fake_phone(
        phone,
        meminfo="MemTotal: 7938048 kB\nMemFree: 50000 kB\nMemAvailable: 700000 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n",
        loadavg=HEALTHY_LOADAVG,
    )
    hg.check_periodic()
    assert hg.consecutive_unhealthy == 1
    # In-run heal stops idle robot user 10, NEVER stops target user 11 or User 0!
    assert "stop_user:10" in hg.healed_actions
    assert not any("am force-stop --user 11" in c for c in phone.commands)
    assert not any("am force-stop --user 0" in c for c in phone.commands)

    now_t[0] = 120.0
    _configure_fake_phone(phone, meminfo=HEALTHY_MEMINFO, loadavg=HEALTHY_LOADAVG)
    hg.check_periodic()
    assert hg.consecutive_unhealthy == 0

    # 3 consecutive critical low-RAM checks abort cleanly with needs_owner + reboot suggestion!
    _configure_fake_phone(
        phone,
        meminfo="MemTotal: 7938048 kB\nMemFree: 40000 kB\nMemAvailable: 600000 kB\nSwapTotal: 3145724 kB\nSwapFree: 1100000 kB\n",
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
    )
    now_t[0] = 150.0
    hg.check_periodic()
    now_t[0] = 180.0
    hg.check_periodic()
    now_t[0] = 210.0
    with pytest.raises(NonRecoverableStop) as exc_info:
        hg.check_periodic()
    assert exc_info.value.scope == "phone"
    assert exc_info.value.kind == "phone_unhealthy"
    assert "needs owner:" in exc_info.value.why
    assert "u0 com.hoffnung" in exc_info.value.why
    assert "reboot" in exc_info.value.why.lower()


def test_adb_close_system_dialogs_counts_u0_android_system_anr(monkeypatch):
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    focuses = [
        "mCurrentFocus=Window{111 u0 android}",
        "mCurrentFocus=Window{222 u0 android}",
        "mCurrentFocus=Window{333 u11 com.google.android.youtube/Home}",
    ]
    cmds: list[str] = []
    monkeypatch.setattr(phone, "focused_window", lambda: focuses.pop(0) if focuses else "")
    monkeypatch.setattr(phone, "shell", lambda cmd, timeout=60: cmds.append(cmd) or "")
    monkeypatch.setattr("robotapp.adb.time.sleep", lambda _s: None)

    cfg = HealthConfig(max_system_anrs_per_run=2)
    with attach_in_run_health_guard(phone, None, target_user=11, config=cfg, sleep=lambda _s: None) as hg:
        with pytest.raises(NonRecoverableStop) as exc_info:
            phone.close_system_dialogs()
        assert exc_info.value.kind == "system_anr_limit"
        assert hg.system_anr_count == 2
        assert [c for c in cmds if c.startswith("input")] == ["input keyevent KEYCODE_BACK"] * 2
        assert not any("force-stop" in c for c in cmds)


def test_engage_detailed_counts_system_anr_overlay_and_aborts_at_limit(monkeypatch):
    phone = FakePhone(guard=fake_guard())
    monkeypatch.setattr(engage.time, "sleep", lambda _s: None)
    monkeypatch.setattr(engage, "build_mode", lambda: True)
    cfg = HealthConfig(max_system_anrs_per_run=2)
    with attach_in_run_health_guard(phone, None, target_user=11, config=cfg, sleep=lambda _s: None) as hg:
        with pytest.raises(NonRecoverableStop) as exc_info:
            engage.engage_detailed(
                phone,
                minutes=(1.0, 1.0),
                screen_probe=lambda: (12345, "process system isn't responding", "", True),
            )
        assert exc_info.value.kind == "system_anr_limit"
        assert hg.system_anr_count == 2


# ---------------------------------------------------------------------------
# 6. End-to-end flow wiring: doctor, CLI health, sitting, warmup, views, login, account, post
# ---------------------------------------------------------------------------
def test_doctor_reports_phone_health_and_thresholds():
    phone = _configure_fake_phone(
        FakePhone(guard=fake_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
        dumpsys_anr=YT_FX_26_DUMPSYS_ANR,
        focus="mCurrentFocus=Window{cafe u0 android}",
    )
    from datetime import datetime
    from robotapp.window import WIB

    rep = doctor.check(phone, moment=datetime(2026, 11, 18, 9, 0, tzinfo=WIB))
    assert rep.ok is False
    assert rep.health["healthy"] is False
    assert rep.health["thresholds"]["max_loadavg_1m"] == 32.0
    assert any("loadavg 1m high" in p for p in rep.problems)
    assert any("system_server CPU high" in p for p in rep.problems)
    assert any("needs owner:" in w for w in rep.warnings)
    assert any("reboot" in w.lower() for w in rep.warnings)
    text = doctor.format_report(rep)
    assert "health     UNHEALTHY" in text


def test_cmd_health_readonly_cli_healthy_and_unhealthy(monkeypatch, tmp_path: Path, capsys):
    healthy_phone = _configure_fake_phone(FakePhone(guard=fake_guard()))
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (healthy_phone, None))
    settings = Settings(data_dir=tmp_path)

    args = SimpleNamespace(fake=True, json=True, user=11, heal=False, warmup=False, account=False)
    assert cli.cmd_health(args, settings) == cli.EXIT_OK
    out_json = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out_json["t"] == "health_preflight"
    assert out_json["ok"] is True
    assert out_json["thresholds"]["min_mem_available_mb"] == 1536.0
    assert out_json["healed_actions"] == []

    # Unhealthy phone in read-only mode returns EXIT_NEEDS and NEVER mutates phone.
    bad_phone = _configure_fake_phone(
        FakePhone(guard=fake_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
        dumpsys_anr=YT_FX_26_DUMPSYS_ANR,
        focus="mCurrentFocus=Window{cafe u0 android}",
    )
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (bad_phone, None))
    args_text = SimpleNamespace(fake=True, json=False, user=11, heal=False, warmup=False, account=False)
    assert cli.cmd_health(args_text, settings) == cli.EXIT_NEEDS
    text = capsys.readouterr().out
    assert "UNHEALTHY" in text
    assert "needs owner:" in text
    assert "u0 com.hoffnung" in text
    assert "suggest owner reboot" in text
    assert "thresholds" in text
    assert not any(c.startswith(("am stop-user", "am force-stop", "input ")) for c in bad_phone.commands)


def test_cmd_sitting_and_cmd_warmup_skip_cleanly_when_preflight_unhealthy(monkeypatch, tmp_path: Path):
    entered: list[int] = []
    emitted: list[dict] = []
    bad_phone = _configure_fake_phone(
        FakePhone(guard=fake_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
        dumpsys_anr=YT_FX_26_DUMPSYS_ANR,
    )
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (bad_phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda phone, settings, **kw: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda phone, user: entered.append(user))
    monkeypatch.setattr(cli, "emit", emitted.append)
    settings = Settings(data_dir=tmp_path, health=HealthConfig(cooldown_attempts=1, cooldown_wait_s=0.0))

    # 1. cmd_sitting skips before entering space or posting.
    sitting_file = tmp_path / "sitting.json"
    sitting_file.write_text(
        json.dumps(
            {
                "proto": 1,
                "job_id": "sit-bad",
                "brand": "vtubers",
                "user": 11,
                "posts": [{"upload_id": "u1", "platform": "youtube", "video": str(tmp_path / "v.mp4")}],
            }
        ),
        encoding="utf-8",
    )
    rc_sit = cli.cmd_sitting(SimpleNamespace(file=str(sitting_file), dry_run=False, fake=True), settings)
    assert rc_sit == cli.EXIT_NEEDS
    assert entered == []
    assert any(e["t"] == "health_preflight" and e["ok"] is False for e in emitted)
    needs_sit = [e for e in emitted if e["t"] == "needs"]
    assert len(needs_sit) == 1
    assert needs_sit[0]["reason_code"] == "phone_unhealthy"
    assert "u0 com.hoffnung" in needs_sit[0]["needs_owner"]

    # 2. cmd_warmup skips before entering space or running warmup.
    emitted.clear()
    bad_warmup_phone = _configure_fake_phone(
        FakePhone(guard=fake_warmup_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
        dumpsys_anr=YT_FX_26_DUMPSYS_ANR,
    )
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (bad_warmup_phone, None))
    warmup_file = tmp_path / "warmup.json"
    warmup_file.write_text(
        json.dumps(
            {
                "proto": 1,
                "job_id": "wm-bad",
                "brand": "vtubers",
                "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
                "user": 11,
                "proxy_id": "p1",
                "profile_id": "prof1",
                "platform": "youtube",
                "day_index": 1,
                "targets": {"watch_time_s": 60},
            }
        ),
        encoding="utf-8",
    )
    rc_wm = cli.cmd_warmup(SimpleNamespace(file=str(warmup_file), test_mode=True, fake=True), settings)
    assert rc_wm == cli.EXIT_NEEDS
    assert entered == []
    assert any(e["t"] == "needs" and e["reason_code"] == "phone_unhealthy" for e in emitted)


def test_cmd_views_skips_cleanly_when_preflight_unhealthy(monkeypatch, tmp_path: Path):
    entered: list[int] = []
    emitted: list[dict] = []
    bad_phone = _configure_fake_phone(
        FakePhone(guard=fake_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        top=YT_FX_26_TOP,
    )
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (bad_phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda phone, settings, **kw: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda phone, user: entered.append(user))
    monkeypatch.setattr(cli, "emit", emitted.append)
    settings = Settings(data_dir=tmp_path, health=HealthConfig(cooldown_attempts=0, cooldown_wait_s=0.0))

    rc = cli.cmd_views(SimpleNamespace(upload_id="u1", platform="tiktok", user=11, fake=True), settings)
    assert rc == cli.EXIT_NEEDS
    assert entered == []
    assert any(e["t"] == "needs" and e["reason_code"] == "phone_unhealthy" for e in emitted)


def test_sitting_system_anr_abort_after_press_preserves_unsure_and_never_force_stops(monkeypatch, tmp_path: Path):
    phone = FakePhone(guard=fake_guard())
    phone.current = 11
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"video")
    sitting = sitting_module.Sitting.from_json(
        {
            "proto": 1,
            "job_id": "sit-anr-unsure",
            "brand": "vtubers",
            "user": 11,
            "posts": [{"upload_id": "up-1", "platform": "youtube", "video": str(clip)}],
        }
    )

    class _AnrAfterPressPoster:
        def __init__(self, *a, **kw):
            self.screen = FakeScreen()

        def post(self, spec, dry_run=False):
            # Simulate Post already claimed in journal before 3rd system ANR aborts the sitting.
            journal.claim_press(sitting.job_id, spec.upload_id, spec.platform)
            raise NonRecoverableStop("system ANR limit reached (3/3)", scope="phone", kind="system_anr_limit")

    monkeypatch.setattr(sitting_module, "YouTubePoster", _AnrAfterPressPoster)
    monkeypatch.setattr(sitting_module, "push_video", lambda *a, **kw: "/sdcard/Movies/c.mp4")
    monkeypatch.setattr(sitting_module, "find_media_uri", lambda *a, **kw: "content://media/external/video/media/1")
    monkeypatch.setattr(sitting_module, "prune_robot_videos", lambda *a, **kw: None)
    monkeypatch.setattr(sitting_module, "post_allowed", lambda: True)

    emitted: list[dict] = []
    with pytest.raises(NonRecoverableStop) as exc_info:
        sitting_module.run(sitting, phone, FakeScreen(), journal, None, emitted.append, dry_run=False, incidents_dir=tmp_path / "inc")

    assert exc_info.value.kind == "system_anr_limit"
    # Pressed upload is marked unsure_after_post and YouTube is NEVER force-stopped!
    assert any(e.get("t") == "done" and e.get("outcome") == "unsure_after_post" for e in emitted)
    assert not any("am force-stop --user 11 com.google.android.youtube" in c for c in phone.commands)
    journal.close()


def test_warmup_driver_check_environment_triggers_in_run_health_abort():
    now_t = [0.0]
    phone = _configure_fake_phone(
        FakePhone(guard=fake_warmup_guard()),
        meminfo="MemTotal: 7938048 kB\nMemFree: 40000 kB\nMemAvailable: 512000 kB\nSwapTotal: 3145724 kB\nSwapFree: 1000000 kB\n",
        loadavg=YT_FX_26_LOADAVG,
        uptime=YT_FX_26_UPTIME,
        top=YT_FX_26_TOP,
    )
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "wm-inrun",
            "brand": "vtubers",
            "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
            "user": 11,
            "proxy_id": "p1",
            "profile_id": "prof1",
            "platform": "youtube",
            "day_index": 1,
            "targets": {"watch_time_s": 120},
        }
    )
    cfg = HealthConfig(in_run_check_interval_s=30.0, in_run_unhealthy_limit=2)
    emitted: list[dict] = []
    with attach_in_run_health_guard(
        phone,
        FakeScreen(),
        target_user=11,
        config=cfg,
        emit=emitted.append,
        clock=lambda: now_t[0],
        sleep=lambda _s: None,
    ):
        driver = WarmupSessionDriver(
            spec,
            phone,
            FakeScreen(),
            emitted.append,
            clock=lambda: now_t[0],
            sleep=lambda _s: None,
        )
        now_t[0] = 30.0
        driver.check_environment()
        now_t[0] = 60.0
        with pytest.raises(NonRecoverableStop) as exc_info:
            driver.check_environment()
        assert exc_info.value.scope == "phone"
        assert exc_info.value.kind == "phone_unhealthy"


def test_cmd_post_login_and_account_skip_cleanly_when_preflight_unhealthy(monkeypatch, tmp_path: Path):
    entered: list[int] = []
    emitted: list[dict] = []
    bad_phone = _configure_fake_phone(
        FakePhone(guard=fake_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        top=YT_FX_26_TOP,
    )
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (bad_phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda phone, settings, **kw: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda phone, user: entered.append(user))
    monkeypatch.setattr(cli, "emit", emitted.append)
    settings = Settings(data_dir=tmp_path, health=HealthConfig(cooldown_attempts=0, cooldown_wait_s=0.0))

    # 1. cmd_post
    clip = tmp_path / "v.mp4"
    clip.write_bytes(b"video")
    post_args = SimpleNamespace(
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
        job="post-bad",
        fake=True,
    )
    assert cli.cmd_post(post_args, settings) == cli.EXIT_NEEDS
    assert entered == []
    assert any(e["t"] == "needs" and e["reason_code"] == "phone_unhealthy" for e in emitted)

    # 2. cmd_login
    emitted.clear()
    monkeypatch.setattr(cli.Chameleon, "login_identity", lambda self, pid, plat: ("vt@example.com", "acct-1"))
    login_args = SimpleNamespace(
        platform="tiktok",
        user=11,
        profile_id="prof-1",
        email="vt@example.com",
        package="",
        code="",
        code_file="",
        job="login-bad",
        keep_space=False,
        force=False,
        fake=True,
    )
    assert cli.cmd_login(login_args, settings) == cli.EXIT_NEEDS
    assert entered == []
    assert any(e["t"] == "needs" and e["reason_code"] == "phone_unhealthy" for e in emitted)

    # 3. cmd_account
    emitted.clear()
    bad_acct_phone = _configure_fake_phone(
        FakePhone(guard=fake_account_guard()),
        meminfo=YT_FX_26_MEMINFO,
        loadavg=YT_FX_26_LOADAVG,
        top=YT_FX_26_TOP,
    )
    monkeypatch.setattr(cli, "build", lambda args, settings, **kw: (bad_acct_phone, None))
    acct_args = SimpleNamespace(
        account_action="logout",
        app="youtube",
        user=11,
        email="vt@example.com",
        profile_id="",
        dry_run=True,
        job="acct-bad",
        fake=True,
    )
    assert cli.cmd_account(acct_args, settings) == cli.EXIT_NEEDS
    assert entered == []
    assert any(e["t"] == "needs" and e["reason_code"] == "phone_unhealthy" for e in emitted)


def test_recovery_guard0_runs_in_run_health_check_and_respects_pressed(tmp_path: Path):
    from robotapp.recovery import RecoveryContext, RecoveryEngine

    now_t = [0.0]
    phone = _configure_fake_phone(
        FakePhone(guard=fake_guard()),
        meminfo="MemTotal: 7938048 kB\nMemFree: 40000 kB\nMemAvailable: 512000 kB\nSwapTotal: 3145724 kB\nSwapFree: 1000000 kB\n",
        loadavg=YT_FX_26_LOADAVG,
        top=YT_FX_26_TOP,
    )
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:13} running",
        "\tUserInfo{10:Speed:10} running",
        "\tUserInfo{11:vtubers:10} running",
    ]
    phone.current = 11
    journal = Journal(tmp_path / "robot.db")
    journal.start_job("j1", "sitting", brand="vtubers")
    journal.claim_press("j1", "up1", "youtube")
    ctx = RecoveryContext(
        phone=phone,
        screen=FakeScreen(),
        platform="youtube",
        package="com.google.android.youtube",
        user=11,
        incidents_dir=tmp_path / "inc",
        job_id="j1",
        upload_id="up1",
        journal=journal,
    )
    engine = RecoveryEngine(ctx)
    cfg = HealthConfig(in_run_check_interval_s=30.0, in_run_unhealthy_limit=1)
    with attach_in_run_health_guard(phone, ctx.screen, target_user=11, config=cfg, clock=lambda: now_t[0], sleep=lambda _s: None):
        now_t[0] = 30.0
        with pytest.raises(NonRecoverableStop) as exc_info:
            engine._guard0([])
        assert exc_info.value.kind == "phone_unhealthy"
        # Because Post was already pressed (`ctx.pressed()` is True), `allow_heal` was False -> zero stop_user/force_stop calls!
        assert not any(c.startswith(("am stop-user", "am force-stop")) for c in phone.commands)
    journal.close()


def test_probe_timeout_marks_phone_unhealthy(monkeypatch):
    import subprocess

    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    monkeypatch.setattr(health, "batch_shell", lambda *a, **kw: None)

    def _timeout_shell(cmd: str, timeout: int = 60) -> str:
        if "dumpsys activity" in cmd:
            raise subprocess.TimeoutExpired(cmd, timeout)
        return ""

    monkeypatch.setattr(phone, "shell", _timeout_shell)
    monkeypatch.setattr(phone, "focused_window", lambda: "")
    monkeypatch.setattr(phone, "users", lambda: [])
    monkeypatch.setattr(phone, "battery", lambda: Battery(85, 38.0, "2"))

    snap = read_health_snapshot(phone, light=False)
    assert snap.healthy is False
    assert any("dumpsys_activity timeout" in e for e in snap.probe_errors)
    assert any("timed out" in i for i in snap.issues)


def test_real_infinix_healthy_baseline_passes_and_cpu_saturation_fails():
    # Exact resting reading captured from Infinix X6815D on 2026-12-16 19:36 WIB (97.6% idle CPU,
    # MediaTek D-state loadavg 20.02/25.75, SwapUsed 1617/4145 MB = 39%, MemAvailable 3238/7567 MB).
    infinix_mem = (
        "MemTotal:        7748664 kB\n"
        "MemFree:          487628 kB\n"
        "MemAvailable:    3316224 kB\n"
        "SwapTotal:       4244228 kB\n"
        "SwapFree:        2588316 kB\n"
    )
    infinix_top = (
        "Tasks: 800 total,   1 running, 799 sleeping,   0 stopped,   0 zombie\n"
        "800%cpu   7%user   0%nice  11%sys 781%idle   0%iow   0%irq   0%sirq   0%host\n"
        "  PID USER         PR  NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\n"
        " 1346 system       18  -2  21G 502M 150M S  3.7   6.6  55:26.04 system_server\n"
        " 2654 u0_a272      20   0  18G 324M 248M S  3.7   4.2   0:11.52 us.zoom.videomeetings\n"
    )
    snap = evaluate_health(
        meminfo_raw=infinix_mem,
        loadavg_raw="20.02 25.75 25.72 1/800 6521\n",
        uptime_raw="8913.50 61200.00\n",
        battery=Battery(82, 37.5, "2"),
        focused_window="mCurrentFocus=Window{42db133 u11 io.nekohasekai.sfa/io.nekohasekai.sfa.compose.MainActivity}",
        dumpsys_activity_raw=HEALTHY_DUMPSYS_ANR,
        top_cpu_raw=infinix_top,
        running_users=[0, 11],
    )
    assert snap.healthy is True
    assert snap.cpu_busy_pct == pytest.approx(2.4, abs=0.1)
    assert snap.issues == []

    # True CPU saturation (91.2% busy >= 85%) is caught even when loadavg is below 32.
    saturated_top = (
        "800%cpu 620%user   0%nice 110%sys  70%idle   0%iow   0%irq   0%sirq   0%host\n"
        "  PID USER         PR  NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\n"
        " 9101 u0_a241      20   0  14G 380M 120M R  65.0   4.9  22:01.00 com.hoffnung\n"
    )
    assert parse_top_cpu_busy_pct(saturated_top) == pytest.approx(91.2, abs=0.1)
    sat_snap = evaluate_health(
        meminfo_raw=infinix_mem,
        loadavg_raw="22.00 21.00 20.00 4/800 9101\n",
        top_cpu_raw=saturated_top,
    )
    assert sat_snap.healthy is False
    assert any("CPU busy high" in i for i in sat_snap.issues)


def test_batch_shell_ignores_inline_markers_inside_process_args():
    from robotapp.adb import batch_shell

    class _BatchPhone:
        SUPPORTS_SHELL_BATCH = True

        def shell(self, command: str, timeout: int = 20) -> str:
            # Simulate a process listing line whose ARGS column contains the full sh command line.
            return (
                "1234 shell R 1.0 sh -c 'top ; echo __RB_BSEP_0__ ; dumpsys battery ; echo __RB_BSEP_1__'\n"
                "__RB_BSEP_0__\n"
                "level: 85\ntemperature: 375\n"
                "__RB_BSEP_1__\n"
            )

    parts = batch_shell(_BatchPhone(), ["top", "dumpsys battery"])
    assert parts is not None
    assert "sh -c" in parts[0]
    assert "level: 85" in parts[1]
    assert "temperature: 375" in parts[1]


def test_reclaim_space_idle_bloat_stops_secondary_bloat_only_never_user0_or_social():
    from robotapp.health import reclaim_space_idle_bloat

    phone = FakePhone(guard=fake_guard())
    # Refuses User 0, User 999, and non-robot users
    assert reclaim_space_idle_bloat(phone, 0) == []
    assert reclaim_space_idle_bloat(phone, 999) == []
    assert reclaim_space_idle_bloat(phone, 15) == []
    assert not phone.commands

    actions = reclaim_space_idle_bloat(phone, 11, protected_packages=("com.android.chrome",))
    assert "force_stop:u11:com.google.android.gm" in actions
    assert "force_stop:u11:com.google.android.googlequicksearchbox" in actions
    assert "force_stop:u11:com.android.vending" in actions
    assert "force_stop:u11:com.transsion.plat.appupdate" in actions
    assert "force_stop:u11:com.android.chrome" not in actions
    assert not any("io.nekohasekai.sfa" in a for a in actions)
    assert not any(s in a for a in actions for s in ("musically", "instagram", "youtube"))
    assert not any("--user 0" in c for c in phone.commands)


def test_in_run_zram_compression_with_healthy_ram_and_calm_load_warns_only_but_pressure_still_fails():
    # Benign User 0 zRAM compression in User 11: SwapUsed 3338 / 4145 MB (80.5%), MemAvail 2406 MB, Load1m 27.3.
    benign_mem = (
        "MemTotal:        7748710 kB\n"
        "MemFree:          160000 kB\n"
        "MemAvailable:    2463744 kB\n"
        "SwapTotal:       4244228 kB\n"
        "SwapFree:         826116 kB\n"
    )
    snap_ok = evaluate_health(
        meminfo_raw=benign_mem,
        loadavg_raw="27.32 28.00 27.00 2/900 1234\n",
        battery=Battery(72, 42.4, "Discharging"),
        in_run=True,
    )
    assert snap_ok.healthy is True
    assert any("swap elevated in-run" in w for w in snap_ok.warnings)

    # Preflight (in_run=False) MUST still reject high swap (>= 2560 MB / 70%).
    snap_pre = evaluate_health(
        meminfo_raw=benign_mem,
        loadavg_raw="20.00 22.00 22.00 2/900 1234\n",
        battery=Battery(72, 41.5, "Discharging"),
        in_run=False,
    )
    assert snap_pre.healthy is False
    assert any("swap high" in i for i in snap_pre.issues)

    # In-run with memory pressure (MemAvail 1200 MB < 1536 MB) MUST still flag swap high.
    low_mem = benign_mem.replace("2463744 kB", "1228800 kB")
    snap_low_ram = evaluate_health(
        meminfo_raw=low_mem,
        loadavg_raw="27.32 28.00 27.00 2/900 1234\n",
        battery=Battery(72, 42.4, "Discharging"),
        in_run=True,
    )
    assert snap_low_ram.healthy is False
    assert any("swap high" in i for i in snap_low_ram.issues)

    # In-run with near-full zRAM (SwapUsed 3700 / 4145 MB = 89.3% >= 88%) MUST still flag swap high.
    full_zram = benign_mem.replace("826116 kB", "455000 kB")
    snap_full = evaluate_health(
        meminfo_raw=full_zram,
        loadavg_raw="25.00 25.00 25.00 2/900 1234\n",
        battery=Battery(72, 41.0, "Discharging"),
        in_run=True,
    )
    assert snap_full.healthy is False
    assert any("swap high" in i for i in snap_full.issues)

    # In-run with high load (37.3 >= 36) + high swap MUST still flag BOTH swap high and loadavg high.
    snap_thrash = evaluate_health(
        meminfo_raw=benign_mem,
        loadavg_raw="37.30 30.00 28.00 4/900 1234\n",
        battery=Battery(72, 42.4, "Discharging"),
        in_run=True,
    )
    assert snap_thrash.healthy is False
    assert any("swap high" in i for i in snap_thrash.issues)
    assert any("loadavg 1m high" in i for i in snap_thrash.issues)


def test_in_run_load_streak_confirms_calm_via_full_cpu_check_and_still_aborts_when_busy():
    benign_mem = (
        "MemTotal:        7748710 kB\n"
        "MemFree:          160000 kB\n"
        "MemAvailable:    2487603 kB\n"
        "SwapTotal:       4244228 kB\n"
        "SwapFree:         810500 kB\n"
    )
    calm_top = (
        "Tasks: 412 total,   1 running, 411 sleeping,   0 stopped,   0 zombie\n"
        "800%cpu  90%user   4%nice  70%sys 636%idle   0%iow   0%irq   0%sirq   0%host\n"
        "  PID USER         PR  NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\n"
        " 5102 u11_a201     20   0  15G 700M 110M S  39.3   9.0   1:02.11 com.zhiliaoapp.musically\n"
    )
    now_t = [0.0]
    events: list[dict] = []
    phone = FakePhone(guard=fake_guard())
    phone.current = 11
    phone.user_rows = ["Users:", "\tUserInfo{0:Owner:13} running", "\tUserInfo{11:vtubers:10} running"]
    _configure_fake_phone(
        phone,
        meminfo=benign_mem,
        loadavg="38.92 33.79 30.10 2/900 1234\n",
        top=calm_top,
    )
    cfg = HealthConfig(in_run_check_interval_s=30.0, in_run_unhealthy_limit=3)
    hg = InRunHealthGuard(phone, target_user=11, config=cfg, emit=events.append, clock=lambda: now_t[0], sleep=lambda _s: None)
    for t in (30.0, 60.0, 90.0):
        now_t[0] = t
        hg.check_periodic()
    assert hg.consecutive_unhealthy == 0
    assert any(e.get("name") == "in_run_health_confirmed_calm" for e in events)

    # Real CPU / system_server saturation MUST still abort immediately on strike 3.
    _configure_fake_phone(
        phone,
        meminfo=benign_mem,
        loadavg="38.92 33.79 30.10 4/900 1234\n",
        top=YT_FX_26_TOP,
    )
    now_t[0] = 120.0
    hg.check_periodic()
    now_t[0] = 150.0
    hg.check_periodic()
    now_t[0] = 180.0
    with pytest.raises(NonRecoverableStop) as exc:
        hg.check_periodic()
    assert exc.value.kind == "phone_unhealthy"







class _OwnerAppsPhone:
    def __init__(self, notifications="", fail=False):
        self.commands, self.notifications, self.fail = [], notifications, fail

    def shell(self, command, timeout=20):
        self.commands.append(command)
        if self.fail:
            raise RuntimeError("no answer")
        if command.startswith("pm list"):
            return "package:com.tokopedia.tkpd\npackage:io.nekohasekai.sfa\npackage:id.dana\npackage:bad;name\n"
        return self.notifications


def test_close_idle_owner_apps_only_uses_the_gentle_kill():
    from robotapp.health import close_idle_owner_apps

    phone = _OwnerAppsPhone()
    assert close_idle_owner_apps(phone) == 2
    assert phone.commands[-1] == "am kill --user 0 com.tokopedia.tkpd; am kill --user 0 id.dana"
    assert not any("force-stop" in c or "pm clear" in c or "sfa" in c for c in phone.commands)


def test_close_idle_owner_apps_never_stops_a_session():
    from robotapp.health import close_idle_owner_apps

    assert close_idle_owner_apps(_OwnerAppsPhone(fail=True)) == 0
    assert close_idle_owner_apps(None) == 0


_ANR_XML = (
    '<node text="Close app" resource-id="android:id/aerr_close" bounds="[48,1180][1032,1324]" />'
    '<node text="Wait" resource-id="android:id/aerr_wait" enabled="true" bounds="[48,1324][1032,1468]" />'
)


class _AnrPhone:
    def __init__(self, xml):
        self.commands, self.xml = [], xml

    def shell(self, command, timeout=20):
        self.commands.append(command)
        return self.xml if "uiautomator dump" in command else ""


def test_a_frozen_app_window_is_closed_with_wait_not_back():
    from robotapp.health import dismiss_system_anr_safely

    phone = _AnrPhone(_ANR_XML)
    assert dismiss_system_anr_safely(phone, None, sleep=lambda _s: None) == "wait"
    assert phone.commands[-1] == "input tap 540 1396"


def test_no_wait_button_falls_back_to_back_and_never_taps_close():
    from robotapp.health import dismiss_system_anr_safely

    phone = _AnrPhone(_ANR_XML.split("/>")[0] + "/>")
    assert dismiss_system_anr_safely(phone, None, sleep=lambda _s: None) == "back"
    assert not any("input tap" in c for c in phone.commands)


def test_leave_frozen_app_waits_goes_home_and_kills_gently():
    from robotapp.health import leave_frozen_app

    class Phone(_AnrPhone):
        def shell(self, command, timeout=20):
            out = super().shell(command, timeout)
            if "mCurrentFocus" in command:
                gone = any(c.startswith("am kill") for c in self.commands)
                return "mCurrentFocus=Window{1 u0 " + (
                    "com.launcher/.Home}" if gone else "Application Not Responding: com.google.android.gm}")
            return out

    phone = Phone(_ANR_XML)
    assert leave_frozen_app(phone, sleep=lambda _s: None)
    assert phone.commands[2:5] == [
        "input tap 540 1396", "input keyevent KEYCODE_HOME", "am kill --user 0 com.google.android.gm"]
    assert not any("force-stop" in c for c in phone.commands)

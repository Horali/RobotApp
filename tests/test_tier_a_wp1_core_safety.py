"""Regression tests for Tier A Hardening Work Package 1 (WP1 — Core Safety, ADB, UI, VPN, & Probe Infra)."""

from __future__ import annotations

import ctypes
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import cli, popups, reconnect, recovery, spaces, ui, vpn, window
from robotapp.adb import (
    AdbError,
    AdbLinkLostError,
    AdbPhone,
    _AdbCommandDispatchedError,
    _adb_read_shell_v2,
    _is_mutating_shell_cmd,
)
from robotapp.errors import AbortPost, NeedsHuman, NonRecoverableStop, RobotError
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.input_driver import InputDriver
from robotapp.reconnect import Reconnector, Service, _is_forbidden_model, _is_forbidden_target, load_transport_cache, save_transport_cache
from robotapp.recovery import RecoveryContext, RecoveryEngine, Step, detect_non_recoverable
from robotapp.touch_model import TouchSynthesizer
from robotapp.ui import Element, SwipePlan, U2Screen
from robotapp.warmup import probe_device, probe_recovery
from robotapp.warmup.base import SessionCutoff
from robotapp.window import WIB, LockHeld, OutsideWindow, WindowGuard


# ---------------------------------------------------------------------------
# 1. recovery.py — C-N1, H-C11-1, C10
# ---------------------------------------------------------------------------


def test_cn1_generic_title_and_desc_never_blind_guard0_and_modal_disables_puzzle_exemption() -> None:
    phone = FakePhone(guard=fake_guard())
    # Generic :id/title and :id/desc in modal dialogs across apps must trigger Guard 0.
    for rid, text, expected_kind in (
        ("android:id/title", "Verify you are human", "captcha"),
        ("com.google.android.gms:id/desc", "Enter your password", "password"),
        ("com.instagram.android:id/title", "Enter the verification code", "2fa"),
        ("com.zhiliaoapp.musically:id/title", "You are logged out", "logged_out"),
        ("android:id/desc", "Puzzle", "captcha"),
    ):
        hit = detect_non_recoverable(phone, [Element(text=text, resource_id=rid)])
        assert hit is not None and hit[:2] == ("brand", expected_kind), (rid, text, hit)

    # Modal container on top of active player disables bare "puzzle" exemption.
    modal_over_player = [
        Element(resource_id="com.zhiliaoapp.musically:id/view_pager"),
        Element(text="Security Check", resource_id="android:id/alertTitle"),
        Element(text="Puzzle", resource_id="com.zhiliaoapp.musically:id/desc"),
    ]
    hit_modal = detect_non_recoverable(phone, modal_over_player, "tiktok")
    assert hit_modal is not None and hit_modal[:2] == ("brand", "captcha")

    # Active player with NO modal dialog allows bare "puzzle" in player caption...
    active_tt_caption = [
        Element(resource_id="com.zhiliaoapp.musically:id/view_pager"),
        Element(text="Hatsune Miku mystery puzzle collection", resource_id="com.zhiliaoapp.musically:id/desc"),
    ]
    assert detect_non_recoverable(phone, active_tt_caption, "tiktok") is None

    # ...while STILL catching password / 2FA / logged-out / explicit CAPTCHA phrases in those nodes.
    for text, kind in (
        ("Enter your password", "password"),
        ("Enter the verification code", "2fa"),
        ("You are logged out", "logged_out"),
        ("Verify you are human", "captcha"),
        ("Drag the slider to fit the puzzle", "captcha"),
    ):
        tree = [
            Element(resource_id="com.zhiliaoapp.musically:id/view_pager"),
            Element(text=text, resource_id="com.zhiliaoapp.musically:id/desc"),
        ]
        hit = detect_non_recoverable(phone, tree, "tiktok")
        assert hit is not None and hit[:2] == ("brand", kind), (text, hit)


def test_hc11_1_detect_non_recoverable_batch_shell_reads_focused_window_past_null_line(monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    monkeypatch.setattr(
        recovery,
        "batch_shell",
        lambda _p, _cmds, timeout=15: [
            "level: 85\ntemperature: 350\nstatus: 2\n",
            "mCurrentFocus=null\nmFocusedWindow=Window{abc123 u11 com.instagram.android/.ChallengeActivity}\n",
        ],
    )
    hit = detect_non_recoverable(phone, [], "instagram")
    assert hit is not None and hit[:2] == ("brand", "captcha")


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: OutsideWindow("window closed"),
        lambda: LockHeld("busy"),
        lambda: NeedsHuman("captcha"),
        lambda: NonRecoverableStop("stop", scope="brand", kind="captcha"),
        lambda: AdbLinkLostError(["adb"], 1, "offline", dead_s=125.0),
        lambda: SessionCutoff("window_cutoff", "cutoff"),
    ],
)
def test_c10_recovery_reraises_fatal_guard_errors(tmp_path: Path, exc_factory) -> None:
    def _boom(*_a, **_kw):
        raise exc_factory()

    # detect_non_recoverable (battery + focused_window paths)
    p_bat = SimpleNamespace(battery=_boom, focused_window=lambda: "", link_dead_exceeded=lambda: False)
    if not isinstance(exc_factory(), AdbLinkLostError):
        with pytest.raises(type(exc_factory())):
            detect_non_recoverable(p_bat, [])
    p_foc = SimpleNamespace(
        battery=lambda: adb_mod.Battery(90, 35.0, "2"),
        focused_window=_boom,
        link_dead_exceeded=lambda: False,
    )
    with pytest.raises(type(exc_factory())):
        detect_non_recoverable(p_foc, [], battery=adb_mod.Battery(90, 35.0, "2"))

    def _ctx(**overrides) -> RecoveryContext:
        base = dict(
            phone=FakePhone(guard=fake_guard()),
            screen=FakeScreen([]),
            platform="tiktok",
            package="com.zhiliaoapp.musically",
            user=11,
            incidents_dir=tmp_path / "inc",
            sleep=lambda _s: None,
            clock=lambda: 0.0,
        )
        base.update(overrides)
        return RecoveryContext(**base)

    # _wake
    p_wake = FakePhone(guard=fake_guard())
    p_wake.shell = _boom
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_wake))._wake()

    # _guard0 cool_down
    p_hot = FakePhone(guard=fake_guard())
    p_hot.battery_temp = 470
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_hot, cool_down=_boom))._guard0([])

    # guard_transport (current_user / switch_user / fore_app / start_app)
    p_gt = FakePhone(guard=fake_guard())
    p_gt.current_user = _boom
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_gt)).guard_transport()

    # stage_2a (leave_play / resume_app)
    p_2a = FakePhone(guard=fake_guard())
    p_2a.force_stop = _boom
    sc_2a = FakeScreen([Element(text="Additional files"), Element(text="Download from Play"), Element(text="Dismiss", clickable=True)])
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_2a, screen=sc_2a)).stage_2a(Step("s", lambda: None), sc_2a.current)

    # _app_in_front
    p_front = FakePhone(guard=fake_guard())
    p_front.fore_app = _boom
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_front))._app_in_front()

    # stage_2c (press_back + start_app + restart_from_home + restart_app)
    sc_2c = FakeScreen([])
    sc_2c.press_back = _boom
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(screen=sc_2c)).stage_2c(Step("s", lambda: None), [])

    # stage_2d (online + ensure_vpn)
    p_2d = FakePhone(guard=fake_guard())
    p_2d.online = _boom
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_2d)).stage_2d()

    p_2d_vpn = FakePhone(guard=fake_guard())
    with pytest.raises(type(exc_factory())):
        RecoveryEngine(_ctx(phone=p_2d_vpn, ensure_vpn=_boom)).stage_2d()


# ---------------------------------------------------------------------------
# 2. popups.py — C-N2
# ---------------------------------------------------------------------------


def test_cn2_android_content_never_matches_system_dialog_and_execute_known_confirms_window() -> None:
    assert "android:id/" not in popups._SYSTEM_DIALOG_RES_MARKERS
    phone = FakePhone(guard=fake_guard())
    # App tree with android:id/content + caption mentioning "has stopped" must NOT be treated as system dialog.
    app_tree = [
        Element(text="", resource_id="android:id/content", bounds=(0, 0, 1080, 2400)),
        Element(text="my car has stopped running lol", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1800, 900, 1950)),
        Element(text="OK", resource_id="com.zhiliaoapp.musically:id/btn_ok", bounds=(400, 1200, 600, 1300), clickable=True),
    ]
    assert popups._is_system_dialog_tree(app_tree) is False
    sc = FakeScreen(app_tree)
    assert popups.auto_dismiss_system_popup(sc, app_tree, sleep=lambda _s: None, phone=phone) is None
    assert phone.commands == []

    # Direct execute_known on an AdbPhone with normal app focused_window MUST use screen.tap (never raw adb input tap).
    real_phone = object.__new__(AdbPhone)
    shell_cmds: list[str] = []
    real_phone.focused_window = lambda: "mCurrentFocus=Window{abc u11 com.zhiliaoapp.musically/.MainActivity}"
    real_phone.shell = lambda cmd, timeout=10: shell_cmds.append(cmd) or ""
    match = popups.match_known(app_tree, platform="tiktok")
    assert match is not None and match.rule.id == "android_app_crash"
    sc2 = FakeScreen(app_tree)
    popups.execute_known(sc2, match, sleep=lambda _s: None, phone=real_phone, seen=app_tree)
    assert shell_cmds == []
    assert sc2.taps == ["OK"]

    # Real ANR dialog with explicit android:id/alertTitle + system focus DOES use direct adb input tap.
    anr_tree = [
        Element(text="XOS Launcher isn't responding", resource_id="android:id/alertTitle", bounds=(96, 1112, 984, 1195)),
        Element(text="Close app", resource_id="android:id/aerr_close", bounds=(48, 1240, 1032, 1384), clickable=True),
    ]
    assert popups._is_system_dialog_tree(anr_tree) is True
    real_phone.focused_window = lambda: "mCurrentFocus=Window{def u11 Application Not Responding: com.transsion.XOSLauncher}"
    sc3 = FakeScreen(anr_tree)
    done = popups.auto_dismiss_system_popup(sc3, anr_tree, sleep=lambda _s: None, phone=real_phone)
    assert done == "android_xos_anr: close app"
    assert shell_cmds == ["input tap 540 1312"]
    assert sc3.taps == []


# ---------------------------------------------------------------------------
# 3. input_driver.py & ui.py — C-N3 & C-N4
# ---------------------------------------------------------------------------


def test_cn3_broken_pipe_during_stdin_write_marks_dispatched_and_never_retries_or_falls_back(monkeypatch) -> None:
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)
    spawn_count = [0]

    class _BrokenOnStrokeStdin:
        def __init__(self) -> None:
            self.calls = 0

        def write(self, data: str) -> int:
            self.calls += 1
            if data.startswith("STROKE "):
                raise BrokenPipeError("pipe broke mid-flush")
            return len(data)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = _BrokenOnStrokeStdin()
            self.stdout = io.StringIO("PONG mtk-tpd\n")
            self.stderr = io.StringIO("")
            self._rc = None

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            self._rc = 0
            return 0

        def terminate(self):
            self._rc = 0

        def kill(self):
            self._rc = -9

    def fake_popen(cmd, **kw):
        spawn_count[0] += 1
        return _FakeProc()

    drv = InputDriver(
        Path("adb.exe"),
        "0953925324001286",
        guard=fake_guard(),
        synthesizer=TouchSynthesizer(seed=1),
        popen_factory=fake_popen,
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""),
    )
    u2_clicks: list[tuple[int, int]] = []
    fake_dev = SimpleNamespace(
        click=lambda x, y: u2_clicks.append((x, y)),
        long_click=lambda x, y, d: u2_clicks.append((x, y)),
        window_size=lambda: (1080, 2460),
    )
    screen = U2Screen(fake_dev, guard=fake_guard(), serial="0953925324001286", input_driver=drv)

    with pytest.raises(BrokenPipeError) as caught:
        screen.tap_xy(540, 1200)
    assert getattr(caught.value, "_stroke_dispatched", False) is True
    assert spawn_count[0] == 1  # execute_stroke did NOT retry
    assert u2_clicks == []      # U2Screen did NOT fall back to u2 click


def test_cn4_dispatched_swipes_drag_never_fallback_and_u2_gestures_use_zero_retries(monkeypatch) -> None:
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)
    fake_u2 = ModuleType("uiautomator2")
    monkeypatch.setitem(sys.modules, "uiautomator2", fake_u2)

    def _dispatched_err() -> RuntimeError:
        err = RuntimeError("broken after dispatch")
        setattr(err, "_stroke_dispatched", True)
        return err

    u2_calls: list[str] = []
    drv = SimpleNamespace(
        serial="0953925324001286",
        swipe=lambda *a, **k: (_ for _ in ()).throw(_dispatched_err()),
        feed_swipe=lambda *a, **k: (_ for _ in ()).throw(_dispatched_err()),
        close=lambda: None,
    )
    dev = SimpleNamespace(
        swipe=lambda *a, **k: u2_calls.append("swipe"),
        window_size=lambda: (1080, 2460),
    )
    screen = U2Screen(dev, guard=fake_guard(), serial="0953925324001286", input_driver=drv)
    plan = SwipePlan(points=((500, 1800), (500, 600)), duration_s=0.3, segment_steps=4)

    with pytest.raises(RuntimeError, match="broken after dispatch"):
        screen.swipe_curve(plan)
    with pytest.raises(RuntimeError, match="broken after dispatch"):
        screen.swipe_up()
    with pytest.raises(RuntimeError, match="broken after dispatch"):
        screen.drag(200, 800, 800, 800)
    assert u2_calls == []

    # u2 retries=0 on long_press, press_back, and swipe_curve: never replays after RemoteDisconnected.
    counts = {"long_click": 0, "press": 0, "swipe": 0}
    rebound = SimpleNamespace(
        long_click=lambda *a: counts.__setitem__("long_click", counts["long_click"] + 1),
        press=lambda *a: counts.__setitem__("press", counts["press"] + 1),
        swipe=lambda *a: counts.__setitem__("swipe", counts["swipe"] + 1),
        window_size=lambda: (1080, 2460),
    )
    monkeypatch.setattr(ui, "_attach", lambda _u2, _s: rebound)

    def _make_dead(name: str):
        def _boom(self, *a, **k):
            counts[name] += 1
            raise http.client.RemoteDisconnected("closed")

        cls = type(
            "DeadU2",
            (),
            {
                "long_click": _boom if name == "long_click" else (lambda self, *a: None),
                "press": _boom if name == "press" else (lambda self, *a: None),
                "swipe": _boom if name == "swipe" else (lambda self, *a: None),
                "window_size": lambda self: (1080, 2460),
                "stop_uiautomator": lambda self, wait=False: None,
            },
        )
        cls.__module__ = "uiautomator2"
        return cls()

    s_lp = U2Screen(_make_dead("long_click"), guard=fake_guard(), serial="0953925324001286")
    with pytest.raises(http.client.RemoteDisconnected):
        s_lp.long_press(Element(text="x", bounds=(100, 100, 200, 200)))
    assert counts["long_click"] == 1
    assert s_lp.device is rebound

    s_bk = U2Screen(_make_dead("press"), guard=fake_guard(), serial="0953925324001286")
    with pytest.raises(http.client.RemoteDisconnected):
        s_bk.press_back()
    assert counts["press"] == 1
    assert s_bk.device is rebound

    s_sw = U2Screen(_make_dead("swipe"), guard=fake_guard(), serial="0953925324001286")
    with pytest.raises(http.client.RemoteDisconnected):
        s_sw.swipe_curve(plan)
    assert counts["swipe"] == 1
    assert s_sw.device is rebound


# ---------------------------------------------------------------------------
# 4. adb.py — H-N5, H-C3-3, H4
# ---------------------------------------------------------------------------


def test_hn5_shell_v2_eof_before_exit_raises_and_mutating_socket_once_never_replays(monkeypatch) -> None:
    # 1. _adb_read_shell_v2 must raise EOFError when EOF hits before pkt_id == 3.
    s1, s2 = socket.socketpair()
    try:
        # Send stdout packet (id=1, len=2, b"ok"), then close without exit packet (id=3).
        s2.sendall(b"\x01" + (2).to_bytes(4, "little") + b"ok")
        s2.close()
        with pytest.raises(EOFError, match="before exit packet"):
            _adb_read_shell_v2(s1)
    finally:
        s1.close()

    # 2. _shell_via_socket_once dropping after sending a mutating command raises _AdbCommandDispatchedError
    #    and shell() NEVER replays via subprocess.run!
    spawns: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: spawns.append(list(cmd)))

    phone = AdbPhone(Path("adb"), "127.0.0.1:5555", guard=fake_guard(), persistent_socket=True)
    monkeypatch.setattr(phone, "_shell_via_persistent", lambda cmd, timeout: None)

    class _DroppingSock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def sendall(self, data: bytes) -> None:
            if b"shell,v2:input tap" in data:
                raise BrokenPipeError("dropped after dispatch")

        def recv(self, n: int) -> bytes:
            return b"OKAY"

    monkeypatch.setattr(phone, "_socket_connect", lambda timeout: _DroppingSock())
    with pytest.raises(_AdbCommandDispatchedError):
        phone._shell_via_socket_once("input tap 500 500", 5.0)
    with pytest.raises(AdbError):
        phone.shell("input tap 500 500", timeout=5)
    assert spawns == []


def test_hc3_3_expanded_mutating_regex_and_persistent_timeout_marks_link_lost(monkeypatch) -> None:
    for cmd in (
        "cmd wifi connect-network 'home' wpa2",
        "cmd vpn set-always-on",
        "cmd appops set pkg op allow",
        "cmd notification allow_dnd",
        "cmd deviceidle whitelist +pkg",
        "cmd alarm set-timezone UTC",
        "cmd connectivity airplane-mode enable",
        "cmd statusbar collapse",
        "cmd overlay enable foo",
        "cmd package install /tmp/a.apk",
        "appops set pkg RUN_ANY_IN_BACKGROUND allow",
        "settings --user 11 put secure always_on_vpn_lockdown 1",
        "settings delete --user 11 secure always_on_vpn_app",
        "content insert --uri content://settings/global",
        "content update --uri content://foo",
        "content delete --uri content://foo",
        "content call --uri content://foo",
        "setprop persist.sys.timezone UTC",
        "sh -c 'echo hi'",
        "kill -9 1234",
        "pkill -f foo",
        "echo hi > /data/local/tmp/flag",
    ):
        assert _is_mutating_shell_cmd(cmd) is True, cmd

    for ro_cmd in (
        "dumpsys battery",
        "getprop ro.serialno",
        "ps -A -o UID,ARGS",
        "echo ok 2>/dev/null",
        "settings get global http_proxy",
    ):
        assert _is_mutating_shell_cmd(ro_cmd) is False, ro_cmd

    # Persistent timeout marks link lost and trips AdbLinkLostError past limit without replay.
    clock = {"t": 0.0}
    spawns: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: spawns.append(list(cmd)))
    phone = AdbPhone(
        Path("adb"), "127.0.0.1:5555", guard=fake_guard(), persistent_socket=True,
        link_dead_limit_s=60.0, clock=lambda: clock["t"],
    )
    monkeypatch.setattr(phone, "_open_persistent_shell_locked", lambda timeout: object())
    monkeypatch.setattr(phone, "_persistent_run_raw_locked", lambda cmd, timeout: (_ for _ in ()).throw(TimeoutError("hang")))

    with pytest.raises(subprocess.TimeoutExpired):
        phone.shell("input tap 10 10", timeout=2)
    assert phone._link_lost_since == 0.0
    clock["t"] = 65.0
    with pytest.raises(AdbLinkLostError):
        phone.shell("input tap 10 10", timeout=2)
    assert spawns == []


def test_h4_adb_start_app_reraises_am_start_adb_error_instead_of_not_installed(monkeypatch) -> None:
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    monkeypatch.setattr(adb_mod.time, "sleep", lambda _s: None)

    def fake_shell(cmd: str, timeout: int = 30) -> str:
        if cmd.startswith("cmd package resolve-activity"):
            return "com.instagram.android/.MainActivity\n"
        if cmd.startswith("am start "):
            raise AdbError(["adb", "shell", cmd], 1, "device offline during am start")
        return ""

    monkeypatch.setattr(phone, "shell", fake_shell)
    with pytest.raises(AdbError, match="device offline during am start"):
        phone.start_app("com.instagram.android", user=11)


# ---------------------------------------------------------------------------
# 5. vpn.py — C10, H-N6, H4
# ---------------------------------------------------------------------------


def test_c10_vpn_reraises_fatal_guards_across_helpers(monkeypatch) -> None:
    def _boom(*_a, **_kw):
        raise OutsideWindow("closed")

    p = SimpleNamespace(
        shell=_boom,
        fore_app=_boom,
        settings_put=_boom,
        force_stop=_boom,
        grant=_boom,
        appops=_boom,
        reverse_port=_boom,
        close_system_dialogs=_boom,
        focused_window=_boom,
    )
    with pytest.raises(OutsideWindow):
        vpn.whitelist_doze(p)
    with pytest.raises(OutsideWindow):
        vpn.keep_active(p, 11)
    with pytest.raises(OutsideWindow):
        vpn.ensure_standby_active(p, 11)
    with pytest.raises(OutsideWindow):
        vpn.clear_lockdown(p, 11)
    p_rst = SimpleNamespace(force_stop=_boom, shell=lambda *a, **k: "", grant=lambda *a, **k: "", appops=lambda *a, **k: "")
    with pytest.raises(OutsideWindow):
        vpn.reset_sfa(p_rst, 11)
    with pytest.raises(OutsideWindow):
        vpn.read_http_proxy(p)
    with pytest.raises(OutsideWindow):
        vpn.active_tun_interfaces(p)
    with pytest.raises(OutsideWindow):
        vpn.global_ipv6_addresses(p)
    with pytest.raises(OutsideWindow):
        vpn.current_wifi_ssid(p)
    with pytest.raises(OutsideWindow):
        vpn.ensure_vpn_speed(p, None, 11, "px", lambda _e: None, measure=lambda: 10.0, rebuild=_boom)

    # assert_no_http_proxy clear path
    calls = {"n": 0}
    def _proxy_shell(cmd, timeout=10):
        calls["n"] += 1
        if calls["n"] == 1:
            return "127.0.0.1:8080"
        raise OutsideWindow("closed")
    p_proxy = SimpleNamespace(shell=_proxy_shell)
    with pytest.raises(OutsideWindow):
        vpn.assert_no_http_proxy(p_proxy, clear=True)

    # connect_router_ssid force_stop path
    p_ssid = SimpleNamespace(
        shell=lambda cmd, timeout=10: "",
        settings_put=lambda *a, **k: "",
        force_stop=_boom,
    )
    with pytest.raises(OutsideWindow):
        vpn.connect_router_ssid(p_ssid, "MyRouter", user=11)

    # sfa_import fore_app path
    monkeypatch.setattr(vpn, "import_profile", lambda *_a: None)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    p_sfa = SimpleNamespace(force_stop=lambda *a: None, fore_app=_boom, start_app=lambda *a: None)
    sc_sfa = SimpleNamespace(elements=lambda: [Element(text="unrelated screen")])
    with pytest.raises(OutsideWindow):
        vpn.sfa_import(p_sfa, sc_sfa, "http://127.0.0.1:9/c.json", 11)

    # measure_vpn_upload_kbps
    monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", _boom)
    p_spd = SimpleNamespace(force_stop=lambda *a: None)
    with pytest.raises(OutsideWindow):
        vpn.measure_vpn_upload_kbps(p_spd, None, 11, timeout_s=0.1)


def test_hn6_vpn_strictly_clamps_timeouts_to_remaining_deadline(monkeypatch) -> None:
    phone = object.__new__(AdbPhone)
    phone.serial = "0953925324001286"
    phone._component_cache = {}
    phone._batch_shell_supported = True

    seen_batch: list[float] = []
    seen_shell: list[float] = []
    now = [100.0]
    monkeypatch.setattr(vpn.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(vpn, "batch_shell", lambda _p, _c, timeout=20: (seen_batch.append(float(timeout)), None)[1])
    phone.shell = lambda cmd, timeout=20: (seen_shell.append(float(timeout)), "")[1]

    # Tight 0.4 s deadline: NO timeout may exceed 0.4 s.
    vpn.vpn_state(phone, 11, deadline=100.4)
    assert seen_batch and all(t <= 0.4 + 1e-6 for t in seen_batch)
    assert all(t <= 0.4 + 1e-6 for t in seen_shell)

    # Expired deadline (rem <= 0): zero calls.
    seen_batch.clear()
    seen_shell.clear()
    vpn.vpn_state(phone, 11, deadline=99.9)
    assert seen_batch == [] and seen_shell == []

    # recovery_foreground strictly respects 0.4 s timeout (no 2.5 s floor).
    seen_batch.clear()
    seen_shell.clear()
    vpn.recovery_foreground(phone, 0.4)
    assert seen_batch == [pytest.approx(0.4)]
    assert seen_shell == [pytest.approx(0.4)]

    # start_recovery_app strictly respects 0.4 s timeout (no 1.5 s floor).
    seen_shell.clear()
    phone.shell = lambda cmd, timeout=20: (
        seen_shell.append(float(timeout)),
        "com.instagram.android/.MainActivity\n" if "resolve-activity" in cmd else "Starting: Intent",
    )[1]
    vpn.start_recovery_app(phone, "com.instagram.android", 11, timeout=0.4)
    assert seen_shell and all(t <= 0.4 + 1e-6 for t in seen_shell)


def test_h4_vpn_start_recovery_app_invalidates_stale_cache_on_adb_error_and_rejects_bad_output() -> None:
    phone = object.__new__(AdbPhone)
    phone.serial = "0953925324001286"
    phone._component_cache = {(11, "com.instagram.android"): "com.instagram.android/.StaleActivity"}
    cmds: list[str] = []

    def fake_shell(cmd: str, timeout: float = 20) -> str:
        cmds.append(cmd)
        if ".StaleActivity" in cmd:
            raise AdbError(["adb"], 1, "transient stale failure")
        if "resolve-activity" in cmd:
            return "com.instagram.android/.FreshActivity\n"
        if ".FreshActivity" in cmd:
            return "Starting: Intent { cmp=com.instagram.android/.FreshActivity }"
        return ""

    phone.shell = fake_shell
    vpn.start_recovery_app(phone, "com.instagram.android", 11, timeout=5.0)
    assert phone._component_cache[(11, "com.instagram.android")] == "com.instagram.android/.FreshActivity"
    assert any(".StaleActivity" in c for c in cmds)
    assert any(".FreshActivity" in c for c in cmds)

    # Empty output or SecurityException must fail (never silently succeed).
    phone._component_cache = {}
    for bad_out in ("", "SecurityException: Permission Denial", "Unable to resolve intent", "User 11 not running"):
        phone.shell = lambda cmd, timeout=20, bo=bad_out: (
            "com.instagram.android/.MainActivity\n" if "resolve-activity" in cmd else bo
        )
        with pytest.raises(RuntimeError):
            vpn.start_recovery_app(phone, "com.instagram.android", 11, timeout=5.0)
        assert (11, "com.instagram.android") not in phone._component_cache


# ---------------------------------------------------------------------------
# 6. reconnect.py — H-N7
# ---------------------------------------------------------------------------


def test_hn7_samsung_detection_cache_stripping_shell_verify_guard_and_lan_mdns_exclusion(tmp_path: Path) -> None:
    for tok in ("SM_S918B", "sm-s928b", "Galaxy_S25", "adb-SM-S936B-abc"):
        assert _is_forbidden_target(tok) is True, tok
        assert _is_forbidden_model(tok) is True, tok

    # Cache strips forbidden entries even when device_model is Infinix.
    cache = tmp_path / "transports.json"
    cache.write_text(
        json.dumps({"transports": ["192.168.1.67:46501", "SM-S936B", "192.168.1.8:5555"], "device_model": "Infinix_X6815D"}),
        encoding="utf-8",
    )
    assert load_transport_cache(cache) == (["192.168.1.8:5555"], "Infinix_X6815D")
    save_transport_cache(cache, ["Galaxy_S25", "192.168.1.67:5555", "192.168.1.9:5555"], device_model="Infinix_X6815D")
    assert json.loads(cache.read_text(encoding="utf-8"))["transports"] == ["192.168.1.9:5555", "192.168.1.8:5555"]

    # _matches_this_phone refuses forbidden target BEFORE allow_shell_verify runs `shell getprop`.
    shell_calls: list[tuple[str, ...]] = []
    rec = Reconnector(tmp_path / "adb.exe", allow_shell_verify=True)
    rec._adb = lambda *args, **kw: (shell_calls.append(args), (0, "0953925324001286"))[1]
    rec.devices = lambda: {"SM-S936B": "device", "192.168.1.67:5555": "device"}
    rec.devices_long = lambda: {}
    assert rec._matches_this_phone("SM-S936B", usb_serial="0953925324001286")[0] is False
    assert rec._matches_this_phone("192.168.1.67:5555", usb_serial="0953925324001286")[0] is False
    assert shell_calls == []

    # find_on_lan_5555 excludes foreign/Samsung mDNS IPs even when usb_serial == "".
    probed: list[list[str]] = []
    rec_lan = Reconnector(tmp_path / "adb.exe", lan_scan=True)
    rec_lan.devices_long = lambda: {"192.168.1.77:41234": {"state": "device", "model": "SM_S936B"}}
    rec_lan.mdns_services = lambda: [
        Service("adb-SM-S928B-abc", "_adb-tls-connect._tcp", "192.168.1.88:41111"),
        Service("adb-GalaxyPhone-xyz", "_adb-tls-connect._tcp", "192.168.1.89:41112"),
    ]
    rec_lan.find_on_lan_5555(
        "192.168.1.52:5555",
        usb_serial="",
        arp_hosts_fn=lambda _p: ["192.168.1.77", "192.168.1.88", "192.168.1.89", "192.168.1.12"],
        probe_fn=lambda ips, timeout=0.35: (probed.append(list(ips)), [])[1],
    )
    all_probed = {ip for batch in probed for ip in batch}
    assert "192.168.1.77" not in all_probed
    assert "192.168.1.88" not in all_probed
    assert "192.168.1.89" not in all_probed
    assert "192.168.1.12" in all_probed


# ---------------------------------------------------------------------------
# 7. window.py — H-N8
# ---------------------------------------------------------------------------


def test_hn8_pid_alive_sets_64bit_ctypes_argtypes_and_restype(monkeypatch) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ctypes check")
    from ctypes import wintypes

    high_handle = (1 << 40) + 0x1234
    closed_handles: list[int] = []

    class _Fn:
        def __init__(self, impl):
            self.impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.impl(*args)

    open_fn = _Fn(lambda access, inherit, pid: high_handle)

    def _get_exit(handle, code_ptr):
        assert handle == high_handle
        ctypes.cast(code_ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = 259
        return 1

    exit_fn = _Fn(_get_exit)
    close_fn = _Fn(lambda handle: (closed_handles.append(handle), 1)[1])
    fake_k32 = SimpleNamespace(OpenProcess=open_fn, GetExitCodeProcess=exit_fn, CloseHandle=close_fn)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: fake_k32)

    assert window._pid_alive(4242) is True
    assert open_fn.argtypes == (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    assert open_fn.restype is wintypes.HANDLE
    assert exit_fn.argtypes == (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    assert exit_fn.restype is wintypes.BOOL
    assert close_fn.argtypes == (wintypes.HANDLE,)
    assert close_fn.restype is wintypes.BOOL
    assert closed_handles == [high_handle]


# ---------------------------------------------------------------------------
# 8. cli.py — H-N4
# ---------------------------------------------------------------------------


def test_hn4_setup_vpn_finally_restores_always_on_under_phone_cleanup(monkeypatch) -> None:
    clock = {"t": datetime(2026, 12, 16, 9, 59, tzinfo=WIB)}
    guard = WindowGuard(clock=lambda: clock["t"], mode="post", allow_outside=False)
    phone = FakePhone(guard=guard)

    def _abort_after_window_close(_phone, _user):
        clock["t"] = datetime(2026, 12, 16, 10, 5, tzinfo=WIB)
        raise OutsideWindow("window closed mid-rebuild")

    monkeypatch.setattr(cli, "_wake_screen", lambda _p: None)
    monkeypatch.setattr(vpn, "clear_lockdown", lambda _p, _u: None)
    monkeypatch.setattr(vpn, "reset_sfa", _abort_after_window_close)

    chameleon = SimpleNamespace(proxy=lambda _pid: {"host": "1.2.3.4", "port": 1080})
    with pytest.raises(OutsideWindow):
        cli.setup_vpn(phone, None, chameleon, SimpleNamespace(serial="fake:5555"), 11, "px1", lambda _e: None, wait_s=1.0)

    # Despite OutsideWindow, finally ran always_on inside _phone_cleanup(phone).
    assert any("always_on_vpn_lockdown 1" in c for c in phone.commands)
    assert any(f"always_on_vpn_app {vpn.SFA_PACKAGE}" in c for c in phone.commands)


# ---------------------------------------------------------------------------
# 9. spaces.py — H-C17-2
# ---------------------------------------------------------------------------


def test_hc17_2_spaces_fatal_stops_strict_keyguard_no_chained_swipe_and_deadline_clamp() -> None:
    # 1. Fatal stops propagate from _keyguard_showing and wake_screen_stealth.
    p_fatal = FakePhone(guard=fake_guard())
    p_fatal.focused_window = lambda: (_ for _ in ()).throw(OutsideWindow("closed"))
    with pytest.raises(OutsideWindow):
        spaces._keyguard_showing(p_fatal)
    with pytest.raises(OutsideWindow):
        spaces.wake_screen_stealth(p_fatal)

    # 2. Generic `showing=true` (e.g. StatusBar) does NOT trigger keyguard; keyguard+showing=true DOES.
    assert spaces._policy_indicates_keyguard("mStatusBar window=StatusBar showing=true\nisKeyguardShowing=false\n") is False
    assert spaces._policy_indicates_keyguard("mKeyguardDelegate showing=true\n") is True
    assert spaces._policy_indicates_keyguard("isStatusBarKeyguard=true\n") is True

    # 3. Unlocked notification shade runs ONLY `cmd statusbar collapse` (never chained, never swiped).
    class _ShadeBatchPhone:
        SUPPORTS_SHELL_BATCH = True

        def __init__(self) -> None:
            self.calls: list[str] = []
            self.collapsed = False

        def shell(self, command: str, timeout: float = 20) -> str:
            self.calls.append(command)
            if command.strip() == "cmd statusbar collapse":
                self.collapsed = True
                return ""
            out: list[str] = []
            for p in [x.strip() for x in command.split(";")]:
                if p.startswith("echo "):
                    out.append(p[5:].strip())
                elif "mCurrentFocus" in p:
                    out.append(
                        "mCurrentFocus=Window{u11 com.google.android.youtube/.Main}"
                        if self.collapsed
                        else "mCurrentFocus=Window{u0 NotificationShade}"
                    )
                elif "dumpsys window policy" in p:
                    out.append("mStatusBar showing=true\nisKeyguardShowing=false")
            return "\n".join(out)

    p_shade = _ShadeBatchPhone()
    spaces.wake_screen_stealth(p_shade, user_id=11, sleep=lambda _s: None)
    assert "cmd statusbar collapse" in p_shade.calls
    assert not any("input swipe" in c for c in p_shade.calls)
    assert not any("cmd statusbar collapse" in c and "input swipe" in c for c in p_shade.calls)

    # 4. Locked keyguard collapses first, re-checks, THEN swipes separately (never chained with collapse).
    class _LockedBatchPhone:
        SUPPORTS_SHELL_BATCH = True

        def __init__(self) -> None:
            self.calls: list[str] = []
            self.timeouts: list[float] = []
            self.swiped = False

        def shell(self, command: str, timeout: float = 20) -> str:
            self.calls.append(command)
            self.timeouts.append(float(timeout))
            if "input swipe" in command:
                self.swiped = True
                return ""
            out: list[str] = []
            for p in [x.strip() for x in command.split(";")]:
                if p.startswith("echo "):
                    out.append(p[5:].strip())
                elif "mCurrentFocus" in p:
                    out.append("mCurrentFocus=Window{u11 Keyguard}" if not self.swiped else "mCurrentFocus=Window{u11 App}")
                elif "dumpsys window policy" in p:
                    out.append("isKeyguardShowing=true" if not self.swiped else "isKeyguardShowing=false")
                elif "screen_off_timeout" in p and " get " in p:
                    out.append("30000")
            return "\n".join(out)

    p_lock = _LockedBatchPhone()
    sleeps: list[float] = []
    now = [10.0]
    prev = spaces.wake_screen_stealth(
        p_lock,
        user_id=11,
        extend_timeout_ms=120_000,
        sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s))[1],
        deadline=10.3,
        clock=lambda: now[0],
    )
    assert prev == "30000"
    assert "cmd statusbar collapse" in p_lock.calls
    assert "input swipe 540 1900 540 600 250" in p_lock.calls
    assert not any("cmd statusbar collapse" in c and "input swipe" in c for c in p_lock.calls)
    assert all(t <= 0.3 + 1e-6 for t in p_lock.timeouts)
    assert all(s <= 0.3 + 1e-6 for s in sleeps)


# ---------------------------------------------------------------------------
# 10. probe_device.py & probe_recovery.py — C-N5, C-C10-2, H14
# ---------------------------------------------------------------------------


def test_cn5_lookalike_restricted_to_ocr_and_youtube_never_overwrites_confirmed_wrong_a11y_handle() -> None:
    # 1. Plain a11y lookalike node (@vtuberscllps9o) must NOT match @vtubersclips90 via _OCR_LOOKALIKE_TRANS.
    a11y_lookalike = [Element(text="@vtuberscllps9o", resource_id="com.google.android.youtube:id/handle", bounds=(40, 200, 400, 260))]
    assert probe_device._match_ocr_handle_in_header(
        a11y_lookalike, height=2460, max_y_frac=0.60, expected_handle="vtubersclips90"
    ) is None
    assert probe_device._extract_youtube_handle_robust(
        a11y_lookalike, 2460, expected_handle="vtubersclips90"
    ) == "@vtuberscllps9o"

    # Lookalike spoofing (@vtuberscllps9o) is ALSO rejected on vision:ocr (exact-only OCR from slot-swap [RT]);
    # only RapidOCR whitespace between "@" and handle (@ vtubersclips90) is normalized.
    ocr_lookalike = [Element(text="@vtuberscllps9o", resource_id="vision:ocr", bounds=(40, 200, 400, 260))]
    assert probe_device._match_ocr_handle_in_header(
        ocr_lookalike, height=2460, max_y_frac=0.60, expected_handle="vtubersclips90"
    ) is None
    ocr_space = [Element(text="@ vtubersclips90", resource_id="vision:ocr", bounds=(40, 200, 400, 260))]
    assert probe_device._extract_youtube_handle_robust(
        ocr_space, 2460, expected_handle="vtubersclips90"
    ) == "@vtubersclips90"

    # 2. _read_youtube_identity_only: View channel returns confirmed wrong a11y handle @wrongaccount;
    #    You-tab OCR mentioning @vtubersclips90 MUST NOT overwrite it -> verify_probe_account fails closed!
    you_els = [
        Element(text="Wrong Channel", bounds=(40, 200, 400, 260)),
        Element(text="View channel", bounds=(40, 340, 320, 400), clickable=True),
    ]
    channel_wrong_a11y = [
        Element(text="Edit channel", bounds=(700, 900, 950, 960)),
        Element(text="@wrongaccount", bounds=(100, 300, 500, 360)),
    ]
    you_ocr_poison = [
        *you_els,
        Element(text="shoutout @vtubersclips90", resource_id="vision:ocr", bounds=(40, 280, 600, 330)),
    ]
    nav = {"page": "you"}

    class _YTScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return channel_wrong_a11y if nav["page"] == "channel" else you_els

        def press_back(self):
            nav["page"] = "you"

    screen = _YTScreen()
    phone = SimpleNamespace(shell=lambda cmd: str(probe_device.PINNED_USER) if cmd == "am get-current-user" else "")

    def safe_tap(el):
        if el.says("View channel"):
            nav["page"] = "channel"
            return True
        return False

    driver = SimpleNamespace(phone=phone, screen=screen, check_environment=lambda _e=None: None, safe_tap=safe_tap, sleep=lambda _s: None)
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube", user=probe_device.PINNED_USER, account_handle="vtubersclips90"),
        driver=driver,
        phone=phone,
        screen=screen,
        poster=SimpleNamespace(_open_you=lambda: None, _channel_in=lambda _e, _h: "Wrong Channel", _clear_dialog=lambda _e: False, _back_to_feed=lambda: None),
        _with_optional_ocr=lambda fn: (fn(channel_wrong_a11y if nav["page"] == "channel" else you_ocr_poison), [], True),
    )
    got_handle, _, _ = probe_device._read_youtube_identity_only(worker, expected_handle="vtubersclips90")
    assert got_handle == "@wrongaccount"
    with pytest.raises(SessionCutoff) as exc:
        probe_device.verify_probe_account(worker)
    assert exc.value.reason_code == "account_guard"


@pytest.mark.parametrize(
    "exc",
    [
        OutsideWindow("closed"),
        LockHeld("busy"),
        AdbLinkLostError(["adb"], 1, "lost", dead_s=125.0),
        NonRecoverableStop("captcha", scope="brand", kind="captcha"),
        SessionCutoff("thermal_pause", "hot"),
        AbortPost("abort"),
        RobotError("robot err"),
    ],
)
def test_cc10_2_read_screen_ocr_reraises_fatal_stops(exc: Exception) -> None:
    worker_with_ocr = SimpleNamespace(_with_optional_ocr=lambda _fn: (_ for _ in ()).throw(exc))
    screen_ok = SimpleNamespace(elements=lambda *, force_ocr=False: [])
    with pytest.raises(type(exc)):
        probe_device._read_screen_ocr(worker_with_ocr, screen_ok)

    worker_no_ocr = SimpleNamespace()
    screen_boom = SimpleNamespace(elements=lambda *, force_ocr=False: (_ for _ in ()).throw(exc))
    with pytest.raises(type(exc)):
        probe_device._read_screen_ocr(worker_no_ocr, screen_boom)


def test_h14_open_pinned_usb_verifies_hardware_and_stop_user11_fails_closed(monkeypatch) -> None:
    # 1. open_pinned_usb_phone sets verify_identity_on_relink=True and calls verify_hardware_identity().
    inv = f"List of devices attached\n{probe_device.PINNED_USB_SERIAL} device model:{probe_device.PINNED_MODEL}\n"

    def fake_run_ok(cmd, **_kw):
        if cmd[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=inv, stderr="")
        if cmd[-1] == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{probe_device.PINNED_USB_SERIAL}\n", stderr="")
        if cmd[-1] == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="Infinix X6815D\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run_ok)
    phone = probe_device.open_pinned_usb_phone(Path("adb"), SimpleNamespace(check=lambda _a="": None))
    assert phone._verify_identity_on_relink is True

    # Spoofed ro.product.model must fail closed at open_pinned_usb_phone!
    def fake_run_spoof(cmd, **_kw):
        if cmd[-1] == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="SM-S936B\n", stderr="")
        return fake_run_ok(cmd, **_kw)

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run_spoof)
    with pytest.raises(SessionCutoff) as exc:
        probe_device.open_pinned_usb_phone(Path("adb"), SimpleNamespace(check=lambda _a="": None))
    assert exc.value.reason_code == "device_guard"

    # 2. _stop_user11_verified fails closed on exception, empty output, and unparseable output, and re-raises fatal stops.
    wall = datetime(2026, 12, 16, 2, 0, tzinfo=WIB)
    for bad_shell in (
        lambda cmd, timeout=8: "",
        lambda cmd, timeout=8: "WARNING: daemon restarted\n",
        lambda cmd, timeout=8: (_ for _ in ()).throw(AdbError(["adb"], 1, "hiccup")),
    ):
        stub = SimpleNamespace(stop_user=lambda _u: "", shell=bad_shell)
        with pytest.raises(RuntimeError):
            probe_recovery._stop_user11_verified(stub, now=lambda: wall, sleep=lambda _s: None)

    for fatal_exc in (OutsideWindow("closed"), AdbLinkLostError(["adb"], 1, "lost", dead_s=130.0), SessionCutoff("device_guard", "bad")):
        stub_fatal = SimpleNamespace(stop_user=lambda _u: "", shell=lambda cmd, timeout=8, e=fatal_exc: (_ for _ in ()).throw(e))
        with pytest.raises(type(fatal_exc)):
            probe_recovery._stop_user11_verified(stub_fatal, now=lambda: wall, sleep=lambda _s: None)


def test_cn2_instagram_window_never_matches_android_slash_and_probe_device_passes_raw_systemui() -> None:
    # C-N2 residual: `com.instagram.android/...` must NEVER match `_SYSTEM_DIALOG_WINDOW_RE`.
    ig_focus = "mCurrentFocus=Window{abc u11 com.instagram.android/com.instagram.mainactivity.InstagramMainActivity}"
    ig_phone = SimpleNamespace(focused_window=lambda: ig_focus, shell=lambda _c, **_kw: (_ for _ in ()).throw(AssertionError("raw adb tap forbidden")))
    for el in (
        Element(text="Close app", resource_id="", bounds=(100, 1000, 400, 1100), clickable=True),
        Element(text="OK", resource_id="android:id/button1", bounds=(100, 1000, 400, 1100), clickable=True),
    ):
        assert popups._confirm_direct_adb_tap(ig_phone, el, seen=[el]) is False

    # Real Android system window (`android/...`) MUST still match.
    sys_phone = SimpleNamespace(focused_window=lambda: "mCurrentFocus=Window{1 u0 android/com.android.internal.app.ResolverActivity}")
    sys_btn = Element(text="Close app", resource_id="android:id/aerr_close", bounds=(100, 1000, 400, 1100), clickable=True)
    assert popups._confirm_direct_adb_tap(sys_phone, sys_btn, seen=[sys_btn]) is True

    # H-C17-1 residual: probe_device._read_youtube_identity_only passes unfiltered raw elements to check_environment.
    you_els = [
        Element(text="Channel", bounds=(40, 200, 400, 260)),
        Element(text="View channel", bounds=(40, 340, 320, 400), clickable=True),
    ]
    pin_els = [
        Element(resource_id="com.android.systemui:id/keyguard_pin_view", bounds=(0, 0, 1080, 2460)),
    ]
    seen_env: list[list[Element]] = []
    state = {"tapped": False}

    class _PinScreen:
        def size(self):
            return (1080, 2460)

        def elements(self):
            return pin_els if state["tapped"] else you_els

        def press_back(self):
            state["tapped"] = False

    def _check_env(els=None):
        if els is not None:
            seen_env.append(list(els))
            if any("keyguard_pin" in (e.resource_id or "") for e in els):
                raise NonRecoverableStop("screen locked with PIN", scope="phone", kind="needs_human")

    def _safe_tap(el):
        if el.says("View channel"):
            state["tapped"] = True
            return True
        return False

    scr = _PinScreen()
    phone = SimpleNamespace(shell=lambda cmd: str(probe_device.PINNED_USER) if cmd == "am get-current-user" else "")
    drv = SimpleNamespace(phone=phone, screen=scr, check_environment=_check_env, safe_tap=_safe_tap, sleep=lambda _s: None)
    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="youtube", user=probe_device.PINNED_USER, account_handle="vtubersclips90"),
        driver=drv,
        phone=phone,
        screen=scr,
        poster=SimpleNamespace(_open_you=lambda: None, _channel_in=lambda _e, _h: "Channel", _clear_dialog=lambda _e: False, _back_to_feed=lambda: None),
    )
    with pytest.raises(NonRecoverableStop, match="PIN"):
        probe_device._read_youtube_identity_only(worker, expected_handle="vtubersclips90")
    assert any(any(e.resource_id == "com.android.systemui:id/keyguard_pin_view" for e in batch) for batch in seen_env)

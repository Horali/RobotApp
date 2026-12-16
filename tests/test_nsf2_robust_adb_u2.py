"""Targeted regression tests for ADB, mDNS, uiautomator2, and ANR robustness."""

from __future__ import annotations

import http.client
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import popups, ui
from robotapp.adb import AdbError, AdbLinkLostError, AdbPhone, _link_lost
from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, fake_guard
from robotapp.reconnect import Reconnector
from robotapp.warmup.base import SessionCutoff
from robotapp.window import LockHeld, OutsideWindow

SIMPLE_XML = '<hierarchy><node text="Home" content-desc="" resource-id="" bounds="[0,0][100,100]" enabled="true" clickable="true"/></hierarchy>'


def _make_u2_class(name: str, body: dict):
    cls = type(name, (), body)
    cls.__module__ = "uiautomator2"
    return cls


def test_u2_recovers_from_remote_disconnected_on_same_serial(monkeypatch):
    attached: list[str] = []
    stops: list[bool] = []
    fake_u2 = ModuleType("uiautomator2")

    def make_dead_dev():
        def dump_hierarchy(self):
            raise http.client.RemoteDisconnected("Remote end closed connection without response")

        def stop_uiautomator(self, wait=False):
            stops.append(bool(wait))

        return _make_u2_class("DeadDevice", {"dump_hierarchy": dump_hierarchy, "stop_uiautomator": stop_uiautomator})()

    def make_live_dev():
        return _make_u2_class(
            "LiveDevice",
            {
                "dump_hierarchy": lambda self: SIMPLE_XML,
                "click": lambda self, x, y: None,
                "press": lambda self, key: None,
                "swipe": lambda self, x0, y0, x1, y1, d: None,
                "window_size": lambda self: (1080, 2460),
            },
        )()

    monkeypatch.setitem(sys.modules, "uiautomator2", fake_u2)
    monkeypatch.setattr(ui, "_attach", lambda _u2, s: attached.append(s) or make_live_dev())
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)

    phone = SimpleNamespace(serial="0953925324001286", online=lambda: True)
    screen = ui.U2Screen(make_dead_dev(), guard=fake_guard(), serial="0953925324001286", phone=phone)

    els = screen.elements()
    assert [e.text for e in els] == ["Home"]
    assert attached == ["0953925324001286"]
    assert stops == [False]


def test_u2_recovers_after_detach_and_mdns_relink(monkeypatch):
    attached: list[str] = []
    relink_calls = 0
    fake_u2 = ModuleType("uiautomator2")
    monkeypatch.setitem(sys.modules, "uiautomator2", fake_u2)
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)

    live_dev = _make_u2_class(
        "LiveMdnsDevice",
        {"dump_hierarchy": lambda self: SIMPLE_XML, "window_size": lambda self: (1080, 2460)},
    )()
    monkeypatch.setattr(ui, "_attach", lambda _u2, s: attached.append(s) or live_dev)

    dead_dev = _make_u2_class(
        "DetachedDeadDevice",
        {
            "start_uiautomator": lambda self: (_ for _ in ()).throw(
                http.client.RemoteDisconnected("Remote end closed connection without response")
            ),
            "stop_uiautomator": lambda self, wait=False: None,
        },
    )()

    class SwitchingPhone:
        serial = "192.168.1.8:43661"

        def online(self) -> bool:
            return False

        def _relink_rounds(self) -> bool:
            nonlocal relink_calls
            relink_calls += 1
            self.serial = "192.168.1.8:49999"
            return True

    driver_closed = []
    drv = SimpleNamespace(serial="192.168.1.8:43661", close=lambda: driver_closed.append(True))
    screen = ui.U2Screen(dead_dev, guard=fake_guard(), serial="192.168.1.8:43661", input_driver=drv, phone=SwitchingPhone())
    screen._attached = False

    els = screen.elements()
    assert [e.text for e in els] == ["Home"]
    assert relink_calls == 1
    assert attached == ["192.168.1.8:49999"]
    assert screen.serial == "192.168.1.8:49999"
    assert drv.serial == "192.168.1.8:49999"
    assert driver_closed == [True]


def test_sync_serial_does_not_poison_serial_when_rebind_fails_once(monkeypatch):
    fake_u2 = ModuleType("uiautomator2")
    monkeypatch.setitem(sys.modules, "uiautomator2", fake_u2)
    attempts = 0
    live_dev = _make_u2_class("ReboundDevice", {"dump_hierarchy": lambda self: SIMPLE_XML})()

    def flaky_attach(_u2, serial):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient attach failure")
        return live_dev

    monkeypatch.setattr(ui, "_attach", flaky_attach)
    old_dev = _make_u2_class("OldDevice", {"stop_uiautomator": lambda self, wait=False: None})()
    phone = SimpleNamespace(serial="192.168.1.8:49999")
    screen = ui.U2Screen(old_dev, guard=fake_guard(), serial="192.168.1.8:43661", phone=phone)

    # First sync fails transiently: serial must remain the old serial so later sync retries.
    assert screen._sync_serial() == "192.168.1.8:43661"
    assert screen.device is old_dev
    # Second sync succeeds and commits the new device + serial.
    assert screen._sync_serial() == "192.168.1.8:49999"
    assert screen.device is live_dev


def test_u2_tap_back_swipe_and_size_recover_from_remote_disconnected(monkeypatch):
    fake_u2 = ModuleType("uiautomator2")
    monkeypatch.setitem(sys.modules, "uiautomator2", fake_u2)
    monkeypatch.setattr(ui.time, "sleep", lambda _s: None)
    calls: list[str] = []

    live_dev = _make_u2_class(
        "HealthyDev",
        {
            "click": lambda self, x, y: calls.append(f"click:{x},{y}"),
            "press": lambda self, k: calls.append(f"press:{k}"),
            "swipe": lambda self, x0, y0, x1, y1, d: calls.append("swipe"),
            "window_size": lambda self: (1080, 2460),
        },
    )()
    monkeypatch.setattr(ui, "_attach", lambda _u2, _s: live_dev)

    def _boom(*_a, **_k):
        raise http.client.RemoteDisconnected("Remote end closed connection without response")

    dead_dev = _make_u2_class(
        "FlakyDev",
        {
            "click": _boom,
            "press": _boom,
            "swipe": _boom,
            "window_size": _boom,
            "start_uiautomator": _boom,
            "stop_uiautomator": lambda self, wait=False: None,
        },
    )()
    phone = SimpleNamespace(serial="0953925324001286", online=lambda: True)

    # Tap recovers when u2 is broken BEFORE dispatch (detached -> reattach fails -> rebind -> single click).
    screen_pre = ui.U2Screen(dead_dev, guard=fake_guard(), serial="0953925324001286", phone=phone)
    screen_pre._attached = False
    screen_pre.tap_xy(100, 200)
    assert calls == ["click:100,200"]

    # Tap NEVER re-dispatches a click if RemoteDisconnected happens AFTER click was sent (Post double-tap guard),
    # yet still rebinds `screen.device` so the next call uses the healthy handle.
    screen_post = ui.U2Screen(dead_dev, guard=fake_guard(), serial="0953925324001286", phone=phone)
    with pytest.raises(http.client.RemoteDisconnected):
        screen_post.tap_xy(100, 200)
    assert calls == ["click:100,200"]
    assert screen_post.device is live_dev

    # C-N4: press_back and swipe_curve NEVER re-dispatch after post-dispatch RemoteDisconnected,
    # yet still rebind `screen.device` to `live_dev` (and recover pre-dispatch when detached).
    for action in ("back", "swipe"):
        screen_pre = ui.U2Screen(dead_dev, guard=fake_guard(), serial="0953925324001286", phone=phone)
        screen_pre._attached = False
        if action == "back":
            screen_pre.press_back()
        else:
            screen_pre.swipe_curve(ui.SwipePlan(points=((500, 1800), (500, 600)), duration_s=0.3, segment_steps=4))
        screen_post = ui.U2Screen(dead_dev, guard=fake_guard(), serial="0953925324001286", phone=phone)
        with pytest.raises(http.client.RemoteDisconnected):
            if action == "back":
                screen_post.press_back()
            else:
                screen_post.swipe_curve(ui.SwipePlan(points=((500, 1800), (500, 600)), duration_s=0.3, segment_steps=4))
        assert screen_post.device is live_dev

    screen_size = ui.U2Screen(dead_dev, guard=fake_guard(), serial="0953925324001286", phone=phone)
    assert screen_size.size() == (1080, 2460)
    assert "press:back" in calls
    assert "swipe" in calls


@pytest.mark.parametrize(
    "exc",
    [
        OutsideWindow("closed"),
        LockHeld("busy"),
        NeedsHuman("captcha"),
        SessionCutoff("account_guard", "mismatch"),
        AdbLinkLostError(["adb"], 1, "offline", dead_s=125.0),
    ],
)
def test_u2_never_treats_control_or_safety_guards_as_transient(exc):
    screen = ui.U2Screen(SimpleNamespace(), guard=fake_guard(), serial="0953925324001286")
    assert screen._is_transient_u2_error(exc) is False


def test_switch_transport_does_not_self_ban_offline_same_ip_during_mdns_rotation(monkeypatch):
    rec = Reconnector(Path("adb"), clock=lambda: 0.0, lan_scan=False, expected_model="Infinix_X6815D")
    connected: list[str] = []
    disconnected: list[str] = []

    def fake_devices_long():
        rows = {
            "192.168.1.8:43661": {"state": "offline", "model": ""},
            "192.168.1.67:39349": {"state": "device", "model": "SM_S936B"},
        }
        if "192.168.1.8:49999" in connected:
            rows["192.168.1.8:49999"] = {"state": "device", "model": "Infinix_X6815D"}
        return rows

    monkeypatch.setattr(rec, "devices_long", fake_devices_long)
    monkeypatch.setattr(rec, "devices", lambda: {k: v["state"] for k, v in fake_devices_long().items()})
    monkeypatch.setattr(rec, "reconnect_offline", lambda: None)
    monkeypatch.setattr(rec, "mdns_candidates", lambda usb_serial="": ["192.168.1.67:41111", "192.168.1.8:49999"])
    monkeypatch.setattr(rec, "connect", lambda addr, timeout=3.0: connected.append(addr) or True)
    monkeypatch.setattr(rec, "disconnect", lambda addr: disconnected.append(addr))
    monkeypatch.setattr(rec, "remember", lambda _items: None)

    chosen, _pool = rec.switch_transport(
        "192.168.1.8:43661",
        configured_serial="192.168.1.8:43661",
        usb_serial="0953925324001286",
        pool=["192.168.1.8:43661"],
        expected_model="Infinix_X6815D",
    )
    assert chosen == "192.168.1.8:49999"
    # Samsung IP must stay forbidden; our own IP must NOT be self-banned.
    assert "192.168.1.67:41111" not in connected
    assert "192.168.1.8:49999" in connected


def test_switch_transport_recovers_mdns_alias_via_reconnect_offline_without_adb_disconnect(monkeypatch):
    alias = "adb-0953925324001286-5g4Eab._adb-tls-connect._tcp"
    rec = Reconnector(Path("adb"), clock=lambda: 0.0, lan_scan=False, expected_model="Infinix_X6815D")
    state = {"online": False}
    disconnects: list[str] = []

    def fake_reconnect_offline():
        state["online"] = True

    def fake_devices_long():
        return {alias: {"state": "device" if state["online"] else "offline", "model": "Infinix_X6815D"}}

    monkeypatch.setattr(rec, "devices_long", fake_devices_long)
    monkeypatch.setattr(rec, "devices", lambda: {k: v["state"] for k, v in fake_devices_long().items()})
    monkeypatch.setattr(rec, "reconnect_offline", fake_reconnect_offline)
    monkeypatch.setattr(rec, "disconnect", lambda addr: disconnects.append(addr))
    monkeypatch.setattr(rec, "remember", lambda _items: None)

    chosen, _pool = rec.switch_transport(alias, usb_serial="0953925324001286", expected_model="Infinix_X6815D")
    assert chosen == alias
    assert disconnects == []


def test_start_app_does_not_lie_not_installed_on_adb_error_and_uses_pm_list_fallback(monkeypatch):
    # Case 1: All shell attempts fail with AdbError -> must raise AdbError, not "not installed".
    phone_err = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    t = {"now": 0.0}
    monkeypatch.setattr(adb_mod.time, "monotonic", lambda: t["now"])
    monkeypatch.setattr(adb_mod.time, "sleep", lambda s: t.__setitem__("now", t["now"] + max(s, 30.0)))
    monkeypatch.setattr(phone_err, "shell", lambda cmd, timeout=30: (_ for _ in ()).throw(AdbError(["adb"], 1, "device offline")))

    with pytest.raises(AdbError):
        phone_err.start_app("com.instagram.android", user=11)

    # Case 2: resolve-activity + dumpsys empty on cold User 11, but `pm list packages --user 11` confirms installed -> intent launch succeeds!
    phone_cold = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    t["now"] = 0.0
    cmds: list[str] = []

    def fake_shell(cmd: str, timeout: int = 30) -> str:
        cmds.append(cmd)
        if cmd == "pm list packages --user 11 com.instagram.android":
            return "package:com.instagram.android\n"
        if cmd.startswith("am start --user 11 -a android.intent.action.MAIN"):
            return "Starting: Intent { act=android.intent.action.MAIN cat=[android.intent.category.LAUNCHER] pkg=com.instagram.android }"
        return ""

    monkeypatch.setattr(phone_cold, "shell", fake_shell)
    out = phone_cold.start_app("com.instagram.android", user=11)
    assert "Starting: Intent" in out
    assert any("pm list packages --user 11 com.instagram.android" in c for c in cmds)


def test_link_lost_matches_extended_transport_errors():
    for msg in (
        "adb: device not found",
        "Broken pipe",
        "Connection reset by peer",
        "daemon not running; starting now",
        "Remote end closed connection without response",
    ):
        assert _link_lost(msg), msg


def test_process_system_anr_uses_direct_adb_tap_when_phone_attached():
    phone = FakePhone(guard=fake_guard())
    seen = [
        ui.Element("Process system isn't responding", "", "android:id/alertTitle", (96, 1112, 984, 1195), False, True),
        ui.Element("Close app", "", "android:id/aerr_close", (48, 1240, 1032, 1384), True, True),
        ui.Element("Wait", "", "android:id/aerr_wait", (48, 1384, 1032, 1528), True, True),
    ]
    tapped: list[str] = []
    screen = SimpleNamespace(tap=lambda e: tapped.append(e.text), press_back=lambda: None, phone=phone)
    done = popups.auto_dismiss_system_popup(screen, seen, sleep=lambda _s: None, phone=phone)
    assert done == "android_anr: wait"
    assert tapped == []
    assert "input tap 540 1456" in phone.commands


def test_auto_dismiss_ignores_app_feed_captions_without_system_dialog_ids():
    phone = FakePhone(guard=fake_guard())
    feed_screen = [
        ui.Element("my phone isn't responding lol", "", "com.zhiliaoapp.musically:id/desc", (40, 1800, 900, 1950), False, True),
        ui.Element("Wait", "", "com.zhiliaoapp.musically:id/comment", (40, 2000, 300, 2100), True, True),
    ]
    tapped: list[str] = []
    screen = SimpleNamespace(tap=lambda e: tapped.append(e.text), press_back=lambda: tapped.append("BACK"), phone=phone)
    assert popups.auto_dismiss_system_popup(screen, feed_screen, sleep=lambda _s: None, phone=phone) is None
    assert tapped == []
    assert phone.commands == []


def test_reconnector_blocks_samsung_before_connect_and_normalizes_model_spaces(monkeypatch):
    rec = Reconnector(Path("adb"), clock=lambda: 0.0, lan_scan=False, expected_model="Infinix X6815D")
    ran: list[tuple[str, ...]] = []
    monkeypatch.setattr(rec, "_adb", lambda *args, timeout=5.0: (ran.append(args), (0, ""))[1])

    assert rec.connect("192.168.1.67:39349") is False
    assert rec.connect("RRCY1032Y6F") is False
    assert ran == []

    ok, _ = rec._matches_this_phone(
        "192.168.1.8:5555",
        long_map={"192.168.1.8:5555": {"state": "device", "model": "Infinix_X6815D"}},
    )
    assert ok is True


def test_start_app_falls_through_to_launcher_intent_on_error_output_and_timeout_trips_link_lost(monkeypatch):
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard())
    cmds: list[str] = []

    def fake_shell(cmd: str, timeout: int = 30) -> str:
        cmds.append(cmd)
        if cmd.startswith("cmd package resolve-activity"):
            return "com.instagram.android/.BrokenActivity\n"
        if "-n 'com.instagram.android/.BrokenActivity'" in cmd:
            return "Error: Activity class {com.instagram.android/.BrokenActivity} does not exist."
        if "-a android.intent.action.MAIN" in cmd:
            return "Starting: Intent { pkg=com.instagram.android }"
        return ""

    monkeypatch.setattr(phone, "shell", fake_shell)
    out = phone.start_app("com.instagram.android", user=11)
    assert "Starting: Intent" in out
    assert any("-a android.intent.action.MAIN" in c for c in cmds)

    # TimeoutExpired advances link_dead_seconds and trips AdbLinkLostError once over limit.
    clock = {"t": 0.0}
    phone2 = AdbPhone(Path("adb"), "0953925324001286", guard=fake_guard(), link_dead_limit_s=60.0, clock=lambda: clock["t"])
    monkeypatch.setattr(
        adb_mod.subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(["adb"], 5)),
    )
    with pytest.raises(subprocess.TimeoutExpired):
        phone2._run(["shell", "echo hi"], timeout=5)
    clock["t"] = 65.0
    with pytest.raises(AdbLinkLostError):
        phone2._run(["shell", "echo hi"], timeout=5)

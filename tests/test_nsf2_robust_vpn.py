"""Targeted regression tests for VPN false-drop prevention and in-run/rebuild recovery."""

from __future__ import annotations

import http.client
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli, recovery, vpn
from robotapp.adb import AdbPhone
from robotapp.fake import FakePhone, fake_guard
from robotapp.ui import Element

SFA = vpn.SFA_PACKAGE
UID_LIST = "package:io.nekohasekai.sfa uid:1110238"
UID_PS = "UID ARGS\n1110238 io.nekohasekai.sfa"
USER11_VPN = (
    "NetworkAgentInfo{network{267} ni{VPN CONNECTED extra: } InterfaceName: tun0 "
    "Uids: <{1100000-1199999}> OwnerUid: 1110238 AdminUids: [1110238]}"
)


def _bare_adb_phone() -> AdbPhone:
    phone = object.__new__(AdbPhone)
    phone.serial = "adb-0953925324001286-5g4Eab._adb-tls-connect._tcp"
    phone._component_cache = {}
    phone._batch_shell_supported = True
    return phone


def test_vpn_state_retries_transient_empty_batch_under_tight_deadline(monkeypatch):
    phone = _bare_adb_phone()
    calls = 0

    def flaky_batch(_phone, cmds, timeout=20):
        nonlocal calls
        calls += 1
        assert 0 < timeout <= 1.5
        if calls == 1:
            return None  # simulate slow first Windows ADB round-trip
        return [USER11_VPN, SFA, "1", UID_LIST, UID_PS]

    monkeypatch.setattr(vpn, "batch_shell", flaky_batch)
    state = vpn.vpn_state(phone, 11, deadline=time.monotonic() + 1.5)
    assert calls == 2
    assert vpn.vpn_ready(state) is True


def test_in_run_recovery_uses_windows_safe_user_timeout_for_live_adb_phone(monkeypatch):
    """Regression for nd_ig_2: 0.5 s timeout on `am get-current-user` killed a healthy VPN."""
    phone = _bare_adb_phone()
    timeouts: list[float] = []

    def fake_shell(command: str, timeout: float = 20) -> str:
        if command == "am get-current-user":
            timeouts.append(float(timeout))
            assert float(timeout) >= 2.0
            return "11\n"
        return ""

    phone.shell = fake_shell
    monkeypatch.setattr(
        vpn,
        "vpn_state",
        lambda _p, _u, deadline=None: {
            "up": True,
            "sfa_alive": True,
            "always_on_app": SFA,
            "lockdown": True,
            "detail": USER11_VPN,
        },
    )
    events: list[dict] = []
    ok = cli.ensure_vpn(phone, None, None, None, 11, "", events.append, in_run=True)
    assert ok is True
    assert timeouts and all(t >= 2.0 for t in timeouts)
    assert any(ev.get("name") == "vpn ok" for ev in events)


def test_recovery_foreground_floors_timeout_and_falls_back_to_top_resumed(monkeypatch):
    """Regression for nsf2_tt_seed3: 0.6 s timeout caused false vpn_resume_failed."""
    phone = _bare_adb_phone()
    seen_timeouts: list[float] = []

    def fake_batch(_phone, cmds, timeout=20):
        seen_timeouts.append(float(timeout))
        return [
            "mCurrentFocus=null",
            "topResumedActivity=ActivityRecord{abc u11 com.zhiliaoapp.musically/.MainActivity t1}",
        ]

    monkeypatch.setattr(vpn, "batch_shell", fake_batch)
    assert vpn.recovery_foreground(phone, 0.6) == ("com.zhiliaoapp.musically", 11)
    assert len(seen_timeouts) == 1 and 0 < seen_timeouts[0] <= 0.6

    # NotificationShade in mCurrentFocus must NEVER be masked by topResumedActivity.
    monkeypatch.setattr(
        vpn,
        "batch_shell",
        lambda _p, _c, timeout=20: [
            "mCurrentFocus=Window{123 u0 NotificationShade}",
            "topResumedActivity=ActivityRecord{abc u11 com.zhiliaoapp.musically/.MainActivity t1}",
        ],
    )
    assert vpn.recovery_foreground(phone, 0.6) == ("com.android.systemui", 0)


def test_vpn_failure_snapshot_batches_probes_on_adb_phone(monkeypatch):
    phone = _bare_adb_phone()
    batched_calls: list[tuple[list[str], float]] = []

    def fake_batch(_phone, cmds, timeout=20):
        batched_calls.append((list(cmds), float(timeout)))
        return [
            "11",
            "User 11 active services:\n  * ServiceRecord{1 u11 io.nekohasekai.sfa/.bg.VPNService}\n    app=ProcessRecord{a 9001:io.nekohasekai.sfa/u11a238}\n    isForeground=true",
            "pid=9001 reason=11",
            USER11_VPN,
        ]

    monkeypatch.setattr(vpn, "batch_shell", fake_batch)
    snap = vpn.vpn_failure_snapshot(phone, 11)
    assert len(batched_calls) == 1
    assert batched_calls[0][1] >= 4.0
    assert snap["current_user"] == 11
    assert snap["service"] == {"present": True, "pid": 9001, "foreground": True}
    assert "VPN CONNECTED" in snap["connectivity"]


def test_tap_start_non_deadline_refocus_handles_tuple_fore_app():
    """Regression for cli.py:893 where `(phone.fore_app() or '').lower()` crashed on tuple."""
    started: list[tuple[str, int]] = []
    phone = SimpleNamespace(
        fore_app=lambda: ("com.transsion.XOSLauncher", 11),
        start_app=lambda pkg, user: started.append((pkg, user)),
    )
    screen = SimpleNamespace(elements=lambda: [Element(text="Home screen")])
    events: list[dict] = []
    cli._tap_start_if_present(screen, events.append, phone=phone, user=11)
    assert started == [(SFA, 11)]
    assert any(ev.get("name") == "refocused" for ev in events)


def test_tap_start_deadline_fast_path_clears_vpn_permission_and_taps_dashboard_then_start(monkeypatch):
    phone = _bare_adb_phone()
    tapped: list[str] = []
    phone.shell = lambda cmd, timeout=20: tapped.append(cmd) or ""

    frames = iter([
        [
            Element(text="Connection request", bounds=(80, 900, 900, 1000), enabled=True),
            Element(text="OK", bounds=(700, 1300, 900, 1420), enabled=True, clickable=True),
        ],
        [
            Element(text="Profiles", bounds=(100, 100, 300, 200), enabled=True),
            Element(text="Dashboard", bounds=(100, 2200, 340, 2320), enabled=True, clickable=True),
        ],
        [
            Element(desc="Start", bounds=(912, 1932, 984, 2004), enabled=True, clickable=False),
        ],
    ])
    fore_seq = iter([("com.android.vpndialogs", 11), (SFA, 11), (SFA, 11), (SFA, 11)])
    monkeypatch.setattr(vpn, "recovery_foreground", lambda *_a: next(fore_seq, (SFA, 11)))
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)

    screen = SimpleNamespace(elements=lambda: next(frames))
    events: list[dict] = []
    cli._tap_start_if_present(screen, events.append, phone=phone, user=11, deadline=time.monotonic() + 8.0)

    assert tapped == ["input tap 800 1360", "input tap 220 2260", "input tap 948 1968"]
    assert [ev["label"] for ev in events] == ["OK (VPN permission)", "Dashboard", "Start"]


def test_sfa_import_resends_deep_link_and_survives_transient_u2_error(monkeypatch):
    phone = FakePhone(guard=fake_guard())
    imports: list[str] = []
    monkeypatch.setattr(vpn, "import_profile", lambda _p, url, _u: imports.append(url))
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    step = {"i": 0}
    tapped: list[str] = []

    def fake_elements():
        step["i"] += 1
        if step["i"] == 1:
            raise http.client.RemoteDisconnected("Remote end closed connection without response")
        if step["i"] <= 5:
            return [Element(text="No profiles configured")]
        if step["i"] == 6:
            return [Element(text="Are you sure to import remote profile?"), Element(text="OK", bounds=(700, 1300, 900, 1400))]
        return [Element(text="Profiles")]

    screen = SimpleNamespace(elements=fake_elements, tap=lambda e: tapped.append(e.text), press_back=lambda: None)
    assert vpn.sfa_import(phone, screen, "http://127.0.0.1:9999/p.json", 11) is True
    assert len(imports) == 2
    assert tapped == ["OK"]


def test_ensure_vpn_up_wakes_sfa_when_always_on_unreadable(monkeypatch):
    started: list[tuple[str, int]] = []
    states = iter([
        {"up": False, "always_on_app": "", "lockdown": False},
        {"up": True, "always_on_app": SFA, "lockdown": True},
    ])
    phone = SimpleNamespace(start_app=lambda pkg, user: started.append((pkg, user)))
    monkeypatch.setattr(cli, "vpn_state", lambda _p, _u: next(states))
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)

    cli._ensure_vpn_up(phone, None, 11, lambda _e: None, wait_s=5.0)
    assert started == [(SFA, 11)]


def test_recovery_stage_2d_respects_false_vpn_and_refocuses_target_app(tmp_path):
    phone = FakePhone(guard=fake_guard())
    phone._fore = SFA
    started: list[tuple[str, int]] = []
    phone.start_app = lambda pkg, user: started.append((pkg, user)) or ""
    ctx_fail = recovery.RecoveryContext(
        phone=phone,
        screen=SimpleNamespace(elements=lambda: []),
        platform="tiktok",
        package="com.zhiliaoapp.musically",
        user=11,
        incidents_dir=tmp_path,
        job_id="job-1",
        upload_id="up-1",
        ensure_vpn=lambda: False,
    )
    assert recovery.RecoveryEngine(ctx_fail).stage_2d() is False
    assert started == []

    ctx_ok = recovery.RecoveryContext(
        phone=phone,
        screen=SimpleNamespace(elements=lambda: []),
        platform="tiktok",
        package="com.zhiliaoapp.musically",
        user=11,
        incidents_dir=tmp_path,
        job_id="job-1",
        upload_id="up-1",
        ensure_vpn=lambda: True,
    )
    assert recovery.RecoveryEngine(ctx_ok).stage_2d() is True
    assert started == [("com.zhiliaoapp.musically", 11)]


def test_in_run_vpn_recovery_recovers_after_transient_user_read_miss_and_propagates_outside_window(monkeypatch):
    from robotapp.window import OutsideWindow

    phone = _bare_adb_phone()
    calls = {"user": 0, "vpn": 0}
    clock = {"t": 0.0}

    def fake_shell(command: str, timeout: float = 20) -> str:
        if command == "am get-current-user":
            calls["user"] += 1
            return "" if calls["user"] <= 2 else "11\n"
        return ""

    phone.shell = fake_shell
    monkeypatch.setattr(
        vpn,
        "vpn_state",
        lambda _p, _u, deadline=None: (
            calls.__setitem__("vpn", calls["vpn"] + 1),
            {
                "up": calls["vpn"] >= 3,
                "sfa_alive": calls["vpn"] >= 3,
                "always_on_app": SFA,
                "lockdown": True,
                "detail": USER11_VPN if calls["vpn"] >= 3 else "",
            },
        )[1],
    )
    monkeypatch.setattr(vpn, "start_recovery_app", lambda *_a, **_kw: None)

    events: list[dict] = []
    ok = cli.ensure_vpn(
        phone,
        None,
        None,
        None,
        11,
        "",
        events.append,
        in_run=True,
        wait_s=10.0,
        clock=lambda: clock["t"],
        sleep=lambda s: clock.__setitem__("t", clock["t"] + max(0.5, float(s))),
    )
    assert ok is True

    # Fatal OutsideWindow inside rebuild MUST propagate out of ensure_vpn (never swallowed).
    monkeypatch.setattr(vpn, "vpn_state", lambda *_a, **_kw: {"up": False, "always_on_app": "", "lockdown": False, "detail": ""})
    with pytest.raises(OutsideWindow):
        cli.ensure_vpn(
            FakePhone(guard=fake_guard()),
            None,
            None,
            None,
            11,
            "proxy-1",
            lambda _e: None,
            rebuild=lambda: (_ for _ in ()).throw(OutsideWindow("closed")),
            wait_s=0.0,
            sleep=lambda _s: None,
        )

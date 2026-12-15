"""Offline regression tests for [NSF2] real `run_live` finally cleanup binding."""

from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp.adb import AdbPhone
from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup import probe_recovery
from robotapp.warmup.probe_device import (
    PINNED_MODEL,
    PINNED_USB_SERIAL,
    PinnedUsbAdbPhone,
    PinnedVerifiedMdnsAdbPhone,
)
from tests.test_nsf2_cleanup_loss import (
    MDNS_SERIAL,
    SAMSUNG_SERIAL,
    FakePinnedPhoneState,
    _patch_forbid_reconnector_and_cache,
    _setup_live_env,
    _write_idle_status,
)

FORBIDDEN_CLEANUP_MARKERS = (
    "am start",
    "monkey",
    "pm clear",
    "pm uninstall",
    "adb connect",
    "adb pair",
    "adb mdns",
    "adb tcpip",
)


def _assert_no_activity_revival(cmds: list[list[str]]) -> None:
    for cmd in cmds:
        joined = " ".join(cmd).lower()
        for bad in FORBIDDEN_CLEANUP_MARKERS:
            assert bad not in joined, f"forbidden cleanup command: {cmd}"
        if len(cmd) > 1:
            assert cmd[1] not in {"connect", "disconnect", "pair", "mdns", "tcpip", "uninstall"}, cmd


def test_no_circular_import_between_probe_recovery_and_nichebench():
    """Both import orders must succeed cleanly with zero circular dependency."""
    importlib.reload(probe_recovery)
    importlib.reload(bench)
    assert bench.recover_probe_cleanup is probe_recovery.recover_probe_cleanup
    assert "robotapp.warmup.nichebench" not in probe_recovery.__dict__


@pytest.mark.parametrize("transport_kind", ["usb", "verified_mdns"])
def test_run_live_finally_recovers_pinned_phone_past_dead_limit_while_holding_lock(
    monkeypatch, tmp_path, transport_kind
):
    """Real `run_live` finally binds `recover_probe_cleanup` for pinned USB and mDNS phones."""
    state = FakePinnedPhoneState(transport_kind=transport_kind)
    wall = [datetime(2026, 12, 15, 15, 10, tzinfo=bench.WIB)]
    mono = [100.0]
    in_cleanup = [False]
    cleanup_cmds: list[list[str]] = []
    cleanup_polls = [0]
    lock_order: list[str] = []

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    def hook(cmd_list, shell_cmd, st):
        if in_cleanup[0]:
            cleanup_cmds.append(list(cmd_list))
            lock_order.append(f"adb:{cmd_list[1]}")
            if cmd_list[1:] == ["devices", "-l"] and not st.online:
                cleanup_polls[0] += 1
                if cleanup_polls[0] >= 3:
                    st.online = True

    state.on_command = hook

    def seed_hook(worker):
        state.online = False
        worker.phone._clock = lambda: mono[0]
        worker.phone._mark_link_lost()
        mono[0] += 150.0
        try:
            worker.phone.shell("dumpsys battery")
        finally:
            in_cleanup[0] = True

    _, wt, lock_events = _setup_live_env(monkeypatch, tmp_path, state, seed_hook=seed_hook)
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: lock_order.append("lock"),
            release=lambda: (lock_order.append("release") or True),
        ),
    )

    rep = bench.run_live(
        "instagram",
        minutes=8.0,
        sample_feed=0,
        label=f"bind_{transport_kind}",
        out_dir=wt / "nichebench",
        allow_writes=False,
        vtubers_build_probe=True,
        verified_mdns=(transport_kind == "verified_mdns"),
        now=lambda: wall[0],
        sleep=fake_sleep,
    )

    assert cleanup_polls[0] >= 3
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.timeout_ms == "30000"
    assert state.zone == "Asia/Jakarta"
    assert ("stop", 11, 0) in state.events_log
    assert ("stop", 11, 11) not in state.events_log
    assert "cleanup error" not in rep["cases"][0]["reason"]
    assert lock_order[0] == "lock"
    assert lock_order[-1] == "release"
    assert all(item != "release" for item in lock_order[:-1])
    _assert_no_activity_revival(cleanup_cmds)
    assert all(c[c.index("-s") + 1] == state.expected_serial for c in state.adb_cmds if "-s" in c)


def test_run_live_finally_binds_only_pinned_phones_not_plain_adbphone(monkeypatch, tmp_path):
    """Non-build-probe plain `AdbPhone` uses `cleanup_probe`, never `recover_probe_cleanup`."""
    state = FakePinnedPhoneState(transport_kind="usb")
    wall = [datetime(2026, 12, 15, 15, 12, tzinfo=bench.WIB)]
    shared, wt, _ = _setup_live_env(monkeypatch, tmp_path, state)
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: PINNED_USB_SERIAL)
    monkeypatch.setattr(bench, "can_live_search", lambda *_a, **_kw: (True, "ok"))

    called = {"cleanup_probe": 0, "recover_probe_cleanup": 0}
    orig_cleanup = bench.cleanup_probe

    def spy_cleanup(*args, **kwargs):
        called["cleanup_probe"] += 1
        assert isinstance(args[0], AdbPhone)
        assert not isinstance(args[0], (PinnedUsbAdbPhone, PinnedVerifiedMdnsAdbPhone))
        return orig_cleanup(*args, **kwargs)

    monkeypatch.setattr(bench, "cleanup_probe", spy_cleanup)
    monkeypatch.setattr(
        bench,
        "recover_probe_cleanup",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("recover_probe_cleanup must not run for plain AdbPhone")),
    )

    bench.run_live(
        "instagram",
        minutes=4.0,
        sample_feed=0,
        label="plain_adb",
        out_dir=wt / "nichebench",
        allow_writes=False,
        vtubers_build_probe=False,
        verified_mdns=False,
        now=lambda: wall[0],
        sleep=lambda _s: None,
    )
    assert called["cleanup_probe"] == 1
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.zone == "Asia/Jakarta"


def test_run_live_finally_guards_all_actions_including_detach_during_0530_blackout(monkeypatch, tmp_path):
    """If blackout 05:30-10:00 WIB is reached before finally, zero detach/ADB/sleep calls occur."""
    state = FakePinnedPhoneState(transport_kind="verified_mdns")
    wall = [datetime(2026, 12, 16, 5, 20, tzinfo=bench.WIB)]
    detach_calls = [0]
    cleanup_adb_calls: list[list[str]] = []
    cleanup_sleeps: list[float] = []
    in_cleanup = [False]

    def hook(cmd_list, _shell_cmd, _st):
        if in_cleanup[0]:
            cleanup_adb_calls.append(list(cmd_list))

    state.on_command = hook

    def seed_hook(_worker):
        # Jump wall clock into 05:30-10:00 WIB blackout before entering finally.
        wall[0] = datetime(2026, 12, 16, 5, 30, 0, tzinfo=bench.WIB)
        in_cleanup[0] = True
        raise bench.OutsideWindow("posting window reached")

    _, wt, lock_events = _setup_live_env(monkeypatch, tmp_path, state, seed_hook=seed_hook)
    monkeypatch.setattr(
        bench.U2Screen,
        "connect",
        lambda serial, **_kw: SimpleNamespace(
            serial=serial,
            elements=lambda *, force_ocr=False: [Element(text="App", bounds=(0, 0, 1080, 2400), clickable=True)],
            detach=lambda: detach_calls.__setitem__(0, detach_calls[0] + 1),
            size=lambda: (1080, 2400),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        ),
    )

    def fake_sleep(dt: float) -> None:
        if in_cleanup[0]:
            cleanup_sleeps.append(dt)

    rep = bench.run_live(
        "instagram",
        minutes=4.0,
        sample_feed=0,
        label="blackout_guard",
        out_dir=wt / "nichebench",
        allow_writes=False,
        vtubers_build_probe=True,
        verified_mdns=True,
        now=lambda: wall[0],
        sleep=fake_sleep,
    )

    assert detach_calls[0] == 0
    assert cleanup_adb_calls == []
    assert cleanup_sleeps == []
    assert rep["cases"][0]["passed"] is False
    assert "cleanup error" in rep["cases"][0]["reason"]
    assert lock_events[-1] == "release"


def test_probe_window_still_blocks_0530_blackout_inside_cleanup_context():
    """ProbeWindow.cleanup() bypasses deadline/main_busy, never the 05:30-10:00 WIB blackout."""
    now_t = [datetime(2026, 12, 16, 5, 29, 0, tzinfo=bench.WIB)]
    guard = bench.ProbeWindow(
        lambda: now_t[0],
        on_check=lambda _a: (_ for _ in ()).throw(bench.SessionCutoff("main_busy", "busy")),
    )
    guard.deadline = now_t[0] - timedelta(minutes=1)
    with guard.cleanup():
        guard.check("cleanup before 05:30")
        now_t[0] = datetime(2026, 12, 16, 5, 30, 0, tzinfo=bench.WIB)
        with pytest.raises(bench.OutsideWindow):
            guard.check("cleanup at 05:30")


def test_run_live_keyboard_interrupt_runs_pinned_recovery_under_lock_and_reraises(monkeypatch, tmp_path):
    """Interrupted `run_live` still restores User 0, stops User 11, restores TZ, releases lock, then reraises."""
    state = FakePinnedPhoneState(transport_kind="verified_mdns")
    wall = [datetime(2026, 12, 15, 16, 0, tzinfo=bench.WIB)]
    mono = [0.0]
    lock_order: list[str] = []
    in_cleanup = [False]
    polls = [0]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    def hook(cmd_list, _shell_cmd, st):
        if in_cleanup[0]:
            lock_order.append(f"adb:{cmd_list[1]}")
            if cmd_list[1:] == ["devices", "-l"] and not st.online:
                polls[0] += 1
                if polls[0] >= 2:
                    st.online = True

    state.on_command = hook

    def seed_hook(worker):
        state.online = False
        worker.phone._clock = lambda: mono[0]
        worker.phone._mark_link_lost()
        mono[0] += 140.0
        in_cleanup[0] = True
        raise KeyboardInterrupt("operator interrupted")

    _, wt, _ = _setup_live_env(monkeypatch, tmp_path, state, seed_hook=seed_hook)
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: lock_order.append("lock"),
            release=lambda: (lock_order.append("release") or True),
        ),
    )

    with pytest.raises(KeyboardInterrupt):
        bench.run_live(
            "instagram",
            minutes=8.0,
            sample_feed=0,
            label="kb_interrupt",
            out_dir=wt / "nichebench",
            allow_writes=False,
            vtubers_build_probe=True,
            verified_mdns=True,
            now=lambda: wall[0],
            sleep=fake_sleep,
        )

    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.timeout_ms == "30000"
    assert state.zone == "Asia/Jakarta"
    assert ("stop", 11, 0) in state.events_log
    assert ("stop", 11, 11) not in state.events_log
    assert lock_order[0] == "lock"
    assert lock_order[-1] == "release"
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in state.adb_cmds if "-s" in c)


def test_recovery_rechecks_user0_before_stop_user11_after_retry(monkeypatch):
    """If link drops after User 0 return and User 11 is active on next attempt, switch to User 0 again before stop."""
    state = FakePinnedPhoneState(
        transport_kind="verified_mdns",
        active_user=11,
        timeout_ms="510000",
        zone="America/New_York",
    )
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    wall = [datetime(2026, 12, 15, 16, 10, tzinfo=bench.WIB)]
    mono = [0.0]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    dropped_before_stop = [False]
    offline_polls = [0]

    def hook(cmd_list, shell_cmd, st):
        if shell_cmd.startswith("am stop-user ") and not dropped_before_stop[0]:
            dropped_before_stop[0] = True
            st.online = False
            # Simulate phone slipping back to User 11 while offline.
            st.active_user = 11
        elif cmd_list[1:] == ["devices", "-l"] and not st.online:
            offline_polls[0] += 1
            if offline_polls[0] >= 7:
                st.online = True

    state.on_command = hook
    guard = bench.ProbeWindow(lambda: wall[0])
    phone = PinnedVerifiedMdnsAdbPhone(
        Path("adb"),
        MDNS_SERIAL,
        guard,
        clock=lambda: mono[0],
        sleep=fake_sleep,
        relink_poll_s=0.05,
        relink_max_attempts=2,
    )
    events: list[dict] = []
    res = probe_recovery.recover_probe_cleanup(
        phone,
        screen=None,
        switched=True,
        previous_timeout="30000",
        zone_changed=True,
        events=events,
        lock_held=True,
        now=lambda: wall[0],
        clock=lambda: mono[0],
        sleep=fake_sleep,
        max_wait_s=25.0,
        poll_s=1.0,
        max_attempts=5,
    )
    assert res.ok is True
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert ("stop", 11, 11) not in state.events_log
    assert ("stop", 11, 0) in state.events_log


def test_recovery_fails_closed_cleanly_if_transport_mutated_before_retry(monkeypatch):
    """Mutated transport identity fails closed with cleanup_error instead of crashing finally."""
    state = FakePinnedPhoneState(transport_kind="verified_mdns", active_user=11)
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    wall = datetime(2026, 12, 15, 16, 15, tzinfo=bench.WIB)
    guard = bench.ProbeWindow(lambda: wall)
    phone = PinnedVerifiedMdnsAdbPhone(Path("adb"), MDNS_SERIAL, guard, sleep=lambda _s: None)
    # Tamper after initial _assert_pinned via detach hook.
    events: list[dict] = []

    def tamper_detach():
        phone.serial = SAMSUNG_SERIAL

    res = probe_recovery.recover_probe_cleanup(
        phone,
        screen=SimpleNamespace(detach=tamper_detach),
        switched=True,
        previous_timeout="30000",
        zone_changed=True,
        events=events,
        lock_held=True,
        now=lambda: wall,
        clock=lambda: 0.0,
        sleep=lambda _s: None,
    )
    assert res.ok is False
    assert res.reason == "device_guard"
    assert state.adb_cmds == []
    assert any(ev["t"] == "cleanup_error" and ev["action"] == "cleanup guard" for ev in events)

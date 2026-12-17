"""Offline red-then-green tests for [NSF2] owner restoration under ADB link loss."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import reconnect as rec_mod
from robotapp.adb import AdbPhone
from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.probe_device import (
    PINNED_MODEL,
    PINNED_USB_SERIAL,
    PinnedUsbAdbPhone,
    PinnedVerifiedMdnsAdbPhone,
    open_pinned_probe_phone,
)

MDNS_SERIAL = f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp"
MDNS_SERIAL_ALT = f"adb-{PINNED_USB_SERIAL}-9z8Ycd._adb-tls-connect._tcp"
SAMSUNG_SERIAL = "R5CY123456"
SAMSUNG_ROW = f"{SAMSUNG_SERIAL} device product:pa2qxxx model:SM_S936B device:pa2q transport_id:1"
USB_ROW = f"{PINNED_USB_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:4"
MDNS_ROW = f"{MDNS_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:3"
IP_ROW = f"192.168.1.52:5555 device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:2"


def _write_idle_status(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "status.json").write_text(
        json.dumps({"updated_at": "2026-12-15T15:00:00+07:00", "job": "sitting", "state": "idle"}),
        encoding="utf-8",
    )


class FakePinnedPhoneState:
    """Simulated pinned Infinix phone behind `adb_mod.subprocess.run` with link-loss controls."""

    def __init__(
        self,
        *,
        transport_kind: str = "verified_mdns",
        active_user: int = 0,
        timeout_ms: str = "30000",
        zone: str = "Asia/Jakarta",
        getprop_serial: str = PINNED_USB_SERIAL,
        getprop_model: str = "Infinix X6815D",
    ) -> None:
        self.transport_kind = transport_kind
        self.expected_serial = MDNS_SERIAL if transport_kind == "verified_mdns" else PINNED_USB_SERIAL
        self.active_user = active_user
        self.user11_stopped = False
        self.timeout_ms = timeout_ms
        self.zone = zone
        self.getprop_serial = getprop_serial
        self.getprop_model = getprop_model
        self.online = True
        self.offline_inventory = f"List of devices attached\n{SAMSUNG_ROW}\n"
        self.adb_cmds: list[list[str]] = []
        self.events_log: list[tuple] = []
        self.on_command = None  # optional hook(cmd_list, shell_cmd, state) -> None

    def online_inventory(self) -> str:
        row = MDNS_ROW if self.transport_kind == "verified_mdns" else USB_ROW
        return f"List of devices attached\n{SAMSUNG_ROW}\n{row}\n"

    def run(self, cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        self.adb_cmds.append(cmd_list)
        if cmd_list[1:] == ["devices", "-l"]:
            if callable(self.on_command):
                self.on_command(cmd_list, "", self)
            inv = self.online_inventory() if self.online else self.offline_inventory
            return SimpleNamespace(returncode=0, stdout=inv, stderr="")

        assert "-s" in cmd_list, f"unexpected adb command without -s: {cmd_list}"
        target = cmd_list[cmd_list.index("-s") + 1]
        assert target != SAMSUNG_SERIAL, f"NEVER contact Samsung: {cmd_list}"
        assert target == self.expected_serial, f"contacted wrong transport {target!r}: {cmd_list}"
        shell_cmd = " ".join(cmd_list[4:]) if len(cmd_list) >= 5 and cmd_list[3] == "shell" else ""

        if callable(self.on_command):
            self.on_command(cmd_list, shell_cmd, self)

        if not self.online:
            if _kw.get("text"):
                return SimpleNamespace(returncode=1, stdout="", stderr="adb.exe: device offline")
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")

        def _ok(text: str):
            if _kw.get("text"):
                return SimpleNamespace(returncode=0, stdout=text, stderr="")
            return SimpleNamespace(returncode=0, stdout=text.encode("utf-8"), stderr=b"")

        if shell_cmd == "getprop ro.serialno":
            return _ok(f"{self.getprop_serial}\n")
        if shell_cmd == "getprop ro.product.model":
            return _ok(f"{self.getprop_model}\n")
        if shell_cmd == "am get-current-user":
            return _ok(f"{self.active_user}\n")
        if shell_cmd == "cmd user list":
            u11_state = "" if self.user11_stopped else " running"
            return _ok(f"Users:\n\tUserInfo{{0:Owner:4c13}} running\n\tUserInfo{{11:US 1:410}}{u11_state}\n")
        if shell_cmd.startswith("am switch-user "):
            uid = int(shell_cmd.split()[-1])
            self.active_user = uid
            self.events_log.append(("switch", uid))
            return _ok("")
        if shell_cmd.startswith("am stop-user "):
            uid = int(shell_cmd.split()[-1])
            self.events_log.append(("stop", uid, self.active_user))
            if self.active_user != uid:
                self.user11_stopped = True
            return _ok("")
        if "get system screen_off_timeout" in shell_cmd:
            return _ok(f"{self.timeout_ms}\n")
        if "put system screen_off_timeout" in shell_cmd:
            # Handles both single command and batch_shell with markers.
            parts = shell_cmd.split()
            idx = parts.index("screen_off_timeout")
            self.timeout_ms = parts[idx + 1]
            self.events_log.append(("timeout_put", self.timeout_ms))
            if "__RB_BSEP_0__" in shell_cmd:
                return _ok("__RB_BSEP_0__\n__RB_BSEP_1__\n")
            return _ok("")
        if "cmd alarm set-timezone " in shell_cmd:
            parts = shell_cmd.split()
            idx = parts.index("set-timezone")
            self.zone = parts[idx + 1]
            self.events_log.append(("zone", self.zone))
            if "__RB_BSEP_0__" in shell_cmd:
                return _ok(f"__RB_BSEP_0__\n{self.zone}\n__RB_BSEP_1__\n__RB_BSEP_2__\n__RB_BSEP_3__\n")
            return _ok("")
        if shell_cmd == "getprop persist.sys.timezone":
            return _ok(f"{self.zone}\n")
        if shell_cmd == "dumpsys battery":
            return _ok("  level: 88\n  temperature: 360\n  status: 2\n")
        if "__RB_BSEP_" not in shell_cmd and "/proc/meminfo" in shell_cmd:
            return _ok(
                "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\n"
                "SwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            )
        if "__RB_BSEP_" not in shell_cmd and "/proc/loadavg" in shell_cmd:
            return _ok("1.85 1.42 1.18 2/1120 14820\n")
        return _ok("")


def _patch_forbid_reconnector_and_cache(monkeypatch) -> None:
    monkeypatch.setattr(
        rec_mod,
        "Reconnector",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Reconnector forbidden")),
    )
    monkeypatch.setattr(
        rec_mod,
        "load_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache read forbidden")),
    )
    monkeypatch.setattr(
        rec_mod,
        "save_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache write forbidden")),
    )


def _setup_live_env(monkeypatch, tmp_path: Path, state: FakePinnedPhoneState, *, seed_hook=None):
    shared = tmp_path / "main_data"
    wt = tmp_path / "wt_data"
    shared.mkdir(parents=True, exist_ok=True)
    wt.mkdir(parents=True, exist_ok=True)
    _write_idle_status(shared)
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)
    monkeypatch.setattr(bench, "SHARED_DATA", shared)
    monkeypatch.setattr(bench, "WORKTREE_DATA", wt)

    lock_events: list[str] = []
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: lock_events.append("lock"),
            release=lambda: (lock_events.append("release") or True),
        ),
    )

    def fake_wake(phone, user_id, extend_timeout_ms=None, **_kw):
        if extend_timeout_ms is not None:
            phone.shell(f"settings --user {user_id} put system screen_off_timeout {int(extend_timeout_ms)}")

    monkeypatch.setattr(bench, "wake_screen_stealth", fake_wake)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(
        bench.U2Screen,
        "connect",
        lambda serial, **_kw: SimpleNamespace(
            serial=serial,
            elements=lambda *, force_ocr=False: [Element(text="App", bounds=(0, 0, 1080, 2400), clickable=True)],
            detach=lambda: lock_events.append("detach"),
            size=lambda: (1080, 2400),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        ),
    )

    class WatchWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            if callable(seed_hook):
                return seed_hook(self)
            return False

    monkeypatch.setitem(bench.RUNNERS, "instagram", WatchWorker)
    return shared, wt, lock_events


# -- Part A: Actual ea98d73 probe_device + nichebench cleanup path under link loss ---------------


def test_ea98d73_mid_watch_link_loss_past_dead_limit_leaves_user11_active_even_after_return(
    monkeypatch, tmp_path
):
    """Demonstrates when current ea98d73 cleanup leaves User 11 active after mid-watch link loss.

    When a mid-watch link loss exceeds `link_dead_limit_s`, `_PinnedTransportAdbPhone._relink()`
    exits immediately on `link_dead_exceeded()` without even polling `adb devices -l`. So if
    the first cleanup shell command hits an offline blip and the exact pinned transport is
    immediately online again, `cleanup_probe` still fails and leaves User 11 active.
    """
    state = FakePinnedPhoneState(transport_kind="verified_mdns")
    now_t = datetime(2026, 12, 15, 15, 10, tzinfo=bench.WIB)
    mono = [100.0]
    devices_polls_during_cleanup = [0]
    in_cleanup = [False]

    def hook(cmd_list, shell_cmd, st):
        if in_cleanup[0] and cmd_list[1:] == ["devices", "-l"]:
            devices_polls_during_cleanup[0] += 1
        elif in_cleanup[0] and shell_cmd == "am get-current-user":
            # Transport is back in adb devices -l if _relink would poll, but _relink aborts early.
            st.online = False

    state.on_command = hook

    def seed_hook(worker):
        state.online = False
        worker.phone._clock = lambda: mono[0]
        worker.phone._mark_link_lost()
        mono[0] += 130.0
        try:
            worker.phone.shell("dumpsys battery")
        finally:
            in_cleanup[0] = True

    _, wt, lock_events = _setup_live_env(monkeypatch, tmp_path, state, seed_hook=seed_hook)
    rep = bench.run_live(
        "instagram",
        minutes=8.0,
        sample_feed=0,
        label="midwatch_poison",
        out_dir=wt / "nichebench",
        allow_writes=False,
        vtubers_build_probe=True,
        verified_mdns=True,
        now=lambda: now_t,
        sleep=lambda _s: None,
    )
    assert rep["cases"][0]["passed"] is False
    assert "cleanup error" in rep["cases"][0]["reason"]
    assert state.active_user == 11
    assert state.zone == "America/New_York"
    assert devices_polls_during_cleanup[0] >= 1
    assert lock_events[-1] == "release"
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in state.adb_cmds if "-s" in c)


def test_ea98d73_transient_loss_during_return_to_user0_calls_stop_user11_and_leaves_user11_active(
    monkeypatch, tmp_path
):
    """Demonstrates two concrete ea98d73 cleanup_probe bugs during transient loss in return_owner.

    1. When link drops during `return to User 0` longer than `_relink_rounds()` and comes back
       right after `return_owner` raises, `cleanup_probe` STILL executes `am stop-user 11`
       without verified return to User 0.
    2. `User 11` remains active (`active_user == 11`) after `cleanup_probe` finishes.
    """
    state = FakePinnedPhoneState(transport_kind="verified_mdns", active_user=11, timeout_ms="510000", zone="America/New_York")
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    polls_while_offline = [0]

    def hook(cmd_list, shell_cmd, st):
        if shell_cmd == "am switch-user 0" and st.online and polls_while_offline[0] == 0:
            # Drop link right as switch-user 0 is attempted.
            st.online = False
        elif cmd_list[1:] == ["devices", "-l"] and not st.online:
            polls_while_offline[0] += 1
            # Stay offline for all 3 rounds * 2 attempts = 6 polls of return_owner's switch-user 0,
            # then come back online right after return_owner fails (just in time for stop-user 11).
            if polls_while_offline[0] > 6:
                st.online = True

    state.on_command = hook
    now_t = datetime(2026, 12, 15, 15, 15, tzinfo=bench.WIB)
    guard = bench.ProbeWindow(lambda: now_t)
    phone = PinnedVerifiedMdnsAdbPhone(
        Path("adb"),
        MDNS_SERIAL,
        guard,
        sleep=lambda _s: None,
        relink_poll_s=0.05,
        relink_max_attempts=2,
    )
    events: list[dict] = []
    bench.cleanup_probe(phone, None, True, "30000", True, events, lambda _s: None)

    assert any(ev["t"] == "cleanup_error" and ev["action"] == "return to User 0" for ev in events)
    # Fixed: cleanup_probe now refuses to run stop-user 11 or restore Jakarta TZ while User 0 is unverified.
    assert ("stop", 11, 11) not in state.events_log
    assert any(ev["t"] == "cleanup_error" and ev["action"] == "stop User 11" and ev["error"] == "user0_unverified" for ev in events)
    assert any(ev["t"] == "cleanup_error" and ev["action"] == "restore Jakarta time" and ev["error"] == "user0_unverified" for ev in events)
    assert state.active_user == 11
    assert state.user11_stopped is False


def test_ea98d73_permanent_loss_records_cleanup_errors_never_touches_samsung_and_releases_lock(
    monkeypatch, tmp_path
):
    """Permanent link loss mid-watch leaves User 11 active, records cleanup_error, releases lock."""
    state = FakePinnedPhoneState(transport_kind="verified_mdns")
    now_t = datetime(2026, 12, 15, 15, 20, tzinfo=bench.WIB)

    def seed_hook(worker):
        state.online = False
        worker.phone.shell("am get-current-user")

    _, wt, lock_events = _setup_live_env(monkeypatch, tmp_path, state, seed_hook=seed_hook)
    rep = bench.run_live(
        "instagram",
        minutes=8.0,
        sample_feed=0,
        label="perm_loss",
        out_dir=wt / "nichebench",
        allow_writes=False,
        vtubers_build_probe=True,
        verified_mdns=True,
        now=lambda: now_t,
        sleep=lambda _s: None,
    )
    assert rep["cases"][0]["passed"] is False
    assert "cleanup error" in rep["cases"][0]["reason"]
    assert state.active_user == 11
    assert state.zone == "America/New_York"
    assert lock_events[-1] == "release"
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in state.adb_cmds if "-s" in c)


def test_ea98d73_short_transient_loss_exact_transport_recovery_restores_owner(monkeypatch, tmp_path):
    """A brief drop within `_relink_rounds()` recovers on the exact same transport and restores User 0."""
    state = FakePinnedPhoneState(transport_kind="verified_mdns", active_user=11, timeout_ms="510000", zone="America/New_York")
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    dropped_once = [False]
    polls = [0]

    def hook(cmd_list, shell_cmd, st):
        if shell_cmd == "am switch-user 0" and not dropped_once[0]:
            dropped_once[0] = True
            st.online = False
        elif cmd_list[1:] == ["devices", "-l"] and not st.online:
            polls[0] += 1
            if polls[0] >= 2:
                st.online = True

    state.on_command = hook
    now_t = datetime(2026, 12, 15, 15, 22, tzinfo=bench.WIB)
    guard = bench.ProbeWindow(lambda: now_t)
    phone = PinnedVerifiedMdnsAdbPhone(
        Path("adb"),
        MDNS_SERIAL,
        guard,
        sleep=lambda _s: None,
        relink_poll_s=0.05,
        relink_max_attempts=3,
    )
    events: list[dict] = []
    bench.cleanup_probe(phone, None, True, "30000", True, events, lambda _s: None)

    assert not any(ev["t"] == "cleanup_error" for ev in events)
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.zone == "Asia/Jakarta"
    assert state.timeout_ms == "30000"


# -- Part B: Isolated bounded cleanup-only recovery helper (`probe_recovery.py`) -----------------


def _make_pinned_phone(transport_kind: str, guard, *, clock, sleep):
    if transport_kind == "verified_mdns":
        return PinnedVerifiedMdnsAdbPhone(
            Path("adb"),
            MDNS_SERIAL,
            guard,
            clock=clock,
            sleep=sleep,
            relink_poll_s=0.05,
            relink_max_attempts=2,
        )
    return PinnedUsbAdbPhone(
        Path("adb"),
        PINNED_USB_SERIAL,
        guard,
        clock=clock,
        sleep=sleep,
        relink_poll_s=0.05,
        relink_max_attempts=2,
        verify_identity_on_relink=True,
    )


@pytest.mark.parametrize("transport_kind", ["usb", "verified_mdns"])
def test_recovery_helper_restores_owner_after_mid_watch_drop_and_dead_limit(monkeypatch, transport_kind):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    state = FakePinnedPhoneState(
        transport_kind=transport_kind,
        active_user=11,
        timeout_ms="510000",
        zone="America/New_York",
    )
    state.online = False
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    mono = [100.0]
    wall = [datetime(2026, 12, 15, 15, 30, tzinfo=bench.WIB)]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    polls = [0]

    def hook(cmd_list, _shell_cmd, st):
        if cmd_list[1:] == ["devices", "-l"] and not st.online:
            polls[0] += 1
            if polls[0] >= 3:
                st.online = True

    state.on_command = hook
    guard = bench.ProbeWindow(lambda: wall[0])
    # Simulate expired probe deadline (cleanup must still restore owner outside 05:30-10:00).
    guard.deadline = wall[0] - timedelta(minutes=1)
    phone = _make_pinned_phone(transport_kind, guard, clock=lambda: mono[0], sleep=fake_sleep)
    # Simulate link_dead_exceeded() from an earlier mid-watch drop.
    phone._mark_link_lost()
    mono[0] += 150.0
    assert phone.link_dead_exceeded() is True

    events: list[dict] = []
    res = recover_probe_cleanup(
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
        max_wait_s=20.0,
        poll_s=1.0,
        max_attempts=6,
    )
    assert res.ok is True
    assert res.owner_restored is True
    assert res.user11_stopped is True
    assert res.timeout_restored is True
    assert res.timezone_restored is True
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.timeout_ms == "30000"
    assert state.zone == "Asia/Jakarta"
    # Verify stop-user 11 happened ONLY AFTER User 0 was active.
    assert ("stop", 11, 0) in state.events_log
    assert not any(ev["t"] == "cleanup_error" for ev in events)
    assert all(c[c.index("-s") + 1] == state.expected_serial for c in state.adb_cmds if "-s" in c)


def test_recovery_helper_transient_loss_during_return_to_user0_retries_and_never_stops_user11_early(monkeypatch):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    state = FakePinnedPhoneState(
        transport_kind="verified_mdns",
        active_user=11,
        timeout_ms="510000",
        zone="America/New_York",
    )
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    mono = [0.0]
    wall = [datetime(2026, 12, 15, 15, 35, tzinfo=bench.WIB)]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    dropped_during_switch = [False]
    offline_polls = [0]

    def hook(cmd_list, shell_cmd, st):
        if shell_cmd == "am switch-user 0" and not dropped_during_switch[0]:
            dropped_during_switch[0] = True
            st.online = False
        elif cmd_list[1:] == ["devices", "-l"] and not st.online:
            offline_polls[0] += 1
            # Stay offline longer than phone._relink_rounds() (6 polls), recover during helper retry.
            if offline_polls[0] >= 8:
                st.online = True

    state.on_command = hook
    guard = bench.ProbeWindow(lambda: wall[0])
    phone = _make_pinned_phone("verified_mdns", guard, clock=lambda: mono[0], sleep=fake_sleep)
    events: list[dict] = []

    res = recover_probe_cleanup(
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
        max_wait_s=30.0,
        poll_s=1.0,
        max_attempts=6,
    )
    assert res.ok is True
    assert res.owner_restored is True
    assert res.user11_stopped is True
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.timeout_ms == "30000"
    assert state.zone == "Asia/Jakarta"
    # Never called stop-user 11 while active_user == 11.
    assert ("stop", 11, 11) not in state.events_log
    assert ("stop", 11, 0) in state.events_log


def test_recovery_helper_permanent_loss_fails_closed_without_stopping_user11_or_swallowing(monkeypatch):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    state = FakePinnedPhoneState(
        transport_kind="verified_mdns",
        active_user=11,
        timeout_ms="510000",
        zone="America/New_York",
    )
    state.online = False
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    mono = [0.0]
    wall = [datetime(2026, 12, 15, 15, 40, tzinfo=bench.WIB)]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    guard = bench.ProbeWindow(lambda: wall[0])
    phone = _make_pinned_phone("verified_mdns", guard, clock=lambda: mono[0], sleep=fake_sleep)
    events: list[dict] = []

    res = recover_probe_cleanup(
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
        max_wait_s=5.0,
        poll_s=1.0,
        max_attempts=4,
    )
    assert res.ok is False
    assert res.owner_restored is False
    assert res.user11_stopped is False
    assert res.timeout_restored is False
    assert res.timezone_restored is False
    assert any(ev["t"] == "cleanup_error" for ev in events)
    assert state.active_user == 11
    assert not any(ev[0] == "stop" for ev in state.events_log)
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in state.adb_cmds if "-s" in c)


@pytest.mark.parametrize(
    "transport_kind,alt_inventory,spoof_serial,spoof_model",
    [
        ("verified_mdns", f"List of devices attached\n{SAMSUNG_ROW}\n", PINNED_USB_SERIAL, "Infinix X6815D"),
        ("verified_mdns", f"List of devices attached\n{SAMSUNG_ROW}\n{IP_ROW}\n", PINNED_USB_SERIAL, "Infinix X6815D"),
        (
            "verified_mdns",
            f"List of devices attached\n{SAMSUNG_ROW}\n{MDNS_SERIAL_ALT} device model:{PINNED_MODEL}\n",
            PINNED_USB_SERIAL,
            "Infinix X6815D",
        ),
        ("verified_mdns", f"List of devices attached\n{SAMSUNG_ROW}\n{USB_ROW}\n", PINNED_USB_SERIAL, "Infinix X6815D"),
        ("usb", f"List of devices attached\n{SAMSUNG_ROW}\n{MDNS_ROW}\n", PINNED_USB_SERIAL, "Infinix X6815D"),
        ("verified_mdns", None, SAMSUNG_SERIAL, "SM-S936B"),
        ("verified_mdns", None, PINNED_USB_SERIAL, "Infinix X6815C"),
        ("usb", None, "9999999999999999", "Infinix X6815D"),
    ],
)
def test_recovery_helper_never_reconnects_to_other_transport_samsung_or_spoofed_hardware(
    monkeypatch, transport_kind, alt_inventory, spoof_serial, spoof_model
):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    state = FakePinnedPhoneState(
        transport_kind=transport_kind,
        active_user=11,
        timeout_ms="510000",
        zone="America/New_York",
        getprop_serial=spoof_serial,
        getprop_model=spoof_model,
    )
    if alt_inventory is not None:
        state.online = False
        state.offline_inventory = alt_inventory
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    mono = [0.0]
    wall = [datetime(2026, 12, 15, 15, 45, tzinfo=bench.WIB)]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    guard = bench.ProbeWindow(lambda: wall[0])
    phone = _make_pinned_phone(transport_kind, guard, clock=lambda: mono[0], sleep=fake_sleep)
    events: list[dict] = []

    res = recover_probe_cleanup(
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
        max_wait_s=3.0,
        poll_s=1.0,
        max_attempts=3,
    )
    assert res.ok is False
    assert res.owner_restored is False
    assert state.active_user == 11
    assert state.events_log == []
    assert any(ev["t"] == "cleanup_error" for ev in events)
    assert phone.serial == state.expected_serial
    assert phone.transports == [state.expected_serial]
    assert all(c[c.index("-s") + 1] == state.expected_serial for c in state.adb_cmds if "-s" in c)


@pytest.mark.parametrize("other_user", [10, 12])
def test_recovery_helper_never_changes_another_android_user(monkeypatch, other_user):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    state = FakePinnedPhoneState(
        transport_kind="verified_mdns",
        active_user=other_user,
        timeout_ms="510000",
        zone="America/New_York",
    )
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    wall = datetime(2026, 12, 15, 15, 50, tzinfo=bench.WIB)
    guard = bench.ProbeWindow(lambda: wall)
    phone = _make_pinned_phone("verified_mdns", guard, clock=lambda: 0.0, sleep=lambda _s: None)
    events: list[dict] = []

    res = recover_probe_cleanup(
        phone,
        screen=None,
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
    assert res.reason == "user_guard"
    assert res.owner_restored is False
    assert res.user11_stopped is False
    assert state.active_user == other_user
    assert not any(ev[0] in {"switch", "stop", "zone"} for ev in state.events_log)
    assert any(ev["t"] == "cleanup_error" for ev in events)


def test_recovery_helper_forbids_waiting_outside_lock_and_rejects_unpinned_phone(monkeypatch):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    monkeypatch.setattr(
        adb_mod.subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("ADB forbidden when guard fails")),
    )
    slept: list[float] = []
    wall = datetime(2026, 12, 15, 15, 55, tzinfo=bench.WIB)
    guard = bench.ProbeWindow(lambda: wall)
    phone = _make_pinned_phone("usb", guard, clock=lambda: 0.0, sleep=lambda dt: slept.append(dt))

    with pytest.raises(SessionCutoff) as exc_lock:
        recover_probe_cleanup(
            phone,
            screen=None,
            switched=True,
            previous_timeout="30000",
            zone_changed=True,
            events=[],
            lock_held=False,
            now=lambda: wall,
            sleep=lambda dt: slept.append(dt),
        )
    assert exc_lock.value.reason_code == "lock_guard"
    assert slept == []

    unpinned = AdbPhone(Path("adb"), PINNED_USB_SERIAL, guard)
    with pytest.raises(SessionCutoff) as exc_pin:
        recover_probe_cleanup(
            unpinned,
            screen=None,
            switched=True,
            previous_timeout="30000",
            zone_changed=True,
            events=[],
            lock_held=True,
            now=lambda: wall,
            sleep=lambda dt: slept.append(dt),
        )
    assert exc_pin.value.reason_code == "device_guard"
    assert slept == []


def test_recovery_helper_forbids_phone_use_in_0530_to_1000_window(monkeypatch):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    # 1. Starting directly inside 05:30-10:00 WIB -> zero ADB calls, zero sleeps, explicit failure.
    adb_calls: list[list[str]] = []
    monkeypatch.setattr(
        adb_mod.subprocess,
        "run",
        lambda cmd, **_kw: (adb_calls.append([str(c) for c in cmd]), SimpleNamespace(returncode=0, stdout="", stderr=""))[1],
    )
    slept: list[float] = []
    in_window = datetime(2026, 12, 16, 6, 0, tzinfo=bench.WIB)
    guard = bench.ProbeWindow(lambda: in_window)
    phone = _make_pinned_phone("verified_mdns", guard, clock=lambda: 0.0, sleep=lambda dt: slept.append(dt))
    events: list[dict] = []

    res = recover_probe_cleanup(
        phone,
        screen=None,
        switched=True,
        previous_timeout="30000",
        zone_changed=True,
        events=events,
        lock_held=True,
        now=lambda: in_window,
        clock=lambda: 0.0,
        sleep=lambda dt: slept.append(dt),
    )
    assert res.ok is False
    assert res.reason == "outside_window"
    assert adb_calls == []
    assert slept == []
    assert any(ev["t"] == "cleanup_error" and ev["action"] == "window check" for ev in events)

    # 2. Starting at 05:29:59 WIB while offline -> stops at 05:30:00 WIB with zero ADB calls inside window.
    state = FakePinnedPhoneState(transport_kind="verified_mdns", active_user=11)
    state.online = False
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)
    wall = [datetime(2026, 12, 16, 5, 29, 59, tzinfo=bench.WIB)]
    mono = [0.0]

    def fake_sleep(dt: float) -> None:
        assert dt <= 1.0, f"sleep {dt}s must not cross 05:30:00 WIB"
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    events2: list[dict] = []
    phone2 = _make_pinned_phone("verified_mdns", bench.ProbeWindow(lambda: wall[0]), clock=lambda: mono[0], sleep=fake_sleep)
    res2 = recover_probe_cleanup(
        phone2,
        screen=None,
        switched=True,
        previous_timeout="30000",
        zone_changed=True,
        events=events2,
        lock_held=True,
        now=lambda: wall[0],
        clock=lambda: mono[0],
        sleep=fake_sleep,
        max_wait_s=20.0,
        poll_s=5.0,
        max_attempts=5,
    )
    assert res2.ok is False
    assert res2.reason == "outside_window"
    assert wall[0] == datetime(2026, 12, 16, 5, 30, 0, tzinfo=bench.WIB)
    assert state.active_user == 11


def test_recovery_helper_detects_swallowed_timeout_restore_and_retries_after_recovery(monkeypatch):
    from robotapp.warmup.probe_recovery import recover_probe_cleanup

    state = FakePinnedPhoneState(
        transport_kind="usb",
        active_user=11,
        timeout_ms="510000",
        zone="America/New_York",
    )
    _patch_forbid_reconnector_and_cache(monkeypatch)
    monkeypatch.setattr(adb_mod.subprocess, "run", state.run)

    mono = [0.0]
    wall = [datetime(2026, 12, 15, 16, 0, tzinfo=bench.WIB)]

    def fake_sleep(dt: float) -> None:
        mono[0] += float(dt)
        wall[0] += timedelta(seconds=float(dt))

    dropped_on_timeout = [False]
    offline_polls = [0]

    def hook(cmd_list, shell_cmd, st):
        if "put system screen_off_timeout" in shell_cmd and not dropped_on_timeout[0]:
            dropped_on_timeout[0] = True
            st.online = False
        elif cmd_list[1:] == ["devices", "-l"] and not st.online:
            offline_polls[0] += 1
            if offline_polls[0] >= 7:
                st.online = True

    state.on_command = hook
    guard = bench.ProbeWindow(lambda: wall[0])
    phone = _make_pinned_phone("usb", guard, clock=lambda: mono[0], sleep=fake_sleep)
    events: list[dict] = []

    res = recover_probe_cleanup(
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
        max_wait_s=20.0,
        poll_s=1.0,
        max_attempts=5,
    )
    assert res.ok is True
    assert res.timeout_restored is True
    assert res.owner_restored is True
    assert res.user11_stopped is True
    assert res.timezone_restored is True
    assert state.timeout_ms == "30000"
    assert state.active_user == 0
    assert state.user11_stopped is True
    assert state.zone == "Asia/Jakarta"

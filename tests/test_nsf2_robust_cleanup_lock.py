"""Targeted regression tests for cleanup safety, lock ownership/release, and report integrity."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import cli, g2g, sitting, window
from robotapp.adb import AdbPhone
from robotapp.config import Settings
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.warmup import nichebench as bench
from robotapp.warmup import probe_recovery
from robotapp.warmup.probe_device import (
    PINNED_MODEL,
    PINNED_USB_SERIAL,
    PinnedVerifiedMdnsAdbPhone,
)
from robotapp.window import LockHeld, OutsideWindow, PhoneLock, WIB


def test_pid_alive_treats_windows_access_denied_as_alive(monkeypatch):
    """Low-integrity .venv checking a live Medium-integrity holder gets ERROR_ACCESS_DENIED (5)."""
    if os.name != "nt":
        pytest.skip("Windows-specific OpenProcess integrity check")
    import ctypes

    fake_kernel32 = SimpleNamespace(OpenProcess=lambda _access, _inherit, _pid: 0)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: fake_kernel32)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5)
    assert window._pid_alive(12345) is True

    monkeypatch.setattr(ctypes, "get_last_error", lambda: 87)  # ERROR_INVALID_PARAMETER (dead PID)
    assert window._pid_alive(12345) is False


def test_phone_lock_release_retries_transient_permission_error(tmp_path, monkeypatch):
    lock_path = tmp_path / "phone.lock"
    lock = PhoneLock(holder="robust-test", path=lock_path, pid=os.getpid())
    lock.acquire()
    assert lock_path.exists()

    orig_unlink = Path.unlink
    attempts = {"n": 0}

    def flaky_unlink(self, *args, **kwargs):
        if self == lock_path and attempts["n"] < 2:
            attempts["n"] += 1
            raise PermissionError("WinError 5 transient AV lock")
        return orig_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    monkeypatch.setattr(window.time, "sleep", lambda _s: None)
    assert lock.release() is True
    assert not lock_path.exists()
    assert attempts["n"] == 2


def test_leave_space_refuses_to_stop_active_user_when_owner_not_confirmed(monkeypatch):
    stopped: list[int] = []
    phone = SimpleNamespace(
        guard=fake_guard(),
        read_current_user=lambda: 11,
        current_user=lambda: 11,
        switch_user=lambda _u: (_ for _ in ()).throw(RuntimeError("switch failed")),
        stop_user=lambda uid: stopped.append(uid),
        users=lambda: [SimpleNamespace(id=11, running=True)],
    )
    assert cli.leave_space(phone) is False
    assert stopped == []


def test_leave_space_does_not_mistake_unreadable_adb_output_for_user0():
    phone = object.__new__(AdbPhone)
    phone.shell = lambda cmd, timeout=15: "WARNING: daemon restarted\n" if cmd == "am get-current-user" else ""
    assert phone.read_current_user() is None


def test_cleanup_space_skips_jakarta_tz_when_leave_space_fails(monkeypatch):
    tz_calls: list[str] = []
    closed: list[bool] = []
    phone = SimpleNamespace(
        guard=fake_guard(),
        link_dead_exceeded=lambda: False,
        timezone=lambda: "America/New_York",
        close=lambda: closed.append(True),
        shell=lambda *_a, **_k: "",
    )
    monkeypatch.setattr(cli, "leave_space", lambda _p: False)
    monkeypatch.setattr(cli.timezone, "to_jakarta", lambda _p: tz_calls.append("jakarta"))

    cli._cleanup_space(phone, restore_tz=True, reset_stayon=False)
    assert tz_calls == []
    assert closed == [True]


def test_cli_main_releases_lock_and_resets_status_even_if_write_status_fails(tmp_path, monkeypatch):
    released: list[bool] = []
    statuses: list[str] = []

    class FakeLock:
        def __init__(self, **_kw):
            self._held = False

        def acquire(self, wait_s=0.0):
            self._held = True

        def held_by_me(self):
            return self._held

        def release(self):
            released.append(True)
            self._held = False
            raise PermissionError("transient lock release error")

    def fake_write_status(_path, payload):
        statuses.append(payload["state"])
        if payload["state"] == "running":
            raise PermissionError("WinError 5 on running status")

    monkeypatch.setattr(cli, "PhoneLock", FakeLock)
    monkeypatch.setattr(cli, "write_status", fake_write_status)
    monkeypatch.setattr(cli, "require_window", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "setup", lambda *_a, **_k: None)
    monkeypatch.setattr(cli.Settings, "load", classmethod(lambda cls: Settings(data_dir=tmp_path)))
    monkeypatch.setattr(cli, "cmd_leave_space", lambda _args, _settings: cli.EXIT_OK)

    code = cli.main(["leave-space"])
    assert code == cli.EXIT_OK
    assert released == [True]
    assert statuses == ["running", "idle"]


def test_g2g_finally_restores_dnd_even_when_post_window_closed():
    """Ending past 10:00 WIB must still restore User 0 DND via guard.cleanup()."""
    closed_guard = window.WindowGuard(
        clock=lambda: datetime(2026, 12, 16, 10, 5, tzinfo=WIB),
        mode="post",
        allow_outside=False,
    )
    phone = FakePhone(guard=closed_guard)
    phone.expect(r"settings --user 0 get global zen_mode", "0")
    # Put DND on before window closed? Simulate by setting clock inside window first, then closing window.
    clock_state = {"t": datetime(2026, 12, 16, 9, 59, tzinfo=WIB)}
    dyn_guard = window.WindowGuard(clock=lambda: clock_state["t"], mode="post", allow_outside=False)
    phone = FakePhone(guard=dyn_guard)
    phone.expect(r"settings --user 0 get global zen_mode", "0")

    def close_window_and_fail(*_a, **_k):
        clock_state["t"] = datetime(2026, 12, 16, 10, 5, tzinfo=WIB)
        raise RuntimeError("boom after 10:00")

    import robotapp.leakcheck as lc_mod

    orig_check = lc_mod.check_g2g
    lc_mod.check_g2g = close_window_and_fail
    try:
        gs = g2g.G2GSitting(phone, FakeScreen(), Journal(Path(":memory:")), chameleon=None, emit=lambda _e: None)
        sit = sitting.Sitting(job_id="g2g-1", brand="g2g", user=0, proxy_id="", posts=[])
        with pytest.raises(RuntimeError, match="boom after 10:00"):
            gs.run(sit)
    finally:
        lc_mod.check_g2g = orig_check

    assert "settings --user 0 put global zen_mode 0" in phone.commands


def test_probe_recovery_dead_u2_detach_does_not_poison_successful_owner_restore(monkeypatch):
    mdns = f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp"
    wall = datetime(2026, 12, 16, 2, 0, tzinfo=WIB)
    guard = bench.ProbeWindow(lambda: wall)
    phone = PinnedVerifiedMdnsAdbPhone(Path("adb"), mdns, guard, sleep=lambda _s: None)

    state = {"user": 11, "timeout": "510000", "zone": "America/New_York", "stopped": False}

    def fake_run(cmd, **_kw):
        args = [str(c) for c in cmd]
        if args[1:] == ["devices", "-l"]:
            out = f"List of devices attached\n{mdns} device product:X6815D-GL model:{PINNED_MODEL}\n"
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        shell_cmd = args[-1]
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_USB_SERIAL}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="Infinix X6815D\n", stderr="")
        if shell_cmd == "am get-current-user":
            return SimpleNamespace(returncode=0, stdout=f"{state['user']}\n".encode(), stderr=b"")
        if "put system screen_off_timeout" in shell_cmd:
            state["timeout"] = "30000"
            return SimpleNamespace(returncode=0, stdout=b"__RB_BSEP_0__\n__RB_BSEP_1__\n", stderr=b"")
        if "get system screen_off_timeout" in shell_cmd:
            return SimpleNamespace(returncode=0, stdout=f"{state['timeout']}\n".encode(), stderr=b"")
        if shell_cmd == "am switch-user 0":
            state["user"] = 0
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if shell_cmd.startswith("am stop-user "):
            state["stopped"] = True
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if shell_cmd == "cmd user list":
            return SimpleNamespace(returncode=0, stdout=b"Users:\n\tUserInfo{0:Owner:c13} running\n\tUserInfo{11:vtubers:410}\n", stderr=b"")
        if "set-timezone Asia/Jakarta" in shell_cmd:
            state["zone"] = "Asia/Jakarta"
            return SimpleNamespace(returncode=0, stdout=b"__RB_BSEP_0__\nAsia/Jakarta\n__RB_BSEP_1__\n__RB_BSEP_2__\n__RB_BSEP_3__\n", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    events: list[dict] = []
    dead_screen = SimpleNamespace(detach=lambda: (_ for _ in ()).throw(ConnectionResetError("u2 dead")))

    res = probe_recovery.recover_probe_cleanup(
        phone,
        screen=dead_screen,
        switched=True,
        previous_timeout="30000",
        zone_changed=True,
        events=events,
        lock_held=True,
        now=lambda: wall,
        clock=lambda: 0.0,
        sleep=lambda _s: None,
    )
    assert res.ok is True
    assert state == {"user": 0, "timeout": "30000", "zone": "Asia/Jakarta", "stopped": True}
    assert any(ev["t"] == "cleanup_warning" and ev["action"] == "detach screen" for ev in events)
    assert not any(ev["t"] == "cleanup_error" for ev in events)


def test_run_live_lock_held_does_not_emit_bogus_search_guard_and_u2_error_still_writes_report(tmp_path, monkeypatch):
    """Regression for nd_ig_3 (LockHeld -> bogus 17-search search_guard) and u2 custom exceptions."""
    wall = datetime(2026, 12, 16, 2, 0, tzinfo=WIB)
    wt = tmp_path / "wt"
    (wt / "nichebench").mkdir(parents=True)
    # Seed historical ledger entries that existed BEFORE the probe tried to take the lock.
    ledger = wt / "warmup_search_ledger.json"
    ledger.write_text(
        json.dumps({"entries": [{"app": "instagram", "query": f"q{i}", "at": "2026-12-15T12:00:00+07:00"} for i in range(5)]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(bench, "WORKTREE_DATA", wt)
    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path / "shared")
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: (_ for _ in ()).throw(LockHeld("locked by owner-hora")),
            held_by_me=lambda: False,
            release=lambda: True,
        ),
    )

    rep = bench.run_live(
        "instagram",
        minutes=5.0,
        sample_feed=5,
        label="lock_held_feed_only",
        out_dir=wt / "nichebench",
        allow_writes=False,
        vtubers_build_probe=True,
        feed_only=True,
        now=lambda: wall,
        sleep=lambda _s: None,
    )
    assert rep["cases"][0]["reason"] == "LockHeld"
    assert rep["nsf2_metrics"]["searches"] == 0
    out_dir = Path(rep["output_dir"])
    events = json.loads((out_dir / "events.json").read_text(encoding="utf-8"))
    assert not any(ev.get("reason") == "search_guard" for ev in events)
    assert (out_dir / "report.json").is_file()


def test_run_live_propagates_outside_window_after_lock_acquire(tmp_path, monkeypatch):
    """Regression for M6: OutsideWindow after waiting on PhoneLock must propagate, never be swallowed."""
    from robotapp.window import OutsideWindow

    times = iter([
        datetime(2026, 12, 16, 5, 29, 50, tzinfo=WIB),
        datetime(2026, 12, 16, 5, 29, 50, tzinfo=WIB),
        datetime(2026, 12, 16, 5, 31, 0, tzinfo=WIB),
    ])
    released: list[bool] = []
    wt = tmp_path / "wt"
    (wt / "nichebench").mkdir(parents=True)
    monkeypatch.setattr(bench, "WORKTREE_DATA", wt)
    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path / "shared")
    monkeypatch.setattr(
        bench,
        "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: None,
            held_by_me=lambda: not released,
            release=lambda: (released.append(True), True)[1],
        ),
    )
    with pytest.raises(OutsideWindow):
        bench.run_live(
            "tiktok",
            minutes=5.0,
            sample_feed=0,
            label="window_cutoff_after_lock",
            out_dir=wt / "nichebench",
            allow_writes=False,
            vtubers_build_probe=True,
            now=lambda: next(times),
            sleep=lambda _s: None,
        )
    assert released == [True]


def test_probe_recovery_succeeds_on_verified_mdns_when_same_phone_usb_plugs_in_mid_run(monkeypatch):
    """Regression for yt_fx_12: USB cable appearing mid-run must not break verified_mdns cleanup."""
    mdns = f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp"
    wall = datetime(2026, 12, 16, 4, 17, tzinfo=WIB)
    guard = bench.ProbeWindow(lambda: wall)
    phone = PinnedVerifiedMdnsAdbPhone(Path("adb"), mdns, guard, sleep=lambda _s: None)
    state = {"user": 11, "timeout": "510000", "zone": "America/New_York", "stopped": False}

    def fake_run(cmd, **_kw):
        args = [str(c) for c in cmd]
        if args[1:] == ["devices", "-l"]:
            out = (
                "List of devices attached\n"
                f"{PINNED_USB_SERIAL} device product:X6815D-GL model:{PINNED_MODEL}\n"
                f"{mdns} device product:X6815D-GL model:{PINNED_MODEL}\n"
            )
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        shell_cmd = args[-1]
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_USB_SERIAL}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="Infinix X6815D\n", stderr="")
        if shell_cmd == "am get-current-user":
            return SimpleNamespace(returncode=0, stdout=f"{state['user']}\n".encode(), stderr=b"")
        if "put system screen_off_timeout" in shell_cmd:
            state["timeout"] = "30000"
            return SimpleNamespace(returncode=0, stdout=b"__RB_BSEP_0__\n__RB_BSEP_1__\n", stderr=b"")
        if "get system screen_off_timeout" in shell_cmd:
            return SimpleNamespace(returncode=0, stdout=f"{state['timeout']}\n".encode(), stderr=b"")
        if shell_cmd == "am switch-user 0":
            state["user"] = 0
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if shell_cmd.startswith("am stop-user "):
            state["stopped"] = True
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if shell_cmd == "cmd user list":
            return SimpleNamespace(returncode=0, stdout=b"Users:\n\tUserInfo{0:Owner:c13} running\n\tUserInfo{11:vtubers:410}\n", stderr=b"")
        if "set-timezone Asia/Jakarta" in shell_cmd:
            state["zone"] = "Asia/Jakarta"
            return SimpleNamespace(returncode=0, stdout=b"__RB_BSEP_0__\nAsia/Jakarta\n__RB_BSEP_1__\n__RB_BSEP_2__\n__RB_BSEP_3__\n", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    events: list[dict] = []
    res = probe_recovery.recover_probe_cleanup(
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
    assert res.ok is True
    assert state == {"user": 0, "timeout": "30000", "zone": "Asia/Jakarta", "stopped": True}
    assert not any(ev["t"] == "cleanup_error" for ev in events)

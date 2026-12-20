"""Offline tests for [NSF2] vtubers build-probe measurement controls."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import WarmupSpec
from robotapp.warmup.probe_device import select_pinned_usb_serial
from robotapp.warmup.search_budget import MAX_LIVE_SEARCHES_PER_DAY, record_live_search, summary
from robotapp.warmup.seed_steer import live_search_allowed, reserve_live_search


def _write_status(data_dir: Path, state: str = "idle", job: str = "sitting") -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "status.json"
    path.write_text(
        json.dumps({"updated_at": "2026-12-15T12:00:00+07:00", "job": job, "state": state}),
        encoding="utf-8",
    )
    return path


def _seed_cap(ledger: Path, app: str, now: datetime) -> None:
    for i in range(MAX_LIVE_SEARCHES_PER_DAY):
        record_live_search(
            app, f"q{i}", mode="build_probe", ok=False, ledger_path=ledger,
            now=now - timedelta(minutes=2 + i),
        )


def _setup_live_fakes(
    monkeypatch,
    tmp_path: Path,
    *,
    main_dir: Path | None = None,
    wt_dir: Path | None = None,
    serial: str = bench.VTUBERS_USB_SERIAL,
    expected_model: str = bench.MODEL,
    battery_fn=None,
    worker_cls=None,
    trace: list | None = None,
    on_switch=None,
    on_zone=None,
    on_wake=None,
):
    shared = main_dir or (tmp_path / "main_data")
    worktree = wt_dir or (tmp_path / "wt_data")
    shared.mkdir(parents=True, exist_ok=True)
    worktree.mkdir(parents=True, exist_ok=True)
    _write_status(shared, "idle")
    events = trace if trace is not None else []
    lock_events = []
    current_u = ["0"]

    def make_phone(_adb, dev_serial, guard, **_kw):
        def _switch(u):
            events.append(("switch", int(u)))
            if on_switch:
                on_switch(int(u))
            current_u[0] = str(u)

        def _stop(u):
            events.append(("stop", int(u)))

        def _shell(cmd, timeout=60):
            if cmd == "am get-current-user":
                return current_u[0]
            if "/proc/meminfo" in cmd:
                return "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            if "/proc/loadavg" in cmd:
                return "1.85 1.42 1.18 2/1120 14820\n"
            return "30000"

        return SimpleNamespace(
            serial=dev_serial,
            expected_model=expected_model,
            guard=guard,
            shell=_shell,
            switch_user=_switch,
            stop_user=_stop,
            battery=battery_fn or (lambda: SimpleNamespace(temperature_c=36.0, level=90)),
        )

    raw_screen = SimpleNamespace(
        elements=lambda *, force_ocr=False: [Element(text="App")],
        detach=lambda: events.append("detach"),
        size=lambda: (1080, 2400),
        tap_xy=lambda *_a, **_kw: None,
        human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
    )

    class DefaultWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES[driver.spec.platform],
            )

        def _read_you_channel_and_handle(self):
            return ("vtubers", bench.HANDLES["youtube"])

        def _run_seed_phase(self):
            return False

    def _set_zone(_phone, zone):
        events.append(("zone", zone))
        if on_zone:
            on_zone(zone)

    def _wake(_phone, user, **kw):
        events.append(("wake", user, kw.get("extend_timeout_ms")))
        if on_wake:
            on_wake(user, kw)

    def _restore_timeout(_phone, user, value):
        events.append(("timeout", user, value))

    monkeypatch.setattr(bench, "SHARED_DATA", shared)
    monkeypatch.setattr(bench, "WORKTREE_DATA", worktree)
    monkeypatch.setattr(
        bench, "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: (lock_events.append("acquire"), events.append("lock")),
            release=lambda: (lock_events.append("release"), events.append("release")) and True,
        ),
    )
    def fake_open_pinned_usb(adb, guard, *, pinned_serial=bench.VTUBERS_USB_SERIAL, pinned_model=bench.MODEL, **_kw):
        inventory = f"List of devices attached\n{serial} device model:{expected_model}\n"
        chosen = select_pinned_usb_serial(inventory, pinned_serial=pinned_serial, pinned_model=pinned_model)
        return make_phone(adb, chosen, guard)

    monkeypatch.setattr(bench, "discover_serial", lambda _adb: serial)
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(bench, "open_pinned_usb_phone", fake_open_pinned_usb)
    monkeypatch.setattr(bench, "wake_screen_stealth", _wake)
    monkeypatch.setattr(bench, "restore_screen_timeout", _restore_timeout)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", _set_zone)
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_a, **_kw: raw_screen)
    monkeypatch.setitem(bench.RUNNERS, "instagram", worker_cls or DefaultWorker)
    return shared, worktree, lock_events, events


def test_cli_opt_in_required_for_over_6m_and_strict_booleans(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path / "main_data")
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path / "wt_data")
    out_dir = tmp_path / "out"
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--minutes", "10", "--out-dir", str(out_dir)])
    with pytest.raises(SystemExit):
        bench.main(["--vtubers-build-probe", "--app", "ig"])
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--vtubers-build-probe", "--minutes", "nan", "--out-dir", str(out_dir)])
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--vtubers-build-probe", "--minutes", "inf", "--out-dir", str(out_dir)])
    with pytest.raises(ValueError, match="duration"):
        bench.run_live("instagram", minutes=10.0, sample_feed=0, label="bad", out_dir=out_dir, allow_writes=False)
    # Strict boolean enforcement: truthy non-bools never enable opt-in or feed_only.
    with pytest.raises(ValueError, match="strict boolean"):
        bench.run_live("instagram", minutes=10.0, sample_feed=0, label="truthy", out_dir=out_dir,
                       allow_writes=False, vtubers_build_probe=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="strict boolean"):
        bench.run_live("instagram", minutes=4.0, sample_feed=5, label="truthy2", out_dir=out_dir,
                       allow_writes=False, vtubers_build_probe=True, feed_only="yes")  # type: ignore[arg-type]


def test_local_ledger_increments_at_cap_without_writing_main(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 0, tzinfo=bench.WIB)
    main_dir = tmp_path / "main_data"
    wt_dir = tmp_path / "wt_data"
    main_ledger = main_dir / "sst-tmp" / "live_search_ledger.json"
    wt_ledger = wt_dir / "sst-tmp" / "live_search_ledger.json"
    _seed_cap(main_ledger, "instagram", now_t)
    _seed_cap(wt_ledger, "instagram", now_t)
    seen = {}

    class ProbeWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            seen["niche_searches"] = self.spec.niche_searches
            seen["allow_writes"] = self.driver.allow_writes
            seen["ledger_path"] = self.driver.search_ledger_path
            seen["reserve_ok"] = reserve_live_search(
                self.driver.phone, "instagram", "hololive",
                ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
            )
            return False

    _, _, lock_events, _ = _setup_live_fakes(
        monkeypatch, tmp_path, main_dir=main_dir, wt_dir=wt_dir, worker_cls=ProbeWorker,
    )

    # Without opt-in, daily cap on main ledger blocks run_live before touching the phone.
    blocked = bench.run_live(
        "instagram", minutes=4.0, sample_feed=0, label="capblock", out_dir=tmp_path / "out",
        allow_writes=False, now=lambda: now_t,
    )
    assert blocked["cases"][0]["reason"] == "search_budget"
    assert lock_events == ["acquire", "release"]

    # With strict opt-in, >6m and repeated search at cap use WORKTREE_DATA ledger only.
    report = bench.run_live(
        "instagram", minutes=12.0, sample_feed=0, label="capallow", out_dir=tmp_path / "out",
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t,
    )
    assert seen["niche_searches"] == 1
    assert seen["allow_writes"] is False
    assert seen["ledger_path"] == wt_ledger
    assert seen["reserve_ok"][0] is True
    assert summary(wt_ledger, now=now_t)["instagram"]["today_count"] == MAX_LIVE_SEARCHES_PER_DAY + 1
    assert summary(main_ledger, now=now_t)["instagram"]["today_count"] == MAX_LIVE_SEARCHES_PER_DAY
    assert not (main_dir / "transports.json").exists()
    assert report["cases"][0]["reason"] != "search_budget"


def test_ledger_malformed_or_unwritable_fails_closed_even_in_build_probe(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 5, tzinfo=bench.WIB)
    wt_dir = tmp_path / "wt_data"
    ledger = wt_dir / "sst-tmp" / "live_search_ledger.json"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("{corrupt", encoding="utf-8")

    _setup_live_fakes(monkeypatch, tmp_path, wt_dir=wt_dir)
    report = bench.run_live(
        "instagram", minutes=10.0, sample_feed=0, label="corrupt", out_dir=tmp_path / "out",
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t,
    )
    assert report["cases"][0]["reason"] == "search_budget"

    # Also test unwritable ledger during reserve_live_search.
    valid_ledger = wt_dir / "sst-tmp" / "valid.json"
    _seed_cap(valid_ledger, "instagram", now_t)
    phone = SimpleNamespace(
        serial=bench.VTUBERS_USB_SERIAL,
        expected_model=bench.MODEL,
        _vtubers_build_probe={
            "build_probe": True,
            "brand_id": bench.BRAND,
            "user": 11,
            "app": "instagram",
            "handle": bench.HANDLES["instagram"],
        },
    )
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    monkeypatch.setattr("robotapp.warmup.seed_steer.record_live_search",
                        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("read-only")))
    assert reserve_live_search(phone, "instagram", "hololive", ledger_path=valid_ledger, now=now_t) == (
        False, "search ledger unavailable",
    )


def test_exemption_scope_rejects_mismatches_and_job_json_flags(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 10, tzinfo=bench.WIB)
    ledger = tmp_path / "live_search_ledger.json"
    _seed_cap(ledger, "instagram", now_t)
    _seed_cap(ledger, "tiktok", now_t)

    valid_probe = {
        "build_probe": True,
        "brand_id": bench.BRAND,
        "user": 11,
        "app": "instagram",
        "handle": bench.HANDLES["instagram"],
    }
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")

    phone = SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL,
                            _vtubers_build_probe=dict(valid_probe))
    assert live_search_allowed(phone, "instagram", ledger_path=ledger, now=now_t)[0] is True

    bad_cases = [
        SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "handle": "wrong_handle"}),
        SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "brand_id": "other_brand"}),
        SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "user": 12}),
        SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "app": "youtube"}),
        SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model="SM_S936B",
                        _vtubers_build_probe=dict(valid_probe)),
        SimpleNamespace(serial="SM_S936B", expected_model=bench.MODEL,
                        _vtubers_build_probe=dict(valid_probe)),
        SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "build_probe": False}),
    ]
    for bad_phone in bad_cases:
        assert live_search_allowed(bad_phone, "instagram", ledger_path=ledger, now=now_t)[0] is False

    assert live_search_allowed(phone, "tiktok", ledger_path=ledger, now=now_t)[0] is False

    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    assert live_search_allowed(phone, "instagram", ledger_path=ledger, now=now_t)[0] is False

    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "j1", "brand": "vtubers", "brand_id": bench.BRAND,
        "user": 11, "proxy_id": "p", "profile_id": "prof", "platform": "instagram",
        "day_index": 1, "targets": {"watch_time_s": 60}, "test_mode": True,
    })
    assert spec.test_mode is True
    assert not hasattr(spec, "nsf2_long_session")
    plain_phone = SimpleNamespace(serial=bench.VTUBERS_USB_SERIAL, expected_model=bench.MODEL)
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    assert live_search_allowed(plain_phone, "instagram", ledger_path=ledger, now=now_t)[0] is False


def test_usb_serial_and_model_mismatch_rejected_for_build_probe(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 12, tzinfo=bench.WIB)
    for idx, (serial, model) in enumerate([
        ("9999999999999999", bench.MODEL),
        ("SM_S936B", bench.MODEL),
        ("192.168.1.52:5555", bench.MODEL),
        (bench.VTUBERS_USB_SERIAL, "SM_S936B"),
    ]):
        trace = []
        _setup_live_fakes(monkeypatch, tmp_path / f"case_{idx}", serial=serial, expected_model=model, trace=trace)
        rep = bench.run_live(
            "instagram", minutes=10.0, sample_feed=0, label=f"usb{idx}",
            out_dir=tmp_path / f"out_{idx}", allow_writes=False, vtubers_build_probe=True,
            now=lambda: now_t,
        )
        assert rep["cases"][0]["reason"] == "device_guard"
        assert trace == ["lock", "release"]


def test_switching_to_busy_before_setup_and_cleanup_exception(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 15, tzinfo=bench.WIB)

    # 1. Missing status.json -> fails closed
    shared, _, _, trace = _setup_live_fakes(monkeypatch, tmp_path / "missing")
    (shared / "status.json").unlink()
    rep_missing = bench.run_live("instagram", minutes=3.0, sample_feed=0, label="nostat",
                                 out_dir=tmp_path / "out1", allow_writes=False, now=lambda: now_t)
    assert rep_missing["cases"][0]["reason"] == "main_busy"
    assert trace == ["lock", "release"]

    # 2. Flips to busy right after battery read (before switch_user) -> aborts before switching user
    shared2 = tmp_path / "flip_bat" / "main_data"
    trace2 = []

    def flip_on_battery():
        _write_status(shared2, "running", "sitting")
        return SimpleNamespace(temperature_c=36.0, level=90)

    _setup_live_fakes(monkeypatch, tmp_path / "flip_bat", main_dir=shared2, battery_fn=flip_on_battery, trace=trace2)
    rep_bat = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="flipbat",
                             out_dir=tmp_path / "out2", allow_writes=False, vtubers_build_probe=True,
                             now=lambda: now_t)
    assert rep_bat["cases"][0]["reason"] == "main_busy"
    assert ("switch", 11) not in trace2
    assert trace2 == ["lock", "release"]

    # 3. Flips to busy after user switch (before timezone) -> aborts before timezone, restores User 0 and lock
    shared3 = tmp_path / "flip_tz" / "main_data"
    trace3 = []

    def flip_on_switch(user):
        if user == 11:
            _write_status(shared3, "running", "sitting")

    _setup_live_fakes(monkeypatch, tmp_path / "flip_tz", main_dir=shared3, on_switch=flip_on_switch, trace=trace3)
    rep_tz = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="fliptz",
                            out_dir=tmp_path / "out3", allow_writes=False, vtubers_build_probe=True,
                            now=lambda: now_t)
    assert rep_tz["cases"][0]["reason"] == "main_busy"
    assert ("zone", bench.timezone.NEW_YORK) not in trace3
    assert trace3 == ["lock", ("switch", 11), ("switch", 0), ("stop", 11), "release"]

    # 4. Flips to busy after timezone (before wake) -> restores timeout/User0/Jakarta/lock via cleanup exception
    shared4 = tmp_path / "flip_wake" / "main_data"
    trace4 = []

    def flip_on_zone(zone):
        if zone == bench.timezone.NEW_YORK:
            _write_status(shared4, "running", "sitting")

    _setup_live_fakes(monkeypatch, tmp_path / "flip_wake", main_dir=shared4, on_zone=flip_on_zone, trace=trace4)
    rep_wake = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="flipwake",
                              out_dir=tmp_path / "out4", allow_writes=False, vtubers_build_probe=True,
                              now=lambda: now_t)
    assert rep_wake["cases"][0]["reason"] == "main_busy"
    assert not any(isinstance(item, tuple) and item[0] == "wake" for item in trace4)
    assert trace4 == [
        "lock", ("switch", 11), ("zone", bench.timezone.NEW_YORK),
        ("switch", 0), ("stop", 11), ("zone", bench.timezone.JAKARTA), "release",
    ]

    # 5. ProbeWindow.check raises main_busy outside cleanup, but allows cleanup actions inside guard.cleanup()
    guard = bench.ProbeWindow(lambda: now_t, on_check=lambda _a: bench.check_main_status_idle(shared4 / "status.json"))
    with pytest.raises(bench.SessionCutoff, match="main RobotApp is busy"):
        guard.check("setup")
    with guard.cleanup():
        guard.check("return to User 0")


def test_deadline_before_and_after_verification_and_feed_reserve(tmp_path, monkeypatch):
    start_t = datetime(2026, 12, 15, 14, 0, tzinfo=bench.WIB)
    observed = {}

    class InspectDeadlineWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=self._open_app,
                _back_to_feed=lambda: None,
                _handle=self._read_handle,
            )

        def _open_app(self):
            observed["pre_guard_deadline"] = self.driver.phone.guard.deadline
            observed["pre_spec_deadline"] = self.spec.must_finish_by
            observed["pre_long_session"] = self.driver.nsf2_long_session
            observed["pre_probe_attr"] = hasattr(self.driver.phone, "_vtubers_build_probe")

        def _read_handle(self):
            return bench.HANDLES["instagram"]

        def _run_seed_phase(self):
            observed["post_guard_deadline"] = self.driver.phone.guard.deadline
            observed["seed_spec_deadline"] = self.spec.must_finish_by
            observed["post_long_session"] = self.driver.nsf2_long_session
            observed["post_probe_attr"] = hasattr(self.driver.phone, "_vtubers_build_probe")
            return False

    monkeypatch.setattr(bench, "sample_probe_feed", lambda worker, *_a, **_kw: observed.__setitem__(
        "feed_spec_deadline", worker.spec.must_finish_by
    ))
    _setup_live_fakes(monkeypatch, tmp_path / "ok", worker_cls=InspectDeadlineWorker)
    bench.run_live(
        "instagram", minutes=15.0, sample_feed=5, label="verifyok", out_dir=tmp_path / "out_ok",
        allow_writes=False, vtubers_build_probe=True, now=lambda: start_t,
    )
    # Before verification: capped at 6m, nsf2_long_session=False, no _vtubers_build_probe.
    assert observed["pre_guard_deadline"] == start_t + timedelta(minutes=6)
    assert observed["pre_spec_deadline"] == start_t + timedelta(minutes=6)
    assert observed["pre_long_session"] is False
    assert observed["pre_probe_attr"] is False
    # After verification: extended to 15m, seed phase gets 65s feed reserve, restored for feed.
    assert observed["post_guard_deadline"] == start_t + timedelta(minutes=15)
    assert observed["seed_spec_deadline"] == start_t + timedelta(minutes=15) - timedelta(seconds=65)
    assert observed["feed_spec_deadline"] == start_t + timedelta(minutes=15)
    assert observed["post_long_session"] is True
    assert observed["post_probe_attr"] is True

    # Short build probe (<=6m): nsf2_long_session stays False even after verification.
    observed.clear()
    _setup_live_fakes(monkeypatch, tmp_path / "short", worker_cls=InspectDeadlineWorker)
    bench.run_live(
        "instagram", minutes=6.0, sample_feed=0, label="shortbp", out_dir=tmp_path / "out_short",
        allow_writes=False, vtubers_build_probe=True, now=lambda: start_t,
    )
    assert observed["post_long_session"] is False

    # Handle mismatch: fails with account_guard, deadline never extends, nsf2_long_session stays False.
    mismatch_seen = {}

    class WrongHandleWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: "wrong_account_handle",
            )

        def _run_seed_phase(self):
            mismatch_seen["seed_ran"] = True
            return False

    _setup_live_fakes(monkeypatch, tmp_path / "bad", worker_cls=WrongHandleWorker)
    rep_bad = bench.run_live(
        "instagram", minutes=15.0, sample_feed=0, label="badhandle", out_dir=tmp_path / "out_bad",
        allow_writes=False, vtubers_build_probe=True, now=lambda: start_t,
    )
    assert rep_bad["cases"][0]["reason"] == "account_guard"
    assert "seed_ran" not in mismatch_seen


def test_cleanup_buffer_5m_before_posting_window_cutoff(tmp_path, monkeypatch):
    # At 05:20 WIB, 15-min probe must clamp to 05:25:00 WIB (5-min cleanup buffer before 05:30 WIB),
    # and nsf2_long_session must remain False because <=6m remain.
    start_t = datetime(2026, 12, 15, 5, 20, tzinfo=bench.WIB)
    seen = {}

    class DeadlineWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            seen["deadline"] = self.spec.must_finish_by
            seen["long_session"] = self.driver.nsf2_long_session
            return False

    _setup_live_fakes(monkeypatch, tmp_path / "c1", worker_cls=DeadlineWorker)
    bench.run_live("instagram", minutes=15.0, sample_feed=0, label="cutoff", out_dir=tmp_path / "out1",
                   allow_writes=False, vtubers_build_probe=True, now=lambda: start_t)
    assert seen["deadline"] == datetime(2026, 12, 15, 5, 25, 0, tzinfo=bench.WIB)
    assert seen["long_session"] is False

    # Inside 5-min cleanup buffer (05:25:00 and 05:26:00 WIB) -> immediate window_cutoff before touching phone.
    for idx, late_t in enumerate([
        datetime(2026, 12, 15, 5, 25, 0, tzinfo=bench.WIB),
        datetime(2026, 12, 15, 5, 26, 0, tzinfo=bench.WIB),
    ]):
        trace = []
        _setup_live_fakes(monkeypatch, tmp_path / f"late_{idx}", trace=trace)
        rep_late = bench.run_live("instagram", minutes=5.0, sample_feed=0, label=f"toolate{idx}",
                                  out_dir=tmp_path / f"out_late_{idx}",
                                  allow_writes=False, vtubers_build_probe=True, now=lambda: late_t)
        assert rep_late["cases"][0]["reason"] == "window_cutoff"
        assert trace == ["lock", "release"]

    # Hard stop 05:30-10:00 WIB raises OutsideWindow.
    with pytest.raises(bench.OutsideWindow):
        bench.run_live("instagram", minutes=5.0, sample_feed=0, label="posting",
                       out_dir=tmp_path / "out_post", allow_writes=False, vtubers_build_probe=True,
                       now=lambda: datetime(2026, 12, 15, 5, 30, tzinfo=bench.WIB))


def test_thermal_42c_startup_45c_runtime_and_full_cleanup_restore(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 20, tzinfo=bench.WIB)

    # 1. Startup heat >= 42 C stops before switching user and releases lock.
    trace_start = []
    _setup_live_fakes(
        monkeypatch, tmp_path / "hot42",
        battery_fn=lambda: SimpleNamespace(temperature_c=42.0, level=90),
        trace=trace_start,
    )
    rep_hot = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="hot42",
                             out_dir=tmp_path / "out42", allow_writes=False, vtubers_build_probe=True,
                             now=lambda: now_t)
    assert rep_hot["cases"][0]["reason"] == "startup_limits"
    assert trace_start == ["lock", "release"]

    # 2. Runtime heat >= 45 C aborts with thermal_pause and restores User 0, timeout, Jakarta zone, lock.
    temp = [36.0]
    trace_run = []

    class OverheatWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            temp[0] = 45.0
            self.driver.check_environment()
            return False

    _setup_live_fakes(
        monkeypatch, tmp_path / "hot45",
        battery_fn=lambda: SimpleNamespace(temperature_c=temp[0], level=90),
        worker_cls=OverheatWorker,
        trace=trace_run,
    )
    rep_45 = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="hot45",
                            out_dir=tmp_path / "out45", allow_writes=False, vtubers_build_probe=True,
                            now=lambda: now_t)
    assert rep_45["cases"][0]["reason"] == "thermal_pause"
    assert trace_run == [
        "lock",
        ("switch", 11),
        ("zone", bench.timezone.NEW_YORK),
        ("wake", 11, 390000),
        ("wake", 11, 630000),
        "detach",
        ("timeout", 11, "30000"),
        ("switch", 0),
        ("stop", 11),
        ("zone", bench.timezone.JAKARTA),
        "release",
    ]


def test_write_safety_and_failed_search_ledger_in_worktree(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 25, tzinfo=bench.WIB)
    wt_dir = tmp_path / "wt_data"
    ledger = wt_dir / "sst-tmp" / "live_search_ledger.json"
    _seed_cap(ledger, "instagram", now_t)

    class WriteAndFailWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            ok, _ = reserve_live_search(
                self.driver.phone, "instagram", "hololive",
                ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
            )
            assert ok
            with pytest.raises(bench.SessionCutoff, match="refused a protected screen control"):
                self.driver.screen.tap(Element(text="Follow", bounds=(10, 10, 100, 100), enabled=True))
            raise RuntimeError("search_failed_after_reserve")

    _setup_live_fakes(monkeypatch, tmp_path, wt_dir=wt_dir, worker_cls=WriteAndFailWorker)
    rep_fail = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="failrec",
                              out_dir=tmp_path / "out", allow_writes=False, vtubers_build_probe=True,
                              now=lambda: now_t)
    assert rep_fail["cases"][0]["reason"] == "RuntimeError"
    assert summary(ledger, now=now_t)["instagram"]["today_count"] == MAX_LIVE_SEARCHES_PER_DAY + 1


def test_feed_only_search_free_live_diagnostic_and_cli_validation(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 30, tzinfo=bench.WIB)

    # CLI validation for --feed-only
    for bad_argv in [
        ["--feed-only", "--live", "ig", "--sample-feed", "5"],  # missing --vtubers-build-probe
        ["--feed-only", "--vtubers-build-probe", "--sample-feed", "5"],  # missing --live
        ["--feed-only", "--live", "ig", "--vtubers-build-probe", "--sample-feed", "0"],  # sample-feed < 1
        ["--feed-only", "--live", "ig", "--vtubers-build-probe", "--sample-feed", "21"],  # sample-feed > 20
        ["--feed-only", "--live", "ig", "--vtubers-build-probe", "--sample-feed", "5", "--allow-writes"],
        ["--feed-only", "--live", "ig", "--vtubers-build-probe", "--sample-feed", "5", "--search-stream"],
    ]:
        with pytest.raises(SystemExit):
            bench.main(bad_argv)

    # Live search-free diagnostic: exact checks run, zero seed/search credit, zero ledger writes.
    wt_dir = tmp_path / "wt_data"
    wt_ledger = wt_dir / "sst-tmp" / "live_search_ledger.json"
    trace = []
    seen = {}

    class FeedOnlyWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            pytest.fail("_run_seed_phase must not run in --feed-only mode")

    def fake_sample(worker, result, limit, **_kw):
        seen["niche_searches"] = worker.spec.niche_searches
        seen["long_session"] = worker.driver.nsf2_long_session
        seen["has_probe_attr"] = hasattr(worker.driver.phone, "_vtubers_build_probe")
        seen["limit"] = limit
        result.feed_hits = 2
        result.feed_total = 3

    monkeypatch.setattr(bench, "sample_probe_feed", fake_sample)
    _setup_live_fakes(monkeypatch, tmp_path, wt_dir=wt_dir, worker_cls=FeedOnlyWorker, trace=trace)
    report = bench.run_live(
        "instagram", minutes=8.0, sample_feed=3, label="feeddiag", out_dir=tmp_path / "out",
        allow_writes=False, vtubers_build_probe=True, feed_only=True, now=lambda: now_t,
    )
    assert report["feed_only"] is True
    assert report["vtubers_build_probe"] is True
    assert report["seed_ok"] is False
    assert report["feed_niche"] == {"hits": 2, "total": 3}
    assert report["cases"][0]["passed"] is True
    assert report["cases"][0]["kind"] == "feed"
    assert report["nsf2_metrics"]["searches"] == 0
    assert report["nsf2_metrics"]["niche_watches"] == 0
    assert seen == {"niche_searches": 0, "long_session": False, "has_probe_attr": False, "limit": 3}
    assert not wt_ledger.exists()
    assert trace[-5:] == [("timeout", 11, "30000"), ("switch", 0), ("stop", 11), ("zone", bench.timezone.JAKARTA), "release"]

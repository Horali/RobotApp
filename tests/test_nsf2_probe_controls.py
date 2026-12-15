"""Offline tests for [NSF2] vtubers build-probe measurement controls."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import WarmupSpec
from robotapp.warmup.search_budget import MAX_LIVE_SEARCHES_PER_DAY, record_live_search, summary
from robotapp.warmup.seed_steer import live_search_allowed, reserve_live_search


def _write_status(data_dir: Path, state: str = "idle", job: str = "sitting") -> Path:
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


def _setup_live_fakes(monkeypatch, tmp_path: Path, *, battery_fn=None, worker_cls=None):
    _write_status(tmp_path, "idle")
    cache_file = tmp_path / "transports.json"
    cache_file.write_text(json.dumps({"transports": ["0953925324001286"], "device_model": bench.MODEL}),
                          encoding="utf-8")
    lock_events = []
    current_u = ["0"]

    def make_phone(_adb, _serial, guard, **_kw):
        return SimpleNamespace(
            serial="0953925324001286",
            expected_model=bench.MODEL,
            guard=guard,
            shell=lambda cmd: current_u[0] if cmd == "am get-current-user" else "30000",
            switch_user=lambda u: current_u.__setitem__(0, str(u)),
            stop_user=lambda _u: None,
            battery=battery_fn or (lambda: SimpleNamespace(temperature_c=36.0, level=90)),
        )

    raw_screen = SimpleNamespace(
        elements=lambda *, force_ocr=False: [Element(text="App")],
        detach=lambda: None,
        size=lambda: (1080, 2400),
        tap_xy=lambda *_a, **_kw: None,
        human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
    )

    class DefaultWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES[driver.spec.platform],
            )

        def _read_you_channel_and_handle(self):
            return ("vtubers", bench.HANDLES["youtube"])

        def _run_seed_phase(self):
            return False

    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path)
    monkeypatch.setattr(
        bench, "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: lock_events.append("acquire"),
            release=lambda: lock_events.append("release") or True,
        ),
    )
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "0953925324001286")
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_a, **_kw: raw_screen)
    monkeypatch.setitem(bench.RUNNERS, "instagram", worker_cls or DefaultWorker)
    return lock_events


def test_cli_opt_in_required_for_over_6m_and_requires_live(tmp_path):
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--minutes", "10", "--out-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        bench.main(["--vtubers-build-probe", "--app", "ig"])
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--vtubers-build-probe", "--minutes", "nan", "--out-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--vtubers-build-probe", "--minutes", "inf", "--out-dir", str(tmp_path)])
    with pytest.raises(ValueError, match="duration"):
        bench.run_live("instagram", minutes=10.0, sample_feed=0, label="bad", out_dir=tmp_path, allow_writes=False)


def test_build_probe_allows_over_6m_and_repeated_logged_search_at_cap(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 0, tzinfo=bench.WIB)
    ledger = tmp_path / "sst-tmp" / "live_search_ledger.json"
    _seed_cap(ledger, "instagram", now_t)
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
            seen["reserve_ok"] = reserve_live_search(
                self.driver.phone, "instagram", "hololive",
                ledger_path=self.driver.search_ledger_path, now=self.driver.wall_clock(),
            )
            return False

    lock_events = _setup_live_fakes(monkeypatch, tmp_path, worker_cls=ProbeWorker)

    # Without opt-in, daily cap blocks run_live before touching the phone.
    blocked = bench.run_live(
        "instagram", minutes=4.0, sample_feed=0, label="capblock", out_dir=tmp_path,
        allow_writes=False, now=lambda: now_t,
    )
    assert blocked["cases"][0]["reason"] == "search_budget"
    assert lock_events == ["acquire", "release"]

    # With strict opt-in, >6m and repeated search at cap proceed and record attempt before input.
    report = bench.run_live(
        "instagram", minutes=12.0, sample_feed=0, label="capallow", out_dir=tmp_path,
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t,
    )
    assert seen["niche_searches"] == 1
    assert seen["allow_writes"] is False
    assert seen["reserve_ok"][0] is True
    assert summary(ledger, now=now_t)["instagram"]["today_count"] == MAX_LIVE_SEARCHES_PER_DAY + 1
    assert report["cases"][0]["reason"] != "search_budget"


def test_ledger_malformed_or_unwritable_fails_closed_even_in_build_probe(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 5, tzinfo=bench.WIB)
    ledger = tmp_path / "sst-tmp" / "live_search_ledger.json"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("{corrupt", encoding="utf-8")

    _setup_live_fakes(monkeypatch, tmp_path)
    report = bench.run_live(
        "instagram", minutes=10.0, sample_feed=0, label="corrupt", out_dir=tmp_path,
        allow_writes=False, vtubers_build_probe=True, now=lambda: now_t,
    )
    assert report["cases"][0]["reason"] == "search_budget"

    # Also test unwritable ledger during reserve_live_search.
    valid_ledger = tmp_path / "sst-tmp" / "valid.json"
    _seed_cap(valid_ledger, "instagram", now_t)
    phone = SimpleNamespace(
        serial="0953925324001286",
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

    # Baseline valid
    phone = SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL, _vtubers_build_probe=dict(valid_probe))
    assert live_search_allowed(phone, "instagram", ledger_path=ledger, now=now_t)[0] is True

    # Mismatches: handle, brand, user, app, model, samsung serial, build_probe flag, build_mode off
    bad_cases = [
        SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "handle": "wrong_handle"}),
        SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "brand_id": "other_brand"}),
        SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "user": 12}),
        SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "app": "youtube"}),
        SimpleNamespace(serial="0953925324001286", expected_model="SM_S936B",
                        _vtubers_build_probe=dict(valid_probe)),
        SimpleNamespace(serial="SM_S936B", expected_model=bench.MODEL,
                        _vtubers_build_probe=dict(valid_probe)),
        SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL,
                        _vtubers_build_probe={**valid_probe, "build_probe": False}),
    ]
    for bad_phone in bad_cases:
        assert live_search_allowed(bad_phone, "instagram", ledger_path=ledger, now=now_t)[0] is False

    # Wrong app passed to live_search_allowed
    assert live_search_allowed(phone, "tiktok", ledger_path=ledger, now=now_t)[0] is False

    # Build mode off
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    assert live_search_allowed(phone, "instagram", ledger_path=ledger, now=now_t)[0] is False

    # Job JSON flags (test_mode=True) never grant exemption
    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "j1", "brand": "vtubers", "brand_id": bench.BRAND,
        "user": 11, "proxy_id": "p", "profile_id": "prof", "platform": "instagram",
        "day_index": 1, "targets": {"watch_time_s": 60}, "test_mode": True,
    })
    assert spec.test_mode is True
    plain_phone = SimpleNamespace(serial="0953925324001286", expected_model=bench.MODEL)
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    assert live_search_allowed(plain_phone, "instagram", ledger_path=ledger, now=now_t)[0] is False


def test_main_status_json_enforced_at_start_and_mid_session_sitting(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 15, tzinfo=bench.WIB)
    _setup_live_fakes(monkeypatch, tmp_path)

    # 1. Missing status.json -> fails closed
    (tmp_path / "status.json").unlink()
    rep_missing = bench.run_live("instagram", minutes=3.0, sample_feed=0, label="nostat",
                                 out_dir=tmp_path, allow_writes=False, now=lambda: now_t)
    assert rep_missing["cases"][0]["reason"] == "main_busy"

    # 2. Busy status.json -> fails closed
    _write_status(tmp_path, "running", "sitting")
    rep_busy = bench.run_live("instagram", minutes=3.0, sample_feed=0, label="busy",
                              out_dir=tmp_path, allow_writes=False, now=lambda: now_t)
    assert rep_busy["cases"][0]["reason"] == "main_busy"
    assert json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))["state"] == "running"

    # 3. Mid-session sitting flips status.json to running -> aborts cleanly
    class MidSittingWorker:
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
            _write_status(tmp_path, "running", "sitting")
            self.driver.check_environment()
            return False

    _setup_live_fakes(monkeypatch, tmp_path, worker_cls=MidSittingWorker)
    rep_mid = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="midsit",
                             out_dir=tmp_path, allow_writes=False, vtubers_build_probe=True,
                             now=lambda: now_t)
    assert rep_mid["cases"][0]["reason"] == "main_busy"


def test_cleanup_buffer_before_posting_window_cutoff(tmp_path, monkeypatch):
    # At 05:25 WIB, 15-min probe must stop at 05:29:30 WIB (30s cleanup buffer before 05:30 WIB).
    start_t = datetime(2026, 12, 15, 5, 25, tzinfo=bench.WIB)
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
            return False

    _setup_live_fakes(monkeypatch, tmp_path, worker_cls=DeadlineWorker)
    bench.run_live("instagram", minutes=15.0, sample_feed=0, label="cutoff", out_dir=tmp_path,
                   allow_writes=False, vtubers_build_probe=True, now=lambda: start_t)
    assert seen["deadline"] == datetime(2026, 12, 15, 5, 29, 30, tzinfo=bench.WIB)

    # Inside cleanup buffer (05:29:45 WIB) -> immediate window_cutoff before touching app
    late_t = datetime(2026, 12, 15, 5, 29, 45, tzinfo=bench.WIB)
    rep_late = bench.run_live("instagram", minutes=5.0, sample_feed=0, label="toolate", out_dir=tmp_path,
                              allow_writes=False, vtubers_build_probe=True, now=lambda: late_t)
    assert rep_late["cases"][0]["reason"] == "window_cutoff"


def test_normal_thermal_battery_write_safety_and_failed_search_ledger(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 14, 20, tzinfo=bench.WIB)
    ledger = tmp_path / "sst-tmp" / "live_search_ledger.json"
    _seed_cap(ledger, "instagram", now_t)

    # Startup heat >= 42 C stops before switching user.
    _setup_live_fakes(monkeypatch, tmp_path, battery_fn=lambda: SimpleNamespace(temperature_c=42.5, level=90))
    rep_hot = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="hot", out_dir=tmp_path,
                             allow_writes=False, vtubers_build_probe=True, now=lambda: now_t)
    assert rep_hot["cases"][0]["reason"] == "startup_limits"

    # Write safety: GuardedScreen refuses follow tap when allow_writes=False even in build probe;
    # failed search still leaves its attempt recorded in the shared ledger.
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

    _setup_live_fakes(monkeypatch, tmp_path, worker_cls=WriteAndFailWorker)
    rep_fail = bench.run_live("instagram", minutes=10.0, sample_feed=0, label="failrec", out_dir=tmp_path,
                              allow_writes=False, vtubers_build_probe=True, now=lambda: now_t)
    assert rep_fail["cases"][0]["reason"] == "RuntimeError"
    assert summary(ledger, now=now_t)["instagram"]["today_count"] == MAX_LIVE_SEARCHES_PER_DAY + 1


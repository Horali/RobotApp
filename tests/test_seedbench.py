from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from robotapp.warmup import creators, seedbench
from robotapp.warmup.replay_screen import ReplayMetrics
from robotapp.window import WIB


def test_frozen_niche_matches_baseline_creators() -> None:
    digest = seedbench.verify_frozen_niche_list()
    assert digest == seedbench.FROZEN_VTUBERS_SHA256
    assert tuple(sorted(creators.niche_terms("vtubers"))) == seedbench.FROZEN_VTUBERS_TERMS

    ok_vtuber, terms_v = seedbench.is_niche_frozen("@suisei", "Hoshimachi #vtuber karaoke")
    assert ok_vtuber and "vtuber" in terms_v
    ok_holo, terms_h = seedbench.is_niche_frozen("@hololive_official", "new stream tonight")
    assert ok_holo and "hololive" in terms_h
    ok_off, terms_off = seedbench.is_niche_frozen("미어캣족장", "Today's raccoon #animals")
    assert not ok_off and terms_off == []


@pytest.mark.parametrize(
    "bad_brand",
    ["speed", "ishowspeed", "timmy", "g2g", "gta6", "a71775cde9e44208b00c71b2be00fdce", "a71775cd"],
)
def test_brand_guard_rejects_non_vtubers(bad_brand: str) -> None:
    with pytest.raises(ValueError, match="Hard Guard #1"):
        seedbench.check_allowed_brand(bad_brand)
    assert seedbench.check_allowed_brand("vtubers") == "vtubers"
    assert seedbench.check_allowed_brand("a3fbbea9b9fb493bb1473577aa94ad95") == "vtubers"


def test_wrong_profile_handle_never_counts_as_hit(tmp_path: Path) -> None:
    wrong_run = ReplayMetrics(
        app="tiktok",
        scenario="wrong_handle_check",
        expected_seed_handles=["hololive_official"],
        opened_profile_handles=["random_fan_reposter"],
        wrong_profile_opens=["random_fan_reposter"],
        typed_queries=[{"text": "hololive", "method": "type_text", "allow_typos": False}],
        seed_videos_watched_full=4,
        feed_items_seen=[
            {"index": i, "creator": f"@user{i}", "caption": "#vtuber hololive clip" if i < 15 else "cooking", "watch_s": 10.0}
            for i in range(20)
        ],
        seed_phase_s=120.0,
    )
    cap_path = tmp_path / "tt_captions.jsonl"
    scored = seedbench.score_metrics_runs("tiktok", [wrong_run], captions_path=cap_path)
    assert scored["exact_profile_hits"] == 0
    assert scored["search_success_pct"] == 0.0
    assert scored["wrong_profiles_opened"] == 1
    assert scored["feed_items_evaluated"] == 20
    assert scored["feed_niche_pct"] == 75.0
    rows = [json.loads(line) for line in cap_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 20
    assert sum(1 for r in rows if r["is_niche"]) == 15


def test_warmup_db_live_guards(tmp_path: Path) -> None:
    db_file = tmp_path / "warmup.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE warmup_profiles (profile_id TEXT PRIMARY KEY, paused_reason TEXT)")
    conn.execute("CREATE TABLE warmup_sessions (id TEXT PRIMARY KEY, profile_id TEXT, started_at TEXT, watch_s INTEGER)")
    conn.execute("INSERT INTO warmup_profiles VALUES ('499b269e-a0d8-4ce6-8f1a-eb3de59fa8aa', 'checkpoint')")
    conn.execute("INSERT INTO warmup_profiles VALUES ('6e1be5de-9641-45ad-be1d-6d0eb779b4a4', NULL)")
    conn.execute(
        "INSERT INTO warmup_sessions VALUES ('s1', '6e1be5de-9641-45ad-be1d-6d0eb779b4a4', '2026-12-13T01:30:00+07:00', 600)"
    )
    conn.commit()
    conn.close()

    ok_ig, why_ig = seedbench.check_warmup_db_live_guard("instagram", mode="live", db_path=db_file)
    assert not ok_ig and "checkpoint #11" in why_ig

    ok_tt, why_tt = seedbench.check_warmup_db_live_guard(
        "tiktok",
        mode="live",
        db_path=db_file,
        now=datetime(2026, 12, 13, 2, 0, tzinfo=WIB),
    )
    assert not ok_tt and "one session/night guard" in why_tt

    ok_next_night, _ = seedbench.check_warmup_db_live_guard(
        "tiktok",
        mode="live",
        db_path=db_file,
        now=datetime(2026, 12, 14, 1, 0, tzinfo=WIB),
    )
    assert ok_next_night


def test_seedbench_offline_all_apps_end_to_end(tmp_path: Path) -> None:
    out_dir = tmp_path / "bench"
    report = seedbench.run_benchmark(
        apps=["instagram", "tiktok", "youtube"],
        mode="offline",
        n=2,
        brand="vtubers",
        out_dir=out_dir,
        ledger_path=tmp_path / "ledger.json",
    )
    summary_file = Path(report["summary_file"])
    assert summary_file.exists()
    for app in ("instagram", "tiktok", "youtube"):
        m = report["apps"][app]
        assert m["runs"] == 2
        assert m["feed_items_evaluated"] == 40
        assert m["search_success_pct"] == 100.0
        assert m["wrong_profiles_opened"] == 0
        assert m["seed_videos_watched_full_mean"] >= 3.0
        assert m["seed_phase_min"] <= 6.0
        cap_file = Path(m["captions_file"])
        assert cap_file.exists()
        assert len(cap_file.read_text(encoding="utf-8").splitlines()) == 40


def _make_clean_warmup_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE warmup_profiles (profile_id TEXT PRIMARY KEY, paused_reason TEXT)")
    conn.execute("CREATE TABLE warmup_sessions (id TEXT PRIMARY KEY, profile_id TEXT, started_at TEXT, watch_s INTEGER)")
    conn.execute("INSERT INTO warmup_profiles VALUES ('499b269e-a0d8-4ce6-8f1a-eb3de59fa8aa', 'checkpoint')")
    conn.execute("INSERT INTO warmup_profiles VALUES ('6e1be5de-9641-45ad-be1d-6d0eb779b4a4', NULL)")
    conn.execute("INSERT INTO warmup_profiles VALUES ('9e2426be-b12f-4926-8c00-eb63f9ddb402', NULL)")
    conn.commit()
    conn.close()


def test_seedbench_build_and_live_modes_and_history(monkeypatch, tmp_path: Path) -> None:
    db_file = tmp_path / "warmup.db"
    _make_clean_warmup_db(db_file)
    out_dir = tmp_path / "bench"
    ledger = tmp_path / "ledger.json"

    with pytest.raises(ValueError, match="requires --n 1"):
        seedbench.run_benchmark(
            apps=["tiktok"],
            mode="live",
            n=2,
            brand="vtubers",
            out_dir=out_dir,
            ledger_path=ledger,
            db_path=db_file,
        )

    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "0")
    monkeypatch.setattr(seedbench, "now_wib", lambda: datetime(2026, 12, 13, 18, 0, tzinfo=WIB))
    with pytest.raises(RuntimeError, match="ROBOTAPP_BUILD_MODE=1"):
        seedbench.run_benchmark(
            apps=["tiktok"],
            mode="build",
            n=1,
            brand="vtubers",
            out_dir=out_dir,
            ledger_path=ledger,
            db_path=db_file,
        )

    def _fake_exec(app: str, mode: str) -> ReplayMetrics:
        return ReplayMetrics(
            app=app,
            scenario=f"stub_{mode}",
            expected_seed_handles=["hololive"],
            opened_profile_handles=["hololive"],
            typed_queries=[{"text": "hololive", "method": "runner", "allow_typos": False}],
            seed_videos_watched_full=4,
            seed_phase_s=140.0,
            feed_items_seen=[
                {
                    "index": i,
                    "creator": "@hololive" if i < 16 else "@dailykitchen",
                    "caption": "#vtuber clip" if i < 16 else "cooking",
                    "watch_s": 10.0,
                }
                for i in range(20)
            ],
        )

    # Empty history first: clean zeroed metrics without division-by-zero
    empty_hist = seedbench.run_benchmark(
        apps=["tiktok"],
        mode="history",
        n=1,
        brand="vtubers",
        out_dir=out_dir,
        ledger_path=ledger,
        db_path=db_file,
    )
    assert empty_hist["apps"]["tiktok"]["runs"] == 0
    assert empty_hist["apps"]["tiktok"]["feed_niche_pct"] == 0.0

    # Simulate 3 multi-day live runs inside 00:00-04:55 WIB
    monkeypatch.setattr(seedbench, "now_wib", lambda: datetime(2026, 12, 14, 1, 15, tzinfo=WIB))
    for _ in range(3):
        seedbench.run_benchmark(
            apps=["tiktok"],
            mode="live",
            n=1,
            brand="vtubers",
            out_dir=out_dir,
            ledger_path=ledger,
            db_path=db_file,
            live_executor=_fake_exec,
        )

    hist = seedbench.run_benchmark(
        apps=["tiktok"],
        mode="history",
        n=1,
        brand="vtubers",
        out_dir=out_dir,
        ledger_path=ledger,
        db_path=db_file,
    )
    m = hist["apps"]["tiktok"]
    assert m["runs"] == 3
    assert m["search_success_pct"] == 100.0
    assert m["feed_items_evaluated"] == 60
    assert m["feed_niche_pct"] == 80.0
    assert (out_dir / "live_runs.jsonl").exists()
    assert Path(m["captions_file"]).exists()


def test_assert_robot_phone_rejects_samsung_and_wrong_serial() -> None:
    class _FakeDev:
        def __init__(self, serial: str, model: str, maker: str) -> None:
            self.serial = serial
            self._model = model
            self._maker = maker

        def shell(self, cmd: str, timeout: int = 10) -> str:
            if "ro.product.model" in cmd:
                return self._model
            if "ro.product.manufacturer" in cmd:
                return self._maker
            return ""

    with pytest.raises(RuntimeError, match="Hard Guard"):
        seedbench._assert_robot_phone(_FakeDev("192.168.1.67:44433", "SM_S936B", "samsung"))
    with pytest.raises(RuntimeError, match="Samsung"):
        seedbench._assert_robot_phone(_FakeDev("192.168.1.99:5555", "SM-S936B", "Samsung"))
    # Infinix robot phone should pass cleanly regardless of DHCP IP change
    seedbench._assert_robot_phone(_FakeDev("192.168.1.8:5555", "Infinix X6850", "Infinix"), "192.168.1.52:5555")


def test_check_live_battery_temp_gates() -> None:
    with pytest.raises(RuntimeError, match="live_precheck_wait"):
        seedbench._check_live_battery_temp(60, 38.0, mode="live")
    with pytest.raises(RuntimeError, match="live_precheck_wait"):
        seedbench._check_live_battery_temp(61, 42.0, mode="live")
    seedbench._check_live_battery_temp(61, 41.9, mode="live")
    seedbench._check_live_battery_temp(75, 40.5, mode="live")

    with pytest.raises(RuntimeError, match="battery_low"):
        seedbench._check_live_battery_temp(24, 38.0, mode="build")
    with pytest.raises(RuntimeError, match="thermal_pause"):
        seedbench._check_live_battery_temp(25, 44.0, mode="build")
    seedbench._check_live_battery_temp(25, 43.9, mode="build")


def test_build_live_day1_spec_and_format_report_runs() -> None:
    tt = seedbench._build_live_day1_spec("tiktok")
    yt = seedbench._build_live_day1_spec("youtube")
    assert tt.targets["watch_time_s"] == 1080
    assert yt.targets["watch_time_s"] == 900
    assert tt.targets["likes"] == 0 and tt.targets["follows"] == 0
    assert yt.targets["likes"] == 0 and yt.targets["subscribes"] == 0

    rendered = seedbench.format_report(
        {
            "run_id": "20261214-010000",
            "brand": "vtubers",
            "mode": "history",
            "n": 1,
            "frozen_niche_sha256": seedbench.FROZEN_VTUBERS_SHA256,
            "apps": {
                "tiktok": {
                    "runs": 3,
                    "search_success_pct": 100.0,
                    "wrong_profiles_opened": 0,
                    "tt_search_btn_missing": 0,
                    "seed_videos_watched_full_mean": 4.0,
                    "feed_niche_pct": 80.0,
                    "feed_items_evaluated": 60,
                    "seed_phase_min": 2.5,
                    "replay_passed": 6,
                    "replay_total": 6,
                }
            },
        }
    )
    assert "| runs |" in rendered
    assert "|    3 |" in rendered


def test_warmup_only_window_override_never_affects_posting(monkeypatch, tmp_path: Path) -> None:
    from datetime import date

    from robotapp import window as win_mod

    lock_dir = tmp_path / "PhoneLock"
    lock_dir.mkdir(parents=True, exist_ok=True)
    ov_path = lock_dir / "window_override.json"
    ov_path.write_text(
        json.dumps(
            {
                "warmup": {
                    "start": "2026-12-13T22:40:00+07:00",
                    "until": "2026-12-14T04:55:00+07:00",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(win_mod, "_warmup_override_warned", set())

    t_late = datetime(2026, 12, 13, 23, 20, tzinfo=WIB)
    t_night = datetime(2026, 12, 14, 1, 0, tzinfo=WIB)
    t_expired = datetime(2026, 12, 14, 4, 55, tzinfo=WIB)
    t_post = datetime(2026, 12, 14, 6, 0, tzinfo=WIB)

    assert win_mod.in_warmup_window(t_late) is True
    assert win_mod.warmup_active_allowed(t_late) is True
    assert win_mod.in_warmup_window(t_night) is True
    assert win_mod.warmup_active_allowed(t_night) is True
    assert win_mod.warmup_window_override(t_expired) is None
    assert win_mod.warmup_active_allowed(t_expired) is False
    assert win_mod.in_warmup_window(datetime(2026, 12, 14, 5, 0, tzinfo=WIB)) is False
    assert win_mod.warmup_window_override(t_post) is None

    # Posting window rules remain completely untouched
    assert win_mod.window_override(date(2026, 12, 13)) is None
    assert win_mod.window_override(date(2026, 12, 14)) is None
    with pytest.raises(win_mod.OutsideWindow):
        win_mod.WindowGuard(clock=lambda: t_late, allow_outside=False, mode="post").check()

    db_file = tmp_path / "warmup.db"
    _make_clean_warmup_db(db_file)
    ledger = tmp_path / "ledger.json"
    seedbench.check_live_execution_guards("tiktok", mode="live", ledger_path=ledger, db_path=db_file, now=t_late)

    ov_path.unlink()
    with pytest.raises(RuntimeError, match="Hard Guard #2"):
        seedbench.check_live_execution_guards("tiktok", mode="live", ledger_path=ledger, db_path=db_file, now=t_late)

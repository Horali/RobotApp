from __future__ import annotations

import json
from pathlib import Path

import pytest

from robotapp.journal import Journal
from robotapp.warmup import creators, seedbench
from robotapp.warmup.replay_screen import ReplayMetrics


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


def test_seedbench_offline_all_apps_end_to_end(tmp_path: Path) -> None:
    out_dir = tmp_path / "bench"
    report = seedbench.run_benchmark(
        apps=["instagram", "tiktok", "youtube"],
        mode="offline",
        n=2,
        brand="vtubers",
        out_dir=out_dir,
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
        # YouTube also watches 2 long-form videos 3-5.5 min each (YT-WATCH-1), so its seed phase may reach 15 min.
        assert m["seed_phase_min"] <= (15.0 if app == "youtube" else 6.0)
        cap_file = Path(m["captions_file"])
        assert cap_file.exists()
        assert len(cap_file.read_text(encoding="utf-8").splitlines()) == 40


def test_history_reads_existing_metrics(tmp_path: Path) -> None:
    history = tmp_path / "live_runs.jsonl"
    history.write_text(json.dumps({
        "app": "tiktok", "expected_seed_handles": ["hololive_official"],
        "opened_profile_handles": ["hololive_official"], "seed_videos_watched_full": 3,
        "feed_items_seen": [{"creator": "@hololive_official", "caption": "stream"}],
        "seed_phase_s": 148,
    }) + "\n", encoding="utf-8")
    report = seedbench.run_benchmark(
        apps=["tiktok"], mode="history", n=1, brand="vtubers", out_dir=tmp_path, runs_path=history,
    )
    assert report["apps"]["tiktok"]["search_success_pct"] == 100.0
    assert report["apps"]["tiktok"]["seed_videos_watched_full_mean"] == 3


def test_history_reads_scheduled_seed_evidence(tmp_path: Path) -> None:
    db_path = tmp_path / "robot.db"
    journal = Journal(db_path)
    for job_id, brand_id in (
        ("scheduled", "a3fbbea9b9fb493bb1473577aa94ad95"),
        ("other", "other-brand"),
    ):
        journal.start_job(job_id, "warmup", payload={"brand_id": brand_id})
        journal.mark(job_id, "warmup_seed_evidence", platform="youtube", detail={"events": [
            {"t": "seed_profile", "expected": "hololive", "actual": "hololive", "ok": True},
            {"t": "seed_watch", "watch_s": 35, "full_watch": False},
            {"t": "seed_watch", "watch_s": 36, "full_watch": True},
            {"t": "warmup_done", "outcome": "done", "watch_s": 900},
        ]})
    journal.close()
    runs = seedbench.load_scheduled_runs(db_path, "youtube")
    assert len(runs) == 1
    assert runs[0].exact_profile_hits == 1
    assert runs[0].seed_videos_watched_full == 1
    assert runs[0].total_watch_s == 900

"""Red-green tests for recorded event counters, unavailable legacy metrics, and hybrid S11 replay."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nsf2_replay as nr


def _base_case(name: str, app: str, kind: str, *, passed: bool, checkpoints=None, **extra):
    case = {
        "name": name,
        "app": app,
        "kind": kind,
        "passed": passed,
        "reason": "unit case",
        "sources": [],
        "checkpoints": dict(checkpoints or {}),
        "seed_time": 1.0,
        "search_ok": bool(passed),
        "seeded_handles": [],
        "wrong_profiles": [],
        "verified_handles": [],
        "verified_seeds": 0,
        "niche_watch_s": 0.0,
        "all_watch_s": 0.0,
        "feed_hits": 0,
        "feed_total": 0,
        "vpn_drops": 0,
    }
    case.update(extra)
    return case


def test_recorded_search_counter_counts_step_once_and_keeps_step_only_attempt():
    events = [
        {"t": "step", "name": "search"},
        {"t": "search", "query": "hololive", "ok": True},
        {"t": "step", "name": "search"},
        {"t": "seed_watch", "app": "youtube", "full_watch": True, "watch_s": 34.0},
        {"t": "seed_watch", "app": "youtube", "full_watch": False, "watch_s": 19.36},
        {"t": "seed_watch", "app": "youtube", "watch_s": 5.0},
    ]
    summary = nr.summarize_recorded_events(events)
    assert summary["available"] is True
    assert summary["searches"] == 2
    assert summary["search_attempts"] == 2
    assert summary["step_search_events"] == 2
    assert summary["search_replies"] == 1
    assert summary["reported_seed_watches"] == 3
    assert summary["reported_full"] == 1
    assert summary["reported_partial"] == 2
    assert summary["reported_watch_s"] == 58.36
    assert summary["verified_watches"] == 0
    assert summary["verified_credit"] == 0

    reply_only = nr.summarize_recorded_events([{"t": "search", "query": "vtuber"}])
    assert reply_only["searches"] == 1
    assert reply_only["search_replies"] == 1
    assert reply_only["verified_watches"] == 0


def test_recorded_events_never_overwrite_replayed_result_or_metrics(tmp_path):
    cap = tmp_path / "20261215-010000-000001-instagram-recorded_ig"
    cap.mkdir()
    (cap / "events.json").write_text(
        json.dumps(
            [
                {"t": "step", "name": "search"},
                {"t": "search", "query": "hololive", "ok": True},
                {"t": "seed_watch", "app": "instagram", "full_watch": True, "watch_s": 34.0},
                {"t": "seed_watch", "app": "instagram", "full_watch": True, "watch_s": 34.0},
                {"t": "seed_watch", "app": "instagram", "full_watch": True, "watch_s": 34.0},
            ]
        ),
        encoding="utf-8",
    )
    result = nr.replay_probe_capture(cap, "unit", sample_feed=0)
    # No saved frames: replay must fail and must not turn raw reports into watches.
    assert result["passed"] is False
    assert result["metrics"]["searches"] == 0
    assert result["metrics"]["niche_watches"] == 0
    assert result["metrics"]["all_watch_s"] == 0.0
    recorded = result["recorded"]
    assert recorded["available"] is True
    assert recorded["searches"] == 1
    assert recorded["reported_full"] == 3
    assert recorded["reported_partial"] == 0
    assert recorded["verified_watches"] == 0
    assert recorded["verified_credit"] == 0


def test_legacy_metrics_are_unavailable_without_invented_watch_events():
    case = _base_case(
        "tt_dec5_vtubers_seed_profile",
        "tiktok",
        "seed",
        passed=True,
        checkpoints={
            "runner_search_ok": True,
            "reported_seed_watches": 6,
            "runner_niche_watch_s": 1014.466,
            "safe_search": True,
        },
        search_ok=True,
        verified_seeds=6,
        niche_watch_s=1014.466,
        all_watch_s=1200.6485,
    )
    before = json.loads(json.dumps(case))
    metrics = nr._metrics_from_legacy_or_s11(case)
    assert metrics["available"] is False
    assert metrics["unavailable_reason"] == "no_per_item_evidence"
    assert metrics["searches"] == 0
    assert metrics["niche_watches"] == 0
    assert metrics["niche_watches_per_search"] == 0.0
    assert metrics["niche_watch_s"] == 0
    assert metrics["all_watch_s"] == 0
    assert metrics["per_search_buckets"] == []
    assert case == before


def test_s11_hybrid_is_separate_from_observed_and_modeled_outcomes_stay(tmp_path, monkeypatch):
    hybrid_flag = _base_case(
        "s11_ig_seed_hybrid_flag",
        "instagram",
        "seed",
        passed=False,
        checkpoints={"modeled_search_to_profile": "kureijiollie"},
    )
    hybrid_route = _base_case(
        "s11_yt_seed_hybrid_route",
        "youtube",
        "seed",
        passed=False,
        checkpoints={"frame_route": ["modeled:home", "cold-start"]},
    )
    observed_guard = _base_case(
        "s11_ig_guard_observed",
        "instagram",
        "guard",
        passed=True,
        checkpoints={"frame_route": ["home"]},
    )
    legacy = _base_case(
        "tt_dec5_vtubers_seed_profile",
        "tiktok",
        "seed",
        passed=True,
        checkpoints={
            "runner_search_ok": True,
            "reported_seed_watches": 6,
            "runner_niche_watch_s": 1014.466,
        },
        search_ok=True,
        verified_seeds=6,
        niche_watch_s=1014.466,
        all_watch_s=1200.6485,
    )

    def fake_offline(apps, s11_dir, sample_feed):
        return {
            "s11_directories": 3,
            "cases": [hybrid_flag, hybrid_route, observed_guard, legacy],
        }

    monkeypatch.setattr(nr, "run_s11_and_legacy_offline", fake_offline)
    report = nr.run_nsf2_offline(
        ["instagram", "tiktok", "youtube"],
        niche_dir=tmp_path / "missing_niche",
        main_nichebench_dir=tmp_path / "missing_main",
        s11_dir=tmp_path / "missing_s11",
        sample_feed=0,
        include_legacy=True,
    )
    by_name = {c["name"]: c for c in report["cases"]}
    assert len(report["cases"]) == 4
    assert by_name["s11_ig_seed_hybrid_flag"]["evidence_kind"] == "hybrid"
    assert by_name["s11_ig_seed_hybrid_flag"]["checkpoints"]["has_modeled_prefix"] is True
    assert by_name["s11_yt_seed_hybrid_route"]["evidence_kind"] == "hybrid"
    assert by_name["s11_yt_seed_hybrid_route"]["checkpoints"]["has_modeled_prefix"] is True
    assert by_name["s11_ig_guard_observed"]["evidence_kind"] == "observed"
    assert by_name["s11_ig_guard_observed"]["checkpoints"]["has_modeled_prefix"] is False
    assert by_name["tt_dec5_vtubers_seed_profile"]["evidence_kind"] == "modeled"

    assert report["observed"]["total_cases"] == 1
    assert report["hybrid"]["total_cases"] == 2
    assert report["modeled"]["total_cases"] == 1
    assert report["hybrid"]["apps"]["instagram"]["seed_ok"] == 0
    assert report["hybrid"]["apps"]["instagram"]["seed_total"] == 1
    assert report["hybrid"]["apps"]["youtube"]["seed_ok"] == 0
    assert report["hybrid"]["apps"]["youtube"]["seed_total"] == 1
    assert report["observed"]["apps"]["instagram"]["seed_total"] == 0
    assert report["observed"]["apps"]["instagram"]["gate_guard_pass"] == 1
    # Legacy outcome stays outside metrics, but metrics stop inventing watches.
    assert report["modeled"]["apps"]["tiktok"]["seed_ok"] == 1
    assert report["modeled"]["apps"]["tiktok"]["niche_watches"] == 0
    assert by_name["tt_dec5_vtubers_seed_profile"]["passed"] is True
    assert by_name["tt_dec5_vtubers_seed_profile"]["metrics"]["available"] is False
    assert by_name["tt_dec5_vtubers_seed_profile"]["recorded"]["available"] is False
    text = nr.format_nsf2_report(report)
    assert "HYBRID TOTALS" in text
    assert "FAIL [s11:hybrid]" in text


@pytest.mark.skipif(
    not (nr.DEFAULT_NICHE_DIR.is_dir() and nr.DEFAULT_MAIN_NICHEBENCH_DIR.is_dir()),
    reason="sibling live capture directories not present",
)
def test_real_19_live_probe_recorded_totals(monkeypatch):
    monkeypatch.setattr(
        nr,
        "run_s11_and_legacy_offline",
        lambda apps, s11_dir, sample_feed: {"s11_directories": 0, "cases": []},
    )
    report = nr.run_nsf2_offline(
        ["instagram", "tiktok", "youtube"],
        sample_feed=0,
        include_legacy=False,
    )
    recorded = report["recorded"]
    assert recorded["total_cases"] == 19
    apps = recorded["apps"]
    assert (apps["instagram"]["searches"], apps["tiktok"]["searches"], apps["youtube"]["searches"]) == (6, 6, 6)
    assert (
        apps["instagram"]["reported_full"],
        apps["tiktok"]["reported_full"],
        apps["youtube"]["reported_full"],
    ) == (11, 5, 0)
    assert (
        apps["instagram"]["reported_partial"],
        apps["tiktok"]["reported_partial"],
        apps["youtube"]["reported_partial"],
    ) == (0, 1, 0)
    for app in ("instagram", "tiktok", "youtube"):
        assert apps[app]["verified_watches"] == 0
        assert apps[app]["verified_credit"] == 0

    live_cases = [c for c in report["cases"] if c["source"] in {"niche", "main_nichebench"}]
    assert len(live_cases) == 19
    r2_yt = next(c for c in live_cases if "youtube_r2_yt" in c["name"])
    assert r2_yt["recorded"]["searches"] == 1  # t=step name=search had no reply
    assert r2_yt["recorded"]["step_search_events"] == 1
    assert r2_yt["recorded"]["search_replies"] == 0
    assert r2_yt["passed"] is False  # recorded step never turns the timeout replay into a pass
    assert r2_yt["metrics"]["niche_watches"] == 0

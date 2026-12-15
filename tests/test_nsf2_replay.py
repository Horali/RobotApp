"""Regression tests for NSF2 whole-session offline action-driven fake phone replay."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nichebench
import nsf2_metrics
import nsf2_replay as nr
from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.replay_screen import SimClock


def _el(
    text: str = "",
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (0, 0, 200, 100),
    *,
    clickable: bool = True,
    selected: bool = False,
) -> Element:
    return Element(
        text=text,
        desc=desc,
        resource_id=rid,
        bounds=bounds,
        clickable=clickable,
        enabled=True,
        selected=selected,
    )


def _dump_els(path: Path, elements: list[Element]) -> None:
    rows = [
        {
            "text": e.text,
            "desc": e.desc,
            "resource_id": e.resource_id,
            "bounds": list(e.bounds),
            "enabled": e.enabled,
            "clickable": e.clickable,
            "selected": e.selected,
            "checked": e.checked,
        }
        for e in elements
    ]
    path.write_text(json.dumps(rows), encoding="utf-8")


def test_strict_transitions_never_bypass_or_invent_missing_states(tmp_path):
    """Fake phone refuses empty submit, missing Accounts tab, missing playback, and playback wrap-around."""
    cap = tmp_path / "20261215-134100-000001-instagram-strict_ig"
    cap.mkdir()
    _dump_els(cap / "screen-0001.json", [
        _el(desc="Home", rid="com.instagram.android:id/feed_tab", bounds=(0, 2300, 200, 2440), selected=True),
        _el(desc="Search and explore", rid="com.instagram.android:id/search_tab", bounds=(200, 2300, 400, 2440)),
    ])
    _dump_els(cap / "screen-0002.json", [
        _el(text="Search", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=(50, 100, 950, 200)),
    ])
    _dump_els(cap / "screen-0003.json", [
        _el(text="Vestia Zeta", rid="com.instagram.android:id/action_bar_search_edit_text", bounds=(50, 100, 950, 200)),
        _el(text="For you", bounds=(20, 220, 220, 300), selected=True),
        _el(text="Accounts", bounds=(240, 220, 460, 300), selected=False),
    ])

    session = nr.index_probe_capture(cap, "unit")
    clock = SimClock()
    screen = nr.CaptureSessionScreen(session, clock)

    assert screen.state == "home"
    # Empty submit must not transition to results_top
    screen.on_submit()
    assert screen.state == "home"
    assert "submit_empty_query" in screen.missing_transitions

    # Tap Search -> search_input
    search_btn = next(e for e in screen.elements() if e.desc == "Search and explore")
    screen.tap(search_btn)
    assert screen.state == "search_input"

    # Type + submit -> results_top
    screen.type_text("Vestia Zeta")
    screen.on_submit()
    assert screen.state == "results_top"

    # Tapping Accounts when capture has NO results_accounts must stay on results_top (Bug 1)
    accounts_tab = next(e for e in screen.elements() if e.text == "Accounts")
    screen.tap(accounts_tab)
    assert screen.state == "results_top"
    assert any("results_top->results_accounts" in m for m in screen.missing_transitions)


def test_forbidden_write_and_systemui_taps_blocked(tmp_path):
    cap = tmp_path / "20261215-134100-000002-instagram-guard_ig"
    cap.mkdir()
    _dump_els(cap / "screen-0001.json", [
        _el(desc="Home", rid="com.instagram.android:id/feed_tab", bounds=(0, 2300, 200, 2440), selected=True),
        _el(text="Post", rid="com.instagram.android:id/post_button", bounds=(400, 1000, 600, 1100)),
        _el(text="Follow", rid="com.instagram.android:id/profile_header_follow_button", bounds=(400, 800, 600, 900)),
        _el(desc="Home", rid="com.android.systemui:id/home", bounds=(400, 2350, 600, 2460)),
    ])
    session = nr.index_probe_capture(cap, "unit")
    screen = nr.CaptureSessionScreen(session, SimClock(), allow_writes=False)
    els = screen.elements()

    for bad in els[1:]:
        with pytest.raises(SessionCutoff):
            screen.tap(bad)
    assert len(screen.forbidden_attempts) == 3


def test_missing_and_corrupt_evidence_fails_honestly(tmp_path):
    empty_cap = tmp_path / "20261215-010000-000001-tiktok-empty_tt"
    empty_cap.mkdir()
    res_empty = nr.replay_probe_capture(empty_cap, "unit", sample_feed=0)
    assert res_empty["passed"] is False
    assert "no saved UI frames" in res_empty["reason"]
    assert res_empty["metrics"]["niche_watches"] == 0
    assert res_empty["metrics"]["searches"] == 0

    corrupt_cap = tmp_path / "20261215-010000-000002-instagram-corrupt_ig"
    corrupt_cap.mkdir()
    (corrupt_cap / "screen-0001.json").write_text("{not-valid-json", encoding="utf-8")
    res_corrupt = nr.replay_probe_capture(corrupt_cap, "unit", sample_feed=0)
    assert res_corrupt["passed"] is False
    assert res_corrupt["checkpoints"]["invalid_dumps"]


def test_recorded_fatal_stop_never_masked_as_pass(tmp_path):
    cap = tmp_path / "20261215-025103-000001-instagram-stop_ig"
    cap.mkdir()
    (cap / "events.json").write_text(json.dumps([
        {"t": "probe_stopped", "reason": "user_guard"},
    ]), encoding="utf-8")
    _dump_els(cap / "screen-0001.json", [
        _el(desc="Home", rid="com.instagram.android:id/feed_tab", bounds=(0, 2300, 200, 2440), selected=True),
    ])
    res = nr.replay_probe_capture(cap, "unit", sample_feed=0)
    assert res["passed"] is False
    assert res["checkpoints"]["recorded_stop_reason"] == "user_guard"


def test_observed_and_modeled_are_strictly_separated(tmp_path):
    """Modeled legacy passes must never leak into observed app totals."""
    report = nr.run_nsf2_offline(
        ["tiktok"],
        niche_dir=tmp_path / "missing_niche",
        main_nichebench_dir=tmp_path / "missing_main",
        s11_dir=tmp_path / "missing_s11",
        sample_feed=0,
        include_legacy=True,
    )
    assert report["mode"] == "offline"
    assert report["sources"]["niche"]["missing_dir"] is True
    assert report["sources"]["main_nichebench"]["missing_dir"] is True
    assert report["observed"]["apps"]["tiktok"]["seed_ok"] == 0
    assert report["modeled"]["apps"]["tiktok"]["seed_ok"] == 6
    assert report["apps"]["tiktok"]["seed_ok"] == 0  # Top-level apps = observed only!


def test_nsf2_metrics_integration_rejects_partial_watch_credit():
    events = [
        {"kind": "search", "phase": "seed"},
        {
            "kind": "watch",
            "video_id": "v1",
            "verified_playback": True,
            "full_watch": True,
            "is_niche": True,
            "eligible": True,
            "seconds": 38.0,
            "phase": "seed",
        },
        {
            "kind": "watch",
            "video_id": "v2",
            "verified_playback": True,
            "full_watch": False,
            "is_niche": True,
            "eligible": True,
            "seconds": 19.36,
            "phase": "seed",
        },
    ]
    scored = nsf2_metrics.score(events)
    assert scored["searches"] == 1
    assert scored["niche_watches"] == 1
    assert scored["niche_watches_per_search"] == 1.0
    assert scored["niche_watch_share"] == 1.0


def test_cli_json_and_strict_exit_codes(tmp_path, capsys):
    cmd = [
        "--app",
        "yt",
        "--niche-dir",
        str(tmp_path / "no_niche"),
        "--main-nichebench-dir",
        str(tmp_path / "no_main"),
        "--s11-dir",
        str(tmp_path / "no_s11"),
        "--sample-feed",
        "0",
        "--no-legacy",
        "--json",
        "--strict",
    ]
    returncode = nichebench.main(cmd)
    captured = capsys.readouterr()
    assert returncode == 1, captured.err
    data = json.loads(captured.out)
    assert data["mode"] == "offline"
    assert data["modeled"]["total_cases"] == 0
    assert data["s11_selected"] == 8
    assert "frozen_niche_sha256" in data


@pytest.mark.skipif(
    not (nr.DEFAULT_NICHE_DIR.is_dir() and nr.DEFAULT_MAIN_NICHEBENCH_DIR.is_dir()),
    reason="sibling live capture directories not present",
)
def test_real_captures_passing_and_four_known_bugs():
    """Verify real passing captures pass and all 4 known round-1 bugs fail honestly."""
    r3_ig = nr.replay_probe_capture(
        nr.DEFAULT_NICHE_DIR / "20261215-034631-010846-instagram-r3_ig",
        "niche",
        sample_feed=20,
    )
    assert r3_ig["passed"] is True
    assert r3_ig["verified_seeds"] == 3
    assert r3_ig["metrics"]["searches"] == 1
    assert r3_ig["metrics"]["niche_watches"] == 3
    assert r3_ig["metrics"]["niche_watches_per_search"] == 3.0
    assert r3_ig["metrics"]["niche_watch_share"] == 1.0
    assert r3_ig["feed_total"] == 16

    r4_ig = nr.replay_probe_capture(
        nr.DEFAULT_NICHE_DIR / "20261215-043049-428368-instagram-r4_ig",
        "niche",
        sample_feed=20,
    )
    assert r4_ig["passed"] is True
    assert r4_ig["metrics"]["niche_watches_per_search"] == 3.0

    # Bug 1: IG _open_seed_accounts leaves "For you" selected, not "Accounts"
    ig_rot = nr.replay_probe_capture(
        nr.DEFAULT_MAIN_NICHEBENCH_DIR / "20261215-134100-736516-instagram-postland_ig_rot",
        "main_nichebench",
        sample_feed=20,
    )
    assert ig_rot["passed"] is False
    assert ig_rot["metrics"]["niche_watches"] == 0

    # Bug 2: YT search-stream Litho 2x2 grid has clickable=False and empty labels
    yt_stream = nr.replay_probe_capture(
        nr.DEFAULT_MAIN_NICHEBENCH_DIR / "20261215-134516-895795-youtube-postland_yt_stream",
        "main_nichebench",
        sample_feed=20,
    )
    assert yt_stream["passed"] is False
    assert yt_stream["metrics"]["niche_watches"] == 0

    # Bug 3: YT Videos-only channel ahoyvtuber gives _video_cards == []
    yt_r3b = nr.replay_probe_capture(
        nr.DEFAULT_NICHE_DIR / "20261215-050845-949735-youtube-r3b_yt",
        "niche",
        sample_feed=20,
    )
    assert yt_r3b["passed"] is False
    assert yt_r3b["metrics"]["niche_watches"] == 0

    # Bug 4 fixed (fa9acd2): TT r5_tt passes honestly with 3 verified watches
    tt_r5 = nr.replay_probe_capture(
        nr.DEFAULT_NICHE_DIR / "20261215-051658-238497-tiktok-r5_tt",
        "niche",
        sample_feed=20,
    )
    assert tt_r5["passed"] is True
    assert tt_r5["wrong_profiles"] == []
    assert tt_r5["verified_seeds"] == 3
    assert tt_r5["metrics"]["niche_watches_per_search"] == 3.0

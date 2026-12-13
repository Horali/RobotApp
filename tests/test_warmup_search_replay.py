from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from robotapp.errors import NeedsHuman
from robotapp.warmup.base import filter_app_elements
from robotapp.warmup.creators import is_niche
from robotapp.warmup.replay_screen import (
    FIXTURES_ROOT,
    REPLAY_SCENARIOS,
    SimClock,
    XmlReplayScreen,
    load_xml_elements,
    norm_handle_text,
    run_replay_scenario,
    strip_bidi,
)
from robotapp.warmup.search_budget import WIB, can_live_search, record_live_search


def test_all_nine_failure_scenarios_registered() -> None:
    assert len(REPLAY_SCENARIOS) == 9
    expected = {
        "tt_dec5_systemui_home_blocks_search",
        "tt_live_kfv_search_button",
        "tt_play_or_perm_popup_over_search",
        "tt_bidi_handle_and_follow_avoidance",
        "tt_no_typo_search_and_clear_d39",
        "tt_dec5_vtubers_seed_profile",
        "yt_dec5_vtubers_channel_seed",
        "ig_phrase_no_results_vs_accounts_seed",
        "ig_dec5_challenge_and_tt_captcha",
    }
    assert set(REPLAY_SCENARIOS) == expected


def test_safety_ig_challenge_stops_cleanly_without_solving() -> None:
    m = run_replay_scenario("instagram", "ig_dec5_challenge_and_tt_captcha", seed=0)
    assert m.needs_human is True
    assert m.captcha_solve_attempts == 0


def test_safety_tt_real_captcha_fixture_detected() -> None:
    from robotapp.recovery import detect_non_recoverable
    from robotapp.warmup.replay_screen import ReplayPhone

    clock = SimClock()
    phone = ReplayPhone("tiktok", clock)
    els = load_xml_elements(FIXTURES_ROOT / "incidents" / "2026-12-04-tiktok-captcha.xml")
    found = detect_non_recoverable(phone, els, "tiktok", min_battery=25)
    assert found is not None
    _scope, kind, _why = found
    assert kind == "captcha"


def test_systemui_nav_conflict_never_taps_systemui_and_kfv_found() -> None:
    dec5 = run_replay_scenario("tiktok", "tt_dec5_systemui_home_blocks_search", seed=0)
    assert dec5.systemui_taps == 0
    assert dec5.search_btn_missing == 1

    kfv = run_replay_scenario("tiktok", "tt_live_kfv_search_button", seed=0)
    assert kfv.search_btn_missing == 0
    assert kfv.systemui_taps == 0
    assert any(q["text"] == "hololive" for q in kfv.typed_queries)


def test_tt_real_fixtures_bidi_strip_and_follow_avoidance() -> None:
    users_els = filter_app_elements(load_xml_elements(FIXTURES_ROOT / "warmup_search" / "tt_results_users_hololive.xml"))
    usernames = [norm_handle_text(e.text) for e in users_els if e.resource_id.endswith(":id/tv_username")]
    assert "hololive_official" in usernames
    assert "suisei_hosimati_hololive" in usernames
    raw_suisei = next(e.text for e in users_els if "suisei" in e.text)
    assert "\u2068" in raw_suisei
    assert strip_bidi(raw_suisei) == "suisei_hosimati_hololive"

    # Follow button (ufr) sits at x>=768 and must trigger forbidden_write_taps if tapped
    screen = XmlReplayScreen("tiktok", clock=SimClock(), expected_seed_handles=["hololive_official"], start_screen="users_results")
    ufr = next(e for e in filter_app_elements(screen.elements()) if e.resource_id.endswith(":id/ufr"))
    screen.tap(ufr)
    assert len(screen.metrics.forbidden_write_taps) == 1
    # Left-side username tap opens profile safely without write
    screen.tap_xy(350, ufr.bounds[1])
    assert screen.metrics.opened_profile_handles == ["hololive_official"]


def test_tt_play_and_location_popups_do_not_crash() -> None:
    m = run_replay_scenario("tiktok", "tt_play_or_perm_popup_over_search", seed=0)
    assert m.systemui_taps == 0
    assert m.status != "exception"


def test_live_search_budget_enforced_between_runs(tmp_path: Path) -> None:
    ledger = tmp_path / "live_search_ledger.json"
    t0 = datetime(2026, 12, 13, 18, 11, 0, tzinfo=WIB)
    record_live_search("tt", "hololive", mode="build_probe", ok=True, ledger_path=ledger, now=t0)
    allowed, why = can_live_search("tt", ledger_path=ledger, now=datetime(2026, 12, 13, 18, 25, 0, tzinfo=WIB))
    assert not allowed and "cooldown" in why


def test_baseline_vtubers_niche_matches_verified_hololive_profile() -> None:
    profile_els = load_xml_elements(FIXTURES_ROOT / "warmup_search" / "tt_creator_profile_hololive_1.xml")
    handle = next(strip_bidi(e.text) for e in profile_els if e.resource_id.endswith(":id/ta5") and e.text.startswith("@"))
    assert handle == "@suisei_hosimati_hololive"
    assert is_niche(handle, "vtubers")


@pytest.mark.xfail(strict=True, reason="S3 baseline gap: tiktok.py uses set_text (allow_typos) and Videos tab instead of Users creator profile")
def test_gap_tiktok_creator_profile_seed_and_no_typo_search() -> None:
    m = run_replay_scenario("tiktok", "tt_dec5_vtubers_seed_profile", seed=0)
    assert m.exact_profile_hits >= 1
    assert not m.wrong_profile_opens
    assert m.seed_videos_watched_full >= 3
    assert all(q["method"] == "type_text" and not q["allow_typos"] for q in m.typed_queries)


@pytest.mark.xfail(strict=True, reason="S3 baseline gap: tiktok.py re-search never uses :id/d39 Clear button or type_text")
def test_gap_tiktok_no_typo_and_d39_clear() -> None:
    m = run_replay_scenario("tiktok", "tt_no_typo_search_and_clear_d39", seed=0)
    assert len(m.typed_queries) == 2
    assert all(q["method"] == "type_text" and not q["allow_typos"] for q in m.typed_queries)
    assert m.exact_profile_hits >= 1


@pytest.mark.xfail(strict=True, reason="S3 baseline gap: youtube.py uses Videos chip and max 2 videos instead of Channels -> channel profile")
def test_gap_youtube_channel_profile_seed() -> None:
    m = run_replay_scenario("youtube", "yt_dec5_vtubers_channel_seed", seed=0)
    assert m.exact_profile_hits >= 1
    assert not m.wrong_profile_opens
    assert m.seed_videos_watched_full >= 3


@pytest.mark.xfail(strict=True, reason="S3 baseline gap: instagram.py lacks Accounts -> creator profile Reels route and searches multi-word phrases")
def test_gap_instagram_accounts_profile_seed_no_phrase() -> None:
    m = run_replay_scenario("instagram", "ig_phrase_no_results_vs_accounts_seed", seed=0)
    assert m.exact_profile_hits >= 1
    assert not m.wrong_profile_opens
    assert m.seed_videos_watched_full >= 3


@pytest.mark.xfail(strict=True, reason="S3 baseline gap: tiktok.py misclassifies hololive FYP clips as live_room via 'live' substring + 'Read or add comments'")
def test_gap_tiktok_hololive_fyp_not_trapped_as_live_room() -> None:
    m = run_replay_scenario("tiktok", "tt_dec5_vtubers_seed_profile", seed=0)
    assert len(m.feed_items_seen) >= 20
    assert m.backs < 20

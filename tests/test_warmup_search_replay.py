from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from robotapp.warmup.base import filter_app_elements
from robotapp.warmup.creators import is_niche
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.replay_screen import (
    FIXTURES_ROOT,
    REPLAY_SCENARIOS,
    ReplayPhone,
    ReplayWarmupDriver,
    SimClock,
    XmlReplayScreen,
    build_vtubers_spec,
    load_xml_elements,
    norm_handle_text,
    run_replay_scenario,
    strip_bidi,
)
from robotapp.warmup.search_budget import WIB, can_live_search, record_live_search
from robotapp.warmup.seed_steer import MAX_SEED_PHASE_S, SeedTarget, creator_query_from_text, pick_seed_targets
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup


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

    clock = SimClock()
    phone = ReplayPhone("tiktok", clock)
    els = load_xml_elements(FIXTURES_ROOT / "incidents" / "2026-12-04-tiktok-captcha.xml")
    found = detect_non_recoverable(phone, els, "tiktok", min_battery=25)
    assert found is not None
    _scope, kind, _why = found
    assert kind == "captcha"


def test_systemui_nav_conflict_recovers_without_systemui_taps_and_kfv_found() -> None:
    dec5 = run_replay_scenario("tiktok", "tt_dec5_systemui_home_blocks_search", seed=0)
    assert dec5.systemui_taps == 0
    assert dec5.search_btn_missing == 0
    assert dec5.exact_profile_hits >= 1
    assert dec5.seed_videos_watched_full >= 3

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

    screen = XmlReplayScreen("tiktok", clock=SimClock(), expected_seed_handles=["hololive_official"], start_screen="users_results")
    ufr = next(e for e in filter_app_elements(screen.elements()) if e.resource_id.endswith(":id/ufr"))
    screen.tap(ufr)
    assert len(screen.metrics.forbidden_write_taps) == 1
    screen.tap_xy(350, ufr.bounds[1])
    assert screen.metrics.opened_profile_handles == ["hololive_official"]


def test_tt_play_and_location_popups_dismissed_and_seeded() -> None:
    m = run_replay_scenario("tiktok", "tt_play_or_perm_popup_over_search", seed=0)
    assert m.systemui_taps == 0
    assert m.search_btn_missing == 0
    assert m.status == "done"
    assert m.exact_profile_hits >= 1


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


def test_tiktok_creator_profile_seed_and_no_typo_search() -> None:
    m = run_replay_scenario("tiktok", "tt_dec5_vtubers_seed_profile", seed=0)
    assert m.exact_profile_hits >= 1
    assert not m.wrong_profile_opens
    assert m.seed_videos_watched_full >= 3
    assert m.seed_phase_s / 60.0 <= 6.0
    assert m.forbidden_write_taps == []
    assert all(q["method"] == "type_text" and not q["allow_typos"] for q in m.typed_queries)


def test_tiktok_no_typo_and_d39_clear() -> None:
    m = run_replay_scenario("tiktok", "tt_no_typo_search_and_clear_d39", seed=0)
    assert len(m.typed_queries) == 2
    assert all(q["method"] == "type_text" and not q["allow_typos"] for q in m.typed_queries)
    assert m.exact_profile_hits >= 1
    assert "Clear search field" in m.taps


def test_youtube_channel_profile_seed() -> None:
    m = run_replay_scenario("youtube", "yt_dec5_vtubers_channel_seed", seed=0)
    assert m.exact_profile_hits >= 1
    assert not m.wrong_profile_opens
    assert m.seed_videos_watched_full >= 3
    assert m.seed_phase_s / 60.0 <= 6.0
    assert m.forbidden_write_taps == []


def test_instagram_accounts_profile_seed_no_phrase() -> None:
    m = run_replay_scenario("instagram", "ig_phrase_no_results_vs_accounts_seed", seed=0)
    assert m.exact_profile_hits >= 1
    assert not m.wrong_profile_opens
    assert m.seed_videos_watched_full >= 3
    assert m.seed_phase_s / 60.0 <= 6.0
    assert m.forbidden_write_taps == []
    assert creator_query_from_text("vtuber clips funny moments") == "vtuber"


def test_tiktok_hololive_fyp_not_trapped_as_live_room() -> None:
    m = run_replay_scenario("tiktok", "tt_dec5_vtubers_seed_profile", seed=0)
    assert len(m.feed_items_seen) >= 20
    assert m.backs < 20


def test_tiktok_thirty_consecutive_search_entries_zero_misses() -> None:
    states = ["home", "dec5_profile_systemui", "users_results", "results_top"]
    overlays_seq = [[], ["play_additional_files"], ["perm_location"], []]
    misses = 0
    sysui_taps = 0
    for i in range(30):
        c = SimClock()
        p = ReplayPhone("tiktok", c)
        sp = build_vtubers_spec("tiktok", queries=["hololive"], day_index=1, watch_time_s=60)
        s = XmlReplayScreen(
            "tiktok",
            clock=c,
            expected_seed_handles=["suisei_hosimati_hololive"],
            start_screen=states[i % len(states)],
            overlay_sequence=list(overlays_seq[i % len(overlays_seq)]),
        )
        p.screen_ref = s
        d = ReplayWarmupDriver(sp, p, s, c)
        tk = TikTokWarmup(d)
        res_els = tk._enter_search_and_submit("hololive")
        if res_els is None:
            misses += 1
        sysui_taps += s.metrics.systemui_taps
    assert misses == 0
    assert sysui_taps == 0


@pytest.mark.parametrize(
    ("app", "runner_cls", "expected_handle"),
    [
        ("tiktok", TikTokWarmup, "suisei_hosimati_hololive"),
        ("youtube", YouTubeWarmup, "hololive"),
        ("instagram", InstagramWarmup, "hololive_official"),
    ],
)
def test_wrong_profile_immediately_rejected_with_zero_watches(app: str, runner_cls, expected_handle: str) -> None:
    c = SimClock()
    p = ReplayPhone(app, c)
    sp = build_vtubers_spec(app, queries=["hololive"], day_index=1, watch_time_s=600)
    s = XmlReplayScreen(
        app,
        clock=c,
        expected_seed_handles=[expected_handle],
        start_screen="home",
        force_wrong_profile="wrong_fan_reposter",
    )
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    runner = runner_cls(d)
    target = SeedTarget(query="hololive", handle=expected_handle)
    if app == "youtube":
        ok = runner._seed_channel(target, seed_deadline_t=c.now() + MAX_SEED_PHASE_S)
    else:
        ok = runner._seed_creator(target, seed_deadline_t=c.now() + MAX_SEED_PHASE_S)
    assert not ok
    assert s.metrics.wrong_profile_opens == ["wrong_fan_reposter"]
    assert s.metrics.seed_videos_watched_full == 0
    assert any(ev.get("t") == "seed_profile" and ev.get("wrong_profile") is True for ev in d.events)


def test_seed_rotation_no_creator_searched_twice(tmp_path: Path) -> None:
    targets = pick_seed_targets("a3fbbea9", "tiktok", used_handles={"suisei_hosimati_hololive"})
    handles = [t.handle for t in targets]
    assert "suisei_hosimati_hololive" not in handles
    assert "hololive_official" in handles

    ledger = tmp_path / "live_search_ledger.json"
    record_live_search("tiktok", "hololive_official", mode="build_probe", ok=True, ledger_path=ledger)
    targets_after = pick_seed_targets("a3fbbea9", "tiktok", used_handles={"suisei_hosimati_hololive"}, ledger_path=ledger)
    assert "hololive_official" not in [t.handle for t in targets_after]


@pytest.mark.parametrize(
    ("app", "scenario"),
    [
        ("tiktok", "tt_dec5_vtubers_seed_profile"),
        ("youtube", "yt_dec5_vtubers_channel_seed"),
        ("instagram", "ig_phrase_no_results_vs_accounts_seed"),
    ],
)
def test_day_one_seed_zero_writes(app: str, scenario: str) -> None:
    m = run_replay_scenario(app, scenario, seed=0)
    assert m.forbidden_write_taps == []

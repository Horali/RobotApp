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
from robotapp.errors import NeedsHuman
from robotapp.ui import Element
from robotapp.warmup import seedbench
from robotapp.warmup.search_budget import WIB, can_live_search, record_live_search
from robotapp.warmup.seed_steer import (
    MAX_SEED_PHASE_S, MAX_YT_SEED_PHASE_S, SeedTarget, creator_query_from_text, is_real_video_player, pick_seed_targets,
)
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


@pytest.mark.parametrize("app", ["tiktok", "instagram"])
@pytest.mark.parametrize("state", ["seed_watch", "results_watch"])
def test_replay_has_authentic_player_surfaces(app: str, state: str) -> None:
    screen = XmlReplayScreen(app, clock=SimClock(), start_screen=state)
    assert is_real_video_player(app, screen.elements())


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
    assert m.seed_phase_s / 60.0 <= 15.0  # YT-WATCH-1: 2 long-form videos 3-5.5 min + 3 Shorts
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
        ok = runner._seed_channel(target, seed_deadline_t=c.now() + MAX_YT_SEED_PHASE_S)
    else:
        ok = runner._seed_creator(target, seed_deadline_t=c.now() + MAX_SEED_PHASE_S)
    assert not ok
    assert s.metrics.wrong_profile_opens == ["wrong_fan_reposter"]
    assert s.metrics.seed_videos_watched_full == 0
    assert any(ev.get("t") == "seed_profile" and ev.get("wrong_profile") is True for ev in d.events)


def test_seed_rotation_no_creator_searched_twice() -> None:
    targets = pick_seed_targets("a3fbbea9", "tiktok", used_handles={"suisei_hosimati_hololive"})
    handles = [t.handle for t in targets]
    assert "suisei_hosimati_hololive" not in handles
    assert "hololive_official" in handles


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


@pytest.mark.parametrize(
    ("app", "runner_cls", "expected_handle", "hidden"),
    [
        ("tiktok", TikTokWarmup, "suisei_hosimati_hololive", ("Search", "Users")),
        ("youtube", YouTubeWarmup, "hololive", ("Search", "Channels")),
        ("instagram", InstagramWarmup, "hololive_official", ("Search", "Accounts")),
    ],
)
def test_ocr_fallback_recovers_missing_search_and_tabs(
    app: str,
    runner_cls,
    expected_handle: str,
    hidden: tuple[str, ...],
) -> None:
    c = SimClock()
    p = ReplayPhone(app, c)
    # Day-1 YouTube prioritizes long-form Videos before Shorts, so use the
    # standard 1200s YouTube Day-1 budget (matching the other YT replay tests)
    # to leave budget for 3 full Shorts after long-form previews.
    sp = build_vtubers_spec(
        app,
        queries=["hololive"],
        day_index=1,
        watch_time_s=1200 if app == "youtube" else 600,
    )
    s = XmlReplayScreen(
        app,
        clock=c,
        expected_seed_handles=[expected_handle],
        start_screen="home",
        hide_without_ocr=hidden,
    )
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    runner = runner_cls(d)
    target = SeedTarget(query="hololive", handle=expected_handle)
    if app == "youtube":
        ok = runner._seed_channel(target, seed_deadline_t=c.now() + MAX_YT_SEED_PHASE_S)
    else:
        ok = runner._seed_creator(target, seed_deadline_t=c.now() + MAX_SEED_PHASE_S)
    assert ok
    assert s.ocr_reads >= 2
    assert s.metrics.opened_profile_handles == [expected_handle]
    assert s.metrics.seed_videos_watched_full >= 3


def test_youtube_seed_watches_two_long_form_previews_and_three_shorts() -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=1200)
    s = XmlReplayScreen(
        "youtube",
        clock=c,
        expected_seed_handles=["hololive"],
        start_screen="home",
    )
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    yt = YouTubeWarmup(d)
    ok = yt._run_seed_phase()
    assert ok
    long_evs = [ev for ev in d.events if ev.get("t") == "seed_watch" and ev.get("kind") == "long"]
    short_evs = [ev for ev in d.events if ev.get("t") == "seed_watch" and ev.get("kind") == "short"]
    done_ev = next(ev for ev in d.events if ev.get("t") == "seed_phase_done")
    assert len(long_evs) == 2
    assert len(short_evs) == 3
    assert not any(ev["full_watch"] for ev in long_evs)
    # YT-WATCH-1: each long-form video is watched 3-5.5 min, not 25-40 s (budget allows it here).
    assert all(180.0 <= float(ev["watch_s"]) <= 330.0 for ev in long_evs)
    assert s.metrics.seed_videos_watched_full == 3
    assert float(done_ev["seed_phase_s"]) <= MAX_YT_SEED_PHASE_S


@pytest.mark.parametrize(
    ("app", "runner_cls", "expected_handle", "target_key"),
    [
        ("tiktok", TikTokWarmup, "suisei_hosimati_hololive", "follows"),
        ("youtube", YouTubeWarmup, "hololive", "subscribes"),
        ("instagram", InstagramWarmup, "hololive_official", "follows"),
    ],
)
def test_day_one_no_follow_vs_day_two_follow_after_seed_watch(
    app: str,
    runner_cls,
    expected_handle: str,
    target_key: str,
) -> None:
    # Day 1: zero writes even if profile button is visible
    c1 = SimClock()
    p1 = ReplayPhone(app, c1)
    sp1 = build_vtubers_spec(app, queries=["hololive"], day_index=1, watch_time_s=1200)
    s1 = XmlReplayScreen(app, clock=c1, expected_seed_handles=[expected_handle], allow_writes=False)
    p1.screen_ref = s1
    d1 = ReplayWarmupDriver(sp1, p1, s1, c1)
    r1 = runner_cls(d1)
    t = SeedTarget(query="hololive", handle=expected_handle)
    assert (r1._seed_channel(t, seed_deadline_t=c1.now() + MAX_YT_SEED_PHASE_S) if app == "youtube" else r1._seed_creator(t, seed_deadline_t=c1.now() + MAX_SEED_PHASE_S))
    assert d1.writes == 0
    assert s1.followed_profiles == set()
    assert s1.metrics.forbidden_write_taps == []

    # Day 2+: writes allowed after full seed watch -> follows/subscribes exact profile
    c2 = SimClock()
    p2 = ReplayPhone(app, c2)
    sp2 = build_vtubers_spec(app, queries=["hololive"], day_index=2, watch_time_s=1200)
    sp2.targets[target_key] = 2
    s2 = XmlReplayScreen(app, clock=c2, expected_seed_handles=[expected_handle], allow_writes=True)
    p2.screen_ref = s2
    d2 = ReplayWarmupDriver(sp2, p2, s2, c2)
    r2 = runner_cls(d2)
    assert (r2._seed_channel(t, seed_deadline_t=c2.now() + MAX_YT_SEED_PHASE_S) if app == "youtube" else r2._seed_creator(t, seed_deadline_t=c2.now() + MAX_SEED_PHASE_S))
    assert d2.writes == 1
    assert expected_handle in s2.followed_profiles
    assert any(
        ev.get("t") == "engagement" and ev.get("action_type") in ("follow", "subscribe") and ev.get("author_handle") == expected_handle
        for ev in d2.events
    )


@pytest.mark.parametrize(
    ("app", "runner_cls", "expected_handle"),
    [
        ("tiktok", TikTokWarmup, "suisei_hosimati_hololive"),
        ("youtube", YouTubeWarmup, "hololive"),
        ("instagram", InstagramWarmup, "hololive_official"),
    ],
)
def test_metrics_from_events_parity_with_replay_screen(app: str, runner_cls, expected_handle: str) -> None:
    c = SimClock()
    p = ReplayPhone(app, c)
    sp = build_vtubers_spec(app, queries=["hololive"], day_index=1, watch_time_s=1200)
    s = XmlReplayScreen(app, clock=c, expected_seed_handles=[expected_handle], start_screen="home")
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    runner_cls(d).run()

    ev_m = seedbench.metrics_from_events(app, d.events, scenario="event_parity")
    assert ev_m.opened_profile_handles == s.metrics.opened_profile_handles
    assert ev_m.wrong_profile_opens == []
    assert ev_m.seed_videos_watched_full == s.metrics.seed_videos_watched_full
    assert 0.0 < ev_m.seed_phase_s <= (MAX_YT_SEED_PHASE_S if app == "youtube" else MAX_SEED_PHASE_S)
    assert len(ev_m.feed_items_seen) == 20
    scored = seedbench.score_metrics_runs(app, [ev_m])
    assert scored["search_success_pct"] == 100.0
    assert scored["feed_niche_pct"] < 70.0  # Fixed replay feed does not model a live recommendation shift.


def test_youtube_real_signin_modal_raises_needs_human_with_zero_taps() -> None:
    signin_els = load_xml_elements(FIXTURES_ROOT / "warmup_search" / "yt_u11_signin_problem.xml")
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.elements = lambda *, force_ocr=False: signin_els  # type: ignore[assignment]
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    yt = YouTubeWarmup(d)
    yt.poster._open = lambda: None  # type: ignore[method-assign]

    with pytest.raises(NeedsHuman, match="problem signing in"):
        yt.run()
    assert s.metrics.taps == []
    assert not any(ev.get("t") == "search" for ev in d.events)


def test_tiktok_typing_timeout_falls_back_to_adb_input_text() -> None:
    c = SimClock()
    p = ReplayPhone("tiktok", c)
    shell_cmds: list[str] = []
    orig_shell = p.shell

    def _recording_shell(cmd: str, timeout: int = 60) -> str:
        shell_cmds.append(cmd)
        if cmd.startswith("input text "):
            s.query = cmd[len("input text "):].replace("%s", " ")
        return orig_shell(cmd, timeout=timeout)

    p.shell = _recording_shell  # type: ignore[method-assign]
    sp = build_vtubers_spec("tiktok", queries=["vtuber clips"], day_index=1, watch_time_s=600)
    s = XmlReplayScreen("tiktok", clock=c, expected_seed_handles=["suisei_hosimati_hololive"], start_screen="home")

    def _timeout_type(*_args, **_kwargs) -> None:
        raise TimeoutError("send text keys took more than 30s")

    s.type_text = _timeout_type  # type: ignore[method-assign]
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    tk = TikTokWarmup(d)

    res_els = tk._enter_search_and_submit("vtuber clips")
    assert res_els is not None
    assert any(cmd == "input text vtuber%sclips" for cmd in shell_cmds)


def test_youtube_extract_shorts_meta_reads_litho_desc_and_ignores_chrome() -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=600)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s
    yt = YouTubeWarmup(ReplayWarmupDriver(sp, p, s, c))

    els = [
        Element(
            desc="Please Wait",
            resource_id="com.google.android.youtube:id/reel_playback_loading_spinner",
            bounds=(468, 1080, 612, 1224),
        ),
        Element(desc="VPN on.", bounds=(747, 21, 795, 87)),
        Element(desc="Ringer silent.", bounds=(801, 21, 838, 87)),
        Element(desc="user@example.com notification", bounds=(272, 30, 320, 78)),
        Element(desc="@hololive", bounds=(36, 1730, 420, 1800), clickable=True),
        Element(desc="Gawr Gura funny karaoke clip", bounds=(36, 1830, 760, 1960)),
        Element(desc="Subscribe", bounds=(450, 1730, 650, 1800), clickable=True),
        Element(desc="Like", bounds=(900, 1500, 1040, 1600), clickable=True),
        Element(desc="Share", bounds=(900, 1800, 1040, 1900), clickable=True),
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
        Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True),
        Element(desc="You", bounds=(810, 2196, 1080, 2340), clickable=True),
    ]
    creator, title = yt._extract_shorts_meta(els)
    assert creator == "@hololive"
    assert title == "Gawr Gura funny karaoke clip"


def test_youtube_wait_shorts_ready_polls_past_loading_spinner() -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=600)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s
    d = ReplayWarmupDriver(sp, p, s, c)
    yt = YouTubeWarmup(d)

    spinner = [
        Element(
            desc="Please Wait",
            resource_id="com.google.android.youtube:id/reel_playback_loading_spinner",
            bounds=(468, 1080, 612, 1224),
        )
    ]
    ready = [
        Element(desc="@hololive", bounds=(36, 1730, 420, 1800), clickable=True),
        Element(desc="Suisei karaoke clip", bounds=(36, 1830, 760, 1960)),
    ]
    frames = [spinner, spinner, ready]
    idx = 0

    def _next_els(*, force_ocr: bool = False) -> list[Element]:
        nonlocal idx
        cur = frames[min(idx, len(frames) - 1)]
        idx += 1
        return cur

    s.elements = _next_els  # type: ignore[assignment]
    t0 = c.now()
    res_els = yt._wait_shorts_ready(filter_app_elements(s.elements()))
    assert c.now() - t0 == pytest.approx(3.0)
    assert yt._extract_shorts_meta(res_els) == ("@hololive", "Suisei karaoke clip")


def test_youtube_seed_uses_more_options_search_filters_and_skips_empty_card() -> None:
    live_results = load_xml_elements(FIXTURES_ROOT / "warmup_search" / "yt_results_hololive_live.xml")
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s

    stage = "home"
    stages_seen: list[str] = []
    results_live_taps: list[tuple[int, int]] = []
    orig_elements = s.elements
    orig_tap = s.tap
    orig_tap_xy = s.tap_xy

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if stage == "results_live":
            return live_results
        if stage == "more_menu":
            return [Element(text="Search filters", bounds=(520, 260, 1020, 380), clickable=True)]
        if stage == "filter_sheet":
            return [
                Element(text="Search filters", bounds=(40, 720, 500, 810)),
                Element(text="Type", bounds=(40, 960, 220, 1040)),
                Element(text="All", bounds=(720, 950, 1020, 1050), clickable=True),
                Element(text="Apply", bounds=(720, 1800, 1020, 1920), clickable=True),
            ]
        if stage == "filter_type":
            return [
                Element(text="All", bounds=(80, 1020, 1000, 1120), clickable=True),
                Element(text="Video", bounds=(80, 1140, 1000, 1240), clickable=True),
                Element(text="Channel", bounds=(80, 1260, 1000, 1360), clickable=True),
            ]
        if stage == "filter_selected":
            return [
                Element(text="Search filters", bounds=(40, 720, 500, 810)),
                Element(text="Type", bounds=(40, 960, 220, 1040)),
                Element(text="Channel", bounds=(720, 950, 1020, 1050), clickable=True),
                Element(text="Apply", bounds=(720, 1800, 1020, 1920), clickable=True),
            ]
        return orig_elements(force_ocr=force_ocr)

    def _tap(el: Element) -> None:
        nonlocal stage
        if stage == "results_live":
            results_live_taps.append(el.center)
        if stage == "results_live" and el.says("More options"):
            stage = "more_menu"
            stages_seen.append(stage)
            return
        if stage == "more_menu" and el.says("Search filters"):
            stage = "filter_sheet"
            stages_seen.append(stage)
            return
        if stage == "filter_sheet" and el.says("All"):
            stage = "filter_type"
            stages_seen.append(stage)
            return
        if stage == "filter_type" and el.says("Channel"):
            stage = "filter_selected"
            stages_seen.append(stage)
            return
        if stage == "filter_selected" and el.says("Apply"):
            stage = "delegate"
            s.screen_state = "channels_results"
            stages_seen.append("channels_results")
            return
        orig_tap(el)

    def _tap_xy(x: int, y: int) -> None:
        if stage == "results_live":
            results_live_taps.append((x, y))
        orig_tap_xy(x, y)

    s.elements = _elements  # type: ignore[assignment]
    s.tap = _tap  # type: ignore[method-assign]
    s.tap_xy = _tap_xy  # type: ignore[method-assign]

    d = ReplayWarmupDriver(sp, p, s, c)
    orig_submit = d.submit_search

    def _submit_search() -> None:
        nonlocal stage
        orig_submit()
        stage = "results_live"
        s.screen_state = "results_top"

    d.submit_search = _submit_search  # type: ignore[method-assign]
    yt = YouTubeWarmup(d)
    ok = yt._seed_channel(SeedTarget(query="hololive", handle="hololive"), seed_deadline_t=c.now() + MAX_YT_SEED_PHASE_S)
    assert ok is True
    assert stages_seen == ["more_menu", "filter_sheet", "filter_type", "filter_selected", "channels_results"]
    assert s.metrics.opened_profile_handles == ["hololive"]
    assert all(not (36 <= x <= 1044 and 1159 <= y <= 1402) for x, y in results_live_taps)


def test_youtube_seed_skips_unfiltered_empty_container_and_recovers_from_400_error() -> None:
    live_results = [
        e for e in load_xml_elements(FIXTURES_ROOT / "warmup_search" / "yt_results_hololive_live.xml")
        if not e.says("More options")
    ] + [
        Element(desc="Go to channel hololive", bounds=(36, 1020, 160, 1130), clickable=True),
    ]
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s

    stage = "home"
    taps_xy: list[tuple[int, int]] = []
    back_presses = 0
    orig_elements = s.elements
    orig_tap = s.tap
    orig_back = s.press_back

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if stage == "results_live":
            return live_results
        if stage == "error_400":
            return [
                Element(resource_id="com.google.android.youtube:id/error_full_view", bounds=(0, 252, 1080, 2196)),
                Element(
                    text="There was a problem with the server [400]",
                    resource_id="com.google.android.youtube:id/error_message_text",
                    bounds=(48, 1233, 1032, 1298),
                ),
            ]
        return orig_elements(force_ocr=force_ocr)

    def _tap(el: Element) -> None:
        nonlocal stage
        taps_xy.append(el.center)
        if stage == "results_live" and (el.desc or "").startswith("Go to channel "):
            stage = "error_400"
            return
        orig_tap(el)

    def _press_back() -> None:
        nonlocal stage, back_presses
        back_presses += 1
        if stage == "error_400":
            stage = "results_live"
            return
        orig_back()

    s.elements = _elements  # type: ignore[assignment]
    s.tap = _tap  # type: ignore[method-assign]
    s.press_back = _press_back  # type: ignore[method-assign]

    d = ReplayWarmupDriver(sp, p, s, c)
    orig_submit = d.submit_search

    def _submit_search() -> None:
        nonlocal stage
        orig_submit()
        stage = "results_live"
        s.screen_state = "results_top"

    d.submit_search = _submit_search  # type: ignore[method-assign]
    yt = YouTubeWarmup(d)
    ok = yt._seed_channel(SeedTarget(query="hololive", handle="hololive"), seed_deadline_t=c.now() + MAX_YT_SEED_PHASE_S)
    assert ok is False
    assert back_presses >= 1
    assert s.metrics.opened_profile_handles == []
    assert not any(ev.get("wrong_profile") for ev in d.events if ev.get("t") == "seed_profile")
    assert all(not (36 <= x <= 1044 and 1159 <= y <= 1402) for x, y in taps_xy)
    assert all(not (12 <= x <= 924 and 1414 <= y <= 2188) for x, y in taps_xy)


def test_youtube_verified_header_without_at_handle_matches_live_hololive_fixture() -> None:
    els = filter_app_elements(load_xml_elements(FIXTURES_ROOT / "warmup_search" / "yt_channel_hololive_live.xml"))
    assert YouTubeWarmup._match_hidden_handle_channel(els, pick_seed_targets("vtubers", "youtube")[0], 2460) == "hololive"
    assert YouTubeWarmup._match_hidden_handle_channel(els, SeedTarget(query="ironmouse", handle="ironmouse"), 2460) is None

    unverified_lookalike = [
        Element(desc="hololive clips daily", bounds=(312, 541, 1032, 819)),
        Element(desc="12 thousand subscribers, 50 videos", bounds=(564, 831, 835, 885)),
        Element(text="Videos", bounds=(264, 1286, 412, 1351), clickable=True),
    ]
    assert (
        YouTubeWarmup._match_hidden_handle_channel(
            unverified_lookalike, pick_seed_targets("vtubers", "youtube")[0], 2460
        )
        is None
    )


def test_youtube_extract_shorts_meta_reads_live_litho_short_without_timer_or_chrome() -> None:
    els = filter_app_elements(load_xml_elements(FIXTURES_ROOT / "warmup_search" / "yt_shorts_live.xml"))
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s
    yt = YouTubeWarmup(ReplayWarmupDriver(sp, p, s, c))

    assert yt._extract_shorts_meta(els) == ("@MrPinkGecko", "Best Minecraft Dog Moments")


def test_youtube_run_search_query_respects_live_search_budget(monkeypatch) -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    p.screen_ref = s
    yt = YouTubeWarmup(ReplayWarmupDriver(sp, p, s, c))

    monkeypatch.setattr(
        "robotapp.warmup.youtube.reserve_live_search",
        lambda *_a, **_kw: (False, "cooldown 20 min"),
    )
    assert yt._run_search_query("hololive") == []
    assert s.metrics.taps == []


def test_instagram_seed_recovers_alternate_handle_from_placeholder_dumps() -> None:
    c = SimClock()
    p = ReplayPhone("instagram", c)
    sp = build_vtubers_spec("instagram", queries=["hololive"], day_index=1, watch_time_s=600)
    sp.account_handle = "horalixscripts8"
    sp.own_handles = {"horalixscripts8"}
    s = XmlReplayScreen("instagram", clock=c, expected_seed_handles=["robocosan_hololive"], start_screen="home")
    s.width, s.height = 1080, 2400
    p.screen_ref = s

    orig_elements = s.elements
    acc_reads = 0

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        nonlocal acc_reads
        if s.screen_state == "results_accounts":
            acc_reads += 1
            if acc_reads <= 2:
                return [
                    Element(text="Accounts", bounds=(300, 180, 520, 240), clickable=True),
                    Element(text="", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 280, 580, 334)),
                ]
            return [
                Element(text="Accounts", bounds=(300, 180, 520, 240), clickable=True),
                Element(text="horalixscripts8", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 220, 580, 270), clickable=True),
                Element(text="yukihanalamy_hololive", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 275, 580, 325), clickable=True),
                Element(text="robocosan_hololive", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 330, 580, 380), clickable=True),
            ]
        return orig_elements(force_ocr=force_ocr)

    s.elements = _elements  # type: ignore[assignment]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    ig = InstagramWarmup(d)
    ig._seed_attempted.add("yukihanalamy_hololive")
    ok = ig._run_seed_phase()

    assert ok is True
    assert acc_reads >= 3
    assert s.metrics.opened_profile_handles == ["robocosan_hololive"]
    assert s.metrics.wrong_profile_opens == []
    assert s.metrics.seed_videos_watched_full >= 3
    watch_evs = [ev for ev in d.events if ev.get("t") == "seed_watch"]
    assert watch_evs and all(ev.get("handle") == "robocosan_hololive" for ev in watch_evs)
    done_ev = next(ev for ev in d.events if ev.get("t") == "seed_phase_done")
    assert done_ev["ok"] is True
    assert done_ev["seeded_handles"] == ["robocosan_hololive"]


def test_youtube_seed_exact_suggestion_hidden_channels_chip_and_playback_guard() -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=1200)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s

    stage = "home"
    chips_swiped = False
    orig_elements = s.elements
    orig_tap = s.tap
    orig_swipe = s.swipe_curve

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if stage == "autocomplete":
            return [
                Element(text="hololive", resource_id="com.google.android.youtube:id/search_edit_text", bounds=(160, 120, 900, 220)),
                Element(text="hololive clips", resource_id="com.google.android.youtube:id/text", bounds=(80, 420, 700, 490), clickable=True),
                Element(text="hololive", resource_id="com.google.android.youtube:id/text", bounds=(80, 520, 700, 590), clickable=True),
            ]
        if stage == "results_hidden_chips":
            chips = [
                Element(resource_id="com.google.android.youtube:id/chip_bar_container", bounds=(0, 250, 1080, 350)),
                Element(text="All", bounds=(40, 265, 160, 335), clickable=True),
                Element(text="Videos", bounds=(180, 265, 360, 335), clickable=True),
                Element(text="Shorts", bounds=(380, 265, 560, 335), clickable=True),
            ]
            if chips_swiped:
                chips.append(Element(text="Channels", bounds=(780, 265, 980, 335), clickable=True))
            return chips
        return orig_elements(force_ocr=force_ocr)

    def _tap(el: Element) -> None:
        nonlocal stage
        if stage == "autocomplete" and el.text == "hololive":
            stage = "results_hidden_chips"
            s.screen_state = "results_top"
            return
        if stage == "results_hidden_chips" and el.says("Channels"):
            stage = "delegate"
            s.screen_state = "channels_results"
            return
        orig_tap(el)

    def _swipe_curve(plan) -> None:
        nonlocal chips_swiped
        pts = getattr(plan, "points", plan)
        if stage == "results_hidden_chips" and pts and abs(pts[0][1] - 300) < 80:
            chips_swiped = True
            return
        orig_swipe(plan)

    s.elements = _elements  # type: ignore[assignment]
    s.tap = _tap  # type: ignore[method-assign]
    s.swipe_curve = _swipe_curve  # type: ignore[method-assign]
    d = ReplayWarmupDriver(sp, p, s, c)
    orig_submit = d.submit_search

    def _submit_search() -> None:
        nonlocal stage
        orig_submit()
        stage = "autocomplete"

    d.submit_search = _submit_search  # type: ignore[method-assign]
    d.rng.seed(0)
    yt = YouTubeWarmup(d)
    assert yt._run_seed_phase() is True
    assert chips_swiped is True
    assert s.metrics.opened_profile_handles == ["hololive"]
    assert s.metrics.seed_videos_watched_full == 3

    # Playback guard: missing Pause video refuses to count long or short watches.
    c2 = SimClock()
    p2 = ReplayPhone("youtube", c2)
    sp2 = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=1200)
    s2 = XmlReplayScreen("youtube", clock=c2, expected_seed_handles=["hololive"], start_screen="home")
    p2.screen_ref = s2
    orig_els2 = s2.elements
    s2.elements = lambda *, force_ocr=False: [
        e for e in orig_els2(force_ocr=force_ocr)
        if not e.resource_id.endswith((":id/play_pause_button", ":id/reel_play_pause_button"))
    ]  # type: ignore[assignment]
    d2 = ReplayWarmupDriver(sp2, p2, s2, c2)
    yt2 = YouTubeWarmup(d2)
    yt2._seed_channel(SeedTarget(query="hololive", handle="hololive"), seed_deadline_t=c2.now() + MAX_YT_SEED_PHASE_S)
    assert d2.videos_seen == 0
    assert not any(ev.get("t") == "seed_watch" for ev in d2.events)


def test_instagram_seed_polls_past_reels_tab_loading_before_tapping_tile() -> None:
    c = SimClock()
    p = ReplayPhone("instagram", c)
    sp = build_vtubers_spec("instagram", queries=["hololive"], day_index=1, watch_time_s=600)
    s = XmlReplayScreen("instagram", clock=c, expected_seed_handles=["hololive_official"], start_screen="home")
    s.width, s.height = 1080, 2400
    p.screen_ref = s

    orig_elements = s.elements
    reels_reads = 0

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        nonlocal reels_reads
        if s.screen_state == "creator_reels":
            reels_reads += 1
            if reels_reads <= 2:
                return [
                    Element(text="hololive_official", resource_id="com.instagram.android:id/action_bar_title", bounds=(192, 108, 600, 276)),
                    Element(desc="Reels", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(270, 1378, 540, 1522), clickable=True, selected=True),
                ]
        return orig_elements(force_ocr=force_ocr)

    s.elements = _elements  # type: ignore[assignment]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    ig = InstagramWarmup(d)
    assert ig._run_seed_phase() is True
    assert reels_reads >= 3
    assert s.metrics.seed_videos_watched_full >= 3


def test_instagram_seed_prefers_priority_handle_over_lower_alternate() -> None:
    c = SimClock()
    p = ReplayPhone("instagram", c)
    sp = build_vtubers_spec("instagram", queries=["hololive"], day_index=1, watch_time_s=600)
    sp.account_handle = "horalixscripts8"
    sp.own_handles = {"horalixscripts8"}
    s = XmlReplayScreen("instagram", clock=c, expected_seed_handles=["kureijiollie"], start_screen="home")
    s.width, s.height = 1080, 2400
    p.screen_ref = s

    orig_elements = s.elements

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if s.screen_state == "results_accounts":
            return [
                Element(text="Accounts", bounds=(300, 180, 520, 240), clickable=True),
                Element(text="yukihanalamy_hololive", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 275, 580, 325), clickable=True),
                Element(text="kureijiollie", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 340, 580, 390), clickable=True),
            ]
        return orig_elements(force_ocr=force_ocr)

    s.elements = _elements  # type: ignore[assignment]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    ig = InstagramWarmup(d)
    assert ig._run_seed_phase() is True
    assert s.metrics.opened_profile_handles == ["kureijiollie"]
    assert s.metrics.seed_videos_watched_full >= 3


def test_instagram_seed_falls_back_to_next_alternate_within_same_search_when_no_reels_tab() -> None:
    c = SimClock()
    p = ReplayPhone("instagram", c)
    sp = build_vtubers_spec("instagram", queries=["hololive"], day_index=1, watch_time_s=600)
    sp.account_handle = "horalixscripts8"
    sp.own_handles = {"horalixscripts8"}
    s = XmlReplayScreen("instagram", clock=c, expected_seed_handles=["yukihanalamy_hololive", "hololive_official"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s

    orig_elements = s.elements
    orig_tap = s.tap
    orig_back = s.press_back
    stage = "replay"

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if s.screen_state == "results_accounts" or stage == "accounts":
            return [
                Element(text="Accounts", bounds=(300, 180, 520, 240), clickable=True),
                Element(text="yukihanalamy_hololive", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 275, 580, 325), clickable=True),
                Element(text="hololive_official", resource_id="com.instagram.android:id/row_search_user_username", bounds=(190, 340, 580, 390), clickable=True),
            ]
        if stage == "lamy_profile":
            return [
                Element(text="yukihanalamy_hololive", resource_id="com.instagram.android:id/action_bar_title", bounds=(192, 108, 901, 276)),
                Element(desc="Grid view", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(0, 941, 540, 1085), clickable=True, selected=True),
                Element(desc="Photos of you", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(540, 941, 1080, 1085), clickable=True),
                Element(desc="Photo at Row 1, Column 1", resource_id="com.instagram.android:id/image_button", bounds=(0, 1086, 356, 1561), clickable=True),
            ]
        return orig_elements(force_ocr=force_ocr)

    def _tap(el: Element) -> None:
        nonlocal stage
        if "yukihanalamy_hololive" in (el.text or ""):
            stage = "lamy_profile"
            s.screen_state = "lamy_profile"
            s.metrics.opened_profile_handles.append("yukihanalamy_hololive")
            return
        if "hololive_official" in (el.text or ""):
            stage = "replay"
            orig_tap(el)
            return
        orig_tap(el)

    def _back() -> None:
        nonlocal stage
        if stage == "lamy_profile":
            stage = "accounts"
            s.screen_state = "results_accounts"
            return
        orig_back()

    s.elements = _elements  # type: ignore[assignment]
    s.tap = _tap  # type: ignore[method-assign]
    s.press_back = _back  # type: ignore[method-assign]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    ig = InstagramWarmup(d)
    target = SeedTarget(query="hololive", handle="yukihanalamy_hololive", alternate_handles=("hololive_official",))
    res = ig._seed_creator(target, seed_deadline_t=c.now() + MAX_SEED_PHASE_S)
    assert res == "hololive_official"
    assert s.metrics.opened_profile_handles == ["yukihanalamy_hololive", "hololive_official"]
    search_evs = [ev for ev in d.events if ev.get("t") == "search"]
    assert len(search_evs) == 1 and search_evs[0]["ok"] is True
    assert s.metrics.seed_videos_watched_full >= 3


def test_instagram_seed_matches_reels_tab_tile_without_legacy_id_and_grid_fallback() -> None:
    # Part A: Tier 2 matches 3-col tile on selected Reels tab without legacy resource_id
    c = SimClock()
    p = ReplayPhone("instagram", c)
    sp = build_vtubers_spec("instagram", queries=["hololive"], day_index=1, watch_time_s=600)
    s = XmlReplayScreen("instagram", clock=c, expected_seed_handles=["hololive_official"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s
    orig_elements = s.elements
    orig_tap = s.tap

    def _tier2_elements(*, force_ocr: bool = False) -> list[Element]:
        if s.screen_state == "creator_reels":
            return [
                Element(text="hololive_official", resource_id="com.instagram.android:id/action_bar_title", bounds=(192, 108, 600, 276)),
                Element(desc="Grid view", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(0, 1378, 270, 1522), clickable=True, selected=False),
                Element(desc="Reels", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(270, 1378, 540, 1522), clickable=True, selected=True),
                Element(desc="1.2K views", resource_id="com.instagram.android:id/media_container", bounds=(0, 1523, 356, 1998), clickable=True),
            ]
        return orig_elements(force_ocr=force_ocr)

    def _tier2_tap(el: Element) -> None:
        if el.desc == "1.2K views":
            s.screen_state = "seed_watch"
            return
        orig_tap(el)

    s.elements = _tier2_elements  # type: ignore[assignment]
    s.tap = _tier2_tap  # type: ignore[method-assign]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    ig = InstagramWarmup(d)
    assert ig._seed_creator(SeedTarget(query="hololive", handle="hololive_official"), seed_deadline_t=c.now() + MAX_SEED_PHASE_S) == "hololive_official"

    # Part B: Empty Reels tab falls back to Grid view Tier-1 "Reel by ..." tile even with empty resource_id
    c2 = SimClock()
    p2 = ReplayPhone("instagram", c2)
    s2 = XmlReplayScreen("instagram", clock=c2, expected_seed_handles=["hololive_official"], start_screen="home")
    s2.width, s2.height = 1080, 2460
    p2.screen_ref = s2
    orig_el2 = s2.elements
    orig_tap2 = s2.tap
    grid_fallback_tapped = False

    def _grid_elements(*, force_ocr: bool = False) -> list[Element]:
        if s2.screen_state == "creator_reels":
            return [
                Element(text="hololive_official", resource_id="com.instagram.android:id/action_bar_title", bounds=(192, 108, 600, 276)),
                Element(desc="Grid view", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(0, 1378, 270, 1522), clickable=True, selected=False),
                Element(desc="Reels", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(270, 1378, 540, 1522), clickable=True, selected=True),
            ]
        if s2.screen_state == "creator_grid_fallback":
            return [
                Element(text="hololive_official", resource_id="com.instagram.android:id/action_bar_title", bounds=(192, 108, 600, 276)),
                Element(desc="Grid view", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(0, 1378, 270, 1522), clickable=True, selected=True),
                Element(desc="Reels", resource_id="com.instagram.android:id/profile_tab_icon_view", bounds=(270, 1378, 540, 1522), clickable=True, selected=False),
                Element(desc="Reel by hololive_official at row 1, column 1", resource_id="", bounds=(0, 1523, 356, 1998), clickable=True),
            ]
        return orig_el2(force_ocr=force_ocr)

    def _grid_tap(el: Element) -> None:
        nonlocal grid_fallback_tapped
        if el.desc == "Grid view":
            grid_fallback_tapped = True
            s2.screen_state = "creator_grid_fallback"
            return
        if el.desc.startswith("Reel by "):
            s2.screen_state = "seed_watch"
            return
        orig_tap2(el)

    s2.elements = _grid_elements  # type: ignore[assignment]
    s2.tap = _grid_tap  # type: ignore[method-assign]
    d2 = ReplayWarmupDriver(sp, p2, s2, c2)
    d2.rng.seed(0)
    ig2 = InstagramWarmup(d2)
    assert ig2._seed_creator(SeedTarget(query="hololive", handle="hololive_official"), seed_deadline_t=c2.now() + MAX_SEED_PHASE_S) == "hololive_official"
    assert grid_fallback_tapped is True


def test_youtube_open_channel_filter_swipes_filters_bar_without_chip_container() -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s

    initial = [
        Element(desc="filters", bounds=(0, 252, 1080, 396)),
        Element(text="Ask YouTube", resource_id="com.google.android.youtube:id/chip_cloud_chip_modern_text", bounds=(48, 276, 368, 372), clickable=False),
        Element(text="All", resource_id="com.google.android.youtube:id/chip_cloud_chip_modern_text", bounds=(392, 276, 514, 372), selected=True),
        Element(text="Shorts", resource_id="com.google.android.youtube:id/chip_cloud_chip_modern_text", bounds=(538, 276, 735, 372)),
        Element(text="Videos", resource_id="com.google.android.youtube:id/chip_cloud_chip_modern_text", bounds=(1065, 276, 1080, 372)),
    ]
    swiped_y: list[float] = []
    orig_swipe = s.swipe_curve

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if swiped_y:
            return [
                Element(desc="filters", bounds=(0, 252, 1080, 396)),
                Element(text="Videos", resource_id="com.google.android.youtube:id/chip_cloud_chip_modern_text", bounds=(100, 276, 320, 372)),
                Element(text="Channels", resource_id="com.google.android.youtube:id/chip_cloud_chip_modern_text", bounds=(360, 276, 620, 372)),
            ]
        return initial

    def _swipe_curve(plan) -> None:
        swiped_y.append(plan.points[0][1])
        orig_swipe(plan)

    s.elements = _elements  # type: ignore[assignment]
    s.swipe_curve = _swipe_curve  # type: ignore[method-assign]
    d = ReplayWarmupDriver(sp, p, s, c)
    yt = YouTubeWarmup(d)
    assert yt._open_channel_filter(initial, 2460) is True
    assert swiped_y and 276 <= swiped_y[0] <= 372
    assert "Channels" in s.metrics.taps


def test_youtube_seed_verified_suffix_and_ocr_fallback_without_subscribe_tap() -> None:
    vt = "hololive ホロライブ - VTuber Group"
    assert YouTubeWarmup._matches_verified_channel_name(vt, vt) is True
    assert YouTubeWarmup._matches_verified_channel_name(f"{vt}, Verified, 2.75M subscribers", vt) is True
    assert YouTubeWarmup._matches_verified_channel_name(f"Go to channel {vt} · 2.75M subscribers", vt) is True
    assert YouTubeWarmup._matches_verified_channel_name("hololive clips daily", vt) is False
    assert YouTubeWarmup._matches_verified_channel_name(f"{vt} Fans", vt) is False

    # Part A: verified suffix card + lookalike rejection in accessibility tree
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s
    orig_el = s.elements
    orig_tap = s.tap
    tapped_labels: list[str] = []

    def _suffix_elements(*, force_ocr: bool = False) -> list[Element]:
        if s.screen_state == "channels_results":
            return [
                Element(text="Channels", bounds=(360, 276, 620, 372), selected=True, clickable=True),
                Element(desc="hololive clips daily", bounds=(12, 420, 900, 740), clickable=True),
                Element(desc=f"{vt}, Verified, 2.75M subscribers", bounds=(12, 760, 900, 1080), clickable=True),
            ]
        return orig_el(force_ocr=force_ocr)

    def _suffix_tap(el: Element) -> None:
        tapped_labels.append(el.text or el.desc or "")
        if vt in (el.desc or ""):
            s.selected_handle = "hololive"
            s.screen_state = "creator_profile"
            s.metrics.opened_profile_handles.append("hololive")
            return
        orig_tap(el)

    s.elements = _suffix_elements  # type: ignore[assignment]
    s.tap = _suffix_tap  # type: ignore[method-assign]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    yt = YouTubeWarmup(d)
    target = SeedTarget(query="hololive", handle="hololive", verified_title=vt)
    assert yt._seed_channel(target, seed_deadline_t=c.now() + MAX_YT_SEED_PHASE_S) is True
    assert "hololive clips daily" not in tapped_labels

    # Part B: force_ocr fallback finds channel card when accessibility omits handle/title, and ignores right-side Subscribe/text
    c2 = SimClock()
    p2 = ReplayPhone("youtube", c2)
    sp2 = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s2 = XmlReplayScreen("youtube", clock=c2, expected_seed_handles=["hololive"], start_screen="home")
    s2.width, s2.height = 1080, 2460
    p2.screen_ref = s2
    orig_el2 = s2.elements
    orig_tap2 = s2.tap
    tapped_ocr: list[tuple[str, tuple[int, int, int, int]]] = []

    def _ocr_elements(*, force_ocr: bool = False) -> list[Element]:
        if s2.screen_state == "channels_results":
            base = [Element(text="Channels", bounds=(360, 276, 620, 372), selected=True, clickable=True)]
            if force_ocr:
                return base + [
                    Element(text="Subscribe", bounds=(820, 560, 1030, 640)),
                    Element(text="@hololive", bounds=(810, 480, 1020, 540)),
                    Element(text="@hololive", bounds=(260, 520, 540, 575)),
                ]
            return base
        return orig_el2(force_ocr=force_ocr)

    def _ocr_tap(el: Element) -> None:
        tapped_ocr.append((el.text or el.desc or "", el.bounds))
        if el.text == "@hololive" and el.center[0] <= 777:
            s2.selected_handle = "hololive"
            s2.screen_state = "creator_profile"
            s2.metrics.opened_profile_handles.append("hololive")
            return
        orig_tap2(el)

    s2.elements = _ocr_elements  # type: ignore[assignment]
    s2.tap = _ocr_tap  # type: ignore[method-assign]
    d2 = ReplayWarmupDriver(sp2, p2, s2, c2)
    d2.rng.seed(0)
    yt2 = YouTubeWarmup(d2)
    assert yt2._seed_channel(target, seed_deadline_t=c2.now() + MAX_YT_SEED_PHASE_S) is True
    assert ("@hololive", (260, 520, 540, 575)) in tapped_ocr
    assert all(b != (820, 560, 1030, 640) and b != (810, 480, 1020, 540) for _, b in tapped_ocr)


def test_youtube_seed_selects_alternate_handle_via_ocr_past_sponsored_ad() -> None:
    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = build_vtubers_spec("youtube", queries=["hololive"], day_index=1, watch_time_s=900)
    s = XmlReplayScreen("youtube", clock=c, expected_seed_handles=["hololive", "hololiveenglish"], start_screen="home")
    s.width, s.height = 1080, 2460
    p.screen_ref = s
    orig_el = s.elements
    orig_tap = s.tap
    stage = "replay"

    def _elements(*, force_ocr: bool = False) -> list[Element]:
        if s.screen_state == "channels_results":
            base = [
                Element(text="Channels", bounds=(360, 276, 620, 372), selected=True, clickable=True),
                Element(desc="Sponsored - The Hirayasumi Anime Premieres in 2027 - VIZ Media", bounds=(0, 276, 1080, 1172), clickable=True),
                Element(desc="Go to channel", bounds=(36, 1232, 252, 1448), clickable=True),
                Element(desc="Subscribe to hololive English.", bounds=(36, 1484, 528, 1604), clickable=True),
                Element(desc="View Channel", bounds=(552, 1484, 1044, 1604), clickable=True),
            ]
            if force_ocr:
                return base + [
                    Element(text="hololive English", bounds=(284, 1257, 797, 1331)),
                    Element(text="@hololiveEnglish", bounds=(288, 1340, 564, 1383)),
                    Element(text="1.06M subscribers·620 videos", bounds=(285, 1395, 792, 1433)),
                ]
            return base
        if stage == "en_profile" and s.screen_state == "creator_profile":
            return [
                Element(text="hololive English", bounds=(312, 300, 900, 370)),
                Element(text="@hololiveEnglish", bounds=(312, 380, 720, 440)),
                Element(text="Videos", bounds=(240, 1280, 420, 1350), clickable=True),
                Element(text="Shorts", bounds=(440, 1280, 620, 1350), clickable=True),
            ]
        return orig_el(force_ocr=force_ocr)

    def _tap(el: Element) -> None:
        nonlocal stage
        if el.text == "@hololiveEnglish" and s.screen_state == "channels_results":
            stage = "en_profile"
            s.selected_handle = "hololiveenglish"
            s.screen_state = "creator_profile"
            s.metrics.opened_profile_handles.append("hololiveenglish")
            return
        if s.screen_state == "creator_profile" and el.text in ("Videos", "Shorts"):
            stage = "replay"
        orig_tap(el)

    s.elements = _elements  # type: ignore[assignment]
    s.tap = _tap  # type: ignore[method-assign]
    d = ReplayWarmupDriver(sp, p, s, c)
    d.rng.seed(0)
    yt = YouTubeWarmup(d)
    target = pick_seed_targets("vtubers", "youtube")[0]
    assert target.alternate_handles == ("hololiveenglish",)
    assert yt._seed_channel(target, seed_deadline_t=c.now() + MAX_YT_SEED_PHASE_S) is True
    prof_ev = next(ev for ev in d.events if ev.get("t") == "seed_profile")
    assert prof_ev["expected"] == "hololiveenglish" and prof_ev["ok"] is True
    watch_evs = [ev for ev in d.events if ev.get("t") == "seed_watch"]
    assert watch_evs and all(ev.get("handle") == "hololiveenglish" for ev in watch_evs)






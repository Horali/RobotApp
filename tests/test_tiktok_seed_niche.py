from collections import Counter
from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup import tiktok as tiktok_mod
from robotapp.warmup.first_post import S11_GATE_REPAIRS_ENV, PhoneGateReader, _tiktok_studio_state
from robotapp.warmup.creators import is_niche, platform_seed_allowlist
from robotapp.warmup.nichebench import ROOT, S11_NAME, SHARED_DATA, load_dump
from robotapp.warmup.replay_screen import (
    WARMUP_SEARCH_FIXTURES, ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen,
    build_vtubers_spec, load_xml_elements,
)
from robotapp.warmup.seed_steer import (
    SeedTarget, is_real_video_player, recent_seeded_handles, record_seeded_handle,
)
from robotapp.warmup.tiktok import TikTokWarmup, _MAX_ITERS


PRIMARY = "suisei_hosimati_hololive"
RECENT = "hololive_official"
SECOND = "nekomataokayu_hololive"
DISPLAY_NAME = "星街すいせい(本物)"
TRUNCATED_CAPTION = "【Uncover the truth about Mike’s whereabouts! …"


def replay(*handles, screen_type=XmlReplayScreen, watch_time_s=1200):
    clock = SimClock()
    phone = ReplayPhone("tiktok", clock)
    screen = screen_type("tiktok", clock=clock, expected_seed_handles=list(handles))
    phone.screen_ref = screen
    spec = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=watch_time_s)
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(0)
    return TikTokWarmup(driver), driver, screen


class SeedProfileScreen(XmlReplayScreen):
    profile_display_name = DISPLAY_NAME

    def tap(self, element):
        if self.screen_state == "creator_profile" and element.resource_id.endswith(":id/f_g"):
            x, y, _, _ = element.bounds
            self.video_index = (y - 1000) // 400 * 3 + x // 350
        super().tap(element)

    def _elements_for_tiktok(self):
        if self.screen_state == "creator_profile":
            tiles = []
            for index in range(len(self.videos)):
                row, column = divmod(index, 3)
                x, y = column * 350, 1000 + row * 400
                tiles.append(Element(resource_id="tiktok:id/f_g", clickable=True, bounds=(x, y, x + 350, y + 400)))
            return [
                Element(text="Notifications", bounds=(36, 338, 220, 374)),
                Element(text=f"\u2066{self.profile_display_name}\u2069", bounds=(36, 292, 668, 376)),
                Element(text=f"@{self.current_profile_handle}", resource_id="tiktok:id/ta5",
                        bounds=(36, 382, 493, 427)),
                *tiles,
            ]
        if self.screen_state == "seed_watch":
            creator, caption, post_time, music = self.videos[self.video_index]
            return [
                Element(desc="Pause video"),
                Element(desc="Like video."),
                Element(text=creator, resource_id="tiktok:id/title"),
                Element(text=caption, resource_id="tiktok:id/desc"),
                Element(text=post_time, resource_id="tiktok:id/tv_post_time"),
                Element(text=music, resource_id="tiktok:id/ptm"),
            ]
        return super()._elements_for_tiktok()


def test_seed_watches_a_player_with_the_verified_profile_display_name():
    worker, driver, screen = replay(PRIMARY, screen_type=SeedProfileScreen)
    screen.screen_state = "users_results"
    screen.videos = [(DISPLAY_NAME, TRUNCATED_CAPTION, "· 15h ago", "")]
    deadline = driver.clock() + 180

    handle = worker._open_seed_profile([PRIMARY], deadline=deadline)
    assert handle == PRIMARY
    assert worker._watch_profile_videos(f"@{handle.upper()}", deadline=deadline, count=1, seed=True) == 1
    event = next(event for event in driver.events if event["t"] == "seed_profile")
    assert event["display_name"] == DISPLAY_NAME


@pytest.mark.parametrize("verified,creator", [(False, DISPLAY_NAME), (True, "Another creator")])
def test_seed_rejects_unverified_or_unrelated_display_names(verified, creator):
    worker, driver, screen = replay(PRIMARY, screen_type=SeedProfileScreen)
    screen.screen_state = "users_results"
    screen.videos = [(creator, TRUNCATED_CAPTION, "· 15h ago", "")]
    deadline = driver.clock() + 180

    if verified:
        assert worker._open_seed_profile([PRIMARY], deadline=deadline) == PRIMARY
    else:
        screen.screen_state = "creator_profile"
        screen.current_profile_handle = PRIMARY

    assert worker._watch_profile_videos(PRIMARY, deadline=deadline, count=1, seed=True) == 0
    assert not any(event["t"] == "seed_watch" for event in driver.events)


@pytest.mark.parametrize("post_times,music_tracks", [
    (("· 15h ago", "· 1d ago", "· 2d ago"), ("Same track",) * 3),
    (("· 15h ago",) * 3, ("First track", "Second track", "Third track")),
])
def test_seed_watches_distinct_videos_with_the_same_caption(post_times, music_tracks):
    worker, driver, screen = replay(PRIMARY, screen_type=SeedProfileScreen)
    screen.screen_state = "creator_profile"
    screen.current_profile_handle = PRIMARY
    screen.videos = [(PRIMARY, TRUNCATED_CAPTION, post_time, music)
                     for post_time, music in zip(post_times, music_tracks)]
    screen.videos.insert(1, (PRIMARY, TRUNCATED_CAPTION, f"\u2066{post_times[0]}\u2069", music_tracks[0].upper()))
    screen.videos.append((PRIMARY, "", "· 3d ago", "Another track"))

    assert worker._watch_profile_videos(PRIMARY, deadline=driver.clock() + 180, count=5, seed=True) == 3
    assert sum(event["t"] == "seed_watch" for event in driver.events) == 3


def test_authentic_tiktok_player_rejects_nonvideo_surfaces():
    home = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_foryou.xml")
    profile = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_creator_profile_hololive_1.xml")
    assert is_real_video_player("tiktok", home)
    assert not is_real_video_player("tiktok", profile)
    for label in ("LIVE", "Photo mode", "Sponsored"):
        assert not is_real_video_player("tiktok", home + [Element(text=label)])


def test_seed_skips_profile_photo_live_and_ad_tiles():
    class InvalidTiles(XmlReplayScreen):
        tile_taps = 0

        def tap(self, element):
            if self.screen_state == "creator_profile" and element.resource_id.endswith(":id/f_g"):
                self.tile_taps += 1
                if self.tile_taps == 1:
                    return
            super().tap(element)

        def _elements_for_tiktok(self):
            elements = super()._elements_for_tiktok()
            overlays = {2: "Photo mode", 3: "LIVE", 4: "Sponsored"}
            if self.screen_state == "seed_watch" and self.tile_taps in overlays:
                elements.append(Element(text=overlays[self.tile_taps]))
            return elements

    worker, driver, screen = replay(PRIMARY, screen_type=InvalidTiles)
    assert worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=driver.clock() + 300)
    assert screen.tile_taps == 6
    assert [item["kind"] for item in driver.items_log] == ["niche", "niche"]
    assert sum(event["t"] == "seed_watch" for event in driver.events) == 2
    assert screen.screen_state == "home"


def test_seed_uses_two_allowlisted_creators_on_one_users_search(tmp_path):
    worker, driver, screen = replay(PRIMARY, RECENT, SECOND)
    driver.search_ledger_path = tmp_path / "searches.json"
    record_seeded_handle("tiktok", RECENT, ledger_path=tmp_path / "recent_seeds.json")
    assert worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=driver.clock() + 330)
    seed_watches = Counter(event["handle"] for event in driver.events
                           if event["t"] == "seed_watch" and event["full_watch"])
    assert seed_watches == {PRIMARY: 3, SECOND: 3}
    assert screen.metrics.opened_profile_handles == [PRIMARY, SECOND]
    assert screen.metrics.expected_seed_handles == [PRIMARY, SECOND]
    assert len(screen.metrics.typed_queries) == 1
    assert sum(event["t"] == "search" for event in driver.events) == 1
    assert screen.screen_state == "home"


def test_full_session_hits_eighty_percent_niche_watch_share():
    worker, driver, _ = replay(PRIMARY, RECENT)
    assert worker.run().outcome == "done"
    stats = driver.watch_stats()
    assert stats["total_watch_s"] >= worker.spec.targets["watch_time_s"]
    assert stats["niche_watch_share"] >= 0.80
    skips = [item for item in driver.items_log if item["kind"] == "off"]
    assert skips
    assert all(item["mode"] == "quick_skip" and 1.5 <= item["watched_s"] <= 3.0 for item in skips)


def test_stalled_feed_stops_after_iteration_limit(monkeypatch):
    worker, driver, _ = replay(PRIMARY)
    monkeypatch.setattr(driver, "watch_slice_loop", lambda _duration: 0.0)
    worker._feed_loop()
    assert driver.watch_s == 0
    assert driver.videos_seen == _MAX_ITERS


def test_niche_foryou_profile_chain_uses_no_search():
    worker, driver, screen = replay(PRIMARY, watch_time_s=200)
    screen.feed_idx = 3  # Niche For You clip, played before any search.
    driver.begin_item("off")
    driver.watch_slice_loop(55)
    driver.end_item()
    worker._feed_loop()
    assert "ironmouse" in worker._chained_creators
    assert len([item for item in driver.items_log if item["kind"] == "niche"]) >= 3
    assert not screen.metrics.typed_queries
    assert screen.screen_state == "home"


@pytest.fixture(params=["synthetic", "saved"])
def truncated_studio_frames(request):
    if request.param == "synthetic":
        return (
            [Element(text="TikTok Studio"), Element(text="Posts")],
            [Element(text="Inspiration", resource_id="vision:ocr")],
        )

    folders = [data / S11_NAME / "tt-health-ocr-s11f" for data in (ROOT / "data", SHARED_DATA)]
    folder = next((folder for folder in folders if (folder / "studio-ui-1.json").is_file()), None)
    if folder is None:
        pytest.skip("S11 TikTok Studio capture unavailable")
    return load_dump(folder / "studio-ui-1.json"), load_dump(folder / "studio-ocr-1.json")


@pytest.mark.parametrize(("flag", "uses_ocr"), [
    pytest.param(None, False, id="unset"),
    pytest.param("0", False, id="disabled"),
    pytest.param("true", False, id="noncanonical"),
    pytest.param("1", True, id="enabled"),
])
def test_tiktok_studio_ocr_ready_on_truncated_s11_capture(monkeypatch, flag, uses_ocr, truncated_studio_frames):
    if flag is None:
        monkeypatch.delenv(S11_GATE_REPAIRS_ENV, raising=False)
    else:
        monkeypatch.setenv(S11_GATE_REPAIRS_ENV, flag)

    ui, ocr = truncated_studio_frames
    assert ui and ocr
    assert _tiktok_studio_state(ui) == "loading"
    assert _tiktok_studio_state(ui + ocr) == "ready"

    state = "profile"
    ocr_reads = 0
    swipes = 0
    taps = []
    menu = Element(desc="Menu", bounds=(940, 132, 1050, 240), clickable=True)
    studio = Element(text="TikTok Studio", bounds=(360, 940, 670, 1010), clickable=True)
    profile = [Element(text="Edit profile"), menu]
    drawer = [studio]

    def elements(*, force_ocr=False):
        nonlocal ocr_reads
        if force_ocr:
            ocr_reads += 1
        if state == "studio":
            return ui + ocr if force_ocr else ui
        return profile if state == "profile" else drawer

    def tap(element):
        nonlocal state
        taps.append(element)
        state = "drawer" if element == menu else "studio"
        return True

    def swipe():
        nonlocal swipes
        swipes += 1

    driver = SimpleNamespace(check_environment=lambda _els=None: None, safe_tap=tap,
                             pause=lambda _s: None, swipe_next_feed_item=swipe)
    screen = SimpleNamespace(elements=elements, size=lambda: (1080, 2340))
    poster = SimpleNamespace(_back_to_feed=lambda: None, _tap_nav=lambda label: label == "Profile")
    worker = SimpleNamespace(spec=SimpleNamespace(platform="tiktok"), driver=driver, screen=screen, poster=poster)
    # Both paths enter Studio. The capture ends before a verdict from Account Check.
    assert PhoneGateReader(worker).health() == ""
    assert taps == [menu, studio]
    assert bool(ocr_reads) == uses_ocr
    assert swipes > 0


def test_r3_tt_hololive_organic_video_with_add_comment_is_not_flagged_as_live() -> None:
    """Regression for r3_tt screen-0051: 'hololive' must not match 'live' in is_live_overlay_text."""
    els = [
        Element(resource_id="com.zhiliaoapp.musically:id/long_press_layout", desc="Video", clickable=True),
        Element(resource_id="com.zhiliaoapp.musically:id/user_avatar", desc="hololive production profile", clickable=True),
        Element(resource_id="com.zhiliaoapp.musically:id/j40", desc="Follow hololive production", clickable=True),
        Element(resource_id="com.zhiliaoapp.musically:id/ggb", desc="Like video. 1,277 likes", clickable=True),
        Element(resource_id="com.zhiliaoapp.musically:id/exn", desc="Read or add comments. 17 comments", clickable=True),
        Element(resource_id="com.zhiliaoapp.musically:id/psc", desc="Original sound by hololive production", clickable=True),
        Element(resource_id="com.zhiliaoapp.musically:id/es8", text="Add comment..."),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text="hololive production"),
        Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text="· 6d ago"),
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text="hololive RECORDS MUSIC STAGE 2027"),
    ]
    assert TikTokWarmup._tiktok_live_kind(els) == ""
    assert TikTokWarmup._is_ad_or_live(els) is False

    live_room_els = [
        Element(resource_id="com.zhiliaoapp.musically:id/es8", text="Add comment..."),
        Element(resource_id="com.zhiliaoapp.musically:id/top_viewers", text="LIVE 1.2K viewers"),
    ]
    assert TikTokWarmup._tiktok_live_kind(live_room_els) == "live_room"
    assert TikTokWarmup._is_ad_or_live(live_room_els) is True


def test_live_overlay_word_boundaries_keep_follow_gift_variants() -> None:
    from robotapp.engage import is_live_overlay_text

    assert is_live_overlay_text("LIVE Explore Following 1.2K") == "live_room"
    assert is_live_overlay_text("LIVE Explore Gifting") == "live_room"
    assert is_live_overlay_text("LIVE 1.2K viewers Add comment...") == "live_room"
    assert is_live_overlay_text("hololive video Add comment... 12 views") == ""
    assert is_live_overlay_text("Add comment... Follow hololive production") == ""


def test_r3b_tt_users_error_taps_retry_before_swiping() -> None:
    """Regression for r3b_tt screen-0038: tap Retry on Users-tab error before scrolling."""
    error_els = [
        Element(text="Users", bounds=(480, 264, 601, 384)),
        Element(resource_id="com.zhiliaoapp.musically:id/zw5", text="Something went wrong", bounds=(262, 1360, 818, 1426)),
        Element(resource_id="com.zhiliaoapp.musically:id/message_tv", text="Try again later", bounds=(402, 1450, 679, 1504)),
        Element(resource_id="com.zhiliaoapp.musically:id/vt6", text="Retry", bounds=(96, 2160, 984, 2304), clickable=True),
    ]
    row_el = Element(
        resource_id="com.zhiliaoapp.musically:id/tv_username",
        text="@hololive_official",
        bounds=(160, 480, 560, 540),
        clickable=True,
    )
    profile_els = [
        Element(resource_id="com.zhiliaoapp.musically:id/ta5", text="@hololive_official", bounds=(36, 382, 420, 427)),
        Element(text="Videos", bounds=(48, 933, 244, 1053), clickable=True),
    ]

    class UsersRetryScreen(XmlReplayScreen):
        def __init__(self, app: str, *, clock: SimClock, expected_seed_handles=(), recover_on_tap: int = 1) -> None:
            super().__init__(app, clock=clock, expected_seed_handles=expected_seed_handles)
            self._size = (1080, 2460)
            self.stage = "users_error"
            self.recover_on_tap = recover_on_tap
            self.retry_taps = 0
            self.scrolls = 0

        def elements(self, *, force_ocr: bool = False):
            if self.stage == "users_error":
                return list(error_els)
            if self.stage == "users_loaded":
                return [Element(text="Users", bounds=(480, 264, 601, 384)), row_el]
            if self.stage == "creator_profile":
                return list(profile_els)
            return super().elements(force_ocr=force_ocr)

        def tap(self, element):
            if self.stage == "users_error" and element.says("Retry"):
                self.retry_taps += 1
                if self.retry_taps >= self.recover_on_tap:
                    self.stage = "users_loaded"
                return
            if self.stage == "users_loaded" and element == row_el:
                self.stage = "creator_profile"
                return
            super().tap(element)

        def tap_xy(self, x: int, y: int) -> None:
            if self.stage == "users_loaded" and row_el.bounds[1] - 50 <= y <= row_el.bounds[3] + 50:
                self.stage = "creator_profile"
                return
            super().tap_xy(x, y)

        def swipe_curve(self, plan):
            self.scrolls += 1

    # Case 1: tapping Retry once loads @hololive_official with zero scrolls and verifies profile.
    c1 = SimClock()
    s1 = UsersRetryScreen("tiktok", clock=c1, expected_seed_handles=["hololive_official"], recover_on_tap=1)
    p1 = ReplayPhone("tiktok", c1)
    p1.screen_ref = s1
    spec1 = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=600)
    d1 = ReplayWarmupDriver(spec1, p1, s1, c1)
    tt1 = TikTokWarmup(d1)
    assert tt1._open_seed_profile(["hololive_official"], deadline=c1.now() + 60.0) == "hololive_official"
    assert s1.retry_taps == 1
    assert s1.scrolls == 0
    assert any(ev.get("t") == "seed_profile" and ev.get("ok") is True for ev in d1.events)

    # Case 2: persistent error caps Retry at 2 taps and exits cleanly without wrong_profile events.
    c2 = SimClock()
    s2 = UsersRetryScreen("tiktok", clock=c2, expected_seed_handles=["hololive_official"], recover_on_tap=99)
    p2 = ReplayPhone("tiktok", c2)
    p2.screen_ref = s2
    spec2 = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=600)
    d2 = ReplayWarmupDriver(spec2, p2, s2, c2)
    tt2 = TikTokWarmup(d2)
    assert tt2._open_seed_profile(["hololive_official"], deadline=c2.now() + 60.0) == ""
    assert s2.retry_taps == 2
    assert not any(ev.get("wrong_profile") for ev in d2.events if ev.get("t") == "seed_profile")


def test_r4_tt_retries_users_tab_when_top_stays_selected(tmp_path, monkeypatch) -> None:
    """Regression for r4_tt screen-0036..0039: retry Users tap if Top stays selected."""
    top_selected = [
        Element(desc="Top", bounds=(288, 264, 444, 384), clickable=False, selected=True),
        Element(text="Top", bounds=(318, 264, 414, 384), clickable=False, selected=True),
        Element(desc="Users", bounds=(444, 264, 625, 384), clickable=True, selected=False),
        Element(text="Users", bounds=(474, 264, 595, 384), clickable=False, selected=False),
    ]
    user_row = Element(
        resource_id="com.zhiliaoapp.musically:id/tv_username",
        text="@hololive_official",
        bounds=(160, 480, 560, 540),
        clickable=True,
    )
    users_selected = [
        Element(desc="Top", bounds=(288, 264, 444, 384), clickable=True, selected=False),
        Element(desc="Users", bounds=(444, 264, 625, 384), clickable=True, selected=True),
        user_row,
    ]
    profile_els = [
        Element(resource_id="com.zhiliaoapp.musically:id/ta5", text="@hololive_official", bounds=(36, 382, 420, 427)),
        Element(text="Videos", bounds=(48, 933, 244, 1053), clickable=True),
    ]

    class TabRetryScreen(XmlReplayScreen):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self._size = (1080, 2460)
            self.users_taps = 0

        def _elements_for_tiktok(self):
            if self.screen_state == "results_top":
                return [
                    Element(resource_id="com.zhiliaoapp.musically:id/i3_", text="hololive", bounds=(138, 126, 936, 246)),
                    *top_selected,
                    Element(text="#hololiveclips sample video", bounds=(36, 1249, 498, 1357)),
                ]
            if self.screen_state == "users_results":
                return list(users_selected)
            if self.screen_state == "creator_profile":
                return list(profile_els)
            return super()._elements_for_tiktok()

        def tap(self, element):
            if self.screen_state == "results_top" and element.says("Users"):
                assert element.clickable is True
                self.users_taps += 1
                if self.users_taps >= 2:
                    self.screen_state = "users_results"
                return
            if self.screen_state == "users_results" and element == user_row:
                self.screen_state = "creator_profile"
                return
            super().tap(element)

    tt, driver, screen = replay("hololive_official", screen_type=TabRetryScreen, watch_time_s=600)
    driver.search_ledger_path = tmp_path / "search_ledger.json"
    monkeypatch.setattr(tt, "_watch_profile_videos", lambda *_args, **_kwargs: 1)
    target = SeedTarget(query="hololive", handle="hololive_official")
    assert tt._seed_creator(target, seed_deadline_t=driver.clock() + 180.0) == "hololive_official"
    assert screen.users_taps == 2
    assert any(ev.get("t") == "seed_profile" and ev.get("ok") is True for ev in driver.events)


def test_long_session_prefers_self_niche_seed_handles_in_continuation_order(monkeypatch):
    def candidate_calls(*, long_session):
        worker, driver, screen = replay(PRIMARY, RECENT, SECOND)
        driver.nsf2_long_session = long_session
        offered = []

        def fake_open(handles, *, deadline):
            offered.append(list(handles))
            return handles[0]

        monkeypatch.setattr(worker, "_open_seed_profile", fake_open)
        monkeypatch.setattr(worker, "_watch_profile_videos", lambda *args, **kwargs: 1)
        assert worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=driver.clock() + 1800)
        return offered

    orig_allow = platform_seed_allowlist

    def _allow_with_plain(brand_name, platform):
        base = orig_allow(brand_name, platform)
        out = {}
        inserted = False
        for k, v in base.items():
            if k == "nekomataokayu_hololive" and not inserted:
                out["plaincreator"] = {
                    "name": "Plain Creator",
                    "handle": "plaincreator",
                    "verified_title": "",
                    "role": "related",
                }
                inserted = True
            out[k] = v
        if not inserted:
            out["plaincreator"] = {
                "name": "Plain Creator",
                "handle": "plaincreator",
                "verified_title": "",
                "role": "related",
            }
        return out

    monkeypatch.setattr(tiktok_mod, "platform_seed_allowlist", _allow_with_plain)
    assert all(
        is_niche(h, "vtubers")
        for h in ("hololive_official", "hololive_en", "hololiveid_official", "nekomataokayu_hololive", "kobokanaeru")
    )
    assert not is_niche("plaincreator", "vtubers")

    default = candidate_calls(long_session=False)
    assert len(default) == 1
    assert default[0][0] == PRIMARY
    assert default[0].index("plaincreator") < default[0].index("nekomataokayu_hololive")

    long_run = candidate_calls(long_session=True)
    assert long_run[0][0] == PRIMARY
    continuation = long_run[1]
    for niche_handle in ("hololive_official", "hololive_en", "hololiveid_official", "nekomataokayu_hololive"):
        assert continuation.index(niche_handle) < continuation.index("plaincreator")
    assert continuation[:3] == ["hololive_official", "hololive_en", "hololiveid_official"]


def test_long_session_skips_non_niche_seed_video_then_watches_next_niche_video():
    class SwipingSeedScreen(SeedProfileScreen):
        def swipe_curve(self, plan):
            super().swipe_curve(plan)
            if self.screen_state == "seed_watch":
                self.video_index = self.profile_video_idx

        def swipe_up(self):
            super().swipe_up()
            if self.screen_state == "seed_watch":
                self.video_index = self.profile_video_idx

    handle = "plaincreator"
    assert is_niche(handle, "vtubers") is False
    worker, driver, screen = replay(handle, screen_type=SwipingSeedScreen)
    driver.nsf2_long_session = True
    screen.screen_state = "creator_profile"
    screen.current_profile_handle = handle
    screen.videos = [
        (handle, "Premier League football highlight", "· 1d ago", "Track A"),
        (handle, "Hololive clip #hololive", "· 2d ago", "Track B"),
    ]

    watched = worker._watch_profile_videos(handle, deadline=driver.clock() + 180, count=1, seed=True)

    assert watched == 1
    assert screen.video_index == 1
    assert driver.videos_seen == 1
    assert len(driver.items_log) == 1
    assert driver.watch_s < 60
    seed_watches = [event for event in driver.events if event["t"] == "seed_watch"]
    assert len(seed_watches) == 1 and seed_watches[0]["full_watch"] is True


def test_long_session_self_niche_handle_skips_display_name_non_niche_videos_and_exits_profile():
    class CountingSeedScreen(SeedProfileScreen):
        profile_display_name = "Plain Display Name"

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.tile_taps = 0

        def tap(self, element):
            if self.screen_state == "creator_profile" and element.resource_id.endswith(":id/f_g"):
                self.tile_taps += 1
            super().tap(element)

        def swipe_curve(self, plan):
            super().swipe_curve(plan)
            if self.screen_state == "seed_watch":
                self.video_index = self.profile_video_idx

    assert is_niche(PRIMARY, "vtubers") is True
    worker, driver, screen = replay(PRIMARY, screen_type=CountingSeedScreen)
    driver.nsf2_long_session = True
    screen.screen_state = "users_results"
    screen.videos = [
        ("Plain Display Name", f"Premier League football highlight {i}", f"· {i + 1}d ago", f"Track {i}")
        for i in range(10)
    ]
    deadline = driver.clock() + 180

    handle = worker._open_seed_profile([PRIMARY], deadline=deadline)
    assert handle == PRIMARY
    watched = worker._watch_profile_videos(handle, deadline=deadline, count=4, seed=True)

    assert watched == 0
    assert driver.videos_seen == 0
    assert not driver.items_log
    assert not any(event["t"] == "seed_watch" for event in driver.events)
    assert screen.tile_taps == 1
    assert screen.screen_state == "creator_profile"


def _long_session_worker(monkeypatch, ledger_path, offered=None):
    worker, driver, _ = replay(PRIMARY, RECENT, SECOND, watch_time_s=0)
    driver.nsf2_long_session = True
    driver.search_ledger_path = ledger_path

    def fake_open(handles, *, deadline):
        if offered is not None:
            offered.append(list(handles))
        return handles[0]

    monkeypatch.setattr(worker, "_open_seed_profile", fake_open)
    monkeypatch.setattr(worker, "_watch_profile_videos", lambda *args, **kwargs: 1)
    return worker, driver


def test_long_session_records_primary_preferred_seed_handle_to_recent_seeds(tmp_path, monkeypatch):
    ledger = tmp_path / "run1.json"
    worker, driver = _long_session_worker(monkeypatch, ledger)

    handle = worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=driver.clock() + 1800)

    assert handle == PRIMARY
    recent_path = tmp_path / "recent_seeds.json"
    assert recent_path.is_file()
    assert recent_seeded_handles("tiktok", ledger_path=recent_path) == {PRIMARY}


def test_long_session_second_run_rotates_past_recorded_primary_to_fresh_niche_handle(tmp_path, monkeypatch):
    first_worker, first_driver = _long_session_worker(monkeypatch, tmp_path / "run1.json")
    first = first_worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=first_driver.clock() + 1800)
    assert first == PRIMARY

    offered = []
    second_worker, second_driver = _long_session_worker(monkeypatch, tmp_path / "run2.json", offered=offered)
    second = second_worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=second_driver.clock() + 1800)

    assert second == RECENT
    assert second != first
    assert offered[0][0] == RECENT
    assert offered[0].index(RECENT) < offered[0].index(PRIMARY)

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from robotapp.post import youtube as posting
from robotapp.ui import Element
from robotapp.warmup.base import filter_app_elements
from robotapp.warmup.replay_screen import ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen, build_vtubers_spec
from robotapp.warmup.seed_steer import SeedTarget, recent_seeded_handles
from robotapp.warmup.youtube import YouTubeWarmup, extract_youtube_handle


def dump(relative: str) -> list[Element]:
    root = Path(__file__).resolve().parents[1]
    for project in (root, root.with_name("RobotApp")):
        path = project / "data" / "s11-2026-12-14" / relative
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            return [
                Element(
                    text=node.get("text") or "", desc=node.get("desc") or "",
                    resource_id=node.get("resource_id") or node.get("id") or "",
                    bounds=tuple(node["bounds"]), enabled=node.get("enabled", True),
                    clickable=node.get("clickable", True), selected=node.get("selected", False),
                )
                for node in raw
            ]
    pytest.skip(f"S11 capture unavailable: {relative}")


def runner(clock: SimClock, screen: XmlReplayScreen, *, watch_time: int = 600) -> YouTubeWarmup:
    phone = ReplayPhone("youtube", clock)
    phone.screen_ref = screen
    spec = build_vtubers_spec("youtube", queries=["hololive"], watch_time_s=watch_time)
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(12)
    return YouTubeWarmup(driver)


def test_cold_start_you_tab_retries_through_fourth_read(monkeypatch):
    you = dump("yt-seed-s11c/yt-you-tab.json")

    class ColdStart(XmlReplayScreen):
        reads = 0

        def elements(self, **kwargs):
            self.reads += 1
            if self.screen_state == "you":
                return you
            return [e for e in you if e.says("You")] if self.reads >= 4 else []

    class LiveTimingPhone(ReplayPhone):
        pass

    clock = SimClock()
    screen = ColdStart("youtube", clock=clock)
    screen._size = (1080, 2460)
    delays = []
    monkeypatch.setattr(posting, "AdbPhone", LiveTimingPhone)
    monkeypatch.setattr(posting.time, "sleep", delays.append)
    poster = posting.YouTubePoster(LiveTimingPhone("youtube", clock), screen, None, "s11f")
    assert poster._open_you() == you
    assert screen.metrics.taps == ["You"]
    assert delays == [poster.YOU_TAB_RETRY_S] * 3

    delays.clear()
    fake_screen = ColdStart("youtube", clock=clock)
    fake_screen._size = (1080, 2460)
    fake_poster = posting.YouTubePoster(ReplayPhone("youtube", clock), fake_screen, None, "s11f-fake")
    assert fake_poster._open_you() == you
    assert fake_screen.metrics.taps == ["You"]
    assert delays == []


def test_view_channel_reads_ocr_handle_and_returns_home():
    you = dump("yt-seed-s11c/yt-you-tab.json")
    profile = dump("yt-seed-s11c/yt-channel-self.json")
    ocr = [
        e for e in dump("yt-seed-s11d/yt-you-tab-ocr.json")
        if e.says("@vtubersclips90")
    ]
    assert ocr and extract_youtube_handle(profile, 2460) is None

    class SelfChannel(XmlReplayScreen):
        profile_ocr = False

        def elements(self, *, force_ocr=False):
            if self.screen_state == "you":
                return you
            if self.screen_state == "self_channel":
                self.profile_ocr |= force_ocr
                return profile + ocr if force_ocr else profile
            return super().elements(force_ocr=force_ocr)

        def tap(self, element):
            if element.says("View channel") and self.screen_state == "you":
                assert element.clickable
                self.metrics.taps.append("View channel")
                self.screen_state = "self_channel"
                return
            super().tap(element)

        def press_back(self):
            if self.screen_state == "self_channel":
                self.metrics.backs += 1
                self.screen_state = "you"
                return
            super().press_back()

    clock = SimClock()
    screen = SelfChannel("youtube", clock=clock)
    screen._size = (1080, 2460)
    yt = runner(clock, screen)
    assert yt._read_you_channel_and_handle() == ("VTubers Clips", "@vtubersclips90")
    assert screen.profile_ocr and screen.metrics.backs == 1
    assert screen.metrics.taps == ["You", "View channel", "Home"]
    assert screen.screen_state == "home"


@pytest.mark.parametrize("swipes_needed", [3, 4])
def test_channel_filter_reaches_offscreen_chip(swipes_needed):
    initial = dump("yt-seed-s11d/search-failed.json")

    class DelayedChip(XmlReplayScreen):
        def elements(self, **kwargs):
            if self.metrics.swipes < swipes_needed:
                return initial
            return initial + [Element(text="Channels", bounds=(500, 276, 760, 372), clickable=True)]

        def swipe_curve(self, plan):
            assert 252 <= plan.points[0][1] <= 396
            assert plan.points[0][0] > plan.points[-1][0]
            self.metrics.swipes += 1

    clock = SimClock()
    screen = DelayedChip("youtube", clock=clock, start_screen="results_top")
    yt = runner(clock, screen)
    assert yt._open_channel_filter(filter_app_elements(initial), 2460)
    assert screen.metrics.swipes == swipes_needed
    assert screen.screen_state == "channels_results"


def test_search_recovers_stuck_s11_autocomplete_by_exact_suggestion():
    editing = dump("yt2/fail_youtube_182038.json")
    results = dump("yt1/fail_youtube_181753.json")

    class StuckSearch(XmlReplayScreen):
        def elements(self, **kwargs):
            return editing if self.screen_state == "search_input" else results

        def tap(self, element):
            assert element.text == "hololive"
            assert element.resource_id.endswith(":id/text")
            self.metrics.taps.append(element.text)
            self.on_submit()

    clock = SimClock()
    screen = StuckSearch("youtube", clock=clock, start_screen="search_input")
    yt = runner(clock, screen)
    found = yt._search_results("hololive")
    assert screen.metrics.taps == ["hololive"]
    assert any(e.resource_id.endswith(":id/search_query") for e in found)


def test_filtered_result_ocr_and_channel_title_match():
    filtered = dump("yt-seed-s11e/yt-after-filter.json")
    ocr = dump("yt-seed-s11e/yt-after-filter-ocr.json")
    identities = {"hololiveenglish": "hololive English"}
    fan_video = Element(desc="My reaction to @hololiveEnglish", bounds=(40, 600, 1040, 1200), clickable=True)

    class Filtered(XmlReplayScreen):
        def elements(self, *, force_ocr=False):
            return filter_app_elements(ocr if force_ocr else filtered)

    clock = SimClock()
    screen = Filtered("youtube", clock=clock)
    screen._size = (1080, 2460)
    yt = runner(clock, screen)
    normal = yt._channel_result_matches(filter_app_elements([fan_video, *filtered]), identities, filtered=True)
    assert normal[0][1].says("View Channel")
    matches = yt._find_channel_results(identities, filtered=True, deadline=clock.now() + 30)
    assert matches[0][0] == "hololiveenglish"
    assert matches[0][1].says("@hololiveEnglish")
    assert screen.metrics.swipes == 0
    target = SeedTarget(query="hololive", handle="hololiveenglish", verified_title="hololive English")
    tabs = [Element(text="Videos", bounds=(250, 1550, 420, 1610))]
    header = Element(text="hololive English", bounds=(285, 410, 790, 485))
    assert yt._match_hidden_handle_channel([*tabs, header], target, 2460) == target.handle
    assert yt._match_hidden_handle_channel([*tabs, replace(header, text="hololive English Fans")], target, 2460) is None


def _hololive_channel_buttons(y1: int, y2: int) -> list[Element]:
    return [
        Element(desc="Subscribe to hololive English.", bounds=(36, y1, 528, y2), clickable=True),
        Element(desc="View Channel", bounds=(552, y1, 1044, y2), clickable=True),
    ]


@pytest.mark.parametrize(("ad_bottom", "button_y", "ocr_bounds", "expected_steps"), [
    pytest.param(1855, (2167, 2196), (288, 2023, 565, 2065), ["swipe", "ocr"], id="r1-0035-0037"),
    pytest.param(1172, (1484, 1604), (288, 1340, 564, 1383), ["ocr"], id="s11e"),
])
def test_filtered_channel_results_scroll_past_tall_sponsored_card(ad_bottom, button_y, ocr_bounds, expected_steps):
    # Project the r1 and S11 captures onto the ad, channel buttons, and OCR handle.
    sponsored = Element(desc="Sponsored - example", bounds=(0, 276, 1080, ad_bottom), clickable=True)
    buttons = _hololive_channel_buttons(*button_y)
    clipped_ocr = Element(text="@hololiveEnglish", resource_id="vision:ocr", bounds=ocr_bounds, clickable=True)
    mid_ocr = replace(clipped_ocr, bounds=(288, 1000, 565, 1042))
    exposed_link = Element(desc="Go to channel hololive English", bounds=(36, 1915, 252, 2131), clickable=True)
    steps = []

    class SponsoredResults(XmlReplayScreen):
        def elements(self, *, force_ocr=False):
            moved = self.metrics.swipes > 0
            page = _hololive_channel_buttons(1144, 1264) if moved else [sponsored, *buttons]
            if not moved and ad_bottom == 1855:
                page.append(exposed_link)
            if force_ocr:
                steps.append("ocr")
                page.append(mid_ocr if moved else clipped_ocr)
            return page

        def swipe_curve(self, plan):
            steps.append("swipe")
            assert plan.points[0][1] == pytest.approx(2460 * 0.72, abs=25)
            assert plan.points[-1][1] == pytest.approx(2460 * 0.28, abs=25)
            super().swipe_curve(plan)

    clock = SimClock()
    screen = SponsoredResults("youtube", clock=clock, start_screen="channels_results")
    screen._size = (1080, 2460)
    yt = runner(clock, screen)
    identities = {"hololiveenglish": "hololive English"}
    if ad_bottom == 1855:
        assert yt._channel_result_matches([sponsored, *buttons], identities, filtered=True) == []
    matches = yt._find_channel_results(identities, filtered=True, deadline=clock.now() + 30)
    assert steps == expected_steps
    assert matches == [("hololiveenglish", mid_ocr if "swipe" in steps else clipped_ocr)]


@pytest.mark.parametrize("ad", [
    Element(desc="\u200eSponsored - example", bounds=(0, 276, 1080, 2071)),
    Element(text="Install", bounds=(36, 1879, 1044, 1999)),
])
def test_channel_matches_ignore_accessibility_and_ocr_elements_inside_ads(ad):
    clock = SimClock()
    screen = XmlReplayScreen("youtube", clock=clock, start_screen="channels_results")
    screen._size = (1080, 2460)
    yt = runner(clock, screen)
    identities = {"hololiveenglish": "hololive English"}
    fake_link = Element(desc="Go to channel hololive English", bounds=(120, 1890, 370, 1960), clickable=True)
    fake_ocr = Element(text="@hololiveEnglish", bounds=fake_link.bounds, resource_id="vision:ocr")
    buttons = _hololive_channel_buttons(1879, 1999)
    assert yt._channel_result_matches([fake_link, ad], identities, direct_only=True) == []
    assert yt._channel_result_matches([fake_ocr, *buttons, ad], identities, filtered=True, ocr=True) == []


@pytest.mark.parametrize(("chooser", "returns_to_search"), [
    (Element(text="Open with", resource_id="android:id/title", bounds=(1152, 1738, 1992, 1803)), True),
    (Element(text="Palm Store", resource_id="com.transsion.resolver:id/text1", bounds=(1156, 2041, 1309, 2082)), False),
])
def test_seed_channel_dismisses_external_chooser_before_retry_or_exit(tmp_path, monkeypatch, chooser, returns_to_search):
    # r1-0038 opened the r1-0039 Android app chooser before YouTube returned a profile.
    target = SeedTarget(query="hololive", handle="hololiveenglish", verified_title="hololive English")
    candidate = Element(desc="Go to channel hololive English", bounds=(36, 1000, 252, 1216), clickable=True)
    steps = []

    class ExternalChooser(XmlReplayScreen):
        def _elements_for_youtube(self):
            if self.screen_state == "chooser":
                return [chooser]
            if self.screen_state == "results_top":
                return [
                    Element(text="hololive", resource_id="com.google.android.youtube:id/search_query",
                            bounds=(168, 132, 672, 228)),
                    Element(resource_id="com.google.android.youtube:id/chip_bar_container"),
                    candidate,
                ]
            return super()._elements_for_youtube()

        def tap(self, element):
            if element == candidate:
                steps.append("candidate")
                if self.metrics.swipes:
                    self._open_creator_profile(target.handle)
                else:
                    self.screen_state = "chooser"
                return
            super().tap(element)

        def press_back(self):
            if self.screen_state == "chooser":
                steps.append("dismiss")
                self.screen_state = "results_top" if returns_to_search else "home"
                return
            super().press_back()

        def swipe_curve(self, plan):
            assert self.screen_state == "results_top"
            steps.append("swipe")
            super().swipe_curve(plan)

    clock = SimClock()
    screen = ExternalChooser("youtube", clock=clock)
    screen._size = (1080, 2460)
    yt = runner(clock, screen)
    yt.driver.search_ledger_path = tmp_path / "search.json"
    monkeypatch.setattr(yt, "_watch_seed_channel", lambda *_args, **_kwargs: 1)
    assert yt._seed_channel(target, seed_deadline_t=clock.now() + 90) is returns_to_search
    assert steps == (["candidate", "dismiss", "swipe", "candidate"] if returns_to_search else ["candidate", "dismiss"])
    assert screen.screen_state == "home"
    profile_events = [event for event in yt.driver.events if event["t"] == "seed_profile"]
    if returns_to_search:
        assert len(profile_events) == 1
        assert profile_events[0]["ok"]
        assert profile_events[0]["display_name"] == "hololive English"
    else:
        assert not profile_events


@pytest.mark.parametrize(("labels", "expected_creator"), [
    (["Tap to watch live", "Subscribe to @PebbleSonaa."], "@PebbleSonaa"),
    (["Go to channel Its_Eniix"], "Its_Eniix"),
    (["Subscribe to hololive English."], "hololive English"),
    (["Subscribe to hololive English.", "Go to channel @hololiveEnglish"], "@hololiveEnglish"),
    (["Subscribe to ."], ""),
])
def test_shorts_metadata_ignores_live_ring_and_prefers_handle(labels, expected_creator):
    clock = SimClock()
    screen = XmlReplayScreen("youtube", clock=clock)
    screen._size = (1080, 2460)
    yt = runner(clock, screen)
    caption = "I Challenged Biboo to Edit Her Own Clips"
    elements = [Element(desc=label, bounds=(48, 1842, 737, 1962)) for label in labels]
    elements.append(Element(desc=caption, bounds=(48, 1986, 888, 2040)))
    assert yt._extract_shorts_meta(elements) == (expected_creator, caption)


@pytest.mark.parametrize("shorts", [False, True])
def test_seed_player_requires_enabled_organic_playback(shorts):
    control = "reel_play_pause_button" if shorts else "play_pause_button"
    playing = Element(desc="Pause video", resource_id=f"com.google.android.youtube:id/{control}")
    assert YouTubeWarmup._seed_playing([playing], shorts=shorts)
    for elements in (
        [replace(playing, enabled=False)],
        [replace(playing, desc="Play video")],
        [Element(text="Videos"), Element(text="Subscribe")],
        [playing, Element(resource_id="com.google.android.youtube:id/search_query", text="hololive")],
        [playing, Element(text="Sponsored")],
        [playing, Element(desc="Skip ad")],
    ):
        assert not YouTubeWarmup._seed_playing(elements, shorts=shorts)


def test_two_channels_one_search_and_high_watch_share_on_off_niche_feed(tmp_path):
    s11 = dump("yt1/fail_youtube_181753.json")

    class TwoChannels(XmlReplayScreen):
        def _elements_for_youtube(self):
            if self.screen_state in {"results_top", "channels_results"}:
                # Place the second organic link between the video row and the sponsored card.
                return s11 + [Element(desc="Go to channel hololive English", bounds=(36, 1268, 252, 1328), clickable=True)]
            if self.screen_state == "shorts":
                items = super()._elements_for_youtube()
                caption = "Kobo Kanaeru VTuber karaoke" if self.feed_idx % 11 == 10 else f"Football replay {self.feed_idx}"
                return [replace(items[0], text=caption), replace(items[1], text="@football", desc=""), *items[2:]]
            return super()._elements_for_youtube()

        def tap(self, element):
            if self.screen_state in {"results_top", "channels_results"}:
                for name, handle in (("Ahoy VTuber Ch.", "ahoyvtuber"), ("hololive English", "hololiveenglish")):
                    if element.says(f"Go to channel {name}"):
                        self.metrics.taps.append(element.desc)
                        self._open_creator_profile(handle)
                        return
            super().tap(element)

    clock = SimClock()
    screen = TwoChannels("youtube", clock=clock, expected_seed_handles=["ahoyvtuber", "hololiveenglish"])
    screen._size = (1080, 2460)
    yt = runner(clock, screen, watch_time=600)
    yt.driver.search_ledger_path = tmp_path / "search.json"
    yt.poster._open = lambda: None

    result = yt.run()

    assert result.outcome == "done"
    assert len(screen.metrics.typed_queries) == 1
    assert yt.driver.niche_searches_started == 1
    assert len([ev for ev in yt.driver.events if ev["t"] == "search"]) == 1
    assert screen.metrics.opened_profile_handles == ["hololiveenglish", "ahoyvtuber"]
    assert screen.metrics.expected_seed_handles == screen.metrics.opened_profile_handles
    assert screen.metrics.wrong_profile_opens == []
    assert recent_seeded_handles("youtube", ledger_path=tmp_path / "recent_seeds.json") == {"ahoyvtuber", "hololiveenglish"}
    phase = next(e for e in yt.driver.events if e["t"] == "seed_phase_done")
    assert phase["seeded_handles"] == screen.metrics.opened_profile_handles
    watches = [e for e in yt.driver.events if e["t"] == "seed_watch"]
    first = [e for e in watches if e["handle"] == phase["seeded_handles"][0]]
    assert len(first) >= 3 and {e["kind"] for e in first} == {"long", "short"}
    assert result.watch_stats["niche_watch_share"] >= 0.80
    assert result.watch_stats["off_quick_skips"] > 0
    assert all(1.5 <= item["watched_s"] <= 3.0 for item in yt.driver.items_log if item["kind"] == "off")


def test_youtube_seed_watch_left_respects_must_finish_by_wall_bound():
    clock = SimClock()
    screen = XmlReplayScreen("youtube", clock=clock)
    yt = runner(clock, screen, watch_time=600)
    assert yt.spec.must_finish_by is None
    assert yt._seed_watch_left(clock.now() + 300.0) == 300.0

    wall = [datetime(2026, 12, 15, 3, 25, 0)]
    yt.driver.wall_clock = lambda: wall[0]
    yt.spec.must_finish_by = wall[0] + timedelta(seconds=120)
    # Leaves 55s margin for sample_probe_feed / cleanup -> 120 - 55 = 65s
    assert yt._seed_watch_left(clock.now() + 300.0) == 65.0
    wall[0] += timedelta(seconds=80)
    assert yt._seed_watch_left(clock.now() + 300.0) == 0.0


def test_youtube_seed_retries_search_tap_until_input_opens_or_fails_without_timeout(tmp_path):
    """Reproduces 2026-12-15 r2_yt screen-0016..0018: missed Search tap must retry and never call type_text on Home."""
    search_btn = Element(desc="Search", resource_id="com.google.android.youtube:id/menu_item_view",
                         bounds=(936, 108, 1080, 252), clickable=True)
    home_els = [
        Element(desc="YouTube", resource_id="com.google.android.youtube:id/youtube_logo", bounds=(0, 108, 366, 252)),
        search_btn,
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
    ]

    class RetrySearchScreen(XmlReplayScreen):
        def __init__(self, clock, *, fail_after_taps: int):
            super().__init__("youtube", clock=clock, expected_seed_handles=["hololiveenglish"], start_screen="home")
            self._size = (1080, 2460)
            self.fail_after_taps = fail_after_taps
            self.search_taps = 0
            self.typed_without_input = False

        def elements(self, *, force_ocr: bool = False):
            if self.screen_state == "home":
                return list(home_els)
            return super().elements(force_ocr=force_ocr)

        def tap(self, element):
            if self.screen_state == "home" and element.says("Search"):
                self.search_taps += 1
                self.metrics.taps.append(f"search:{self.search_taps}")
                if self.search_taps >= self.fail_after_taps:
                    self.screen_state = "search_input"
                return
            super().tap(element)

        def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
            if not YouTubeWarmup._has_search_input(self.elements()):
                self.typed_without_input = True
                raise TimeoutError("send text keys took more than 30s")
            super().type_text(text, min_ms=min_ms, max_ms=max_ms, index=index)

    # Case 1: first tap misses, second tap opens :id/search_edit_text -> succeeds cleanly.
    c1 = SimClock()
    s1 = RetrySearchScreen(c1, fail_after_taps=2)
    yt1 = runner(c1, s1, watch_time=600)
    assert yt1._open_search_edit(allow_existing_query=False) is True
    assert s1.search_taps == 2
    assert s1.screen_state == "search_input"
    assert not s1.typed_without_input

    # Case 2: all 3 Search taps leave YouTube on Home -> type_text is NEVER called (no TimeoutError).
    c2 = SimClock()
    s2 = RetrySearchScreen(c2, fail_after_taps=99)
    yt2 = runner(c2, s2, watch_time=600)
    yt2.driver.search_ledger_path = tmp_path / "search.json"
    target = SeedTarget(query="hololive", handle="hololiveenglish", verified_title="hololive English")
    assert yt2._seed_channel(target, seed_deadline_t=c2.now() + 180.0) is False
    assert s2.search_taps == 3
    assert not s2.typed_without_input
    assert any(ev.get("t") == "search" and ev.get("ok") is False for ev in yt2.driver.events)

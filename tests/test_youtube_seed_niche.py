from __future__ import annotations

import json
from dataclasses import replace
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
    target = SeedTarget(query="hololive", handle="hololiveenglish", verified_title="hololive English")
    tabs = [Element(text="Videos", bounds=(250, 1550, 420, 1610))]
    header = Element(text="hololive English", bounds=(285, 410, 790, 485))
    assert yt._match_hidden_handle_channel([*tabs, header], target, 2460) == target.handle
    assert yt._match_hidden_handle_channel([*tabs, replace(header, text="hololive English Fans")], target, 2460) is None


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
                return s11 + [Element(desc="Go to channel hololive English", bounds=(30, 1510, 280, 1720), clickable=True)]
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

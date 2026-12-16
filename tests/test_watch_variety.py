"""Tests for Step 3: watch variety (age parsing, deeper scrolls, older uploads, channel visits)."""

from __future__ import annotations

import random
from datetime import datetime
from pathlib import Path

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.watch_variety import (
    clean_youtube_watch_meta,
    niche_like_probability,
    open_youtube_channel_older_upload,
    parse_age_days,
    plan_deep_scrolls,
    select_diverse_candidates,
    should_visit_niche_profile,
    watched_to_end,
)
from robotapp.warmup.watched_memory import WatchedVideoMemory
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB

VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
T0 = datetime(2026, 12, 16, 1, 0, tzinfo=WIB)


def test_parse_age_days_handles_long_and_short_formats() -> None:
    assert parse_age_days("Hololive clip - 2 years ago - play video") == 730.0
    assert parse_age_days("Streamed 6 months ago") == 180.0
    assert parse_age_days("3 weeks ago") == 21.0
    assert parse_age_days("Biboo highlight · 1y") == 365.0
    assert parse_age_days("No age text here") is None


def test_select_diverse_candidates_skips_watched_and_picks_older(tmp_path: Path) -> None:
    mem = WatchedVideoMemory(tmp_path / "watched.json")
    mem.record_watched(VTUBERS, "youtube", creator="@takoponclips", title="Recent top video one", now=T0)

    cards = [
        "Recent top video one - 8:10 - Takopon Clips - 2 days ago - play video",
        "Another brand new upload - 10:05 - Takopon Clips - 1 week ago - play video",
        "Classic Hololive Myth collab - 14:30 - Takopon Clips - 2 years ago - play video",
        "Old Hololive Advent debut - 12:15 - Takopon Clips - 8 months ago - play video",
    ]
    picked = select_diverse_candidates(
        cards,
        watched_memory=mem,
        brand=VTUBERS,
        platform="youtube",
        label_fn=lambda s: s,
        rng=random.Random(7),
        now=T0,
        force_older=True,
    )
    assert all("Recent top video one" not in c for c in picked)
    assert picked[0] in (cards[2], cards[3])


def test_select_diverse_candidates_picks_deeper_grid_tile_without_age_labels(tmp_path: Path) -> None:
    mem = WatchedVideoMemory(tmp_path / "watched.json")
    tiles = [f"tile-{i}" for i in range(6)]
    picked = select_diverse_candidates(
        tiles,
        watched_memory=mem,
        brand=VTUBERS,
        platform="tiktok",
        label_fn=lambda s: s,
        rng=random.Random(3),
        now=T0,
        force_older=True,
    )
    assert picked[0] != "tile-0"
    assert len(picked) == 6


def test_plan_deep_scrolls_and_profile_visit_gate_stay_off_in_test_mode() -> None:
    rng = random.Random(1)
    assert plan_deep_scrolls(rng, test_mode=True) == 0
    assert 1 <= plan_deep_scrolls(rng, test_mode=True, force=True, min_swipes=1, max_swipes=2) <= 2

    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "v1",
            "brand": "vtubers Clips",
            "brand_id": VTUBERS,
            "user": 11,
            "profile_id": "p1",
            "platform": "tiktok",
            "targets": {"watch_time_s": 300},
            "test_mode": True,
        }
    )
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), _DummyChannelScreen(), lambda _e: None, sleep=lambda _s: None)
    assert not should_visit_niche_profile(driver, visits_done=0, watch_left_s=200.0)
    assert should_visit_niche_profile(driver, visits_done=0, watch_left_s=200.0, force=True)
    assert not should_visit_niche_profile(driver, visits_done=1, max_visits=1, watch_left_s=200.0, force=True)


class _DummyChannelScreen:
    def __init__(self) -> None:
        self.state = "shorts"
        self.swipes = 0
        self.taps: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def elements(self) -> list[Element]:
        if self.state == "shorts":
            return [
                Element(text="@KosekiBijou", bounds=(40, 1800, 420, 1890), clickable=True),
                Element(desc="Shorts", bounds=(270, 2200, 540, 2340), clickable=True),
            ]
        if self.state == "channel_home":
            return [
                Element(text="@KosekiBijou", bounds=(40, 260, 420, 330)),
                Element(text="Home", bounds=(40, 460, 240, 540), clickable=True, selected=True),
                Element(text="Videos", bounds=(260, 460, 480, 540), clickable=True, selected=False),
                Element(text="Shorts", bounds=(500, 460, 720, 540), clickable=True, selected=False),
            ]
        if self.state == "channel_videos":
            return [
                Element(text="Videos", bounds=(260, 460, 480, 540), clickable=True, selected=True),
                Element(
                    desc="New Biboo Clip - 8 minutes, 10 seconds - Go to channel - KosekiBijou - 50K views - 2 days ago - play video",
                    bounds=(40, 620, 1040, 1180),
                    clickable=True,
                ),
                Element(
                    desc="Classic Biboo Debut Stream - 14 minutes, 20 seconds - Go to channel - KosekiBijou - 400K views - 2 years ago - play video",
                    bounds=(40, 1220, 1040, 1780),
                    clickable=True,
                ),
            ]
        return [
            Element(desc="Pause video", resource_id="com.google.android.youtube:id/play_pause_button", bounds=(440, 440, 640, 640)),
        ]

    def tap(self, el: Element) -> None:
        lbl = (el.text or el.desc or "").strip()
        self.taps.append(lbl)
        if "@KosekiBijou" in lbl:
            self.state = "channel_home"
        elif lbl == "Videos":
            self.state = "channel_videos"
        elif "play video" in lbl.lower():
            self.state = "watch"

    def swipe_curve(self, _plan) -> None:
        self.swipes += 1

    def press_back(self) -> None:
        if self.state == "watch":
            self.state = "channel_videos"
        elif self.state in ("channel_videos", "channel_home"):
            self.state = "shorts"


def test_open_youtube_channel_older_upload_opens_videos_tab_and_picks_older_card(tmp_path: Path) -> None:
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "yt-var",
            "brand": "vtubers Clips",
            "brand_id": VTUBERS,
            "user": 11,
            "profile_id": "p-yt",
            "platform": "youtube",
            "targets": {"watch_time_s": 120},
            "test_mode": True,
        }
    )
    screen = _DummyChannelScreen()
    events: list[dict] = []
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        sleep=lambda _s: None,
        rng=random.Random(2),
    )
    # Attach watched_memory directly for Step 3 unit test before Step 6 wiring.
    mem = WatchedVideoMemory(tmp_path / "watched.json")
    driver.watched_memory = mem
    driver.record_watched_video = lambda **kw: mem.record_watched(VTUBERS, "youtube", now=T0, **kw)
    worker = YouTubeWarmup(driver)

    ok = open_youtube_channel_older_upload(worker, screen.elements(), "@KosekiBijou", watch_left_s=90.0, force_deep=True)
    assert ok is True
    assert screen.swipes >= 1
    assert any("Classic Biboo Debut Stream" in t for t in screen.taps)
    assert any(ev.get("t") == "variety_visit" and ev.get("kind") == "channel_videos" for ev in events)
    assert mem.has_watched(VTUBERS, "youtube", creator="@KosekiBijou", title="Classic Biboo Debut Stream", now=T0)
    assert screen.state == "shorts"


def test_niche_like_probability_lifts_end_watched_niche_only_and_blocks_off_niche() -> None:
    for platform, expected_floor in (("instagram", 0.25), ("tiktok", 0.14), ("youtube", 0.12)):
        spec = WarmupSpec.from_json(
            {
                "proto": 1,
                "job_id": f"like-{platform}",
                "brand": "vtubers Clips",
                "brand_id": VTUBERS,
                "user": 11,
                "profile_id": f"p-{platform}",
                "platform": platform,
                "day_index": 3,
                "targets": {"watch_time_s": 1800, "likes": 4},
                "test_mode": False,
            }
        )
        driver = WarmupSessionDriver(
            spec, FakePhone(guard=fake_warmup_guard()), _DummyChannelScreen(), lambda _e: None, sleep=lambda _s: None,
        )
        # Off-niche clip: strictly 0.0 even if watched fully.
        driver.begin_item("off", est_len_s=30.0, len_src="given", mode="watch")
        driver.watch_slice_loop(30.0)
        assert not watched_to_end(driver)
        assert niche_like_probability(driver, 4, 50.0) == 0.0

        # Partial niche clip (80% watched, mode="partial"): no end-watch lift, plain action_probability (4/50=0.08).
        driver.begin_item("niche", est_len_s=30.0, len_src="given", mode="partial")
        driver.watch_slice_loop(24.0)
        assert not watched_to_end(driver)
        assert abs(niche_like_probability(driver, 4, 50.0) - 0.08) < 1e-6

        # Niche clip watched to the end (100%, mode="full"): lifted to platform floor inside research band.
        driver.begin_item("niche", est_len_s=30.0, len_src="given", mode="full")
        driver.watch_slice_loop(30.0)
        assert watched_to_end(driver)
        assert niche_like_probability(driver, 4, 50.0) == expected_floor
        # Still 0.0 when remaining likes target is 0 (respects day1_max & daily target).
        assert niche_like_probability(driver, 0, 50.0) == 0.0


def test_clean_youtube_watch_meta_replaces_seekbar_and_subscribe_chrome_with_card_meta() -> None:
    card = (
        "Koseki Bijou Hilarious HoloAdvent Moment - 16 minutes, 40 seconds - "
        "Go to channel Limbs Clips - Limbs Clips - 45K views - 2 days ago - play video"
    )
    title, creator = clean_youtube_watch_meta(
        "0 minutes 38 seconds of 16 minutes 40 seconds",
        "Limbs Clips",
        card,
    )
    assert title == "Koseki Bijou Hilarious HoloAdvent Moment"
    assert creator == "Limbs Clips"

    title2, creator2 = clean_youtube_watch_meta(
        "Go to channel",
        "Subscribe to hololive ホロライブ - VTuber Group.",
        "Hololive 5th Fes Highlights - 12 minutes, 10 seconds - Go to channel hololive - play video",
    )
    assert title2 == "Hololive 5th Fes Highlights"
    assert creator2 == "hololive ホロライブ - VTuber Group"


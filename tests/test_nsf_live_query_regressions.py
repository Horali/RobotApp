"""Regression tests for LIVE overlay suffix matching and cross-platform re-search rotation."""

from __future__ import annotations

import pytest

from robotapp.engage import is_live_overlay_text
from robotapp.ui import Element
from robotapp.warmup.replay_screen import (
    ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen, build_vtubers_spec,
)
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup


@pytest.mark.parametrize("text", [
    "Add comment... hosting a watch party 12 views",
    "Add comment... hosted by daily show 12 views",
    "Add comment... gifted singer 12 views",
    "Add comment... rosemary chicken recipe 12 views",
    "Add comment... viewership record 12 views",
    "Add comment... hostel tour 12 views",
    "LIVE Explore commentary desk",
    "LIVE Explore gifted singer",
    "LIVE Explore followback party",
])
def test_live_overlay_rejects_unrelated_word_stems(text):
    assert is_live_overlay_text(text) == ""


@pytest.mark.parametrize(("text", "expected"), [
    ("LIVE Explore Following 1.2K", "live_room"),
    ("LIVE Explore Gifting", "live_room"),
    ("LIVE 1.2K viewers Add comment...", "live_room"),
    ("LIVE Explore Comments 1.2K", "live_room"),
    ("LIVE Explore Gifts", "live_room"),
    ("LIVE Explore Followers 1.2K", "live_room"),
    ("LIVE 1.2K Hosts Add comment...", "live_room"),
    ("LIVE 1.2K Roses Add comment...", "live_room"),
    ("LIVE Explore Add comment", "live_room"),
    ("Tap to watch LIVE", "live_preview"),
])
def test_live_overlay_keeps_real_live_word_variants(text, expected):
    assert is_live_overlay_text(text) == expected


def test_tiktok_live_kind_rejects_organic_video_with_broad_stem_words():
    elements = [
        Element(resource_id="com.zhiliaoapp.musically:id/es8", text="Add comment..."),
        Element(resource_id="com.zhiliaoapp.musically:id/tv_caption", text="hosting a watch party"),
    ]
    assert TikTokWarmup._tiktok_live_kind(elements) == ""
    assert TikTokWarmup._is_ad_or_live(elements) is False

    live = [
        Element(resource_id="com.zhiliaoapp.musically:id/es8", text="Add comment..."),
        Element(resource_id="com.zhiliaoapp.musically:id/top_viewers", text="LIVE Explore Following 1.2K"),
    ]
    assert TikTokWarmup._tiktok_live_kind(live) == "live_room"
    assert TikTokWarmup._is_ad_or_live(live) is True


def test_tiktok_feed_re_searches_rotate_queries(monkeypatch):
    clock = SimClock()
    phone = ReplayPhone("tiktok", clock)
    screen = XmlReplayScreen("tiktok", clock=clock)
    phone.screen_ref = screen
    spec = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=600, test_mode=True)
    spec.seed_and_steer = False
    spec.niche_searches = 99
    spec.search_queries = ["hololive", "nijisanji", "holostars"]
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(0)
    worker = TikTokWarmup(driver)
    monkeypatch.setattr(screen, "elements", lambda **_kwargs: [Element(text="For You")])
    monkeypatch.setattr(worker, "_extract_meta", lambda _els: ("@offcreator", "Premier League football highlights"))
    monkeypatch.setattr(driver, "swipe_next_feed_item", lambda: None)
    seen: list[str] = []

    def search_steer(query, **_kwargs):
        seen.append(query)
        if len(seen) == 2:
            driver.watch_s = 600

    monkeypatch.setattr(worker, "_search_steer", search_steer)
    worker._feed_loop()
    assert seen == ["nijisanji", "holostars"]


def test_youtube_shorts_re_searches_rotate_queries(monkeypatch):
    clock = SimClock()
    phone = ReplayPhone("youtube", clock)
    screen = XmlReplayScreen("youtube", clock=clock)
    phone.screen_ref = screen
    spec = build_vtubers_spec("youtube", queries=["hololive"], watch_time_s=600, test_mode=True)
    spec.seed_and_steer = False
    spec.niche_searches = 99
    spec.search_queries = ["hololive", "nijisanji", "holostars"]
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(0)
    worker = YouTubeWarmup(driver)
    monkeypatch.setattr(worker, "_open_shorts_tab", lambda: True)
    monkeypatch.setattr(worker, "_wait_shorts_ready", lambda els: els)
    monkeypatch.setattr(worker, "_extract_shorts_meta", lambda _els: ("@offchannel", "Premier League football highlights"))
    monkeypatch.setattr(worker.poster, "_back_to_feed", lambda: None)
    seen: list[str] = []

    def search_long(_target, *, query_override=None):
        seen.append(query_override)
        if len(seen) == 2:
            driver.watch_s = 600

    monkeypatch.setattr(worker, "_search_and_watch_long", search_long)
    worker._shorts_loop(600)
    assert seen == ["nijisanji", "holostars"]

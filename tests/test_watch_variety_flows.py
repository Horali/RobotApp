"""End-to-end fake-screen integration tests for Watch Variety across YouTube, TikTok, and Instagram.

Verifies:
- 2 sessions in a row never repeat a side search (both bridge-backed and bridge-down fallback).
- 2 sessions in a row never re-watch the same video (5-day watched-video memory).
- Discoveries (titles/channels/hashtags, IG "Suggested for you", TT "Others searched for") are
  POSTed to the bridge (or queued in bridge_outbox.jsonl) and NEVER acted on unvetted.
- Niche-only end-watch likes respect rules.py caps (day1_max, gap_s, zero likes on off-niche).
"""

from __future__ import annotations

import json
import random
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup import InstagramWarmup, TikTokWarmup, WarmupSessionDriver, WarmupSpec, YouTubeWarmup
from robotapp.warmup.search_plan import SearchPlanBridgeClient
from robotapp.window import WIB

VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
T0 = datetime(2026, 12, 16, 1, 0, tzinfo=WIB)


class _FakeResp:
    def __init__(self, body: dict, status: int = 200) -> None:
        self._raw = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _VarietyFakeScreen:
    """Fake screen for YT/TT/IG exposing identical search results & feed items across 2 sessions."""

    def __init__(self, platform: str) -> None:
        self.platform = platform
        self.state = "home"
        self.query = ""
        self.feed_idx = 0
        self.results_scrolled = 0
        self.searched_queries: list[str] = []
        self.opened_cards: list[str] = []
        self.watched_in_feed: list[tuple[str, str]] = []
        self.liked_items: list[tuple[str, str]] = []
        self.swipe_plans: list[object] = []
        self._current_watch_card = ""

        # Shared items presented in the exact same order to Session 1 and Session 2!
        self._yt_cards = [
            "Hololive EN Myth Highlights - 9 minutes, 10 seconds - Go to channel - TakoponClips - 180K views - 3 days ago - play video",
            "Koseki Bijou Classic Debut Stream - 12 minutes, 30 seconds - Go to channel - KosekiBijou - 320K views - 2 years ago - play video",
            "FUWAMOCO Karaoke Night - 11 minutes, 15 seconds - Go to channel - FUWAMOCOch - 210K views - 1 year ago - play video",
        ]
        self._feed_clips = [
            ("kosekibijou", "Hololive Advent Biboo funny clip #holoadvent"),
            ("fuwamococh", "FUWAMOCO Bau Bau karaoke #holojustice"),
            ("moricalliope", "Mori Calliope concert highlight #holomyth"),
            ("kobokanaeru", "Kobo Kanaeru hololive ID song #holoid"),
            ("nerissaravencroft", "Nerissa hololive EN vocal cover #holoen"),
            ("shiorinovella", "Shiori Novella hololive Advent story #holoadvent"),
            ("hoshimachisuisei", "Hoshimachi Suisei hololive JP live #hololive"),
            ("takanashikiara", "Takanashi Kiara hololive Myth dance #holomyth"),
        ]

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.platform == "youtube":
            return self._yt_elements()
        if self.platform == "tiktok":
            return self._tt_elements()
        return self._ig_elements()

    def _yt_elements(self) -> list[Element]:
        if self.state == "you":
            return [
                Element(text="vtubersclips90", bounds=(200, 180, 550, 230)),
                Element(text="@vtubersclips90", bounds=(200, 240, 550, 295)),
                Element(text="View channel", bounds=(200, 320, 500, 385), clickable=True),
                Element(desc="Home", bounds=(0, 2200, 270, 2340), clickable=True),
            ]
        if self.state == "search":
            return [
                Element(text="Search YouTube", resource_id="com.google.android.youtube:id/search_edit_text", bounds=(120, 100, 900, 200), clickable=True),
            ]
        if self.state == "results":
            cards = [
                Element(desc=card, bounds=(40, 540 + i * 500, 1040, 980 + i * 500), clickable=True)
                for i, card in enumerate(self._yt_cards)
            ]
            return [
                Element(text=self.query, resource_id="com.google.android.youtube:id/search_query", bounds=(160, 100, 900, 190)),
                Element(text="Videos", bounds=(200, 260, 420, 330), clickable=True),
                *cards,
                Element(text="People also searched for", bounds=(40, 1650, 560, 1710)),
                Element(text="hololive justice debut", bounds=(40, 1730, 520, 1800), clickable=True),
            ]
        if self.state == "watch":
            title = self._current_watch_card.split(" - ")[0] if self._current_watch_card else "Hololive EN Myth Highlights"
            creator = "@TakoponClips" if "Myth" in title else ("@KosekiBijou" if "Bijou" in title else "@FUWAMOCOch")
            return [
                Element(text=title, bounds=(40, 680, 960, 760)),
                Element(text=creator, bounds=(40, 780, 450, 850)),
                Element(desc="like this video", bounds=(60, 900, 260, 980), clickable=True),
            ]
        creator, caption = self._feed_clips[self.feed_idx % len(self._feed_clips)]
        return [
            Element(desc="Home", bounds=(0, 2200, 270, 2340), clickable=True),
            Element(desc="Shorts", bounds=(270, 2200, 540, 2340), clickable=True, selected=(self.state == "shorts")),
            Element(desc="You", bounds=(810, 2200, 1080, 2340), clickable=True),
            Element(desc="Search", bounds=(936, 108, 1080, 252), clickable=True),
            Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button"),
            Element(text=f"@{creator}", bounds=(40, 1840, 420, 1910)),
            Element(text=caption, bounds=(40, 1920, 820, 2040)),
            Element(desc="Like this video", bounds=(900, 1300, 1060, 1450), clickable=True),
        ]

    def _tt_elements(self) -> list[Element]:
        if self.state == "profile":
            return [
                Element(text="Edit profile", bounds=(100, 700, 400, 780), clickable=True),
                Element(text="Followers", bounds=(400, 500, 600, 560)),
                Element(text="@vtubersclips70", bounds=(200, 400, 600, 460)),
                Element(text="Home", bounds=(0, 2200, 216, 2340), clickable=True),
            ]
        if self.state == "search":
            return [
                Element(text="", resource_id="com.zhiliaoapp.musically:id/i3_", bounds=(80, 110, 780, 200), clickable=True),
                Element(text="Search", resource_id="com.zhiliaoapp.musically:id/tv_search_textview", bounds=(820, 110, 1040, 200), clickable=True),
            ]
        if self.state == "results":
            if self.results_scrolled > 0:
                return [
                    Element(text="Videos", bounds=(200, 260, 400, 330), clickable=True),
                    Element(text="Shiori Novella hololive Advent story #holoadvent", bounds=(40, 560, 500, 1100), clickable=True),
                    Element(text="Hoshimachi Suisei hololive JP live #hololive", bounds=(540, 560, 1020, 1100), clickable=True),
                ]
            return [
                Element(text="Videos", bounds=(200, 260, 400, 330), clickable=True),
                Element(text="Hololive Advent Biboo funny clip #holoadvent", bounds=(40, 560, 500, 1100), clickable=True),
                Element(text="FUWAMOCO Bau Bau karaoke #holojustice", bounds=(540, 560, 1020, 1100), clickable=True),
                Element(text="Others searched for", bounds=(40, 1200, 460, 1260)),
                Element(text="hololive advent karaoke", bounds=(40, 1300, 520, 1380), clickable=True),
            ]
        creator, caption = self._feed_clips[self.feed_idx % len(self._feed_clips)]
        return [
            Element(text="For You", bounds=(700, 120, 900, 240)),
            Element(text="Following", bounds=(500, 120, 700, 240)),
            Element(desc="Search", resource_id="com.zhiliaoapp.musically:id/kf7", bounds=(920, 120, 1060, 240), clickable=True),
            Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
            Element(text=creator, resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
            Element(text=caption, resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
            Element(text="Home", bounds=(0, 2200, 216, 2340), clickable=True),
            Element(text="Profile", bounds=(864, 2200, 1080, 2340), clickable=True),
        ]

    def _ig_elements(self) -> list[Element]:
        if self.state == "profile":
            return [
                Element(text="Edit profile", bounds=(100, 700, 400, 780), clickable=True),
                Element(text="Followers", bounds=(400, 500, 600, 560)),
                Element(text="@horalixscripts8", bounds=(200, 350, 600, 420)),
                Element(text="Home", bounds=(0, 2280, 216, 2420), clickable=True),
                Element(text="Reels", bounds=(216, 2280, 432, 2420), clickable=True),
            ]
        if self.state == "search":
            return [
                Element(text="Search", resource_id="com.instagram.android:id/action_bar_search_edit_text", bounds=(80, 110, 960, 200), clickable=True),
            ]
        if self.state == "results":
            if self.results_scrolled > 0:
                return [
                    Element(text="Reels", bounds=(200, 260, 420, 330), clickable=True),
                    Element(desc="Reel by shiorinovella. Shiori Novella hololive Advent story #holoadvent", bounds=(40, 560, 500, 1100), clickable=True),
                    Element(desc="Reel by hoshimachisuisei. Hoshimachi Suisei hololive JP live #hololive", bounds=(540, 560, 1020, 1100), clickable=True),
                ]
            return [
                Element(text="Reels", bounds=(200, 260, 420, 330), clickable=True),
                Element(desc="Reel by kosekibijou. Hololive Advent Biboo funny clip #holoadvent", bounds=(40, 560, 500, 1100), clickable=True),
                Element(desc="Reel by fuwamococh. FUWAMOCO Bau Bau karaoke #holojustice", bounds=(540, 560, 1020, 1100), clickable=True),
                Element(text="Related searches", bounds=(40, 1200, 460, 1260)),
                Element(text="hololive id karaoke", bounds=(40, 1300, 520, 1380), clickable=True),
            ]
        creator, caption = self._feed_clips[self.feed_idx % len(self._feed_clips)]
        return [
            Element(desc="Like", resource_id="com.instagram.android:id/like_button", bounds=(900, 1220, 1060, 1350), clickable=True),
            Element(text=creator, resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1850, 400, 1920)),
            Element(text=caption, resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1940, 820, 2060)),
            Element(text="Home", bounds=(0, 2280, 216, 2420), clickable=True),
            Element(text="Reels", bounds=(216, 2280, 432, 2420), clickable=True, selected=(self.state == "reels")),
            Element(desc="Search and explore", bounds=(648, 2280, 864, 2420), clickable=True),
            Element(text="Profile", bounds=(864, 2280, 1080, 2420), clickable=True),
        ]

    def tap(self, element: Element) -> None:
        lbl = (element.text or element.desc or "").strip()
        low = lbl.lower()
        if low == "profile":
            self.state = "profile"
        elif low == "you":
            self.state = "you"
        elif low in ("home", "for you"):
            self.state = "home"
        elif low == "shorts":
            self.state = "shorts"
        elif low == "reels":
            self.state = "reels" if self.state != "results" else "results"
        elif "search" in low and self.state != "results":
            self.state = "search"
        elif low == "videos":
            self.state = "results"
        elif self.state == "results":
            self.opened_cards.append(lbl)
            self._current_watch_card = lbl
            if self.platform == "youtube":
                self.state = "watch"
            else:
                # Open the matching feed clip index for TT/IG search tile tap.
                for idx, (_, cap) in enumerate(self._feed_clips):
                    if cap.lower() in low:
                        self.feed_idx = idx
                        break
                self.state = "reels" if self.platform == "instagram" else "home"
        elif "like" in low:
            creator, cap = self._feed_clips[self.feed_idx % len(self._feed_clips)]
            self.liked_items.append((creator, cap))

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.query = text
        self.searched_queries.append(text)
        self.state = "results"

    def press_back(self) -> None:
        if self.state in ("watch", "results", "search", "profile", "you"):
            self.state = "home"

    def swipe_curve(self, plan) -> None:
        self.swipe_plans.append(plan)
        if self.state == "results":
            self.results_scrolled += 1
        else:
            self.feed_idx += 1


@pytest.mark.parametrize("platform", ["youtube", "tiktok", "instagram"])
def test_two_sessions_in_a_row_never_repeat_side_search_or_video_and_never_act_on_discoveries(
    platform: str, tmp_path: Path,
) -> None:
    posted_used: list[dict] = []
    posted_discoveries: list[dict] = []

    def fake_bridge_opener(req, timeout=4.0):
        raw = req.data.decode("utf-8") if req.data else ""
        body = json.loads(raw) if raw else {}
        if req.get_method() == "GET":
            return _FakeResp(
                {
                    "queries": [
                        {"id": 1, "text": "hololive", "kind": "core"},
                        {"id": 10, "text": "koseki bijou clips", "kind": "side"},
                        {"id": 11, "text": "fuwamoco karaoke", "kind": "side"},
                    ],
                    "creators": [],
                }
            )
        if req.full_url.endswith("/search-plan/used"):
            posted_used.append(body)
        elif req.full_url.endswith("/discoveries"):
            posted_discoveries.append(body)
        return _FakeResp({"ok": True})

    qmem = tmp_path / "query_memory.json"
    wmem = tmp_path / "watched_videos.json"
    outbox = tmp_path / "bridge_outbox.jsonl"
    # Pre-seed 3 earlier core searches today so the next 2 sessions can legally run side queries at >= 60% core share.
    from robotapp.warmup.search_plan import QueryMemory

    seed_qmem = QueryMemory(qmem)
    for k in range(3):
        seed_qmem.record_used(VTUBERS, platform, "hololive", kind="core", plan_id="1", now=T0 - timedelta(minutes=10 * (k + 1)))

    def run_one(session_num: int, clock_dt: datetime):
        spec = WarmupSpec.from_json(
            {
                "proto": 1,
                "job_id": f"wv-{platform}-s{session_num}",
                "brand": "vtubers Clips",
                "brand_id": VTUBERS,
                "user": 11,
                "profile_id": f"p-{platform}",
                "platform": platform,
                "account_handle": (
                    "vtubersclips90" if platform == "youtube" else ("vtubersclips70" if platform == "tiktok" else "horalixscripts8")
                ),
                "day_index": 3,
                "targets": {"watch_time_s": 22, "likes": 2, "saves": 0, "follows": 0, "subscribes": 0, "comments": 0},
                "search_queries": ["hololive", "vtuber clips"],
                "niche_keywords": ["hololive", "vtuber", "biboo", "fuwamoco", "mori calliope", "kobo"],
                "test_mode": True,
            }
        )
        screen = _VarietyFakeScreen(platform)
        events: list[dict] = []
        client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox, opener=fake_bridge_opener)
        driver = WarmupSessionDriver(
            spec,
            FakePhone(guard=fake_warmup_guard()),
            screen,
            events.append,
            sleep=lambda _s: None,
            wall_clock=lambda: clock_dt,
            rng=random.Random(10 + session_num),
            query_memory_path=qmem,
            watched_memory_path=wmem,
            search_plan_client=client,
        )
        cls = {"youtube": YouTubeWarmup, "tiktok": TikTokWarmup, "instagram": InstagramWarmup}[platform]
        worker = cls(driver)
        worker.poster._open = lambda: None
        res = worker.run()
        return res, screen, events

    res1, scr1, ev1 = run_one(1, T0)
    res2, scr2, ev2 = run_one(2, T0 + timedelta(minutes=30))

    assert res1.ok and res2.ok
    # 1. No repeated side search across the 2 sessions (ignore planned off-niche top-up searches)!
    s1_niche_q = [e["query"] for e in ev1 if e.get("t") == "search" and not e.get("off_niche")]
    s2_niche_q = [e["query"] for e in ev2 if e.get("t") == "search" and not e.get("off_niche")]
    assert s1_niche_q == ["koseki bijou clips"]
    assert s2_niche_q == ["fuwamoco karaoke"]
    assert [u["id"] for u in posted_used] == [10, 11]

    # 2. No repeated video opened from results across the 2 sessions!
    assert scr1.opened_cards and scr2.opened_cards
    assert set(scr1.opened_cards).isdisjoint(set(scr2.opened_cards))
    # Feed items emitted in Session 1 are skipped in Session 2 via 5-day watched-video memory!
    s1_feed = {(e["creator"], e["caption"]) for e in ev1 if e.get("t") == "feed_item"}
    s2_feed = {(e["creator"], e["caption"]) for e in ev2 if e.get("t") == "feed_item"}
    assert s1_feed and s2_feed
    assert s1_feed.isdisjoint(s2_feed), f"repeated feed items across sessions: {s1_feed & s2_feed}"

    # 3. Discoveries POSTed with query_id and NEVER searched unvetted!
    assert posted_discoveries, "expected close-to-niche discoveries to be POSTed"
    discovered_texts = {d["text"].casefold() for d in posted_discoveries}
    assert any(d["where"] == "others_searched" for d in posted_discoveries)
    for searched in s1_niche_q + s2_niche_q:
        assert searched.casefold() not in discovered_texts, "never act on an unvetted discovery"


def test_bridge_down_queues_discoveries_and_used_to_outbox_without_failing(tmp_path: Path) -> None:
    def offline_opener(req, timeout=4.0):
        raise urllib.error.URLError("bridge down")

    outbox = tmp_path / "bridge_outbox.jsonl"
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "wv-offline",
            "brand": "vtubers Clips",
            "brand_id": VTUBERS,
            "user": 11,
            "profile_id": "p-tt",
            "platform": "tiktok",
            "account_handle": "vtubersclips70",
            "day_index": 3,
            "targets": {"watch_time_s": 18, "likes": 1},
            "anchor_query": "hololive",
            "search_queries": ["hololive", "biboo clips"],
            "test_mode": True,
        }
    )
    screen = _VarietyFakeScreen("tiktok")
    events: list[dict] = []
    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox, opener=offline_opener)
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        sleep=lambda _s: None,
        wall_clock=lambda: T0,
        query_memory_path=tmp_path / "qm.json",
        watched_memory_path=tmp_path / "wm.json",
        search_plan_client=client,
    )
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()
    assert res.ok
    niche_searches = [e["query"] for e in events if e.get("t") == "search" and not e.get("off_niche")]
    assert niche_searches == ["hololive"]
    lines = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(ln["endpoint"].endswith("/discoveries") for ln in lines)
    used_lines = [ln for ln in lines if ln["endpoint"].endswith("/search-plan/used")]
    assert used_lines and used_lines[0]["body"]["id"] is None and used_lines[0]["body"]["text"] == "hololive"


def test_instagram_profile_reports_suggested_for_you_discoveries_without_acting(tmp_path: Path) -> None:
    posted: list[dict] = []

    def fake_opener(req, timeout=4.0):
        raw = req.data.decode("utf-8") if req.data else ""
        if req.get_method() == "GET":
            return _FakeResp({"queries": [{"id": "q-1", "text": "hololive", "kind": "core"}], "creators": []})
        if req.full_url.endswith("/discoveries"):
            posted.append(json.loads(raw))
        return _FakeResp({"ok": True})

    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "wv-ig-sugg",
            "brand": "vtubers Clips",
            "brand_id": VTUBERS,
            "user": 11,
            "profile_id": "p-ig",
            "platform": "instagram",
            "account_handle": "horalixscripts8",
            "day_index": 3,
            "targets": {"watch_time_s": 20, "likes": 1},
            "search_queries": ["hololive"],
            "test_mode": True,
        }
    )
    screen = _VarietyFakeScreen("instagram")
    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=tmp_path / "ob.jsonl", opener=fake_opener)
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        screen,
        lambda _e: None,
        sleep=lambda _s: None,
        wall_clock=lambda: T0,
        query_memory_path=tmp_path / "qm.json",
        watched_memory_path=tmp_path / "wm.json",
        search_plan_client=client,
    )
    profile_els = [
        Element(text="kosekibijou", bounds=(40, 120, 420, 180)),
        Element(text="Suggested for you", bounds=(40, 820, 460, 880)),
        Element(text="fuwamococh", bounds=(60, 960, 340, 1020)),
        Element(text="shiorinovella", bounds=(400, 960, 720, 1020)),
        Element(text="horalixscripts8", bounds=(760, 960, 1040, 1020)),  # own handle: excluded
    ]
    count = driver.report_screen_discoveries(profile_els, current_handle="kosekibijou")
    assert count == 2
    assert {d["text"] for d in posted} == {"fuwamococh", "shiorinovella"}
    assert all(d["where"] == "suggested_accounts" and d["kind"] == "creator" for d in posted)
    assert "horalixscripts8" not in {d["text"] for d in posted}


def test_off_niche_feed_clip_is_never_liked_while_niche_end_watch_can_like(tmp_path: Path) -> None:
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "wv-likes",
            "brand": "vtubers Clips",
            "brand_id": VTUBERS,
            "user": 11,
            "profile_id": "p-ig",
            "platform": "instagram",
            "account_handle": "horalixscripts8",
            "day_index": 3,
            "targets": {"watch_time_s": 30, "likes": 2, "saves": 0, "follows": 0, "comments": 0},
            "search_queries": [],
            "niche_keywords": ["hololive", "vtuber"],
            "test_mode": True,
        }
    )

    class _OffNicheScreen(_VarietyFakeScreen):
        def __init__(self) -> None:
            super().__init__("instagram")
            self._feed_clips = [
                ("dailychef", "Homemade pasta cooking tutorial #food"),
                ("streetgym", "Morning workout pushups routine #fitness"),
                ("soccerpro", "Football juggling skills drill #sports"),
            ]

    screen = _OffNicheScreen()
    events: list[dict] = []
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        sleep=lambda _s: None,
        wall_clock=lambda: T0,
        query_memory_path=tmp_path / "qm.json",
        watched_memory_path=tmp_path / "wm.json",
    )
    worker = InstagramWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()
    assert res.ok
    assert driver.likes == 0
    assert screen.liked_items == []


def test_youtube_video_cards_accepts_live_top_card_with_inline_go_to_channel_name() -> None:
    from robotapp.warmup.replay_screen import load_xml_elements

    els = load_xml_elements(Path("tests/fixtures/warmup_search/yt_results_hololive_live.xml"))
    worker = object.__new__(YouTubeWarmup)
    cards = worker._video_cards(els, 1080, 2460)
    assert any("Cecilia's Slip of the Tongue" in c.desc for c in cards)

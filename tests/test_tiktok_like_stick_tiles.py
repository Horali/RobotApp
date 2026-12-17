"""Tests for Bug #6: TikTok like_stick_check opens Liked-tab thumbnail tiles when grid exposes counts only."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.tiktok import TikTokWarmup


class _LikedGridScreen:
    def __init__(self, *, liked_creator: str = "poofypossum", empty: bool = False) -> None:
        self.state = "foryou"
        self.liked_creator = liked_creator
        self.empty = empty
        self.opened_tiles = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        if el.says("Liked videos"):
            self.state = "liked_grid"
        elif self.state == "liked_grid" and el.resource_id.endswith(":id/cover"):
            self.opened_tiles += 1
            self.state = "liked_video"

    def press_back(self) -> None:
        if self.state == "liked_video":
            self.state = "liked_grid"
        elif self.state == "liked_grid":
            self.state = "foryou"

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "profile":
            return [
                Element(text="@vtubersclips70", resource_id="com.zhiliaoapp.musically:id/ta5", bounds=(36, 406, 332, 451)),
                Element(desc="Liked videos", bounds=(835, 951, 1032, 1071), clickable=True),
            ]
        if self.state == "liked_grid":
            if self.empty:
                return [Element(text="No liked videos yet", bounds=(100, 1200, 980, 1300))]
            return [
                Element(desc="Liked videos", bounds=(835, 951, 1032, 1071), clickable=True, selected=True),
                Element(
                    desc="Video 12.4K views",
                    resource_id="com.zhiliaoapp.musically:id/cover",
                    bounds=(0, 1080, 358, 1560),
                    clickable=True,
                ),
            ]
        if self.state == "liked_video":
            return [
                Element(text=self.liked_creator, resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1760, 480, 1820)),
                Element(text="hololive VTuber stream highlight", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1840, 900, 1940)),
                Element(desc="Like video. 12.4K likes", bounds=(920, 1400, 1040, 1520), clickable=True),
            ]
        return [
            Element(text="For You", bounds=(734, 108, 912, 282), selected=True),
            Element(desc="Home", bounds=(0, 2193, 216, 2340), clickable=True, selected=True),
        ]


def _make_worker(tmp_path: Path, screen: _LikedGridScreen) -> tuple[TikTokWarmup, list[dict]]:
    ls = tmp_path / "like_stick.json"
    ls.write_text(json.dumps({"tiktok:prof-tt": ["poofypossum"]}), encoding="utf-8")
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="tt-bug6-like-stick",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-tt",
        platform="tiktok",
        day_index=3,
        targets={"watch_time_s": 220},
        account_handle="vtubersclips70",
        gates=["like_stick_check"],
        like_stick_path=ls,
    )
    phone = FakePhone(guard=fake_warmup_guard())
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    worker = TikTokWarmup(driver)

    def _tap_nav(tab: str) -> bool:
        if tab == "Profile":
            screen.state = "profile"
        elif tab == "Home":
            screen.state = "foryou"
        return True

    worker.poster = SimpleNamespace(_tap_nav=_tap_nav)
    return worker, events


def test_tiktok_like_stick_opens_liked_tile_and_verifies_creator(tmp_path: Path) -> None:
    screen = _LikedGridScreen(liked_creator="poofypossum")
    worker, events = _make_worker(tmp_path, screen)

    assert worker._check_like_stick() is True
    assert screen.opened_tiles == 1
    gate = [e for e in events if e.get("t") == "gate" and e.get("name") == "like_stick_check"][-1]
    assert gate["ok"] is True and gate["stuck"] == 1


def test_tiktok_like_stick_still_fails_closed_when_liked_tab_empty_or_unmatched(tmp_path: Path) -> None:
    screen = _LikedGridScreen(empty=True)
    worker, _ = _make_worker(tmp_path, screen)

    with pytest.raises(NonRecoverableStop) as exc:
        worker._check_like_stick()
    assert exc.value.kind == "action_blocked"
    assert screen.opened_tiles == 0


def test_tiktok_like_stick_nav_miss_does_not_false_trigger_action_blocked(tmp_path: Path) -> None:
    screen = _LikedGridScreen(liked_creator="poofypossum")
    worker, events = _make_worker(tmp_path, screen)
    worker.poster = SimpleNamespace(_tap_nav=lambda _tab: False)

    assert worker._check_like_stick() is False
    gate = [e for e in events if e.get("t") == "gate" and e.get("name") == "like_stick_check"][-1]
    assert gate["ok"] is False
    assert "nav_miss" in str(gate.get("reason") or "")
    assert not any(e.get("t") == "needs" and e.get("kind") == "action_blocked" for e in events)


def test_profile_tiles_excludes_drafts_tile_and_keeps_video_tiles() -> None:
    els = [
        Element(resource_id="com.zhiliaoapp.musically:id/cover", bounds=(0, 1073, 358, 1550), clickable=True),
        Element(text="Drafts: 4", resource_id="com.zhiliaoapp.musically:id/tv_draft", bounds=(18, 1091, 340, 1139), clickable=False),
        Element(desc="Drafts", bounds=(12, 1490, 60, 1538), clickable=False),
        Element(resource_id="com.zhiliaoapp.musically:id/f_g", bounds=(361, 1073, 719, 1550), clickable=True),
    ]
    tiles = TikTokWarmup._profile_tiles(els, 1080, 2460)
    assert len(tiles) == 1
    assert tiles[0].resource_id.endswith(":id/f_g")


class _TwoTapLikedScreen(_LikedGridScreen):
    """Simulates real TikTok where tap 1 on Liked videos stays on Posts (Drafts) and tap 2 selects Liked videos."""

    def __init__(self, *, sticky_posts: bool = False) -> None:
        super().__init__(liked_creator="poofypossum", empty=False)
        self.liked_taps = 0
        self.sticky_posts = sticky_posts

    def tap(self, el: Element) -> None:
        if el.says("Liked videos"):
            self.liked_taps += 1
            if not self.sticky_posts and self.liked_taps >= 2:
                self.state = "liked_grid"
            return
        if self.state == "liked_grid" and el.resource_id.endswith(":id/f_g"):
            self.opened_tiles += 1
            self.state = "liked_video"

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "profile":
            return [
                Element(text="@vtubersclips70", resource_id="com.zhiliaoapp.musically:id/ta5", bounds=(36, 406, 332, 451)),
                Element(desc="Videos", bounds=(48, 840, 244, 960), clickable=True, selected=True),
                Element(desc="Liked videos", bounds=(835, 840, 1032, 960), clickable=True, selected=False),
                Element(resource_id="com.zhiliaoapp.musically:id/cover", bounds=(0, 1073, 358, 1550), clickable=True),
                Element(text="Drafts: 4", resource_id="com.zhiliaoapp.musically:id/tv_draft", bounds=(18, 1091, 340, 1139)),
            ]
        if self.state == "liked_grid":
            return [
                Element(desc="Videos", bounds=(48, 840, 244, 960), clickable=True, selected=False),
                Element(desc="Liked videos", bounds=(835, 840, 1032, 960), clickable=True, selected=True),
                Element(text="You can make liked videos public in Privacy", resource_id="com.zhiliaoapp.musically:id/nfa", bounds=(48, 998, 960, 1094)),
                Element(resource_id="com.zhiliaoapp.musically:id/f_g", bounds=(0, 1133, 358, 1610), clickable=True),
            ]
        return super().elements()


def test_tiktok_like_stick_retries_liked_tab_selection_and_verifies_fg_tile(tmp_path: Path) -> None:
    screen = _TwoTapLikedScreen()
    worker, events = _make_worker(tmp_path, screen)

    assert worker._check_like_stick() is True
    assert screen.liked_taps == 2
    assert screen.opened_tiles == 1
    gate = [e for e in events if e.get("t") == "gate" and e.get("name") == "like_stick_check"][-1]
    assert gate["ok"] is True and gate["stuck"] == 1


def test_tiktok_like_stick_returns_nav_miss_if_posts_tab_stays_selected(tmp_path: Path) -> None:
    screen = _TwoTapLikedScreen(sticky_posts=True)
    worker, events = _make_worker(tmp_path, screen)

    assert worker._check_like_stick() is False
    assert screen.liked_taps == 3
    assert screen.opened_tiles == 0
    gate = [e for e in events if e.get("t") == "gate" and e.get("name") == "like_stick_check"][-1]
    assert gate["ok"] is False and "nav_miss" in str(gate.get("reason") or "")
    assert not any(e.get("t") == "needs" and e.get("kind") == "action_blocked" for e in events)


def test_tiktok_like_stick_retries_swallowed_tile_tap_and_still_fails_closed_on_wrong_creator(tmp_path: Path) -> None:
    class _RetryTileScreen(_LikedGridScreen):
        def __init__(self, liked_creator: str) -> None:
            super().__init__(liked_creator=liked_creator, empty=False)
            self.tile_taps = 0

        def tap(self, el: Element) -> None:
            if el.says("Liked videos"):
                self.state = "liked_grid"
            elif self.state == "liked_grid" and el.resource_id.endswith(":id/cover"):
                self.tile_taps += 1
                # First tap swallowed (stays on Liked grid); second tap opens video.
                if self.tile_taps >= 2:
                    self.opened_tiles += 1
                    self.state = "liked_video"

    # Case 1: matching creator opens on retry -> PASS
    s1 = _RetryTileScreen("poofypossum")
    w1, ev1 = _make_worker(tmp_path, s1)
    assert w1._check_like_stick() is True
    assert s1.tile_taps == 2 and s1.opened_tiles == 1
    assert [e for e in ev1 if e.get("t") == "gate" and e.get("name") == "like_stick_check"][-1]["ok"] is True

    # Case 2: non-matching creator opens on retry -> STILL fails closed with action_blocked!
    s2 = _RetryTileScreen("unrelated_creator")
    w2, _ = _make_worker(tmp_path, s2)
    with pytest.raises(NonRecoverableStop) as exc:
        w2._check_like_stick()
    assert exc.value.kind == "action_blocked"

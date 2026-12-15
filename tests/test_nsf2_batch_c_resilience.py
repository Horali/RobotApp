"""Targeted unit tests for Batch C self-healing fixes (account_guard, RemoteDisconnected, IG search retry, TT stream tab)."""

from __future__ import annotations

import http.client
from pathlib import Path
from typing import Any

import pytest

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.human import SwipePlan
from robotapp.post import tiktok as tt_post
from robotapp.ui import Element, U2Screen
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.window import WindowGuard


class _SimClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, float(seconds))


def _guard() -> WindowGuard:
    return fake_warmup_guard()


def test_tiktok_handle_from_tree_ignores_foryou_following_and_caption_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """For You has a 'Following' tab + '@caption'; _handle_from_tree must retry Profile instead of returning caption."""

    class _FeedThenProfileScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.profile_taps = 0
            self.cur = [
                Element(text="Following", bounds=(300, 120, 500, 180), clickable=True),
                Element(text="For You", bounds=(520, 120, 740, 180), clickable=True),
                Element(
                    resource_id="com.zhiliaoapp.musically:id/desc",
                    text="@chiikawa.official #chiikawa #video",
                    bounds=(36, 1980, 840, 2100),
                ),
                Element(
                    resource_id="com.zhiliaoapp.musically:id/video_seek_bar",
                    bounds=(0, 2148, 1080, 2232),
                ),
                Element(text="Profile", bounds=(864, 2280, 1080, 2340), clickable=True),
            ]

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return list(self.cur)

        def tap(self, element: Element) -> None:
            super().tap(element)
            if element.says("Profile"):
                self.profile_taps += 1
                if self.profile_taps >= 2:
                    self.cur = [
                        Element(text="Followers", bounds=(400, 520, 620, 580)),
                        Element(
                            resource_id="com.zhiliaoapp.musically:id/ta5",
                            text="@vtubersclips70",
                            bounds=(300, 400, 700, 450),
                        ),
                    ]

    screen = _FeedThenProfileScreen()
    poster = tt_post.TikTokPoster.__new__(tt_post.TikTokPoster)
    poster.screen = screen
    poster._cached_elements = None
    monkeypatch.setattr(tt_post.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        tt_post,
        "wait_for",
        lambda scr, sig, timeout=10: scr.elements() if sig.matches(scr.elements()) else (_ for _ in ()).throw(tt_post.ScreenTimeout("x")),
    )

    assert poster._handle_from_tree() == "@vtubersclips70"
    assert screen.profile_taps == 2


def test_u2screen_rebinds_and_retries_on_remote_disconnected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Transient RemoteDisconnected on same serial rebinds u2 and retries read, tap, back, and swipe once."""
    monkeypatch.setattr("robotapp.ui.time.sleep", lambda s: None)
    monkeypatch.setattr("robotapp.ui.jitter", lambda lo, hi: None)

    class _FlakyDevice:
        def __init__(self) -> None:
            self.restarts = 0
            self.calls = {"dump": 0, "click": 0, "press": 0, "swipe": 0}

        def start_uiautomator(self) -> None:
            self.restarts += 1

        def dump_hierarchy(self) -> str:
            self.calls["dump"] += 1
            if self.calls["dump"] == 1:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")
            return '<hierarchy><node text="OK" bounds="[0,0][100,100]" enabled="true" clickable="true"/></hierarchy>'

        def click(self, x: int, y: int) -> None:
            self.calls["click"] += 1
            if self.calls["click"] == 1:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")

        def press(self, key: str) -> None:
            self.calls["press"] += 1
            if self.calls["press"] == 1:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")

        def swipe(self, x0: float, y0: float, x1: float, y1: float, dur: float) -> None:
            self.calls["swipe"] += 1
            if self.calls["swipe"] == 1:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")

    dev = _FlakyDevice()
    screen = U2Screen(dev, _guard(), serial="same-serial", input_driver=None, phone=None)

    els = screen._read_elements_once()
    assert len(els) == 1 and els[0].text == "OK"
    screen.tap_xy(50, 50)
    screen.press_back()
    screen.swipe_curve(SwipePlan(points=[(500, 1800), (500, 500)], duration_s=0.3, segment_steps=10))

    assert dev.restarts == 4
    assert dev.calls == {"dump": 2, "click": 2, "press": 2, "swipe": 2}


def test_u2screen_never_swallows_session_cutoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("robotapp.ui.time.sleep", lambda s: None)

    class _CutoffDevice:
        def start_uiautomator(self) -> None:
            raise AssertionError("must not rebind on SessionCutoff")

        def press(self, key: str) -> None:
            raise SessionCutoff("thermal_pause", "too hot")

    screen = U2Screen(_CutoffDevice(), _guard(), serial="same-serial", input_driver=None, phone=None)
    with pytest.raises(SessionCutoff, match="too hot"):
        screen.press_back()


def test_instagram_enter_search_retries_after_home_feed_miss(tmp_path: Path) -> None:
    clock = _SimClock()

    class _IgRetryScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.nav_taps = 0
            self.phase = "home"
            self.typed: list[str] = []

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.phase == "home":
                return [
                    Element(desc="Search and explore", bounds=(216, 2240, 432, 2340), clickable=True),
                    Element(text="Home feed post", bounds=(36, 400, 900, 600)),
                ]
            if self.phase == "explore":
                return [
                    Element(
                        resource_id="com.instagram.android:id/action_bar_search_edit_text",
                        text="Search",
                        bounds=(80, 120, 960, 220),
                        clickable=True,
                    ),
                ]
            return [
                Element(text="Accounts", bounds=(400, 260, 620, 320), clickable=True),
            ]

        def tap(self, element: Element) -> None:
            super().tap(element)
            if element.says("Search and explore"):
                self.nav_taps += 1
                if self.nav_taps >= 2:
                    self.phase = "explore"
            elif element.resource_id.endswith(":id/action_bar_search_edit_text"):
                self.phase = "results"

        def type_text(self, text: str, **kwargs: Any) -> None:
            self.typed.append(text)

    screen = _IgRetryScreen()
    phone = FakePhone(guard=_guard())
    spec = WarmupSpec(
        job_id="j_ig",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_ig",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    driver = WarmupSessionDriver(spec, phone, screen, lambda e: None, clock=clock.now, sleep=clock.sleep)
    worker = InstagramWarmup(driver)
    res = worker._enter_search_and_submit("hololive")
    assert res is not None
    assert screen.nav_taps == 2
    assert screen.typed == ["hololive"]


def test_tiktok_search_stream_retries_videos_tab_until_selected(tmp_path: Path) -> None:
    clock = _SimClock()

    class _TtVideosTabScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.videos_taps = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return [
                Element(text="Top", bounds=(40, 220, 200, 300), clickable=True, selected=(self.videos_taps < 2)),
                Element(text="Videos", bounds=(220, 220, 420, 300), clickable=True, selected=(self.videos_taps >= 2)),
            ]

        def tap(self, element: Element) -> None:
            super().tap(element)
            if element.says("Videos"):
                self.videos_taps += 1

    screen = _TtVideosTabScreen()
    phone = FakePhone(guard=_guard())
    spec = WarmupSpec(
        job_id="j_tt",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_tt",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 120},
        search_queries=["hololive"],
        test_mode=True,
        search_stream=True,
    )
    driver = WarmupSessionDriver(spec, phone, screen, lambda e: None, clock=clock.now, sleep=clock.sleep)
    worker = TikTokWarmup(driver)
    worker._enter_search_and_submit = lambda q: screen.elements()  # type: ignore[method-assign]
    worker._run_search_stream()
    assert screen.videos_taps == 2

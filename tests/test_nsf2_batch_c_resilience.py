"""Targeted unit tests for Batch C self-healing fixes (account_guard, RemoteDisconnected, IG search retry, TT stream tab)."""

from __future__ import annotations

import http.client
from pathlib import Path
from types import SimpleNamespace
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
    """Transient RemoteDisconnected rebinds u2: retries read once, never retries tap/back/swipe after dispatch."""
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
    with pytest.raises(http.client.RemoteDisconnected):
        screen.tap_xy(50, 50)
    with pytest.raises(http.client.RemoteDisconnected):
        screen.press_back()
    with pytest.raises(http.client.RemoteDisconnected):
        screen.swipe_curve(SwipePlan(points=[(500, 1800), (500, 500)], duration_s=0.3, segment_steps=10))

    assert dev.restarts == 4
    assert dev.calls == {"dump": 2, "click": 1, "press": 1, "swipe": 1}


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


def test_instagram_watch_creator_reels_only_follows_after_verified_stop_and_emits_skip() -> None:
    from robotapp.warmup.seed_steer import Nsf2VerifiedLoopState

    clock = _SimClock()
    events: list[dict[str, Any]] = []
    followed: list[str] = []

    class _IgReelsScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.idx = 0
            self.frames = [
                # Reel 0: missing caption -> triggers seed_skip
                [
                    Element(resource_id="com.instagram.android:id/clips_video_container", desc="Reel by hololiveproduction_en. Double tap to play or pause", bounds=(0, 0, 1080, 2200)),
                    Element(resource_id="com.instagram.android:id/clips_author_username", text="hololiveproduction_en", bounds=(40, 1800, 600, 1860)),
                    Element(resource_id="com.instagram.android:id/like_button", desc="Like", bounds=(920, 1400, 1040, 1520), clickable=True),
                ],
                # Reel 1: valid hololive reel (watch 1)
                [
                    Element(resource_id="com.instagram.android:id/clips_video_container", desc="Reel by hololiveproduction_en. Double tap to play or pause", bounds=(0, 0, 1080, 2200)),
                    Element(resource_id="com.instagram.android:id/clips_author_username", text="hololiveproduction_en", bounds=(40, 1800, 600, 1860)),
                    Element(resource_id="com.instagram.android:id/clips_caption_text", text="Hololive concert clip #hololive", bounds=(40, 1900, 820, 2040)),
                    Element(resource_id="com.instagram.android:id/like_button", desc="Like", bounds=(920, 1400, 1040, 1520), clickable=True),
                ],
                # Reel 2: valid hololive reel (watch 2)
                [
                    Element(resource_id="com.instagram.android:id/clips_video_container", desc="Reel by hololiveproduction_en. Double tap to play or pause", bounds=(0, 0, 1080, 2200)),
                    Element(resource_id="com.instagram.android:id/clips_author_username", text="hololiveproduction_en", bounds=(40, 1800, 600, 1860)),
                    Element(resource_id="com.instagram.android:id/clips_caption_text", text="VTuber festival clip #vtuber", bounds=(40, 1900, 820, 2040)),
                    Element(resource_id="com.instagram.android:id/like_button", desc="Like", bounds=(920, 1400, 1040, 1520), clickable=True),
                ],
            ]

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return list(self.frames[min(self.idx, len(self.frames) - 1)])

        def swipe_curve(self, plan: Any) -> None:
            super().swipe_curve(plan)
            self.idx = min(self.idx + 1, len(self.frames) - 1)

    screen = _IgReelsScreen()
    phone = FakePhone(guard=_guard())
    spec = WarmupSpec(
        job_id="j_ig_reels",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_ig_reels",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 300, "follows": 2, "likes": 0},
        test_mode=True,
    )
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=clock.now, sleep=clock.sleep)
    driver.nsf2_long_session = True
    # Pretend 1 raw watch succeeded but verified count only reaches target=2 on watch 2.
    verified_count = 0
    driver.nsf2_verified_count = lambda: verified_count
    driver.is_vtubers_test_brand = lambda: True  # type: ignore[method-assign]

    worker = InstagramWarmup(driver)
    worker._maybe_follow_seed_creator = lambda h: followed.append(h)  # type: ignore[method-assign]

    orig_watch = driver.watch_niche_item

    def _counting_watch(*args: Any, **kwargs: Any) -> tuple[float, bool]:
        nonlocal verified_count
        res = orig_watch(*args, **kwargs)
        # First real watch does not verify (e.g. blank start frame), second reaches verified target=1
        if screen.idx >= 2:
            verified_count = 1
        return res

    driver.watch_niche_item = _counting_watch  # type: ignore[method-assign]
    vstate = Nsf2VerifiedLoopState(driver, target=1, max_raw_attempts=3)

    watched = worker._watch_creator_reels(
        "hololiveproduction_en", count=1, deadline=clock.now() + 200.0, seed=True, verified_state=vstate,
    )
    assert watched == 2
    assert followed == ["hololiveproduction_en"]  # followed ONLY once, after verified target was reached
    assert any(e.get("t") == "seed_skip" and e.get("reason") == "missing_caption" for e in events)


def test_tiktok_scrolled_profile_verified_accepts_play_count_grid_and_rejects_search() -> None:
    clock = _SimClock()
    screen = FakeScreen()
    phone = FakePhone(guard=_guard())
    spec = WarmupSpec(
        job_id="j_tt_scroll",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_tt_scroll",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    driver = WarmupSessionDriver(spec, phone, screen, lambda e: None, clock=clock.now, sleep=clock.sleep)
    worker = TikTokWarmup(driver)

    page2_profile = [
        Element(resource_id="com.zhiliaoapp.musically:id/tv_play_count", text="11.8K", bounds=(12, 959, 358, 1007)),
        Element(resource_id="com.zhiliaoapp.musically:id/f_g", bounds=(0, 520, 358, 1010), clickable=True),
    ]
    search_screen = [
        Element(text="Top", bounds=(40, 220, 200, 300), clickable=True, selected=True),
        Element(resource_id="com.zhiliaoapp.musically:id/tv_play_count", text="11.8K", bounds=(12, 959, 358, 1007)),
        Element(resource_id="com.zhiliaoapp.musically:id/f_g", bounds=(0, 520, 358, 1010), clickable=True),
    ]
    assert worker._profile_still_verified("suisei_hosimati_hololive", page2_profile, scrolled=True) is True
    assert worker._profile_still_verified("suisei_hosimati_hololive", search_screen, scrolled=True) is False


def test_check_vpn_retries_once_on_transient_adb_probe_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from robotapp.adb import AdbPhone

    clock = _SimClock(start=100.0)
    calls = {"state": 0, "recover": 0}

    class _StubAdbPhone(AdbPhone):
        def __init__(self) -> None:
            self.serial = "adb-test"

    def _fake_vpn_state(phone: Any, user: int, *, deadline: float | None = None) -> dict[str, Any]:
        calls["state"] += 1
        if calls["state"] == 1:
            return {"up": False, "sfa_alive": None, "always_on_app": "", "lockdown": False, "detail": "timeout"}
        return {"up": True, "sfa_alive": True, "always_on_app": "io.nekohasekai.sfa", "lockdown": True, "detail": "ok"}

    monkeypatch.setattr("robotapp.vpn.vpn_state", _fake_vpn_state)
    phone = _StubAdbPhone()
    spec = WarmupSpec(
        job_id="j_vpn",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_vpn",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    driver = WarmupSessionDriver(
        spec,
        phone,
        FakeScreen(),
        lambda e: None,
        clock=clock.now,
        sleep=clock.sleep,
        ensure_vpn=lambda: (calls.__setitem__("recover", calls["recover"] + 1) or True),
    )
    driver._check_vpn()
    assert calls["state"] == 2
    assert calls["recover"] == 0


def test_instagram_vtubers_lookalike_miss_falls_back_to_next_creator(tmp_path: Path) -> None:
    clock = _SimClock()
    events: list[dict[str, Any]] = []
    searched: list[str] = []
    phone = FakePhone(guard=_guard())
    spec = WarmupSpec(
        job_id="j_ig_fallback",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_ig_fallback",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 300},
        test_mode=True,
    )
    driver = WarmupSessionDriver(spec, phone, FakeScreen(), events.append, clock=clock.now, sleep=clock.sleep)
    driver.nsf2_long_session = True
    driver.is_vtubers_test_brand = lambda: True  # type: ignore[method-assign]
    worker = InstagramWarmup(driver)
    assert worker._lookalike_rotation_enabled() is True

    def _fake_seed_creator(target: Any, *, seed_deadline_t: float) -> str | bool:
        searched.append(target.handle)
        worker._nsf2_search_used = True
        if len(searched) == 1:
            return False
        worker._phase_seeded_handles.append(target.handle)
        return target.handle

    worker._seed_creator = _fake_seed_creator  # type: ignore[method-assign]
    assert worker._run_seed_phase() is True
    assert len(searched) == 2
    assert worker._phase_seeded_handles == [searched[1]]


def test_sample_probe_feed_backs_out_of_instagram_comments_sheet(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timedelta
    import robotapp.warmup.nichebench as bench
    from robotapp.warmup.feed_enrich import EnrichedFeedResult
    from robotapp.warmup.niche_extract import extract_niche_signals

    clock = _SimClock()
    now_t = [datetime(2026, 12, 16, 3, 50, 0, tzinfo=bench.WIB)]

    def sim_sleep(seconds: float) -> None:
        clock.sleep(seconds)
        now_t[0] += timedelta(seconds=seconds)

    back_count = 0

    class _IgCommentsSheetScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.comments_open = False
            self.item_idx = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.comments_open:
                return [
                    Element(resource_id="com.instagram.android:id/row_comment_textview", text="nice clip!", bounds=(80, 900, 900, 980)),
                    Element(text="Reply", bounds=(80, 1000, 220, 1050), clickable=True),
                ]
            creator = "randomuser" if self.item_idx == 0 else "otheruser"
            return [
                Element(text="Reels", desc="Reels", bounds=(432, 2240, 648, 2340), clickable=True, selected=True),
                Element(resource_id="com.instagram.android:id/clips_video_container", desc=f"Reel by {creator}. Double tap to play or pause", bounds=(0, 0, 1080, 2200)),
                Element(resource_id="com.instagram.android:id/clips_author_username", text=creator, bounds=(40, 1800, 500, 1860)),
                Element(resource_id="com.instagram.android:id/clips_caption_text", text="street food vlog", bounds=(40, 1900, 820, 2000)),
            ]

        def swipe_curve(self, plan: Any) -> None:
            super().swipe_curve(plan)
            self.item_idx += 1
            # Simulate swipe landing with comments sheet open on item 1.
            self.comments_open = True

        def press_back(self) -> None:
            nonlocal back_count
            back_count += 1
            self.comments_open = False

    screen = _IgCommentsSheetScreen()
    phone = FakePhone(guard=_guard())
    spec = WarmupSpec(
        job_id="j_ig_feed_sheet",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_ig_feed_sheet",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    driver = WarmupSessionDriver(spec, phone, screen, lambda e: None, clock=clock.now, sleep=sim_sleep)
    worker = InstagramWarmup(driver)
    worker.poster._back_to_feed = lambda: None  # type: ignore[method-assign]
    result = bench.CaseResult("live_ig_sheet", "instagram", "seed")

    def _fake_enrich(*a: Any, **kw: Any) -> EnrichedFeedResult:
        # Simulate caption expand opening the IG comments sheet on item 0.
        if screen.item_idx == 0:
            screen.comments_open = True
        creator = "randomuser" if screen.item_idx == 0 else "otheruser"
        return EnrichedFeedResult(
            elements=screen.elements(),
            creator=creator,
            caption="street food vlog",
            signals=extract_niche_signals("instagram", [], creator=creator, caption="street food vlog"),
            reason="",
            source="caption_expand",
            caption_expanded=(screen.item_idx == 0),
        )

    monkeypatch.setattr("robotapp.warmup.nichebench.enrich_feed_niche", _fake_enrich)
    bench.sample_probe_feed(
        worker, result, 2, deadline=now_t[0] + timedelta(seconds=30), now=lambda: now_t[0], watch_niche=False,
    )
    assert back_count == 2  # once after caption_expand opened comments, once before organic check on item 1
    assert screen.comments_open is False
    assert result.feed_total == 2
    assert [it["creator"] for it in result.checkpoints["feed_items"]] == ["randomuser", "otheruser"]


def test_warmup_driver_dismisses_foreign_youtube_pip_only_when_target_foreground() -> None:
    clock = _SimClock(start=100.0)
    events: list[dict[str, Any]] = []
    stopped: list[tuple[str, int]] = []

    class _StopPhone(FakePhone):
        def force_stop(self, package: str, user: int = 0) -> str:
            stopped.append((package, user))
            return ""

    phone = _StopPhone(guard=_guard())
    screen = FakeScreen()
    spec = WarmupSpec(
        job_id="j_pip",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_pip",
        platform="instagram",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=clock.now, sleep=clock.sleep)
    driver.app_package = "com.instagram.android"

    # Case 1: Only YouTube nodes (Instagram not in foreground yet) -> do NOT force-stop.
    yt_only = [
        Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Play video", bounds=(798, 1860, 942, 2004)),
    ]
    assert driver._dismiss_foreign_pip(yt_only) is False
    assert stopped == []

    # Case 2: Both Instagram foreground nodes and YouTube PiP overlay -> force-stop YouTube in user 11.
    mixed = [
        Element(resource_id="com.instagram.android:id/clips_video_container", desc="Reel by ayunda_risu", bounds=(0, 0, 1080, 2200)),
        Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Play video", bounds=(798, 1860, 942, 2004)),
    ]
    assert driver._dismiss_foreign_pip(mixed) is True
    assert stopped == [("com.google.android.youtube", 11)]
    assert any(e.get("t") == "info" and e.get("name") == "foreign pip dismissed" for e in events)


def test_check_vpn_on_adb_phone_gives_fresh_resume_budget_after_slow_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime
    from robotapp.adb import AdbPhone
    from robotapp.window import WIB

    clock = _SimClock(start=100.0)
    seen_fg_timeouts: list[float] = []

    class _SlowAdbPhone(AdbPhone):
        def __init__(self) -> None:
            self.serial = "adb-wifi"

    def _down_vpn_state(phone: Any, user: int, *, deadline: float | None = None) -> dict[str, Any]:
        return {"up": False, "sfa_alive": None, "always_on_app": "", "lockdown": False, "detail": "timeout"}

    def _slow_ensure_vpn() -> bool:
        # Simulate slow WiFi ADB recover_vpn taking 11s (> initial 10s deadline) and succeeding.
        clock.sleep(11.0)
        return True

    def _fake_recovery_fg(phone: Any, timeout: float) -> tuple[str, int]:
        seen_fg_timeouts.append(timeout)
        return ("com.zhiliaoapp.musically", 11)

    monkeypatch.setattr("robotapp.vpn.vpn_state", _down_vpn_state)
    monkeypatch.setattr("robotapp.vpn.recovery_foreground", _fake_recovery_fg)

    spec = WarmupSpec(
        job_id="j_vpn_slow",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_vpn_slow",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    driver = WarmupSessionDriver(
        spec,
        _SlowAdbPhone(),
        FakeScreen(),
        lambda e: None,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
        ensure_vpn=_slow_ensure_vpn,
    )
    driver.app_package = "com.zhiliaoapp.musically"
    driver._check_vpn()
    assert seen_fg_timeouts == [2.5]


def test_c_c10_1_vpn_and_pip_recovery_re_raises_fatal_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime
    from robotapp.adb import AdbLinkLostError, AdbPhone
    from robotapp.errors import NonRecoverableStop
    from robotapp.window import LockHeld, OutsideWindow, WIB

    class _StubAdbPhone(AdbPhone):
        def __init__(self, *, fail_shell: bool = True) -> None:
            self.serial = "adb-wifi"
            self._fail_shell = fail_shell

        def shell(self, cmd: str, timeout: int = 60) -> str:
            if self._fail_shell:
                raise OutsideWindow("blackout during statusbar collapse")
            if "dumpsys notification" in cmd:
                return "Notification Manager\n"
            return ""

        def force_stop(self, package: str, user: int = 0) -> str:
            raise LockHeld("lock lost")

    spec = WarmupSpec(
        job_id="j_fatal",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_fatal",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 120},
        test_mode=True,
    )
    clock = _SimClock(start=100.0)
    driver = WarmupSessionDriver(
        spec, _StubAdbPhone(), FakeScreen(), lambda e: None,
        clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
        ensure_vpn=lambda: True,
    )
    driver.app_package = "com.zhiliaoapp.musically"

    # 1. _check_vpn must re-raise OutsideWindow / AdbLinkLostError / NonRecoverableStop from vpn_state
    for exc in (
        OutsideWindow("05:30 blackout"),
        AdbLinkLostError(["adb"], 1, "offline", dead_s=121.0),
        NonRecoverableStop("captcha", scope="brand", kind="captcha"),
    ):
        monkeypatch.setattr("robotapp.vpn.vpn_state", lambda *a, _e=exc, **kw: (_ for _ in ()).throw(_e))
        with pytest.raises(type(exc)):
            driver._check_vpn()

    # 2. _resume_app_after_vpn must re-raise OutsideWindow from statusbar collapse / start_recovery_app
    monkeypatch.setattr("robotapp.vpn.recovery_foreground", lambda phone, timeout: ("io.nekohasekai.sfa", 11))
    with pytest.raises(OutsideWindow):
        driver._resume_app_after_vpn(clock.now() + 5.0)

    # 3. _dismiss_foreign_pip must re-raise fatal stops (OutsideWindow from shell, LockHeld from force_stop)
    #    on secondary user, skip force_stop during active upload, and no-op on User 0 (C-C3-2).
    mixed = [
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text="clip", bounds=(0, 0, 100, 100)),
        Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Play video", bounds=(700, 1600, 900, 1900)),
    ]
    with pytest.raises(OutsideWindow):
        driver._dismiss_foreign_pip(mixed)

    driver_lock = WarmupSessionDriver(
        spec, _StubAdbPhone(fail_shell=False), FakeScreen(), lambda e: None,
        clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
    )
    driver_lock.app_package = "com.zhiliaoapp.musically"
    with pytest.raises(LockHeld):
        driver_lock._dismiss_foreign_pip(mixed)

    stopped_upload: list[str] = []

    class _UploadingAdbPhone(AdbPhone):
        def __init__(self) -> None:
            self.serial = "adb-wifi"

        def shell(self, cmd: str, timeout: int = 60) -> str:
            return (
                "NotificationRecord(0x1: pkg=com.google.android.youtube user=UserHandle{11} "
                "android.title=String (Uploading video...) android.progress=45 android.progressMax=100)"
            )

        def force_stop(self, package: str, user: int = 0) -> str:
            stopped_upload.append(package)
            return ""

    driver_up = WarmupSessionDriver(
        spec, _UploadingAdbPhone(), FakeScreen(), lambda e: None,
        clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
    )
    driver_up.app_package = "com.zhiliaoapp.musically"
    assert driver_up._dismiss_foreign_pip(mixed) is False
    assert stopped_upload == []

    spec_u0 = WarmupSpec(
        job_id="j_u0", brand="g2g", brand_id="f3a1aa5a", user=0, proxy_id="", profile_id="p_u0",
        platform="tiktok", day_index=1, targets={"watch_time_s": 120}, test_mode=True,
    )
    driver_u0 = WarmupSessionDriver(spec_u0, _StubAdbPhone(), FakeScreen(), lambda e: None, clock=clock.now, sleep=clock.sleep)
    driver_u0.app_package = "com.zhiliaoapp.musically"
    assert driver_u0._dismiss_foreign_pip(mixed) is False


def test_h_c10_2_resume_app_after_vpn_clamps_to_must_finish_by_and_never_overshoots(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timedelta
    from robotapp.adb import AdbPhone
    from robotapp.window import WIB

    clock = _SimClock(start=100.0)
    wall = [datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB)]
    start_calls: list[float] = []

    class _StubAdbPhone(AdbPhone):
        def __init__(self) -> None:
            self.serial = "adb-wifi"

        def shell(self, cmd: str, timeout: int = 60) -> str:
            # Simulate statusbar collapse consuming all remaining deadline
            clock.sleep(3.0)
            wall[0] += timedelta(seconds=3.0)
            return ""

    monkeypatch.setattr("robotapp.vpn.recovery_foreground", lambda phone, timeout: ("io.nekohasekai.sfa", 11))
    monkeypatch.setattr("robotapp.vpn.start_recovery_app", lambda phone, pkg, user, timeout: start_calls.append(timeout))

    spec = WarmupSpec(
        job_id="j_h2",
        brand="vtubers",
        brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11,
        proxy_id="",
        profile_id="p_h2",
        platform="tiktok",
        day_index=1,
        targets={"watch_time_s": 120},
        must_finish_by=wall[0] + timedelta(seconds=2.0),
        test_mode=True,
    )
    driver = WarmupSessionDriver(
        spec, _StubAdbPhone(), FakeScreen(), lambda e: None,
        clock=clock.now, sleep=clock.sleep, wall_clock=lambda: wall[0],
        ensure_vpn=lambda: True,
    )
    driver.app_package = "com.zhiliaoapp.musically"

    # When statusbar collapse burns past deadline, start_recovery_app must NOT be called (no max(0.2, ...) overshoot)
    assert driver._resume_app_after_vpn(clock.now() + 2.0) is False
    assert start_calls == []

    # When must_finish_by already expired during ensure_vpn, _check_vpn raises window_cutoff without resuming
    monkeypatch.setattr("robotapp.vpn.vpn_state", lambda *a, **kw: {"up": False, "sfa_alive": True, "always_on_app": "io.nekohasekai.sfa", "lockdown": True})
    with pytest.raises(SessionCutoff) as exc_info:
        driver._check_vpn()
    assert exc_info.value.reason_code == "window_cutoff"


def test_h_c10_1_max_watch_s_85_preserves_full_and_can_write_on_long_short_clips() -> None:
    import random
    from datetime import datetime
    from robotapp.window import WIB

    for platform, clip_label in (
        ("tiktok", "0:05 / 2:30"),      # 150 s (> 121.4 s)
        ("tiktok", "0:05 / 1:55"),      # 115 s (107-121 s TT zone)
        ("youtube", "0 minutes 2 seconds of 1 minute 58 seconds"),  # 118 s (114-121 s YT zone)
        ("instagram", "0:02 / 2:20"),   # 140 s (> 121.4 s)
    ):
        clock = _SimClock(start=50.0)
        spec = WarmupSpec(
            job_id=f"j_{platform}",
            brand="vtubers",
            brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
            user=11,
            proxy_id="",
            profile_id=f"p_{platform}",
            platform=platform,
            day_index=2,
            targets={"watch_time_s": 600, "likes": 5, "follows": 2},
            test_mode=False,
        )
        driver = WarmupSessionDriver(
            spec, FakePhone(guard=_guard()), FakeScreen(), lambda e: None,
            clock=clock.now, sleep=clock.sleep,
            wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
            rng=random.Random(7),
        )
        els = [Element(desc=clip_label, bounds=(0, 1979, 1080, 2123))]
        spent, full = driver.watch_niche_item(els, limit_s=300.0, keep_open=True)
        assert spent <= 85.5
        assert full is True, f"{platform} {clip_label} spent={spent} pct={driver.effective_item_pct()}"
        assert driver.can_write("like") is True, f"{platform} {clip_label} refused={driver.writes_refused}"
        driver.end_item()
        assert "max_watch_s" not in driver.items_log[-1]

    # Truncated session limit_s (e.g. 20s left on a 150s clip) must STILL fail full & can_write!
    clock = _SimClock(start=50.0)
    spec = WarmupSpec(
        job_id="j_trunc", brand="vtubers", brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11, proxy_id="", profile_id="p_trunc", platform="tiktok", day_index=2,
        targets={"watch_time_s": 600, "likes": 5}, test_mode=False,
    )
    driver = WarmupSessionDriver(
        spec, FakePhone(guard=_guard()), FakeScreen(), lambda e: None,
        clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
        rng=random.Random(7),
    )
    spent, full = driver.watch_niche_item([Element(desc="0:05 / 2:30", bounds=(0, 1979, 1080, 2123))], limit_s=20.0, keep_open=True)
    assert spent <= 20.5
    assert full is False
    assert driver.can_write("like") is False


def test_h_c3_2_ig_comments_sheet_ignores_caption_reply_and_h_n2_refresh_stops_on_app_exit() -> None:
    import robotapp.warmup.nichebench as bench
    from robotapp.adb import AdbPhone
    from robotapp.warmup.first_post import refresh_feed_tab

    # H-C3-2: a Reel caption containing "Reply" must NOT be mistaken for an open comments sheet.
    reel_with_reply_caption = [
        Element(resource_id="com.instagram.android:id/clips_caption_text", text="Reply to @fan about hololive", bounds=(40, 1900, 820, 2000)),
        Element(text="Reply", resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1900, 200, 1960), clickable=True),
    ]
    assert bench._is_ig_comments_sheet(reel_with_reply_caption) is False

    real_sheet = [
        Element(text="Comments", bounds=(400, 400, 680, 480)),
        Element(text="Reply", bounds=(80, 1000, 220, 1050), clickable=True),
    ]
    assert bench._is_ig_comments_sheet(real_sheet) is True

    # H-N2: refresh_feed_tab must stop pressing Back if fore_app() left the target app.
    class _ExitedPhone(AdbPhone):
        def __init__(self) -> None:
            self.serial = "adb-wifi"
            self._link_lost_since = None
            self.in_app = True

        def fore_app(self) -> tuple[str, int]:
            return ("com.instagram.android" if self.in_app else "com.transsion.XOSLauncher", 11)

        def focused_window(self) -> str:
            return "com.instagram.android/com.instagram.mainactivity.InstagramMainActivity" if self.in_app else "com.transsion.XOSLauncher/.Launcher"

        def battery(self) -> Any:
            return SimpleNamespace(level=80, temperature_c=35.0)

    class _BackExitScreen:
        def __init__(self, phone: _ExitedPhone) -> None:
            self.phone = phone
            self.backs = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self) -> list[Element]:
            return [Element(resource_id="com.instagram.android:id/search_box", text="Search", bounds=(40, 100, 900, 200))]

        def press_back(self) -> None:
            self.backs += 1
            self.phone.in_app = False

    from datetime import datetime
    from robotapp.window import WIB

    phone = _ExitedPhone()
    screen = _BackExitScreen(phone)
    clock = _SimClock()
    spec = WarmupSpec(
        job_id="j_hn2", brand="vtubers", brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
        user=11, proxy_id="", profile_id="p_hn2", platform="instagram", day_index=1,
        targets={"watch_time_s": 120}, test_mode=True,
    )
    driver = WarmupSessionDriver(
        spec, phone, screen, lambda e: None,
        clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 16, 1, 0, 0, tzinfo=WIB),
    )
    worker = SimpleNamespace(
        driver=driver, screen=screen, spec=spec, package="com.instagram.android",
        poster=SimpleNamespace(_back_to_feed=lambda: None),
    )
    assert refresh_feed_tab(worker, wait_s=0.1) is False
    assert screen.backs == 1


def test_c_c3_1_run_live_finally_skips_force_stop_during_blackout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext
    from datetime import datetime
    import robotapp.warmup.nichebench as bench
    from robotapp.window import OutsideWindow

    cur_t = [datetime(2026, 12, 16, 5, 29, 55, tzinfo=bench.WIB)]
    force_stops: list[str] = []

    class _BlackoutWorker:
        package = "com.zhiliaoapp.musically"

        def __init__(self, driver: Any) -> None:
            self.driver = driver
            self.spec = driver.spec
            self.screen = driver.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None, _handle=lambda **_kw: bench.HANDLES["tiktok"])

        def _run_seed_phase(self) -> bool:
            cur_t[0] = datetime(2026, 12, 16, 5, 30, 5, tzinfo=bench.WIB)
            raise OutsideWindow("05:30 blackout reached")

    fake_screen = SimpleNamespace(
        size=lambda: (1080, 2460),
        elements=lambda **_kw: [],
        detach=lambda: None,
    )
    monkeypatch.setattr(bench, "frozen_checksum", lambda: "chk")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_k: True, release=lambda: True))
    monkeypatch.setattr(bench, "check_main_status_idle", lambda: None)
    monkeypatch.setattr(bench, "default_ledger_path", lambda _root: tmp_path / "ledger.json")
    monkeypatch.setattr(bench, "can_live_search", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        bench,
        "open_pinned_probe_phone",
        lambda *_a, **_k: SimpleNamespace(
            serial="usb-test",
            transport_kind="usb",
            expected_model=bench.MODEL,
            guard=SimpleNamespace(check=lambda *_a: None, cleanup=nullcontext),
            battery=lambda: SimpleNamespace(temperature_c=38.0, level=80),
            shell=lambda cmd, **_k: (
                "11"
                if "get-current-user" in cmd
                else (
                    "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
                    if "/proc/meminfo" in cmd
                    else ("1.85 1.42 1.18 2/1120 14820\n" if "/proc/loadavg" in cmd else "60000")
                )
            ),
            switch_user=lambda _u: None,
            stop_user=lambda _u: None,
            force_stop=lambda pkg, user=0: force_stops.append(f"{pkg}:{user}"),
        ),
    )
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_k: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_k: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _s: True)
    monkeypatch.setattr(bench.U2Screen, "connect", staticmethod(lambda *_a, **_k: fake_screen))
    monkeypatch.setattr(bench, "verify_u2_binding", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "verify_probe_account", lambda *_a, **_k: bench.HANDLES["tiktok"])
    monkeypatch.setattr(bench, "cleanup_probe", lambda *_a, **_k: None)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_a, **_k: None)
    monkeypatch.setitem(bench.RUNNERS, "tiktok", _BlackoutWorker)
    monkeypatch.setattr(bench, "WatchEvidence", lambda *_a, **_k: SimpleNamespace(
        score=lambda _res: None, metric_events=[], playback_evidence=[], nsf2_metrics={"searches": 0, "niche_watches": 0}, stream_verified=set(),
    ))

    bench.run_live(
        "tiktok", minutes=6.0, sample_feed=3, label="tt_blackout", out_dir=tmp_path / "out",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True, now=lambda: cur_t[0], sleep=lambda _s: None,
    )
    assert force_stops == []






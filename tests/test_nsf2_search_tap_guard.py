"""Tests for search-results tap guard across TikTok and Instagram."""

from __future__ import annotations

from robotapp.ui import Element
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.replay_screen import (
    ReplayPhone,
    ReplayWarmupDriver,
    SimClock,
    XmlReplayScreen,
    build_vtubers_spec,
)
from robotapp.warmup.seed_steer import SeedTarget
from robotapp.warmup.tiktok import TikTokWarmup

TT_HOLOLIVE = "hololive_official"
TT_SUISEI = "suisei_hosimati_hololive"
IG_OLLIE = "kureijiollie"
IG_ROBOCO = "robocosan_hololive"


class _TikTokTapGuardScreen(XmlReplayScreen):
    """TikTok replay screen that drops row taps for specific handles a configured number of times."""

    def __init__(
        self,
        clock: SimClock,
        *,
        handles: list[str],
        drop_counts: dict[str, int] | None = None,
        wrong_handle_for: dict[str, str] | None = None,
    ) -> None:
        super().__init__("tiktok", clock=clock, expected_seed_handles=list(handles))
        self._size = (1080, 2460)
        self.screen_state = "users_results"
        self.handles = handles
        self.drop_counts = dict(drop_counts or {})
        self.wrong_handle_for = dict(wrong_handle_for or {})
        self.row_taps: list[str] = []

    def _elements_for_tiktok(self) -> list[Element]:
        if self.screen_state == "users_results":
            els = [Element(text="Users", bounds=(444, 264, 625, 384), clickable=True, selected=True)]
            for idx, handle in enumerate(self.handles):
                y = 480 + idx * 200
                els.append(
                    Element(
                        resource_id="com.zhiliaoapp.musically:id/tv_username",
                        text=handle,
                        bounds=(220, y, 680, y + 60),
                        clickable=True,
                    )
                )
            return els
        if self.screen_state == "creator_profile":
            return [
                Element(text="Creator", bounds=(36, 292, 688, 376)),
                Element(
                    resource_id="com.zhiliaoapp.musically:id/ta5",
                    text=f"@{self.current_profile_handle}",
                    bounds=(36, 382, 493, 427),
                ),
                Element(text="Videos", bounds=(48, 933, 244, 1053), clickable=True, selected=True),
            ]
        return super()._elements_for_tiktok()

    def tap_xy(self, x: int, y: int) -> None:
        self.metrics.taps.append(f"xy:{x},{y}")
        if self.screen_state == "users_results":
            for e in self._elements_for_tiktok():
                if e.resource_id.endswith(":id/tv_username") and e.bounds[1] - 50 <= y <= e.bounds[3] + 50:
                    handle = e.text
                    self.row_taps.append(handle)
                    left = self.drop_counts.get(handle, 0)
                    if left > 0:
                        self.drop_counts[handle] = left - 1
                        return
                    actual = self.wrong_handle_for.get(handle, handle)
                    self._open_creator_profile(actual)
                    return
        super().tap_xy(x, y)


class _InstagramTapGuardScreen(XmlReplayScreen):
    """Instagram replay screen that drops row taps on Accounts results a configured number of times."""

    def __init__(
        self,
        clock: SimClock,
        *,
        handles: list[str],
        drop_counts: dict[str, int] | None = None,
        wrong_handle_for: dict[str, str] | None = None,
    ) -> None:
        super().__init__("instagram", clock=clock, expected_seed_handles=list(handles), own_handle="horalixscripts8")
        self._size = (1080, 2460)
        self.screen_state = "results_accounts"
        self.handles = handles
        self.drop_counts = dict(drop_counts or {})
        self.wrong_handle_for = dict(wrong_handle_for or {})
        self.row_taps: list[str] = []

    def _elements_for_instagram(self) -> list[Element]:
        if self.screen_state == "results_accounts":
            els = [
                Element(text="For you", bounds=(40, 270, 220, 360), clickable=True, selected=False),
                Element(text="Accounts", bounds=(240, 270, 460, 360), clickable=True, selected=True),
            ]
            for idx, handle in enumerate(self.handles):
                y = 480 + idx * 200
                els.append(
                    Element(
                        resource_id="com.instagram.android:id/row_search_user_username",
                        text=handle,
                        bounds=(220, y, 680, y + 60),
                        clickable=True,
                    )
                )
            return els
        if self.screen_state == "creator_profile":
            handle = self.current_profile_handle
            return [
                Element(
                    resource_id="com.instagram.android:id/action_bar_title",
                    text=handle,
                    bounds=(192, 108, 700, 276),
                ),
                Element(
                    resource_id="com.instagram.android:id/profile_tab_icon_view",
                    desc="Reels",
                    bounds=(270, 1421, 540, 1565),
                    clickable=True,
                    selected=True,
                ),
                Element(
                    resource_id="com.instagram.android:id/image_button",
                    desc=f"Reel by {handle}. Hololive clip 1",
                    bounds=(0, 1566, 358, 2041),
                    clickable=True,
                ),
            ]
        if self.screen_state == "seed_watch":
            handle = self.current_profile_handle
            return [
                Element(
                    resource_id="com.instagram.android:id/clips_media_component",
                    desc=f"Reel by {handle}. Double tap to play or pause.",
                    bounds=(0, 108, 1080, 2196),
                ),
                Element(
                    resource_id="com.instagram.android:id/clips_author_username",
                    text=handle,
                    bounds=(180, 1900, 550, 1955),
                    clickable=True,
                ),
                Element(
                    resource_id="com.instagram.android:id/clips_caption_text",
                    text=f"Hololive clip {self.profile_video_idx}",
                    bounds=(48, 2000, 900, 2125),
                ),
                Element(
                    resource_id="com.instagram.android:id/like_button",
                    desc="Like",
                    bounds=(960, 1300, 1050, 1420),
                    clickable=True,
                ),
            ]
        return super()._elements_for_instagram()

    def tap(self, element: Element) -> None:
        if self.screen_state == "results_accounts" and element.resource_id.endswith(":id/row_search_user_username"):
            handle = element.text
            self.row_taps.append(handle)
            left = self.drop_counts.get(handle, 0)
            if left > 0:
                self.drop_counts[handle] = left - 1
                return
            actual = self.wrong_handle_for.get(handle, handle)
            self._open_creator_profile(actual)
            return
        super().tap(element)


def _tt_worker(screen: _TikTokTapGuardScreen, clock: SimClock) -> tuple[TikTokWarmup, ReplayWarmupDriver]:
    phone = ReplayPhone("tiktok", clock)
    phone.screen_ref = screen
    spec = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=600)
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    return TikTokWarmup(driver), driver


def _ig_worker(
    screen: _InstagramTapGuardScreen, clock: SimClock, *, test_mode: bool = True,
) -> tuple[InstagramWarmup, ReplayWarmupDriver]:
    phone = ReplayPhone("instagram", clock)
    phone.screen_ref = screen
    spec = build_vtubers_spec("instagram", queries=["hololive"], watch_time_s=600, test_mode=test_mode)
    spec.account_handle = "horalixscripts8"
    spec.own_handles = {"horalixscripts8"}
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    return InstagramWarmup(driver), driver


def test_tiktok_search_tap_stays_on_users_retries_once_and_opens_profile() -> None:
    clock = SimClock()
    screen = _TikTokTapGuardScreen(clock, handles=[TT_HOLOLIVE], drop_counts={TT_HOLOLIVE: 1})
    worker, driver = _tt_worker(screen, clock)

    opened = worker._open_seed_profile([TT_HOLOLIVE], deadline=clock.now() + 60.0)

    assert opened == TT_HOLOLIVE
    assert screen.row_taps == [TT_HOLOLIVE, TT_HOLOLIVE]
    profile_events = [e for e in driver.events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1
    assert profile_events[0]["ok"] is True
    assert profile_events[0]["wrong_profile"] is False


def test_tiktok_search_tap_stays_on_users_twice_skips_without_wrong_profile() -> None:
    clock1 = SimClock()
    screen1 = _TikTokTapGuardScreen(clock1, handles=[TT_SUISEI], drop_counts={TT_SUISEI: 2})
    worker1, driver1 = _tt_worker(screen1, clock1)

    assert worker1._open_seed_profile([TT_SUISEI], deadline=clock1.now() + 60.0) == ""
    assert screen1.row_taps == [TT_SUISEI, TT_SUISEI]
    assert not any(e.get("t") == "seed_profile" for e in driver1.events)

    clock2 = SimClock()
    screen2 = _TikTokTapGuardScreen(
        clock2,
        handles=[TT_SUISEI, TT_HOLOLIVE],
        drop_counts={TT_SUISEI: 2, TT_HOLOLIVE: 0},
    )
    worker2, driver2 = _tt_worker(screen2, clock2)

    assert worker2._open_seed_profile([TT_SUISEI, TT_HOLOLIVE], deadline=clock2.now() + 60.0) == TT_HOLOLIVE
    assert screen2.row_taps == [TT_SUISEI, TT_SUISEI, TT_HOLOLIVE]
    profile_events = [e for e in driver2.events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1
    assert profile_events[0]["expected"] == TT_HOLOLIVE
    assert profile_events[0]["ok"] is True
    assert profile_events[0]["wrong_profile"] is False


def test_tiktok_wrong_profile_opened_still_emits_wrong_profile() -> None:
    clock = SimClock()
    screen = _TikTokTapGuardScreen(
        clock,
        handles=[TT_HOLOLIVE],
        wrong_handle_for={TT_HOLOLIVE: "impostor_vtuber"},
    )
    worker, driver = _tt_worker(screen, clock)

    opened = worker._open_seed_profile([TT_HOLOLIVE], deadline=clock.now() + 60.0)

    assert opened == ""
    profile_events = [e for e in driver.events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1
    assert profile_events[0]["ok"] is False
    assert profile_events[0]["wrong_profile"] is True
    assert profile_events[0]["actual"] == "@impostor_vtuber"


def test_instagram_search_tap_stays_on_accounts_retries_once_and_opens_profile() -> None:
    clock = SimClock()
    screen = _InstagramTapGuardScreen(clock, handles=[IG_OLLIE], drop_counts={IG_OLLIE: 1})
    worker, driver = _ig_worker(screen, clock)
    target = SeedTarget("hololive", IG_OLLIE)

    res = worker._seed_account_results(target, "hololive", screen.elements(), seed_deadline_t=clock.now() + 120.0)

    assert res == IG_OLLIE
    assert screen.row_taps == [IG_OLLIE, IG_OLLIE]
    profile_events = [e for e in driver.events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1
    assert profile_events[0]["expected"] == IG_OLLIE
    assert profile_events[0]["ok"] is True
    assert profile_events[0]["wrong_profile"] is False


def test_instagram_search_tap_stays_on_accounts_twice_skips_without_wrong_profile() -> None:
    clock1 = SimClock()
    screen1 = _InstagramTapGuardScreen(clock1, handles=[IG_OLLIE], drop_counts={IG_OLLIE: 2})
    worker1, driver1 = _ig_worker(screen1, clock1)

    res1 = worker1._seed_account_results(
        SeedTarget("hololive", IG_OLLIE), "hololive", screen1.elements(), seed_deadline_t=clock1.now() + 120.0,
    )
    assert res1 is False
    assert screen1.row_taps == [IG_OLLIE, IG_OLLIE]
    assert not any(e.get("t") == "seed_profile" for e in driver1.events)

    clock2 = SimClock()
    screen2 = _InstagramTapGuardScreen(
        clock2,
        handles=[IG_OLLIE, IG_ROBOCO],
        drop_counts={IG_OLLIE: 2, IG_ROBOCO: 0},
    )
    worker2, driver2 = _ig_worker(screen2, clock2)

    res2 = worker2._seed_account_results(
        SeedTarget("hololive", IG_OLLIE), "hololive", screen2.elements(), seed_deadline_t=clock2.now() + 120.0,
    )
    assert res2 == IG_ROBOCO
    assert screen2.row_taps == [IG_OLLIE, IG_OLLIE, IG_ROBOCO]
    profile_events = [e for e in driver2.events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1
    assert profile_events[0]["expected"] == IG_ROBOCO
    assert profile_events[0]["ok"] is True
    assert profile_events[0]["wrong_profile"] is False


def test_instagram_wrong_profile_opened_still_emits_wrong_profile() -> None:
    clock = SimClock()
    screen = _InstagramTapGuardScreen(
        clock,
        handles=[IG_OLLIE],
        wrong_handle_for={IG_OLLIE: "impostor_vtuber"},
    )
    worker, driver = _ig_worker(screen, clock)

    res = worker._seed_account_results(
        SeedTarget("hololive", IG_OLLIE), "hololive", screen.elements(), seed_deadline_t=clock.now() + 120.0,
    )

    assert res is False
    profile_events = [e for e in driver.events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1
    assert profile_events[0]["ok"] is False
    assert profile_events[0]["wrong_profile"] is True
    assert profile_events[0]["actual"] == "impostor_vtuber"

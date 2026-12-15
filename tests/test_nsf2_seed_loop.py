"""Offline NSF2 tests for verified-credit seed loop continuation and multi-creator grids."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.replay_screen import SimClock
from robotapp.warmup.seed_steer import NSF2_MAX_ZERO_YIELD_ATTEMPTS
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB

from test_nsf2_instagram import (
    ROBOCO,
    _LongSessionIgScreen,
    _make_driver as _make_ig_driver,
    _reel_frame,
)

MOONA = "moonahoshinova"
KOBO = "kobokanaeru"
from test_nsf2_tiktok import (
    _TikTokLongSessionScreen,
    _make_tt_driver,
)
from test_nsf2_verified_continuation import (
    _BASE_WALL,
    _build_session,
    _full_seed_watches,
    _ledger_entries,
)
from test_nsf2_youtube import (
    _YouTubeLongSessionScreen,
    _make_clip,
    _make_driver as _make_yt_driver,
)


def _attach_prior_and_rejected_counter(
    driver: Any,
    events: list[dict[str, Any]],
    *,
    prior: int = 0,
    rejected: int = 0,
) -> list[int]:
    calls: list[int] = []

    def verified_count() -> int:
        full = len(_full_seed_watches(events))
        credits = prior + max(0, full - rejected)
        calls.append(credits)
        return credits

    driver.nsf2_verified_count = verified_count
    return calls


# ---------------------------------------------------------------------------
# 1. Prior verified credits accounted for across IG, TT, YT
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_prior_credits_stop_at_exact_remaining_needed(app: str, tmp_path: Path) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    calls = _attach_prior_and_rejected_counter(built.driver, built.events, prior=4, rejected=0)

    seeded = built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    assert seeded is True
    assert len(full) == 6, f"{app}: prior=4 needs 6 new watches to reach 10, got {len(full)}"
    assert built.driver.nsf2_verified_count() == 10
    assert calls
    assert built.driver.searches == 1
    assert len(_ledger_entries(built.driver)) == 1
    assert built.driver.writes == 0


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_prior_credits_with_two_rejections_continues_to_ten(app: str, tmp_path: Path) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    calls = _attach_prior_and_rejected_counter(built.driver, built.events, prior=4, rejected=2)

    seeded = built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    assert seeded is True
    assert len(full) == 8, f"{app}: prior=4 + 2 rejected needs 8 new raw watches to reach 10, got {len(full)}"
    assert built.driver.nsf2_verified_count() == 10
    assert calls
    assert built.driver.searches == 1
    assert len(_ledger_entries(built.driver)) == 1
    assert built.driver.writes == 0


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_prior_credits_already_at_ten_skips_search(app: str, tmp_path: Path) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    built.driver.nsf2_verified_count = lambda: 10

    seeded = built.worker._run_seed_phase()

    assert seeded is True
    assert _full_seed_watches(built.events) == []
    assert built.driver.searches == 0
    assert _ledger_entries(built.driver) == []
    assert built.driver.writes == 0


# ---------------------------------------------------------------------------
# 2. Mixed one-result-page multi-creator continuation on retained results
# ---------------------------------------------------------------------------


class _MultiCreatorTikTokScreen(_TikTokLongSessionScreen):
    """Two allowlisted creators on one retained Users results page."""

    def __init__(
        self,
        clock: SimClock,
        creators: list[tuple[str, str, list[dict[str, Any]]]],
    ) -> None:
        self._creators = creators
        self._creator_map = {handle: (display, vids) for handle, display, vids in creators}
        first_handle, first_display, first_vids = creators[0]
        super().__init__(
            clock,
            handle=first_handle,
            display_name=first_display,
            videos=first_vids,
            page_size=3,
            player_continuation=True,
        )

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "results_users":
            els = [Element(text="Users", bounds=(220, 260, 420, 340), clickable=True, selected=True)]
            y = 520
            for handle, _, _ in self._creators:
                els.append(
                    Element(
                        text=handle,
                        resource_id="com.zhiliaoapp.musically:id/tv_username",
                        bounds=(220, y, 680, y + 70),
                        clickable=False,
                    )
                )
                y += 140
            return els
        return super().elements(force_ocr=force_ocr)

    def tap_xy(self, x: int, y: int) -> None:
        if self.state == "results_users":
            row_y = 520
            for handle, display, vids in self._creators:
                if row_y <= y <= row_y + 70:
                    self.handle = handle
                    self.display_name = display
                    self.videos = vids
                    self.page = 0
                    self.active_video_idx = 0
                    self.state = "profile"
                    return
                row_y += 140
            return
        super().tap_xy(x, y)


class _MultiCreatorYouTubeScreen(_YouTubeLongSessionScreen):
    """Two allowlisted channels on one retained search results page."""

    def __init__(
        self,
        channels: list[tuple[str, str, dict[str, list[dict[str, Any]]]]],
    ) -> None:
        self._channels = channels
        first_handle, first_title, first_chains = channels[0]
        super().__init__(
            channel_handle=first_handle,
            channel_title=first_title,
            pages=[["Tile P0-0"]],
            chains=first_chains,
        )

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "search_results":
            els = [
                Element(
                    text="hololive",
                    resource_id="com.google.android.youtube:id/search_query",
                    bounds=(168, 132, 672, 228),
                    clickable=True,
                ),
                Element(
                    resource_id="com.google.android.youtube:id/chip_bar_container",
                    bounds=(0, 252, 1080, 350),
                    clickable=False,
                ),
            ]
            y = 460
            for handle, title, _ in self._channels:
                els.append(
                    Element(
                        desc=f"Go to channel {title}",
                        text=handle,
                        bounds=(40, y, 1020, y + 200),
                        clickable=True,
                    )
                )
                y += 240
            return els
        return super().elements(force_ocr=force_ocr)

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element) and self.state == "search_results":
            for handle, title, chains in self._channels:
                if handle.casefold() in f"{target.text} {target.desc}".casefold():
                    self.channel_handle = handle
                    self.channel_title = title
                    self.chains = chains
                    self.pages = [list(chains.keys())]
                    self.page = 0
                    self.active_tile = ""
                    self.chain_idx = 0
                    self.shorts_tab_selected = False
                    self.state = "channel"
                    return True
        return super().tap(target)


def test_instagram_multi_creator_retained_results_reaches_ten_verified_with_rejections(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    # Creator 1 has 6 reels (first 2 fail proof -> 4 credits); Creator 2 provides remaining 6 credits.
    c1_reels = [
        _reel_frame(ROBOCO, f"Roboco hololive clip {i} #hololive #vtuber")
        for i in range(1, 7)
    ] + [
        # Ad and duplicate noise that must never be credited:
        _reel_frame(ROBOCO, "Sponsored promo") + [Element(text="Sponsored", bounds=(40, 1700, 260, 1760))],
        _reel_frame(ROBOCO, "Roboco hololive clip 1 #hololive #vtuber"),
    ]
    c2_reels = [
        _reel_frame(MOONA, f"Moona hololive clip {i} #hololive #vtuber")
        for i in range(1, 9)
    ]
    screen = _LongSessionIgScreen(
        clock,
        account_rows=[ROBOCO, MOONA],
        creator_reels={ROBOCO: c1_reels, MOONA: c2_reels},
    )
    driver, events = _make_ig_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=1200,
        must_finish_by=_BASE_WALL + timedelta(seconds=1800),
        nsf2_long_session=True,
    )
    _attach_prior_and_rejected_counter(driver, events, prior=0, rejected=2)
    worker = InstagramWarmup(driver)

    assert worker._run_seed_phase() is True
    full = _full_seed_watches(events)
    handles = {e["handle"] for e in full}
    assert len(full) == 12
    assert handles == {ROBOCO, MOONA}
    assert driver.nsf2_verified_count() == 10
    assert driver.searches == 1
    assert len(_ledger_entries(driver)) == 1
    assert driver.writes == 0


def test_tiktok_multi_creator_retained_results_reaches_ten_verified_with_rejections(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    c1_vids = [
        {
            "creator": "Hoshimachi Suisei",
            "caption": f"Suisei hololive clip {i} #hololive #vtuber",
            "post_time": f"{i}h ago",
            "music": f"suisei sound {i}",
            "kind": "video",
        }
        for i in range(1, 7)
    ] + [
        {"creator": "Hoshimachi Suisei", "caption": "Promo", "post_time": "9h ago", "music": "ad", "kind": "ad"},
        {"creator": "Hoshimachi Suisei", "caption": "Unknown", "post_time": "10h ago", "music": "u", "kind": "unknown"},
    ]
    c2_vids = [
        {
            "creator": "hololive official",
            "caption": f"Hololive official clip {i} #hololive #vtuber",
            "post_time": f"{i}d ago",
            "music": f"holo sound {i}",
            "kind": "video",
        }
        for i in range(1, 9)
    ]
    screen = _MultiCreatorTikTokScreen(
        clock,
        creators=[
            ("suisei_hosimati_hololive", "Hoshimachi Suisei", c1_vids),
            ("hololive_official", "hololive official", c2_vids),
        ],
    )
    driver, _phone, events, _ledger = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=1200,
        must_finish_by=_BASE_WALL + timedelta(seconds=1800),
        long_session=True,
        niche_searches=None,
    )
    _attach_prior_and_rejected_counter(driver, events, prior=0, rejected=2)
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is True
    full = _full_seed_watches(events)
    handles = {e["handle"] for e in full}
    assert len(full) == 12
    assert handles == {"suisei_hosimati_hololive", "hololive_official"}
    assert driver.nsf2_verified_count() == 10
    assert driver.searches == 1
    assert len(_ledger_entries(driver)) == 1
    assert driver.writes == 0


def test_youtube_multi_creator_retained_results_reaches_ten_verified_with_rejections(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    c1_chain = [_make_clip(i, creator="@hololiveEnglish") for i in range(1, 7)] + [
        {"creator": "@hololiveEnglish", "caption": "Sponsored promo #hololive", "valid_player": True},
        {"creator": "@hololiveEnglish", "caption": "", "valid_player": False},
    ]
    c2_chain = [
        _make_clip(i, creator="@hololive", caption=f"Hololive JP highlight {i} #hololive #vtuber")
        for i in range(1, 9)
    ]
    screen = _MultiCreatorYouTubeScreen(
        channels=[
            ("@hololiveEnglish", "hololive English", {"Tile P0-0": c1_chain}),
            ("@hololive", "hololive ホロライブ - VTuber Group", {"Tile P1-0": c2_chain}),
        ],
    )
    driver, events = _make_yt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=1200,
        must_finish_by=_BASE_WALL + timedelta(seconds=1800),
        nsf2_long_session=True,
    )
    _attach_prior_and_rejected_counter(driver, events, prior=0, rejected=2)
    worker = YouTubeWarmup(driver)

    assert worker._run_seed_phase() is True
    full = _full_seed_watches(events)
    handles = {e["handle"] for e in full}
    assert len(full) == 12
    assert handles == {"hololiveenglish", "hololive"}
    assert driver.nsf2_verified_count() == 10
    assert driver.searches == 1
    assert len(_ledger_entries(driver)) == 1
    assert driver.writes == 0


# ---------------------------------------------------------------------------
# 3. Negatives: non-opt-in default, zero-yield multi-creator bound, heat stop
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_non_opt_in_default_ignores_verified_callback(app: str, tmp_path: Path) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    built.driver.nsf2_long_session = False
    calls: list[int] = []
    built.driver.nsf2_verified_count = lambda: (calls.append(0) or 0)

    built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    assert calls == [], f"{app}: non-opt-in default session must not consult nsf2_verified_count"
    assert len(full) <= 3, f"{app}: default session must not run long-session loop (got {len(full)})"
    assert built.driver.searches == 1


def test_zero_yield_bounded_across_multi_creator_results(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _LongSessionIgScreen(
        clock,
        account_rows=[ROBOCO, MOONA, KOBO],
        creator_reels={
            ROBOCO: [_reel_frame(ROBOCO, f"R {i} #hololive") for i in range(1, 5)],
            MOONA: [_reel_frame(MOONA, f"M {i} #hololive") for i in range(1, 5)],
            KOBO: [_reel_frame(KOBO, f"K {i} #hololive") for i in range(1, 5)],
        },
    )
    driver, events = _make_ig_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=1200,
        must_finish_by=_BASE_WALL + timedelta(seconds=1800),
        nsf2_long_session=True,
    )
    driver.nsf2_verified_count = lambda: 0
    worker = InstagramWarmup(driver)

    worker._run_seed_phase()

    full = _full_seed_watches(events)
    assert len(full) == NSF2_MAX_ZERO_YIELD_ATTEMPTS
    assert driver.searches == 1
    assert len(_ledger_entries(driver)) == 1


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_heat_cutoff_stops_verified_continuation_cleanly(app: str, tmp_path: Path) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    _attach_prior_and_rejected_counter(built.driver, built.events, prior=0, rejected=2)
    orig_check = built.driver.check_environment

    def hot_after_three(elements: Any = None) -> None:
        if len(_full_seed_watches(built.events)) >= 3:
            raise SessionCutoff("battery_temp", "Phone temperature exceeded 45C")
        orig_check(elements)

    built.driver.check_environment = hot_after_three  # type: ignore[method-assign]

    with pytest.raises(SessionCutoff) as exc_info:
        built.worker._run_seed_phase()

    assert exc_info.value.reason_code == "battery_temp"
    assert len(_full_seed_watches(built.events)) == 3
    assert built.driver.searches == 1
    assert len(_ledger_entries(built.driver)) == 1

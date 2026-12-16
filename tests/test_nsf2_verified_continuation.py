"""Offline NSF2 regression tests: long sessions must continue to verified proof credits.

These tests use the existing simulated platform fixtures and supply a deterministic
``driver.nsf2_verified_count`` callback. The stand-in rejects the first two full
watch attempts (motion rejected), so raw completions do not equal proof credits.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, NamedTuple

import pytest

from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.replay_screen import SimClock
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB

from test_nsf2_instagram import (
    ROBOCO,
    _LongSessionIgScreen,
    _make_driver as _make_ig_driver,
    _reel_frame,
)
from test_nsf2_tiktok import (
    _TikTokLongSessionScreen,
    _make_tt_driver,
)
from test_nsf2_youtube import (
    _YouTubeLongSessionScreen,
    _make_clip,
    _make_driver as _make_yt_driver,
)

_BASE_WALL = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
_REJECTED = 2
_ITEMS = 14


class _IgContinuationScreen(_LongSessionIgScreen):
    """Inherited IG long-session fixture with enough unique reels for continuation."""

    def __init__(self, clock: SimClock, *, count: int = _ITEMS) -> None:
        reels = [
            _reel_frame(ROBOCO, f"Hololive continuation clip {i} #hololive #vtuber")
            for i in range(1, count + 1)
        ]
        super().__init__(clock, account_rows=[ROBOCO], creator_reels={ROBOCO: reels})


class _TikTokContinuationScreen(_TikTokLongSessionScreen):
    """Inherited TikTok long-session fixture with enough unique videos for continuation."""

    def __init__(self, clock: SimClock, *, count: int = _ITEMS) -> None:
        videos = [
            {
                "creator": "Hoshimachi Suisei",
                "caption": f"Hololive continuation clip {i} #hololive #vtuber",
                "post_time": f"{i} hours ago",
                "music": f"Original sound - suisei {i}",
                "kind": "video",
            }
            for i in range(1, count + 1)
        ]
        super().__init__(clock, videos=videos, page_size=3, player_continuation=True)


class _YouTubeContinuationScreen(_YouTubeLongSessionScreen):
    """Inherited YouTube long-session fixture with enough unique Shorts for continuation."""

    def __init__(self, *, count: int = _ITEMS) -> None:
        chains = {"Tile P0-0": [_make_clip(i) for i in range(1, count + 1)]}
        super().__init__(chains=chains)


class _BuiltSession(NamedTuple):
    app: str
    worker: Any
    driver: Any
    events: list[dict[str, Any]]
    clock: SimClock
    screen: Any


def _build_session(
    app: str,
    tmp_path: Path,
    *,
    watch_time_s: int = 1200,
    must_finish_by: datetime | None = None,
) -> _BuiltSession:
    clock = SimClock(start=0.0)
    if app == "instagram":
        screen = _IgContinuationScreen(clock)
        driver, events = _make_ig_driver(
            screen,
            clock,
            tmp_path=tmp_path,
            watch_time_s=watch_time_s,
            day_index=1,
            must_finish_by=must_finish_by,
            nsf2_long_session=True,
        )
        worker = InstagramWarmup(driver)
    elif app == "tiktok":
        screen = _TikTokContinuationScreen(clock)
        driver, _phone, events, _ledger = _make_tt_driver(
            screen,
            clock,
            tmp_path=tmp_path,
            watch_time_s=watch_time_s,
            must_finish_by=must_finish_by,
            long_session=True,
            niche_searches=None,
        )
        worker = TikTokWarmup(driver)
    elif app == "youtube":
        screen = _YouTubeContinuationScreen()
        driver, events = _make_yt_driver(
            screen,
            clock,
            tmp_path=tmp_path,
            watch_time_s=watch_time_s,
            must_finish_by=must_finish_by,
            nsf2_long_session=True,
        )
        worker = YouTubeWarmup(driver)
    else:
        raise AssertionError(app)
    return _BuiltSession(app, worker, driver, events, clock, screen)


def _full_seed_watches(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        e for e in events
        if e.get("t") == "seed_watch" and e.get("full_watch") is True
    ]


def _ledger_entries(driver: Any) -> list[dict[str, Any]]:
    path = Path(driver.search_ledger_path)
    if not path.exists():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("entries") or [])


def _attach_rejected_motion_counter(
    driver: Any,
    events: list[dict[str, Any]],
    *,
    rejected: int = _REJECTED,
) -> tuple[Callable[[], int], list[int]]:
    calls: list[int] = []

    def verified_count() -> int:
        full = len(_full_seed_watches(events))
        credits = max(0, full - rejected)
        calls.append(credits)
        return credits

    driver.nsf2_verified_count = verified_count
    return verified_count, calls


def _assert_single_search_no_writes(built: _BuiltSession) -> None:
    assert built.driver.searches == 1, f"{built.app}: expected one search"
    entries = _ledger_entries(built.driver)
    assert len(entries) == 1, f"{built.app}: expected one ledger search, got {len(entries)}"
    assert built.driver.writes == 0, f"{built.app}: expected zero writes"


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_verified_continuation_continues_to_ten_credits_after_two_rejections(
    app: str, tmp_path: Path,
) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    callback, calls = _attach_rejected_motion_counter(built.driver, built.events)

    seeded = built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    credits = max(0, len(full) - _REJECTED)
    assert seeded is True, f"{app}: long seed phase did not seed"
    assert len(full) >= 12, (
        f"{app}: 10 raw completions yield {credits} proof credits after 2 rejected attempts; "
        f"expected continuation to >=12 full completions (got {len(full)} raw, {credits} credits)"
    )
    assert credits >= 10, f"{app}: expected >=10 proof credits, got {credits}"
    assert callback() == credits
    assert calls, f"{app}: session must consult driver.nsf2_verified_count()"
    _assert_single_search_no_writes(built)


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_verified_continuation_bounded_exit_when_count_never_rises(
    app: str, tmp_path: Path,
) -> None:
    built = _build_session(app, tmp_path, watch_time_s=900)
    built.driver.nsf2_verified_count = lambda: 0

    built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    assert 1 <= len(full) <= _ITEMS, f"{app}: expected bounded unique attempts, got {len(full)}"
    assert built.driver.nsf2_verified_count() == 0
    assert built.clock.now() <= 1200.0, f"{app}: session did not exit in bounded time"
    _assert_single_search_no_writes(built)


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_verified_continuation_bounded_exit_at_must_finish_by(
    app: str, tmp_path: Path,
) -> None:
    deadline_dt = _BASE_WALL + timedelta(seconds=120)
    built = _build_session(app, tmp_path, must_finish_by=deadline_dt)
    callback, _calls = _attach_rejected_motion_counter(built.driver, built.events)

    built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    credits = max(0, len(full) - _REJECTED)
    assert built.driver.wall_clock() <= deadline_dt + timedelta(seconds=10), (
        f"{app}: long session ran past must_finish_by"
    )
    assert credits < 10, f"{app}: tight deadline should stop before 10 credits"
    assert callback() == credits
    _assert_single_search_no_writes(built)


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_verified_continuation_default_long_session_unchanged_without_callback(
    app: str, tmp_path: Path,
) -> None:
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    assert getattr(built.driver, "nsf2_verified_count", None) is None

    seeded = built.worker._run_seed_phase()

    full = _full_seed_watches(built.events)
    assert seeded is True
    assert len(full) == 10, (
        f"{app}: without nsf2_verified_count the default long session must stop at 10 raw completions"
    )
    _assert_single_search_no_writes(built)

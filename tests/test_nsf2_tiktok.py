"""Offline tests for TikTok NSF2 timing fix and opt-in 1-search long session."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.seed_steer import MAX_SEED_PHASE_S, SeedTarget
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.window import WIB


class _OfflineTikTokPhone(FakePhone):
    """Minimal offline phone wired to a stateful TikTok screen without ADB."""

    def __init__(self, screen: Any, *, package: str = "com.zhiliaoapp.musically") -> None:
        super().__init__(guard=fake_warmup_guard())
        self.package = package
        self._screen = screen

    def fore_app(self) -> tuple[str, int]:
        return (self.package, 11)

    def focused_window(self) -> str:
        return f"{self.package}/.MainActivity"

    def shell(self, command: str, timeout: int = 60) -> str:
        res = super().shell(command, timeout=timeout)
        if command.strip() == "input keyevent 66" and hasattr(self._screen, "on_submit"):
            self._screen.on_submit()
        return res


class _TikTokLongSessionScreen(FakeScreen):
    """Stateful TikTok screen supporting grid pagination, player continuation, and fault injection."""

    def __init__(
        self,
        clock: SimClock,
        *,
        handle: str = "suisei_hosimati_hololive",
        display_name: str = "Hoshimachi Suisei",
        videos: list[dict[str, Any]] | None = None,
        page_size: int = 3,
        player_continuation: bool = False,
        nav_delay_first_s: float = 0.0,
        nav_delay_next_s: float = 0.0,
        users_found: bool = True,
        profile_drift_on_page: int | None = None,
        fyp_off_niche: bool = False,
    ) -> None:
        super().__init__()
        self.clock = clock
        self.handle = handle
        self.display_name = display_name
        self.page_size = page_size
        self.player_continuation = player_continuation
        self.nav_delay_first_s = nav_delay_first_s
        self.nav_delay_next_s = nav_delay_next_s
        self.users_found = users_found
        self.profile_drift_on_page = profile_drift_on_page
        self.fyp_off_niche = fyp_off_niche

        self.videos: list[dict[str, Any]] = videos if videos is not None else [
            {
                "creator": display_name,
                "caption": f"Hololive clip {i + 1} #hololive #vtuber",
                "post_time": f"{i + 1}d ago",
                "music": f"Original sound - suisei {i + 1}",
                "kind": "video",
            }
            for i in range(12)
        ]
        self.state = "foryou"
        self.page = 0
        self.active_video_idx = 0
        self.fyp_idx = 0
        self._nav_delay_charged = False
        self.grid_scrolls = 0
        self.player_swipes = 0
        self.on_video_enter: Any = None
        self._tile_bounds = (
            (0, 1250, 358, 1750),
            (361, 1250, 719, 1750),
            (722, 1250, 1080, 1750),
            (0, 1760, 358, 2260),
            (361, 1760, 719, 2260),
            (722, 1760, 1080, 2260),
        )

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def _page_slice(self) -> list[tuple[int, dict[str, Any]]]:
        start = self.page * self.page_size
        return [(idx, self.videos[idx]) for idx in range(start, min(len(self.videos), start + self.page_size))]

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "foryou":
            caption = f"Random cooking recipe {self.fyp_idx}" if self.fyp_off_niche else f"Hololive fyp clip {self.fyp_idx} #hololive"
            creator = f"chef_{self.fyp_idx}" if self.fyp_off_niche else "hololive_official"
            return [
                Element(text="For You", bounds=(420, 120, 660, 210), clickable=True, selected=True),
                Element(desc="Search", resource_id="com.zhiliaoapp.musically:id/kfv", bounds=(940, 120, 1050, 230), clickable=True),
                Element(desc="Video", resource_id="com.zhiliaoapp.musically:id/player_view", bounds=(0, 0, 1080, 2200), clickable=True),
                Element(text=creator, resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1780, 640, 1840)),
                Element(text=caption, resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1850, 860, 1960)),
                Element(desc="Like video.", bounds=(930, 1300, 1040, 1420), clickable=True),
                Element(desc="Profile", bounds=(860, 2240, 1080, 2380), clickable=True),
                Element(desc="Home", bounds=(0, 2240, 220, 2380), clickable=True, selected=True),
            ]
        if self.state == "own_profile":
            return [
                Element(text="Edit profile", bounds=(300, 700, 780, 800), clickable=True),
                Element(text="@vtubersclips70", resource_id="com.zhiliaoapp.musically:id/ta5", bounds=(260, 440, 820, 500)),
                Element(desc="Home", bounds=(0, 2240, 220, 2380), clickable=True),
            ]
        if self.state == "search_input":
            return [
                Element(text="Search", resource_id="com.zhiliaoapp.musically:id/i3_", bounds=(140, 120, 820, 220), clickable=True),
                Element(text="Search", resource_id="com.zhiliaoapp.musically:id/tv_search_textview", bounds=(840, 120, 1050, 220), clickable=True),
            ]
        if self.state == "results_top":
            return [
                Element(text="Top", bounds=(40, 260, 200, 340), clickable=True, selected=True),
                Element(text="Users", bounds=(220, 260, 420, 340), clickable=True, selected=False),
            ]
        if self.state == "results_users":
            els = [Element(text="Users", bounds=(220, 260, 420, 340), clickable=True, selected=True)]
            if self.users_found:
                els.append(
                    Element(
                        text=self.handle,
                        resource_id="com.zhiliaoapp.musically:id/tv_username",
                        bounds=(220, 520, 680, 590),
                        clickable=False,
                    )
                )
            return els
        if self.state == "profile":
            shown_handle = "unrelated_creator" if self.profile_drift_on_page == self.page else self.handle
            shown_name = "Unrelated" if self.profile_drift_on_page == self.page else self.display_name
            els = [
                Element(text=shown_name, bounds=(220, 340, 860, 410), clickable=False),
                Element(text=f"@{shown_handle}", resource_id="com.zhiliaoapp.musically:id/ta5", bounds=(260, 440, 820, 500)),
                Element(text="Videos", bounds=(40, 1120, 360, 1220), clickable=True, selected=True),
            ]
            for slot, (vidx, _vid) in enumerate(self._page_slice()):
                if slot >= len(self._tile_bounds):
                    break
                els.append(
                    Element(
                        desc=f"Video {vidx + 1}",
                        resource_id="com.zhiliaoapp.musically:id/cover",
                        bounds=self._tile_bounds[slot],
                        clickable=True,
                    )
                )
            return els
        if self.state == "video":
            vid = self.videos[self.active_video_idx]
            kind = vid.get("kind", "video")
            if kind == "unknown":
                return [Element(text="Loading...", bounds=(300, 900, 780, 980))]
            els = [
                Element(desc="Video", resource_id="com.zhiliaoapp.musically:id/player_view", bounds=(0, 0, 1080, 2200), clickable=True),
                Element(text=vid["creator"], resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1780, 640, 1840)),
                Element(text=vid["caption"], resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1850, 860, 1960)),
                Element(text=vid.get("post_time", ""), resource_id="com.zhiliaoapp.musically:id/tv_post_time", bounds=(650, 1780, 820, 1840)),
                Element(text=vid.get("music", ""), resource_id="com.zhiliaoapp.musically:id/ptm", bounds=(40, 1980, 820, 2040)),
                Element(desc="Like video.", bounds=(930, 1300, 1040, 1420), clickable=True),
            ]
            if kind == "ad":
                els.append(Element(text="Sponsored", bounds=(40, 1700, 260, 1760)))
            elif kind == "live":
                els.append(Element(text="LIVE 1.2K viewers", bounds=(40, 200, 420, 260)))
                els.append(Element(text="Add comment...", resource_id="com.zhiliaoapp.musically:id/es8", bounds=(40, 2100, 620, 2180)))
            elif kind == "photo":
                els.append(Element(text="Photo mode", bounds=(40, 1700, 260, 1760)))
            return els
        return []

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element):
            if self.state == "foryou" and target.says("Profile"):
                self.state = "own_profile"
            elif self.state == "own_profile" and target.says("Home"):
                self.state = "foryou"
            elif self.state == "foryou" and target.resource_id.endswith(":id/kfv"):
                self.state = "search_input"
            elif self.state == "search_input" and target.resource_id.endswith(":id/tv_search_textview"):
                self.state = "results_top"
            elif self.state == "results_top" and target.says("Users"):
                self.state = "results_users"
            elif self.state == "profile" and target.resource_id.endswith(":id/cover"):
                if not self._nav_delay_charged:
                    self._nav_delay_charged = True
                    if self.nav_delay_first_s > 0:
                        self.clock.sleep(self.nav_delay_first_s)
                elif self.nav_delay_next_s > 0:
                    self.clock.sleep(self.nav_delay_next_s)
                page_items = self._page_slice()
                for slot, (vidx, _vid) in enumerate(page_items):
                    if slot < len(self._tile_bounds) and target.bounds == self._tile_bounds[slot]:
                        self.active_video_idx = vidx
                        break
                self.state = "video"
                if callable(self.on_video_enter):
                    self.on_video_enter(self.active_video_idx)
        return True

    def tap_xy(self, x: int, y: int) -> None:
        if self.state == "results_users" and self.users_found and 520 <= y <= 590:
            self.state = "profile"
            self.page = 0

    def type_text(self, text: str, index: int = 0) -> None:
        return None

    def on_submit(self) -> None:
        if self.state == "search_input":
            self.state = "results_top"

    def swipe_curve(self, plan: Any) -> None:
        if self.state == "profile":
            self.grid_scrolls += 1
            if (self.page + 1) * self.page_size < len(self.videos):
                self.page += 1
        elif self.state == "video":
            self.player_swipes += 1
            if self.player_continuation and self.active_video_idx + 1 < len(self.videos):
                self.active_video_idx += 1
                if callable(self.on_video_enter):
                    self.on_video_enter(self.active_video_idx)
        elif self.state == "foryou":
            self.fyp_idx += 1

    def press_back(self) -> None:
        if self.state == "video":
            self.state = "profile"
        elif self.state == "profile":
            self.state = "results_users"
        elif self.state in ("results_users", "results_top", "search_input"):
            self.state = "foryou"


def _make_tt_driver(
    screen: _TikTokLongSessionScreen,
    clock: SimClock,
    *,
    tmp_path: Path,
    watch_time_s: int = 600,
    must_finish_by: datetime | None = None,
    long_session: Any = None,
    day_index: int = 1,
    niche_searches: int | None = 1,
) -> tuple[WarmupSessionDriver, _OfflineTikTokPhone, list[dict[str, Any]], Path]:
    phone = _OfflineTikTokPhone(screen)
    spec = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=watch_time_s, test_mode=False)
    spec.day_index = day_index
    spec.account_handle = "vtubersclips70"
    spec.niche_searches = niche_searches
    spec.must_finish_by = must_finish_by
    events: list[dict[str, Any]] = []
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    ledger_path = tmp_path / "live_search_ledger.json"
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: base_wall + timedelta(seconds=clock.now()),
        search_ledger_path=ledger_path,
    )
    driver.rng.seed(0)
    if long_session is not None:
        driver.nsf2_long_session = long_session  # type: ignore[attr-defined]
    return driver, phone, events, ledger_path


def _ledger_count(ledger_path: Path) -> int:
    if not ledger_path.exists():
        return 0
    data = json.loads(ledger_path.read_text(encoding="utf-8"))
    return len(data.get("entries") or [])


# ---------------------------------------------------------------------------
# Timing tests (normal mode)
# ---------------------------------------------------------------------------


def test_normal_seed_phase_respects_tight_must_finish_by_hard_deadline(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, nav_delay_first_s=79.0, nav_delay_next_s=9.0)
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    driver, _, events, _ = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        must_finish_by=base_wall + timedelta(seconds=150),
    )
    worker = TikTokWarmup(driver)

    ok = worker._run_seed_phase()
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert ok is True
    assert len(seed_watches) <= 2
    assert clock.now() <= 160.0  # stopped before starting another full watch past hard deadline


def test_normal_seed_phase_bounded_by_max_phase_s_without_hard_deadline(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, nav_delay_first_s=260.0, nav_delay_next_s=20.0)
    driver, _, events, _ = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        must_finish_by=None,
    )
    worker = TikTokWarmup(driver)

    worker._run_seed_phase()
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) <= 2
    assert clock.now() <= MAX_SEED_PHASE_S + 15.0


def test_normal_seed_phase_exits_when_no_watch_budget_remaining(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock)
    driver, _, events, ledger_path = _make_tt_driver(screen, clock, tmp_path=tmp_path, watch_time_s=120)
    driver.watch_s = 120.0
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is False
    assert _ledger_count(ledger_path) == 0
    assert any(e.get("t") == "seed_phase_done" and e.get("ok") is False for e in events)


# ---------------------------------------------------------------------------
# Opt-in gating
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", [None, False, 1, "1", "true"])
def test_long_session_requires_explicit_true_driver_attribute(tmp_path: Path, flag: Any) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, page_size=3, player_continuation=True)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        long_session=flag,
    )
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is True
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) == 3, f"Non-True flag {flag!r} must stay on 3-video seed phase"
    assert _ledger_count(ledger_path) == 1


# ---------------------------------------------------------------------------
# Opt-in long session: 1 search -> >=10 distinct full niche watches
# ---------------------------------------------------------------------------


def test_long_session_grid_pagination_reaches_ten_distinct_full_watches_with_one_search(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, page_size=3, player_continuation=False)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        long_session=True,
        day_index=1,
    )
    worker = TikTokWarmup(driver)

    ok = worker._run_seed_phase()

    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert ok is True
    assert len(seed_watches) >= 10
    assert all(w["full_watch"] is True and w["watch_s"] >= 38.0 for w in seed_watches)
    assert screen.grid_scrolls >= 3
    assert _ledger_count(ledger_path) == 1
    assert driver.watch_stats()["niche_watch_share"] == 1.0
    assert driver.writes == 0


def test_long_session_player_continuation_reaches_ten_distinct_full_watches_whole_session(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, page_size=3, player_continuation=True, fyp_off_niche=True)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=420,
        long_session=True,
        day_index=1,
        niche_searches=None,  # Even with no plan cap, long session must reserve at most 1 search.
    )
    worker = TikTokWarmup(driver)

    res = worker.run()

    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert res.outcome == "done"
    assert len(seed_watches) >= 10
    assert all(w["full_watch"] is True and w["watch_s"] >= 38.0 for w in seed_watches)
    assert screen.player_swipes >= 9
    assert _ledger_count(ledger_path) == 1
    assert driver.watch_stats()["niche_watch_share"] >= 0.90
    assert driver.writes == 0


# ---------------------------------------------------------------------------
# Negative & safety guard tests
# ---------------------------------------------------------------------------


def test_long_session_never_repeats_search_after_failure(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, users_found=False)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        long_session=True,
        niche_searches=None,
    )
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is False
    assert _ledger_count(ledger_path) == 1
    # Calling again in the same session must not reserve a second search.
    assert worker._run_seed_phase() is False
    assert _ledger_count(ledger_path) == 1
    assert [e for e in events if e.get("t") == "seed_watch"] == []


def test_long_session_rejects_drift_ad_live_photo_unknown_and_duplicates(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    videos = [
        {"creator": "Hoshimachi Suisei", "caption": "Hololive clip 1 #hololive", "post_time": "1d ago", "music": "m1", "kind": "video"},
        # Duplicate of video 1:
        {"creator": "Hoshimachi Suisei", "caption": "Hololive clip 1 #hololive", "post_time": "1d ago", "music": "m1", "kind": "video"},
        # Ad, LIVE, Photo, Unknown, and creator drift:
        {"creator": "Hoshimachi Suisei", "caption": "Promo clip", "post_time": "2d ago", "music": "m2", "kind": "ad"},
        {"creator": "Hoshimachi Suisei", "caption": "Live stream", "post_time": "3d ago", "music": "m3", "kind": "live"},
        {"creator": "Hoshimachi Suisei", "caption": "Photo carousel", "post_time": "4d ago", "music": "m4", "kind": "photo"},
        {"creator": "Hoshimachi Suisei", "caption": "Unknown", "post_time": "5d ago", "music": "m5", "kind": "unknown"},
        {"creator": "Random Other Creator", "caption": "Hololive fan reupload #hololive", "post_time": "6d ago", "music": "m6", "kind": "video"},
        # Second valid distinct video:
        {"creator": "Hoshimachi Suisei", "caption": "Hololive clip 2 #hololive", "post_time": "7d ago", "music": "m7", "kind": "video"},
    ]
    screen = _TikTokLongSessionScreen(clock, videos=videos, page_size=3, player_continuation=True)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        long_session=True,
    )
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is True
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) == 2
    assert _ledger_count(ledger_path) == 1
    assert driver.watch_stats()["niche_watch_share"] == 1.0


def test_long_session_backs_out_on_profile_handle_drift_after_pagination(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, page_size=3, player_continuation=False, profile_drift_on_page=1)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        long_session=True,
    )
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is True
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) == 3
    assert _ledger_count(ledger_path) == 1


def test_long_session_stops_immediately_on_foreground_app_drift(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, page_size=3, player_continuation=True)
    driver, phone, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        long_session=True,
    )

    def _drift_after_second(vidx: int) -> None:
        if vidx >= 2:
            phone.package = "com.android.vending"

    screen.on_video_enter = _drift_after_second
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is True
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) == 2
    assert _ledger_count(ledger_path) == 1


def test_long_session_respects_hard_deadline(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TikTokLongSessionScreen(clock, page_size=3, player_continuation=True)
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    driver, _, events, ledger_path = _make_tt_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        must_finish_by=base_wall + timedelta(seconds=140),
        long_session=True,
    )
    worker = TikTokWarmup(driver)

    assert worker._run_seed_phase() is True
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert 2 <= len(seed_watches) <= 4
    assert clock.now() <= 150.0
    assert _ledger_count(ledger_path) == 1

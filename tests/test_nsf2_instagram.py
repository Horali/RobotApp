"""Offline NSF2 tests for Instagram Accounts chip activation, exact-handle queries, and opt-in long sessions."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup import instagram as instagram_mod
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.creators import is_niche, platform_seed_allowlist
from robotapp.warmup.instagram import (
    IG_LOOKALIKE_ROTATION_ENV,
    InstagramWarmup,
    reel_authors,
)
from robotapp.warmup.replay_screen import (
    RECONSTRUCTED_FIXTURES,
    SimClock,
    build_vtubers_spec,
    load_xml_elements,
)
from robotapp.warmup.seed_steer import SeedTarget, recent_seeded_handles, record_seeded_handle
from robotapp.window import WIB

OWN = "horalixscripts8"
ROBOCO = "robocosan_hololive"
NENE = "momosuzunene_hololive"


def _el(suffix: str, bounds: tuple[int, int, int, int], **kwargs: Any) -> Element:
    return Element(resource_id=f"com.instagram.android:id/{suffix}", bounds=bounds, **kwargs)


def _reel_frame(
    handle: str,
    caption: str,
    *,
    author_label: str | None = None,
    ad: bool = False,
) -> list[Element]:
    els = [
        _el("clips_media_component", (0, 108, 1080, 2196), desc=f"Reel by {handle}. Double tap to play or pause."),
        _el("clips_author_username", (180, 1900, 550, 1955), text=author_label or handle, clickable=True),
        _el("clips_caption_text", (48, 2000, 900, 2125), text=caption),
        _el("like_button", (960, 1300, 1050, 1420), desc="Like", clickable=True),
    ]
    if ad:
        els.append(Element(text="Sponsored", bounds=(48, 1840, 260, 1890), clickable=False))
    return els


class _OfflineIgPhone(FakePhone):
    def __init__(self, screen: Any) -> None:
        super().__init__(guard=fake_warmup_guard())
        self._screen = screen

    def fore_app(self) -> tuple[str, int]:
        return ("com.instagram.android", 11)

    def focused_window(self) -> str:
        return "com.instagram.android/.MainActivity"

    def shell(self, command: str, timeout: int = 60) -> str:
        res = super().shell(command, timeout=timeout)
        if command.strip() == "input keyevent 66" and hasattr(self._screen, "on_submit"):
            self._screen.on_submit()
        return res


def _make_driver(
    screen: FakeScreen,
    clock: SimClock,
    *,
    tmp_path: Path,
    watch_time_s: int = 600,
    day_index: int = 1,
    follows: int = 0,
    must_finish_by: datetime | None = None,
    brand: str = "vtubers",
    brand_id: str = "a3fbbea9b9fb493bb1473577aa94ad95",
    nsf2_long_session: bool | None = None,
) -> tuple[WarmupSessionDriver, list[dict[str, Any]]]:
    phone = _OfflineIgPhone(screen)
    spec = build_vtubers_spec("instagram", queries=["hololive"], watch_time_s=watch_time_s, day_index=day_index, test_mode=False)
    spec.brand = brand
    spec.brand_id = brand_id
    spec.account_handle = OWN
    spec.own_handles = {OWN}
    spec.targets["follows"] = follows
    spec.niche_searches = 1
    spec.must_finish_by = must_finish_by
    events: list[dict[str, Any]] = []
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: base_wall + timedelta(seconds=clock.now()),
        search_ledger_path=tmp_path / "live_search_ledger.json",
    )
    driver.rng.seed(0)
    if nsf2_long_session is not None:
        driver.nsf2_long_session = nsf2_long_session  # type: ignore[attr-defined]
    return driver, events


class _PrismChipScreen(FakeScreen):
    """Models Instagram's Prism chip bar with configurable clickability, lag, and row exhaustion."""

    def __init__(
        self,
        *,
        switches_on_attempt: int | None = 1,
        clickable_chip: bool = True,
        clickable_outer_bar: bool = False,
        rows_page0: tuple[str, ...] = (),
    ) -> None:
        super().__init__()
        self.tab = "for_you"
        self.page = 0
        self.switches_on_attempt = switches_on_attempt
        self.clickable_chip = clickable_chip
        self.clickable_outer_bar = clickable_outer_bar
        self.rows_page0 = rows_page0
        self.chip_taps = 0
        self.tapped_bounds: list[tuple[int, int, int, int]] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        fy = self.tab == "for_you"
        acc = self.tab == "accounts"
        els = [
            _el("chips_tab_bar_container", (0, 275, 1080, 395), clickable=self.clickable_outer_bar),
            Element(bounds=(48, 275, 248, 371), clickable=True, selected=fy),
            _el("igds_prism_chip_label", (84, 299, 212, 347), text="For you", clickable=False, selected=fy),
            Element(bounds=(272, 275, 508, 371), clickable=self.clickable_chip, selected=acc),
            _el("igds_prism_chip_label", (308, 299, 472, 347), text="Accounts", clickable=False, selected=acc),
            Element(bounds=(532, 275, 755, 371), clickable=True, selected=False),
            _el("igds_prism_chip_label", (568, 299, 719, 347), text="Features", clickable=False, selected=False),
        ]
        if self.page == 0:
            y = 646
            for handle in self.rows_page0:
                els.append(_el("row_search_user_container", (2, y, 1079, y + 174), clickable=True))
                els.append(_el("row_search_user_username", (242, y + 37, 560, y + 90), text=handle, clickable=False))
                y += 176
        return els

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element):
            self.tapped_bounds.append(target.bounds)
            if target.clickable and target.bounds == (272, 275, 508, 371):
                self.chip_taps += 1
                if self.switches_on_attempt is not None and self.chip_taps >= self.switches_on_attempt:
                    self.tab = "accounts"
                    self.page = 0
        return True

    def swipe_curve(self, plan: Any) -> None:
        self.page += 1


class _LongSessionIgScreen(FakeScreen):
    """Stateful offline Instagram phone screen covering home -> search -> Prism Accounts -> profile -> 10+ reels -> feed."""

    def __init__(
        self,
        clock: SimClock,
        *,
        account_rows: list[str],
        creator_reels: dict[str, list[list[Element]]],
        nav_overhead_s: float = 0.0,
    ) -> None:
        super().__init__()
        self.clock = clock
        self.state = "home"
        self.account_rows = list(account_rows)
        self.creator_reels = creator_reels
        self.nav_overhead_s = nav_overhead_s
        self._nav_charged = False
        self.typed_queries: list[str] = []
        self.opened_profiles: list[str] = []
        self.current_profile = ""
        self.reel_idx = 0
        self.feed_idx = 0
        self.followed: set[str] = set()
        self.watched_frames: list[tuple[str, str]] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def _nav_bar(self) -> list[Element]:
        return [
            Element(desc="Home", bounds=(0, 2196, 216, 2340), clickable=True),
            Element(desc="Search and explore", bounds=(216, 2196, 432, 2340), clickable=True),
            Element(desc="Reels", bounds=(648, 2196, 864, 2340), clickable=True),
            Element(desc="Profile", bounds=(864, 2196, 1080, 2340), clickable=True),
        ]

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "home":
            return [
                Element(text="For you", bounds=(40, 120, 260, 190), clickable=False),
                Element(text="Your story", bounds=(40, 260, 220, 310), clickable=False),
                _el("avatar_image_view", (40, 315, 220, 495), desc=f"{OWN}'s story, Unseen.", clickable=True),
                *self._nav_bar(),
            ]
        if self.state == "profile_own":
            return [
                _el("action_bar_title", (192, 108, 700, 276), text=OWN),
                Element(text="Edit profile", bounds=(40, 620, 500, 710), clickable=True),
                *self._nav_bar(),
            ]
        if self.state in ("explore", "search_input"):
            return [
                _el("action_bar_search_edit_text", (168, 129, 1020, 261), text="Search", clickable=True),
                *self._nav_bar(),
            ]
        if self.state in ("results_for_you", "results_accounts"):
            fy = self.state == "results_for_you"
            acc = self.state == "results_accounts"
            els = [
                _el("chips_tab_bar_container", (0, 275, 1080, 395), clickable=False),
                Element(bounds=(48, 275, 248, 371), clickable=True, selected=fy),
                _el("igds_prism_chip_label", (84, 299, 212, 347), text="For you", clickable=False, selected=fy),
                Element(bounds=(272, 275, 508, 371), clickable=True, selected=acc),
                _el("igds_prism_chip_label", (308, 299, 472, 347), text="Accounts", clickable=False, selected=acc),
                Element(bounds=(532, 275, 755, 371), clickable=True, selected=False),
                _el("igds_prism_chip_label", (568, 299, 719, 347), text="Features", clickable=False, selected=False),
            ]
            if acc:
                y = 440
                for handle in self.account_rows:
                    els.append(_el("row_search_user_container", (2, y, 1079, y + 170), clickable=True))
                    els.append(_el("row_search_user_username", (242, y + 36, 720, y + 92), text=handle, clickable=True))
                    y += 176
            return els
        if self.state == "creator_profile":
            follow_label = "Following" if self.current_profile in self.followed else "Follow"
            return [
                _el("action_bar_title", (192, 108, 900, 276), text=self.current_profile),
                _el("profile_header_follow_button", (48, 620, 500, 710), text=follow_label, clickable=True),
                _el("profile_tab_icon_view", (0, 940, 360, 1080), desc="Grid view", clickable=True, selected=False),
                _el("profile_tab_icon_view", (360, 940, 720, 1080), desc="Reels", clickable=True, selected=True),
                _el(
                    "image_button",
                    (0, 1090, 356, 1600),
                    desc=f"Reel by {self.current_profile}. Clip 1",
                    clickable=True,
                ),
            ]
        if self.state == "seed_watch":
            frames = self.creator_reels[self.current_profile]
            frame = frames[min(self.reel_idx, len(frames) - 1)]
            cap = next((e.text for e in frame if e.resource_id.endswith(":id/clips_caption_text")), "")
            self.watched_frames.append((self.current_profile, cap))
            return frame
        if self.state == "reels":
            return _reel_frame("sportsdaily", f"Premier League football highlight {self.feed_idx}") + self._nav_bar()
        return []

    def tap(self, target: Element | str) -> bool:
        if not isinstance(target, Element):
            return True
        if target.says("Profile") and target.bounds[1] >= 2196:
            self.state = "profile_own"
        elif target.says("Search and explore"):
            self.state = "explore"
        elif target.says("Reels") and target.bounds[1] >= 2196:
            self.state = "reels"
        elif self.state == "explore" and target.resource_id.endswith(":id/action_bar_search_edit_text"):
            self.state = "search_input"
        elif self.state == "results_for_you" and target.clickable and target.bounds == (272, 275, 508, 371):
            self.state = "results_accounts"
        elif self.state == "results_accounts" and target.resource_id.endswith(":id/row_search_user_username"):
            if self.nav_overhead_s > 0 and not self._nav_charged:
                self._nav_charged = True
                self.clock.sleep(self.nav_overhead_s)
            self.current_profile = target.text
            self.opened_profiles.append(target.text)
            self.reel_idx = 0
            self.state = "creator_profile"
        elif self.state == "creator_profile" and target.resource_id.endswith(":id/image_button"):
            self.reel_idx = 0
            self.state = "seed_watch"
        elif self.state == "creator_profile" and target.resource_id.endswith(":id/profile_header_follow_button"):
            self.followed.add(self.current_profile)
        return True

    def type_text(self, text: str, index: int = 0) -> None:
        self.typed_queries.append(text)

    def on_submit(self) -> None:
        if self.state == "search_input":
            self.state = "results_for_you"

    def swipe_curve(self, plan: Any) -> None:
        if self.state == "seed_watch":
            self.reel_idx += 1
        elif self.state == "reels":
            self.feed_idx += 1

    def press_back(self) -> None:
        if self.state == "seed_watch":
            self.state = "creator_profile"
        elif self.state == "creator_profile":
            self.state = "results_accounts"
        elif self.state == "results_accounts":
            self.state = "home"


# ---------------------------------------------------------------------------
# 1. Accounts chip activation, retry, negative cases, and short-list miss
# ---------------------------------------------------------------------------


def test_accounts_chip_selects_smallest_safe_clickable_enclosing_chip_and_retries(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _PrismChipScreen(switches_on_attempt=2)
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path)
    worker = InstagramWarmup(driver)

    opened = worker._open_seed_accounts(screen.elements())

    assert opened is True
    assert screen.tab == "accounts"
    assert screen.chip_taps == 2
    assert screen.tapped_bounds == [(272, 275, 508, 371), (272, 275, 508, 371)]


def test_accounts_chip_refuses_for_you_and_never_blind_taps(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    stuck_screen = _PrismChipScreen(switches_on_attempt=None)
    driver1, _ = _make_driver(stuck_screen, clock, tmp_path=tmp_path)
    assert InstagramWarmup(driver1)._open_seed_accounts(stuck_screen.elements()) is False
    assert stuck_screen.tab == "for_you"
    assert stuck_screen.chip_taps == 2

    non_clickable = _PrismChipScreen(clickable_chip=False, clickable_outer_bar=False)
    driver2, _ = _make_driver(non_clickable, clock, tmp_path=tmp_path)
    assert InstagramWarmup(driver2)._open_seed_accounts(non_clickable.elements()) is False
    assert non_clickable.tapped_bounds == []

    outer_bar_only = _PrismChipScreen(clickable_chip=False, clickable_outer_bar=True)
    driver3, _ = _make_driver(outer_bar_only, clock, tmp_path=tmp_path)
    assert InstagramWarmup(driver3)._open_seed_accounts(outer_bar_only.elements()) is False
    assert outer_bar_only.tapped_bounds == []


def test_exhausted_short_list_records_lookalike_miss_in_existing_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(IG_LOOKALIKE_ROTATION_ENV, "1")
    clock = SimClock(start=0.0)
    screen = _PrismChipScreen(rows_page0=("vestia.zetaa", "zeta.vestias", "vestiazeta.id"))
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path)
    worker = InstagramWarmup(driver)

    assert worker._open_seed_accounts(screen.elements()) is True
    target = SeedTarget(query="Vestia Zeta", handle="vestiazeta")
    found = worker._find_seed_account(
        target, {"vestiazeta", ROBOCO}, set(), deadline=clock.now() + 60.0, remember_miss=True,
    )
    assert found is None
    assert "vestiazeta" in recent_seeded_handles("instagram", ledger_path=tmp_path / "instagram_seed_misses.json")
    assert not (tmp_path / "recent_seed_misses.json").exists()


# ---------------------------------------------------------------------------
# 2. Primary exact search handle without shrinking allowlist
# ---------------------------------------------------------------------------


def test_seed_search_query_prefers_primary_handle_without_shrinking_allowlist() -> None:
    assert InstagramWarmup._seed_search_query(SeedTarget("Vestia Zeta", "vestiazeta")) == "vestiazeta"
    assert InstagramWarmup._seed_search_query(SeedTarget("Mori Calliope", "moricalliope_official")) == "moricalliope_official"
    assert InstagramWarmup._seed_search_query(
        SeedTarget("hololive", "hololiveproduction_en", alternate_handles=("kureijiollie",))
    ) == "hololive"
    assert InstagramWarmup._seed_search_query(SeedTarget("hololive", ROBOCO)) == "hololive"
    allowlist = platform_seed_allowlist("vtubers", "instagram")
    assert len(allowlist) >= 20 and "vestiazeta" in allowlist and ROBOCO in allowlist


# ---------------------------------------------------------------------------
# 3. Opt-in vtubers long session: 1 search -> >=10 unique verified full reels
# ---------------------------------------------------------------------------


def test_nsf2_long_session_one_search_ten_plus_unique_full_reels_single_profile(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    reels = [_reel_frame(ROBOCO, f"Hololive clip number {i} #hololive #vtuber") for i in range(1, 13)]
    screen = _LongSessionIgScreen(
        clock,
        account_rows=["hololive_ero", ROBOCO, NENE],
        creator_reels={ROBOCO: reels},
        nav_overhead_s=90.0,
    )
    driver, events = _make_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        day_index=2,
        follows=1,
        nsf2_long_session=True,
    )
    worker = InstagramWarmup(driver)

    result = worker.run()

    assert result.outcome in ("done", "partial")
    assert len(screen.typed_queries) == 1
    assert driver.searches == 1
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    full_seed_watches = [e for e in seed_watches if e.get("full_watch") is True]
    assert len(full_seed_watches) >= 10
    assert len(set(screen.watched_frames)) >= 10
    assert driver.watch_stats()["niche_watch_share"] >= 0.90
    assert any(e.get("t") == "feed_item" for e in events), "Long session must leave room for Reels feed"
    assert driver.writes == 0 and screen.followed == set(), "Long session must not add extra writes"


def test_nsf2_long_session_same_results_fallback_reaches_ten_unique_reels_one_search(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    roboco_reels = [_reel_frame(ROBOCO, f"Roboco unique clip {i} #hololive") for i in range(1, 7)]
    nene_reels = [
        _reel_frame(ROBOCO, "Roboco unique clip 1 #hololive", author_label=f"{ROBOCO} and {NENE}"),
        *[_reel_frame(NENE, f"Nene unique clip {i} #hololive") for i in range(1, 7)],
    ]
    screen = _LongSessionIgScreen(
        clock,
        account_rows=[ROBOCO, NENE],
        creator_reels={ROBOCO: roboco_reels, NENE: nene_reels},
    )
    driver, events = _make_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        nsf2_long_session=True,
    )
    worker = InstagramWarmup(driver)

    result = worker.run()

    assert result.outcome in ("done", "partial")
    assert len(screen.typed_queries) == 1
    assert screen.opened_profiles == [ROBOCO, NENE]
    full_seed_watches = [e for e in events if e.get("t") == "seed_watch" and e.get("full_watch") is True]
    assert len(full_seed_watches) == 10
    assert sum(1 for e in full_seed_watches if e["handle"] == ROBOCO) == 6
    assert sum(1 for e in full_seed_watches if e["handle"] == NENE) == 4
    assert driver.watch_stats()["niche_watch_share"] >= 0.90
    assert driver.writes == 0


def test_nsf2_long_session_stops_on_real_deadline(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    reels = [_reel_frame(ROBOCO, f"Hololive clip {i} #hololive") for i in range(1, 15)]
    screen = _LongSessionIgScreen(clock, account_rows=[ROBOCO], creator_reels={ROBOCO: reels})
    driver, events = _make_driver(
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=600,
        must_finish_by=base_wall + timedelta(seconds=160),
        nsf2_long_session=True,
    )
    worker = InstagramWarmup(driver)

    result = worker.run()

    assert result.outcome in ("done", "partial")
    assert clock.now() <= 165.0
    assert len(screen.typed_queries) == 1
    assert any(e.get("t") == "seed_watch" for e in events)


def test_nsf2_long_session_opt_in_only_and_single_search_cap_on_failure(tmp_path: Path) -> None:
    # Default (no opt-in) watches only 3 per creator.
    clock1 = SimClock(start=0.0)
    reels = [_reel_frame(ROBOCO, f"Hololive clip {i} #hololive") for i in range(1, 13)]
    screen1 = _LongSessionIgScreen(clock1, account_rows=[ROBOCO], creator_reels={ROBOCO: reels})
    driver1, events1 = _make_driver(screen1, clock1, tmp_path=tmp_path / "c1", watch_time_s=600, nsf2_long_session=False)
    InstagramWarmup(driver1)._run_seed_phase()
    assert sum(1 for e in events1 if e.get("t") == "seed_watch" and e.get("full_watch")) == 3

    # Non-vtubers brand cannot opt in.
    clock2 = SimClock(start=0.0)
    screen2 = _LongSessionIgScreen(clock2, account_rows=[ROBOCO], creator_reels={ROBOCO: reels})
    driver2, _ = _make_driver(
        screen2, clock2, tmp_path=tmp_path / "c2", brand="speed", brand_id="a271b3cb000000000000000000000000",
        nsf2_long_session=True,
    )
    assert InstagramWarmup(driver2)._is_nsf2_long_session() is False

    # Opt-in vtubers probe stops after 1 actual search even when first search yields only lookalikes.
    clock3 = SimClock(start=0.0)
    screen3 = _LongSessionIgScreen(clock3, account_rows=["vestia.zetaa", "zeta.vestias"], creator_reels={})
    driver3, _ = _make_driver(screen3, clock3, tmp_path=tmp_path / "c3", watch_time_s=600, nsf2_long_session=True)
    worker3 = InstagramWarmup(driver3)
    assert worker3._run_seed_phase() is False
    assert len(screen3.typed_queries) == 1
    assert worker3._run_seed_phase() is False
    assert len(screen3.typed_queries) == 1


def test_nsf2_long_session_guards_ads_partial_unknown_wrong_author_duplicate_stuck(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    frames = [
        _reel_frame(ROBOCO, "Valid clip one #hololive"),
        _reel_frame(ROBOCO, "Sponsored clip", ad=True),
        _reel_frame(ROBOCO, ""),
        _reel_frame("wrong_creator", "Different creator clip"),
        _reel_frame(ROBOCO, "Valid clip one #hololive"),
        _reel_frame(ROBOCO, "Valid clip two #hololive"),
        # Stuck repeating valid clip two forever:
        _reel_frame(ROBOCO, "Valid clip two #hololive"),
    ]
    screen = _LongSessionIgScreen(clock, account_rows=[ROBOCO], creator_reels={ROBOCO: frames})
    screen.state = "seed_watch"
    screen.current_profile = ROBOCO
    driver, events = _make_driver(screen, clock, tmp_path=tmp_path, watch_time_s=600, nsf2_long_session=True)
    worker = InstagramWarmup(driver)

    watched = worker._watch_creator_reels(ROBOCO, count=10, deadline=clock.now() + 400.0, seed=True)

    assert watched == 2
    assert sum(1 for e in events if e.get("t") == "seed_watch" and e.get("full_watch") is True) == 2

    # Partial watch under tight deadline must NOT count as full_watch.
    clock2 = SimClock(start=0.0)
    screen2 = _LongSessionIgScreen(
        clock2, account_rows=[ROBOCO], creator_reels={ROBOCO: [_reel_frame(ROBOCO, "Short budget clip #hololive")]},
    )
    screen2.state = "seed_watch"
    screen2.current_profile = ROBOCO
    driver2, events2 = _make_driver(screen2, clock2, tmp_path=tmp_path, watch_time_s=600, nsf2_long_session=True)
    assert InstagramWarmup(driver2)._watch_creator_reels(ROBOCO, count=10, deadline=clock2.now() + 5.0, seed=True) == 0
    assert any(e.get("t") == "seed_watch" and e.get("full_watch") is False for e in events2)


def test_actual_reconstructed_fixture_accounts_tab_and_non_player_rejection(tmp_path: Path) -> None:
    fixture_els = load_xml_elements(RECONSTRUCTED_FIXTURES / "ig_results_accounts_hololive.xml")
    assert reel_authors(fixture_els) == ()

    class _FixtureScreen(FakeScreen):
        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return fixture_els

    clock = SimClock(start=0.0)
    driver, _ = _make_driver(_FixtureScreen(), clock, tmp_path=tmp_path)
    assert InstagramWarmup(driver)._open_seed_accounts(fixture_els) is True


# ---------------------------------------------------------------------------
# 4. Long-session niche ranking, account preference, reel skip, ledger safety
# ---------------------------------------------------------------------------


def _seed_target_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    nsf2_long_session: bool,
    recent: str = "",
) -> list[str]:
    clock = SimClock(start=0.0)
    screen = FakeScreen()
    driver, _ = _make_driver(
        screen, clock, tmp_path=tmp_path, nsf2_long_session=nsf2_long_session,
    )
    if recent:
        record_seeded_handle("instagram", recent, ledger_path=tmp_path / "recent_seeds.json")
    worker = InstagramWarmup(driver)
    order: list[str] = []

    def capture(target: SeedTarget, **kwargs: Any) -> bool:
        order.append(target.handle)
        return False

    monkeypatch.setattr(worker, "_seed_creator", capture)
    worker._run_seed_phase()
    return order


def test_long_session_ranks_self_niche_targets_and_rotates_recent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    assert all(
        is_niche(handle, "vtubers")
        for handle in ("hololiveproduction_en", "kobokanaeru", ROBOCO, NENE, "nijisanji_en")
    )
    assert not is_niche("plaincreator", "vtubers")
    orig_pick = instagram_mod.pick_seed_targets
    with monkeypatch.context() as mp:
        mp.setattr(
            instagram_mod,
            "pick_seed_targets",
            lambda *a, **kw: [SeedTarget("plain", "plaincreator"), *orig_pick(*a, **kw)],
        )
        ranked = _seed_target_order(monkeypatch, tmp_path / "fresh", nsf2_long_session=True)
    for preferred in (ROBOCO, NENE, "nijisanji_en"):
        assert ranked.index(preferred) < ranked.index("plaincreator")

    rotated = _seed_target_order(
        monkeypatch, tmp_path / "recent", nsf2_long_session=True, recent="hololiveproduction_en",
    )
    assert rotated[0] != "hololiveproduction_en"
    assert rotated.index("hololiveproduction_en") > rotated.index(ROBOCO)

    default = _seed_target_order(monkeypatch, tmp_path / "default", nsf2_long_session=False)
    assert default[0] == "hololiveproduction_en"


def test_long_session_accounts_prefers_handle_that_matches_niche(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    orig_allow = platform_seed_allowlist
    monkeypatch.setattr(
        instagram_mod,
        "platform_seed_allowlist",
        lambda b, p: {
            "plaincreator": {
                "name": "Plain Creator",
                "handle": "plaincreator",
                "verified_title": "",
                "role": "related",
            },
            **orig_allow(b, p),
        },
    )
    clock = SimClock(start=0.0)
    screen = _LongSessionIgScreen(
        clock,
        account_rows=["plaincreator", ROBOCO],
        creator_reels={ROBOCO: [_reel_frame(ROBOCO, "Hololive clip #hololive")]},
    )
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path, nsf2_long_session=True)
    worker = InstagramWarmup(driver)
    screen.expected_seed_handles = [ROBOCO]
    monkeypatch.setattr(worker, "_watch_creator_reels", lambda *args, **kwargs: 10)

    assert worker._seed_creator(
        SeedTarget("hololive", "plaincreator"), seed_deadline_t=clock.now() + 260.0,
    ) == ROBOCO
    assert screen.opened_profiles == [ROBOCO]
    assert screen.typed_queries == ["hololive"]


def test_long_session_skips_non_niche_reel_then_watches_next_niche_reel(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    handle = "plaincreator"
    assert is_niche(handle, "vtubers") is False
    frames = [
        _reel_frame(handle, "Premier League football highlight"),
        _reel_frame(handle, "Hololive clip number 1 #hololive"),
    ]
    screen = _LongSessionIgScreen(clock, account_rows=[handle], creator_reels={handle: frames})
    screen.state = "seed_watch"
    screen.current_profile = handle
    driver, events = _make_driver(screen, clock, tmp_path=tmp_path, nsf2_long_session=True)
    worker = InstagramWarmup(driver)

    watched = worker._watch_creator_reels(handle, count=1, deadline=clock.now() + 120.0, seed=True)

    assert watched == 1
    assert screen.reel_idx == 1
    assert driver.videos_seen == 1
    assert driver.watch_stats()["niche_full"] == 1
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) == 1 and seed_watches[0]["full_watch"] is True


def test_long_session_skips_non_niche_reel_on_self_niche_handle(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    handle = "plaincreator"
    assert is_niche(handle, "vtubers") is False
    frames = [
        _reel_frame(handle, "Premier League football highlight", author_label=f"randomchef, {handle}")
        for _ in range(8)
    ]
    screen = _LongSessionIgScreen(clock, account_rows=[handle], creator_reels={handle: frames})
    screen.state = "seed_watch"
    screen.current_profile = handle
    driver, events = _make_driver(screen, clock, tmp_path=tmp_path, nsf2_long_session=True)
    worker = InstagramWarmup(driver)

    watched = worker._watch_creator_reels(handle, count=10, deadline=clock.now() + 120.0, seed=True)

    assert watched == 0
    assert driver.videos_seen == 0
    assert not any(e.get("t") == "seed_watch" for e in events)
    assert screen.reel_idx >= 6


def test_long_session_non_niche_skip_counter_resets_after_full_niche_watch(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    handle = "plaincreator"
    frames = [
        _reel_frame(handle, f"Premier League football highlight {i}", author_label=f"randomchef, {handle}")
        for i in range(3)
    ] + [
        _reel_frame(handle, "Hololive clip one #hololive"),
    ] + [
        _reel_frame(handle, f"Premier League football highlight {i + 3}", author_label=f"randomchef, {handle}")
        for i in range(4)
    ] + [
        _reel_frame(handle, "Hololive clip two #hololive"),
    ]
    screen = _LongSessionIgScreen(clock, account_rows=[handle], creator_reels={handle: frames})
    screen.state = "seed_watch"
    screen.current_profile = handle
    driver, events = _make_driver(screen, clock, tmp_path=tmp_path, nsf2_long_session=True)
    worker = InstagramWarmup(driver)

    watched = worker._watch_creator_reels(handle, count=2, deadline=clock.now() + 400.0, seed=True)

    assert watched == 2
    assert screen.reel_idx == 8
    assert sum(1 for e in events if e.get("t") == "seed_watch" and e.get("full_watch")) == 2


def test_seed_history_and_misses_stay_inside_ledger_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv(IG_LOOKALIKE_ROTATION_ENV, "1")
    fake_data = tmp_path / "main_data"
    monkeypatch.setattr(instagram_mod, "Settings", lambda: SimpleNamespace(data_dir=fake_data))
    clock = SimClock(start=0.0)
    screen = _PrismChipScreen(rows_page0=("vestia.zetaa", "zeta.vestias"))
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path)
    worker = InstagramWarmup(driver)

    history = worker._seed_history_path()
    miss_history = worker._seed_miss_history_path()
    assert history == tmp_path / "recent_seeds.json"
    assert miss_history == tmp_path / "instagram_seed_misses.json"

    worker._record_seed_history(ROBOCO)
    assert worker._open_seed_accounts(screen.elements()) is True
    target = SeedTarget(query="Vestia Zeta", handle="vestiazeta")
    found = worker._find_seed_account(
        target, {"vestiazeta", ROBOCO}, set(), deadline=clock.now() + 60.0, remember_miss=True,
    )
    assert found is None
    assert "robocosan_hololive" in recent_seeded_handles(
        "instagram", ledger_path=tmp_path / "recent_seeds.json",
    )
    assert "vestiazeta" in recent_seeded_handles(
        "instagram", ledger_path=tmp_path / "instagram_seed_misses.json",
    )
    assert not (tmp_path / "recent_seed_misses.json").exists()
    assert not fake_data.exists()

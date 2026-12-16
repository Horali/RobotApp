"""Unit tests for Instagram For you / Features search-stream grid and swipe fingerprint."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.window import WIB


def _el(suffix: str, bounds: tuple[int, int, int, int], **kwargs: Any) -> Element:
    return Element(resource_id=f"com.instagram.android:id/{suffix}", bounds=bounds, **kwargs)


def _search_screen_for_you(*, tiles_below_fold: bool = False, with_tabs: bool = True) -> list[Element]:
    els: list[Element] = []
    if with_tabs:
        els.extend([
            _el("action_bar_search_edit_text", (168, 129, 1020, 261), text="hololive", clickable=True),
            _el("igds_prism_chip_label", (84, 299, 212, 347), text="For you", clickable=True, selected=True),
            _el("igds_prism_chip_label", (308, 299, 472, 347), text="Accounts", clickable=True, selected=False),
            _el("igds_prism_chip_label", (568, 299, 719, 347), text="Features", clickable=True, selected=False),
            _el("igds_prism_chip_label", (815, 299, 916, 347), text="Audio", clickable=True, selected=False),
            _el("igds_prism_chip_label", (1012, 299, 1080, 347), text="Tags", clickable=True, selected=False),
        ])
    y = 646
    if with_tabs:
        for _ in range(5):
            els.append(_el("row_search_user_container", (2, y, 1079, y + 174), clickable=True))
            y += 176
    tile_y1 = 2199 if tiles_below_fold else 1526
    els.extend([
        _el(
            "grid_card_layout_container",
            (2, tile_y1, 539, tile_y1 + 671),
            desc="Reel by hololive (English) at row 9, column 1",
            clickable=True,
        ),
        _el(
            "grid_card_layout_container",
            (541, tile_y1, 1078, tile_y1 + 671),
            desc="Reel by cooking fan at row 9, column 2",
            clickable=True,
        ),
    ])
    return els


def _reel_frame(handle: str, caption: str, *, scrubber_ms: int = 1200) -> list[Element]:
    return [
        _el("clips_media_component", (0, 108, 1080, 2196), desc=f"Reel by {handle}. Double tap to play or pause."),
        _el("clips_author_username", (180, 1900, 550, 1955), text=handle, clickable=True),
        _el("clips_caption_text", (48, 2000, 900, 2125), text=caption),
        _el("like_button", (960, 1300, 1050, 1420), desc="Like", clickable=True),
        _el("scrubber", (0, 2240, 1080, 2260), text=str(scrubber_ms), desc="Seekbar"),
    ]


class _IgSearchPhone(FakePhone):
    def __init__(self, screen: Any) -> None:
        super().__init__(guard=fake_warmup_guard())
        self._screen = screen

    def fore_app(self) -> tuple[str, int]:
        return ("com.instagram.android", 11)

    def focused_window(self) -> str:
        return "com.instagram.android/.MainActivity"

    def shell(self, command: str, timeout: int = 60) -> str:
        res = super().shell(command, timeout=timeout)
        if command.strip() == "input keyevent 66":
            self._screen.state = "results"
        return res


class _IgForYouStreamScreen(FakeScreen):
    def __init__(self, *, tiles_below_fold: bool = False) -> None:
        super().__init__()
        self.state = "home"
        self.tiles_below_fold = tiles_below_fold
        self.scrolled_results = False
        self.tapped_labels: list[str] = []
        self.player_idx = 0
        self.players = [
            _reel_frame("hololiveproduction_en", "#hololive #vtuber live clip!"),
            _reel_frame("moricalliope_official", "#hololive #moricalliope music"),
            _reel_frame("kureijiollie", "#hololive #vtuber highlight"),
        ]

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "home":
            return [
                Element(text="Search and explore", desc="Search and explore", bounds=(216, 2210, 432, 2340), clickable=True),
            ]
        if self.state == "search_input":
            return [
                _el("action_bar_search_edit_text", (168, 129, 1020, 261), clickable=True, text=""),
            ]
        if self.state == "results":
            return _search_screen_for_you(tiles_below_fold=self.tiles_below_fold and not self.scrolled_results)
        if self.state == "scrolled_results_no_tabs":
            return _search_screen_for_you(tiles_below_fold=False, with_tabs=False)
        if self.state == "player":
            return self.players[self.player_idx]
        return []

    def tap(self, element: Element) -> None:
        super().tap(element)
        label = element.desc or element.text or element.resource_id
        self.tapped_labels.append(label)
        if element.says("Search and explore"):
            self.state = "search_input"
        elif element.resource_id.endswith(":id/grid_card_layout_container"):
            self.state = "player"

    def swipe_curve(self, plan: Any) -> None:
        super().swipe_curve(plan)
        if self.state == "results":
            self.scrolled_results = True
        elif self.state == "player" and self.player_idx + 1 < len(self.players):
            self.player_idx += 1

    def press_back(self) -> None:
        super().press_back()
        if self.state == "player":
            self.state = "scrolled_results_no_tabs"


def _make_driver(
    screen: FakeScreen,
    clock: SimClock,
    tmp_path: Path,
    *,
    watch_time_s: int = 120,
) -> tuple[InstagramWarmup, WarmupSessionDriver, list[dict[str, Any]]]:
    phone = _IgSearchPhone(screen)
    spec = build_vtubers_spec("instagram", queries=["hololive"], watch_time_s=watch_time_s, day_index=1, test_mode=False)
    spec.search_stream = True
    spec.niche_searches = 1
    spec.account_handle = "horalixscripts8"
    spec.own_handles = {"horalixscripts8"}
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
    return InstagramWarmup(driver), driver, events


def test_ig_search_stream_uses_for_you_reel_grid_without_reels_tab(tmp_path: Path) -> None:
    clock = SimClock()
    screen = _IgForYouStreamScreen(tiles_below_fold=False)
    worker, driver, events = _make_driver(screen, clock, tmp_path)

    ok = worker._run_search_stream()

    assert ok is True
    items = [e for e in events if e.get("t") == "search_stream_item"]
    assert len(items) >= 2
    assert any("Reel by hololive (English)" in lbl for lbl in screen.tapped_labels)
    assert not any("row_search_user_container" in lbl for lbl in screen.tapped_labels)
    assert driver.watch_stats()["niche"] >= 2


def test_ig_search_stream_scrolls_when_for_you_tiles_below_fold(tmp_path: Path) -> None:
    clock = SimClock()
    screen = _IgForYouStreamScreen(tiles_below_fold=True)
    worker, driver, events = _make_driver(screen, clock, tmp_path, watch_time_s=70)

    ok = worker._run_search_stream()

    assert ok is True
    assert screen.scrolled_results is True
    assert any(e.get("t") == "search_stream_item" and e.get("kind") == "niche" for e in events)
    assert driver.watch_s > 0


def test_feed_fingerprint_ignores_volatile_scrubber_and_dvc(tmp_path: Path) -> None:
    clock = SimClock()
    screen = _IgForYouStreamScreen()
    screen.state = "player"
    _, driver, _ = _make_driver(screen, clock, tmp_path)

    fp1 = driver._feed_fingerprint()
    screen.players[0] = _reel_frame("hololiveproduction_en", "#hololive #vtuber live clip!", scrubber_ms=9800)
    fp2 = driver._feed_fingerprint()

    assert fp1 is not None
    assert fp1 == fp2


def test_ig_search_stream_excludes_follow_overlap_and_marks_swiped_creator(tmp_path: Path) -> None:
    clock = SimClock()

    class _OverlapScreen(_IgForYouStreamScreen):
        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.state == "results":
                els = [
                    _el("action_bar_search_edit_text", (168, 129, 1020, 261), text="hololive", clickable=True),
                    _el("igds_prism_chip_label", (84, 299, 212, 347), text="For you", clickable=True, selected=True),
                    _el("row_search_user_follow_button", (743, 600, 1031, 700), text="Follow", desc="Follow x", clickable=True),
                    _el("grid_card_layout_container", (541, 620, 1078, 1200), desc="Reel by Overlapping at row 1, column 2", clickable=True),
                    _el("grid_card_layout_container", (2, 800, 539, 1450), desc="Reel by hololive (English) at row 2, column 1", clickable=True),
                    _el("grid_card_layout_container", (541, 800, 1078, 1450), desc="Reel by Mori Calliope at row 2, column 2", clickable=True),
                    _el("grid_card_layout_container", (2, 1800, 539, 2320), desc="Reel by Bottom Hidden at row 3, column 1", clickable=True),
                    _el("bottom_search_card_view", (45, 1995, 1035, 2295), clickable=True),
                ]
                return els
            return super().elements(force_ocr=force_ocr)

    screen = _OverlapScreen()
    worker, driver, events = _make_driver(screen, clock, tmp_path, watch_time_s=90)

    assert worker._run_search_stream() is True
    assert not any("Overlapping" in lbl or "Bottom Hidden" in lbl for lbl in screen.tapped_labels)
    assert any("Reel by hololive (English)" in lbl for lbl in screen.tapped_labels)
    # Swiped from hololiveproduction_en to moricalliope_official -> Mori Calliope grid card should not be tapped
    assert not any("Reel by Mori Calliope" in lbl for lbl in screen.tapped_labels)


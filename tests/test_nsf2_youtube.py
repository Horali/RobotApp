"""Offline tests for YouTube NSF2 fixes (r3b_yt cards, 2x2 Litho grid, opt-in 1-search long session)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver
from robotapp.warmup.first_post import S11_GATE_REPAIRS_ENV
from robotapp.warmup.nichebench import GuardedScreen
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.search_budget import summary
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB

_NOW = datetime(2026, 12, 15, 2, 0, tzinfo=WIB)
_LITHO_TILE_BOUNDS = (
    (0, 254, 539, 1172),
    (541, 254, 1080, 1172),
    (0, 1176, 539, 2142),
    (541, 1176, 1080, 2142),
)


class _OfflineYouTubePhone(FakePhone):
    """Minimal offline phone wired to a stateful YouTube screen without ADB."""

    def __init__(self, screen: Any) -> None:
        super().__init__(guard=fake_warmup_guard())
        self._screen = screen

    def fore_app(self) -> tuple[str, int]:
        return ("com.google.android.youtube", 11)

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
    watch_time_s: int = 900,
    queries: list[str] | None = None,
    seed_and_steer: bool = True,
    search_stream: bool = False,
    test_mode: bool = False,
    must_finish_by: datetime | None = None,
    nsf2_long_session: bool = False,
) -> tuple[WarmupSessionDriver, list[dict[str, Any]]]:
    phone = _OfflineYouTubePhone(screen)
    spec = build_vtubers_spec(
        "youtube",
        queries=queries if queries is not None else ["hololive"],
        watch_time_s=watch_time_s,
        test_mode=test_mode,
    )
    spec.seed_and_steer = seed_and_steer
    spec.search_stream = search_stream
    spec.must_finish_by = must_finish_by
    spec.recovery_flag_path = tmp_path / "recovery.json"
    spec.targets["likes"] = 5
    spec.targets["subscribes"] = 5
    spec.targets["comments"] = 2
    spec.day_index = 2
    spec.engage_after_s = 0.0
    events: list[dict[str, Any]] = []
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: _NOW + timedelta(seconds=clock.now()),
        search_ledger_path=tmp_path / "live_search_ledger.json",
    )
    driver.rng.seed(7)
    driver.nsf2_long_session = nsf2_long_session  # type: ignore[attr-defined]
    return driver, events


# ---------------------------------------------------------------------------
# 1. r3b_yt screen-0036: _video_cards acceptance + strict safety negatives
# ---------------------------------------------------------------------------


def test_video_cards_accepts_embedded_go_to_channel_84s_and_rejects_unsafe(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = FakeScreen()
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path, watch_time_s=300, test_mode=True)
    worker = YouTubeWarmup(driver)

    elements = [
        # Valid 84s card matching r3b_yt screen-0036:
        Element(
            desc="KSON and Komori First Collab - 1 minute, 24 seconds - Go to channel - Ahoy VTuber Ch. - 154 views - 8 hours ago - play video",
            bounds=(0, 600, 1080, 913),
            clickable=True,
        ),
        # Nested small action inside the valid card:
        Element(desc="Action menu", bounds=(1005, 624, 1059, 678), clickable=True),
        # Nested large clickable action strictly enclosed inside the valid card:
        Element(
            desc="KSON and Komori First Collab - 1 minute, 24 seconds - Go to channel - Ahoy VTuber Ch. - play video",
            bounds=(40, 640, 900, 880),
            clickable=True,
        ),
        # Too short (61s < 65s threshold):
        Element(
            desc="Hololive Favorite Clip - 1 minute, 1 second - Go to channel - Ahoy VTuber Ch. - 8.6 thousand views - 1 day ago - play video",
            bounds=(0, 920, 1080, 1230),
            clickable=True,
        ),
        # Standalone Go to channel (must reject):
        Element(
            desc="Go to channel Ahoy VTuber Ch. - 2 minutes, 10 seconds - play video",
            bounds=(0, 1240, 1080, 1480),
            clickable=True,
        ),
        # Sponsored card (must reject):
        Element(
            desc="Sponsored Game Ad - 2 minutes, 15 seconds - play video",
            bounds=(0, 1490, 1080, 1730),
            clickable=True,
        ),
        # Install card (must reject):
        Element(
            desc="VTuber RPG - 3 minutes, 0 seconds - Install - play video",
            bounds=(0, 1740, 1080, 1960),
            clickable=True,
        ),
        # Download card (must reject):
        Element(
            desc="Free App Download - 2 minutes, 30 seconds - Download - play video",
            bounds=(0, 1970, 1080, 2110),
            clickable=True,
        ),
    ]

    cards = worker._video_cards(elements, 1080, 2460)
    assert len(cards) == 1
    assert cards[0].bounds == (0, 600, 1080, 913)
    assert "1 minute, 24 seconds" in cards[0].desc


# ---------------------------------------------------------------------------
# 2. postland_yt_stream screen-0028: 2x2 Litho grid + safety negatives
# ---------------------------------------------------------------------------


class _LithoTestScreen(FakeScreen):
    """Models screen-0028 2x2 Litho grid with duplicated child nodes, overlays, OCR, and player states."""

    def __init__(
        self,
        *,
        query_text: str = "hololive",
        extra_elements: list[Element] | None = None,
        ocr_elements: list[Element] | None = None,
        duplicate_children: bool = True,
        player_valid: bool = True,
        player_creator: str = "@hololiveEnglish",
        player_caption: str = "Hololive EN highlight #hololive #vtuber",
        player_ocr_only: bool = False,
    ) -> None:
        super().__init__()
        self.state = "litho_grid"
        self.query_text = query_text
        self.extra_elements = list(extra_elements or [])
        self.ocr_elements = list(ocr_elements or [])
        self.duplicate_children = duplicate_children
        self.player_valid = player_valid
        self.player_creator = player_creator
        self.player_caption = player_caption
        self.player_ocr_only = player_ocr_only
        self.tapped_bounds: list[tuple[int, int, int, int]] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "litho_grid":
            els = [
                Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
                Element(
                    text=self.query_text,
                    resource_id="com.google.android.youtube:id/search_query",
                    bounds=(168, 132, 672, 228),
                    clickable=True,
                ),
                Element(
                    desc="Clear",
                    resource_id="com.google.android.youtube:id/search_clear",
                    bounds=(672, 108, 816, 252),
                    clickable=True,
                ),
                Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
                Element(
                    resource_id="com.google.android.youtube:id/results",
                    bounds=(0, 252, 1080, 2196),
                    clickable=False,
                ),
                Element(bounds=(0, 252, 1080, 1174), clickable=False),
                Element(bounds=(0, 1174, 1080, 2144), clickable=False),
            ]
            for b in _LITHO_TILE_BOUNDS:
                els.append(Element(bounds=b, clickable=False, enabled=True))
                if self.duplicate_children:
                    els.append(Element(bounds=b, clickable=False, enabled=True))
            els.extend(self.extra_elements)
            els.extend([
                Element(
                    resource_id="com.google.android.youtube:id/pivot_bar",
                    bounds=(0, 2196, 1080, 2340),
                    clickable=False,
                ),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
                Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=False),
                Element(desc="You", bounds=(810, 2196, 1080, 2340), clickable=True, selected=False),
            ])
            if force_ocr and self.ocr_elements:
                els.extend(self.ocr_elements)
            return els
        if self.state == "shorts_player":
            els: list[Element] = []
            if self.player_valid:
                els.extend([
                    Element(
                        desc="Pause video",
                        resource_id="com.google.android.youtube:id/reel_play_pause_button",
                        bounds=(440, 1050, 640, 1250),
                        clickable=True,
                    ),
                    Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
                ])
            if not self.player_ocr_only or force_ocr:
                if self.player_creator:
                    els.append(Element(text=self.player_creator, bounds=(48, 1780, 600, 1840), clickable=True))
                if self.player_caption:
                    els.append(Element(text=self.player_caption, bounds=(48, 1860, 780, 1960), clickable=False))
            return els
        return []

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element) and self.state == "litho_grid":
            self.tapped_bounds.append(target.bounds)
            self.state = "shorts_player"
        return True

    def press_back(self) -> None:
        if self.state == "shorts_player":
            self.state = "litho_grid"


def test_litho_grid_deduplicates_duplicated_nodes_and_uses_ocr_safety(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    ocr_els = [
        Element(text="Sponsored Install Now", bounds=(20, 400, 480, 480), clickable=False),
        Element(text="Hololive EN Karaoke", bounds=(560, 400, 1020, 480), clickable=False),
        Element(text="Hololive ID Moment", bounds=(20, 1400, 480, 1480), clickable=False),
    ]
    screen = _LithoTestScreen(ocr_elements=ocr_els, duplicate_children=True)
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path, search_stream=True, seed_and_steer=False, test_mode=True)
    worker = YouTubeWarmup(driver)

    tiles = worker._litho_shorts_grid_tiles(screen.elements(), 1080, 2460, expected_query="hololive")
    assert tiles is not None
    # Top-left tile rejected due to OCR "Sponsored Install Now"; remaining 3 deduplicated tiles kept:
    assert len(tiles) == 3
    assert all(t.element.bounds != _LITHO_TILE_BOUNDS[0] for t in tiles)
    assert any("hololive en karaoke" in t.label for t in tiles)


@pytest.mark.parametrize(
    "case,kwargs,expected_query",
    [
        ("wrong_query", {"query_text": "cooking"}, "hololive"),
        ("empty_expected_query", {"query_text": "hololive"}, ""),
        (
            "sponsored_in_results",
            {"extra_elements": [Element(text="Sponsored", bounds=(40, 300, 300, 360), clickable=False)]},
            "hololive",
        ),
        (
            "paid_partnership_in_results",
            {"extra_elements": [Element(text="Paid partnership", bounds=(40, 300, 400, 360), clickable=False)]},
            "hololive",
        ),
        (
            "ambiguous_overlay_open_with",
            {"extra_elements": [Element(text="Open with", bounds=(200, 900, 800, 1000), clickable=False)]},
            "hololive",
        ),
        (
            "filter_dialog_still_open",
            {
                "extra_elements": [
                    Element(
                        resource_id="com.google.android.youtube:id/filter_dialog_content",
                        bounds=(60, 400, 1020, 1800),
                        clickable=False,
                    )
                ]
            },
            "hololive",
        ),
        (
            "ocr_overlay_play_store",
            {"ocr_elements": [Element(text="Google Play Store", bounds=(200, 900, 800, 1000), clickable=False)]},
            "hololive",
        ),
    ],
)
def test_litho_grid_rejects_unverified_overlays_ads_and_mismatched_query(
    tmp_path: Path, case: str, kwargs: dict[str, Any], expected_query: str,
) -> None:
    clock = SimClock(start=0.0)
    screen = _LithoTestScreen(**kwargs)
    driver, _ = _make_driver(screen, clock, tmp_path=tmp_path, search_stream=True, seed_and_steer=False, test_mode=True)
    worker = YouTubeWarmup(driver)

    tiles = worker._litho_shorts_grid_tiles(screen.elements(), 1080, 2460, expected_query=expected_query)
    assert tiles is None, f"Litho grid must reject case={case}"


def test_litho_search_stream_requires_verified_player_and_creator_and_uses_ocr_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Negative: blank creator on Litho tile (even with verified player) must not watch
    clock1 = SimClock(start=0.0)
    screen1 = _LithoTestScreen(player_valid=True, player_creator="", player_caption="Hololive clip #hololive")
    driver1, events1 = _make_driver(
        screen1, clock1, tmp_path=tmp_path / "no_creator", watch_time_s=90,
        search_stream=True, seed_and_steer=False, test_mode=True,
    )
    worker1 = YouTubeWarmup(driver1)
    monkeypatch.setattr(worker1, "_submit_results_query", lambda _q: screen1.elements())
    monkeypatch.setattr(worker1, "_open_channel_filter", lambda _els, _h, label="Shorts": True)

    assert worker1._run_search_stream() is False
    assert driver1.watch_s == 0
    assert not any(e.get("t") == "search_stream_item" for e in events1)

    # Positive: blank accessibility player metadata recovered safely via OCR
    clock2 = SimClock(start=0.0)
    screen2 = _LithoTestScreen(player_valid=True, player_ocr_only=True)
    driver2, events2 = _make_driver(
        screen2, clock2, tmp_path=tmp_path / "ocr_ok", watch_time_s=90,
        search_stream=True, seed_and_steer=False, test_mode=True,
    )
    worker2 = YouTubeWarmup(driver2)
    monkeypatch.setattr(worker2, "_submit_results_query", lambda _q: screen2.elements())
    monkeypatch.setattr(worker2, "_open_channel_filter", lambda _els, _h, label="Shorts": True)

    assert worker2._run_search_stream() is True
    assert driver2.watch_s > 0
    assert any(e.get("t") == "search_stream_item" and e.get("kind") == "niche" for e in events2)


def test_guarded_screen_not_bypassed_for_blank_non_clickable_litho_tile(tmp_path: Path) -> None:
    """GuardedScreen.tap_xy must remain intact and block blank non-clickable coordinates without unsafe bypass."""
    clock = SimClock(start=0.0)
    raw = _LithoTestScreen()
    guarded = GuardedScreen(raw, verify=lambda: None, dump=lambda _els, force_ocr=False: None, allow_writes=False)
    driver, _ = _make_driver(guarded, clock, tmp_path=tmp_path, search_stream=True, seed_and_steer=False, test_mode=True)
    worker = YouTubeWarmup(driver)

    tiles = worker._litho_shorts_grid_tiles(guarded.elements(), 1080, 2460, expected_query="hololive")
    assert tiles is not None and len(tiles) == 4
    with pytest.raises(SessionCutoff) as exc_info:
        driver.safe_tap(tiles[0].element)
    assert exc_info.value.reason_code == "write_guard"


# ---------------------------------------------------------------------------
# 3. Opt-in nsf2_long_session: 1 search -> >=10 distinct Shorts + drift + grid pages + negatives
# ---------------------------------------------------------------------------


class _YouTubeLongSessionScreen(FakeScreen):
    """Stateful YouTube channel screen supporting exact handle verification, fresh grid pages,
    related Shorts chains, drift injection, OCR-only player metadata, and Shorts feed tail.
    """

    def __init__(
        self,
        *,
        channel_handle: str = "@hololiveEnglish",
        channel_title: str = "hololive English",
        hide_channel_handle: bool = False,
        pages: list[list[str]] | None = None,
        chains: dict[str, list[dict[str, Any]]] | None = None,
        player_valid: bool = True,
    ) -> None:
        super().__init__()
        self.state = "home"
        self.channel_handle = channel_handle
        self.channel_title = channel_title
        self.hide_channel_handle = hide_channel_handle
        self.player_valid = player_valid
        self.pages = pages or [
            ["Tile P0-0", "Tile P0-1", "Tile P0-2"],
            ["Tile P1-0", "Tile P1-1", "Tile P1-2"],
        ]
        self.chains = chains or {}
        self.page = 0
        self.active_tile = ""
        self.chain_idx = 0
        self.shorts_tab_selected = False
        self.feed_idx = 0
        self.trace: list[tuple[str, Any]] = []
        self._tile_bounds = (
            (0, 1200, 355, 1780),
            (362, 1200, 717, 1780),
            (724, 1200, 1080, 1780),
        )

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "home":
            return [
                Element(desc="Search", bounds=(816, 108, 960, 252), clickable=True),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
                Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=False),
            ]
        if self.state == "search_edit":
            return [
                Element(
                    text="Search YouTube",
                    resource_id="com.google.android.youtube:id/search_edit_text",
                    bounds=(168, 108, 960, 252),
                    clickable=True,
                ),
            ]
        if self.state == "search_results":
            return [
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
                Element(
                    desc=f"Go to channel {self.channel_title}",
                    text=self.channel_handle,
                    bounds=(40, 460, 1020, 700),
                    clickable=True,
                ),
            ]
        if self.state == "channel":
            els = [
                Element(desc=self.channel_title, bounds=(160, 420, 880, 510), clickable=False),
                Element(desc=f"Subscribe to {self.channel_title}", bounds=(48, 640, 1032, 740), clickable=True),
                Element(desc="Home", bounds=(48, 860, 220, 960), clickable=True, selected=not self.shorts_tab_selected),
                Element(desc="Shorts", bounds=(240, 860, 460, 960), clickable=True, selected=self.shorts_tab_selected),
                Element(desc="Videos", bounds=(480, 860, 700, 960), clickable=True, selected=False),
            ]
            if not self.hide_channel_handle:
                els.append(Element(desc=self.channel_handle, bounds=(220, 530, 680, 600), clickable=False))
            if self.shorts_tab_selected:
                for idx, title in enumerate(self.pages[self.page]):
                    els.append(
                        Element(
                            desc=f"{title} - play Short",
                            bounds=self._tile_bounds[idx % len(self._tile_bounds)],
                            clickable=True,
                        )
                    )
            return els
        if self.state == "shorts_player":
            chain = self.chains.get(self.active_tile, [])
            if not chain:
                return []
            clip = chain[min(self.chain_idx, len(chain) - 1)]
            els = []
            if self.player_valid and clip.get("valid_player", True):
                els.extend([
                    Element(
                        desc="Pause video",
                        resource_id="com.google.android.youtube:id/reel_play_pause_button",
                        bounds=(440, 1050, 640, 1250),
                        clickable=True,
                    ),
                    Element(desc="like this video", bounds=(920, 1300, 1040, 1420), clickable=True),
                    Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
                ])
            if not clip.get("ocr_only") or force_ocr:
                if clip.get("creator"):
                    els.append(Element(text=clip["creator"], bounds=(48, 1780, 640, 1840), clickable=True))
                if clip.get("caption"):
                    els.append(Element(text=clip["caption"], bounds=(48, 1860, 820, 1960), clickable=False))
            return els
        if self.state == "shorts_feed":
            return [
                Element(
                    desc="Pause video",
                    resource_id="com.google.android.youtube:id/reel_play_pause_button",
                    bounds=(440, 1050, 640, 1250),
                    clickable=True,
                ),
                Element(text=f"@hololiveEnglish", bounds=(48, 1780, 640, 1840), clickable=True),
                Element(text=f"Feed Hololive Short {self.feed_idx} #hololive", bounds=(48, 1860, 820, 1960), clickable=False),
                Element(desc="like this video", bounds=(920, 1300, 1040, 1420), clickable=True),
                Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
            ]
        return []

    def type_text(self, text: str, index: int = 0) -> None:
        self.trace.append(("search", text))

    def on_submit(self) -> None:
        if self.state == "search_edit":
            self.state = "search_results"

    def tap(self, target: Element | str) -> bool:
        if not isinstance(target, Element):
            return True
        if self.state == "home" and target.says("Search"):
            self.state = "search_edit"
        elif self.state == "home" and target.says("Shorts"):
            self.trace.append(("open_feed", "Shorts"))
            self.state = "shorts_feed"
        elif self.state == "search_results" and "go to channel" in (target.desc or "").casefold():
            self.trace.append(("open_channel", self.channel_handle))
            self.state = "channel"
        elif self.state == "channel" and target.says("Shorts"):
            self.shorts_tab_selected = True
            self.trace.append(("tab", "Shorts"))
        elif self.state == "channel" and "play short" in (target.desc or "").casefold():
            tile_name = target.desc.replace(" - play Short", "")
            self.active_tile = tile_name
            self.chain_idx = 0
            self.state = "shorts_player"
            self.trace.append(("tile", tile_name))
        elif self.state == "channel" and "subscribe" in (target.desc or "").casefold():
            self.trace.append(("FORBIDDEN_WRITE", target.desc))
        elif self.state in ("shorts_player", "shorts_feed") and "like" in (target.desc or "").casefold():
            self.trace.append(("FORBIDDEN_WRITE", target.desc))
        return True

    def swipe_curve(self, _plan: Any) -> None:
        if self.state == "shorts_player":
            self.chain_idx += 1
            self.trace.append(("swipe_chain", self.chain_idx))
        elif self.state == "channel":
            if self.page + 1 < len(self.pages):
                self.page += 1
            self.trace.append(("scroll_grid", self.page))
        elif self.state == "shorts_feed":
            self.feed_idx += 1

    def press_back(self) -> None:
        if self.state == "shorts_player":
            self.state = "channel"
            self.trace.append(("back_to_channel", self.page))
        elif self.state == "channel":
            self.state = "search_results"
        elif self.state == "search_results":
            self.state = "home"


def _make_clip(idx: int, *, creator: str = "@hololiveEnglish", caption: str | None = None, ocr_only: bool = False, valid_player: bool = True) -> dict[str, Any]:
    return {
        "creator": creator,
        "caption": caption if caption is not None else f"Hololive EN Clip #{idx} #hololive #vtuber",
        "ocr_only": ocr_only,
        "valid_player": valid_player,
    }


def test_long_session_one_search_watches_10_plus_with_chain_drift_recovery_grid_pages_and_ocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1 logged search -> verified allowlisted handle -> 10+ distinct Shorts across chain, drift recovery,
    OCR fallback, and fresh grid pages, with 0 writes and room left for feed.
    """
    chains = {
        # Tile P0-0: 3 real creator Shorts (1 via OCR fallback), then 2 off-niche/wrong-creator drift items -> triggers recovery!
        "Tile P0-0": [
            _make_clip(1),
            _make_clip(2, ocr_only=True),
            _make_clip(3),
            _make_clip(99, creator="@randomchef", caption="Pasta recipe #cooking"),
            _make_clip(100, creator="@othervtuber", caption="Hololive reaction #hololive"),
        ],
        # Tile P0-1: 3 more distinct creator Shorts, then duplicate of Clip #1 -> returns to grid!
        "Tile P0-1": [_make_clip(4), _make_clip(5), _make_clip(6), _make_clip(1)],
        # Tile P0-2: 2 more distinct creator Shorts, then duplicate -> exhausts page 0 -> scrolls to fresh page 1!
        "Tile P0-2": [_make_clip(7), _make_clip(8), _make_clip(7)],
        # Fresh page 1 Tile P1-0: 4 more distinct creator Shorts (reaches 10+!)
        "Tile P1-0": [_make_clip(9), _make_clip(10), _make_clip(11), _make_clip(12)],
    }
    clock = SimClock(start=0.0)
    screen = _YouTubeLongSessionScreen(chains=chains)
    driver, events = _make_driver(
        screen, clock, tmp_path=tmp_path, watch_time_s=900,
        seed_and_steer=True, search_stream=False, test_mode=False,
        must_finish_by=_NOW + timedelta(seconds=1200),
        nsf2_long_session=True,
    )
    worker = YouTubeWarmup(driver)
    monkeypatch.setattr(worker.poster, "_open", lambda: None)
    monkeypatch.setattr(worker, "_read_you_channel_and_handle", lambda: ("VTubers Clips", "@vtubersclips90"))

    res = worker.run()

    assert res.ok
    search_events = [e for e in events if e.get("t") == "search"]
    assert len(search_events) == 1 and search_events[0]["ok"] is True
    assert summary(driver.search_ledger_path, driver.wall_clock())["youtube"]["today_count"] == 1

    profile_events = [e for e in events if e.get("t") == "seed_profile"]
    assert len(profile_events) == 1 and profile_events[0]["ok"] is True
    assert profile_events[0]["actual"] == "hololiveenglish"

    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) >= 10
    assert all(e["full_watch"] is True and e["kind"] == "short" for e in seed_watches)
    assert any(e.get("t") == "seed_drift" for e in events), "Drift recovery must fire without a new search"
    assert ("scroll_grid", 1) in screen.trace, "Must scroll to a fresh grid page when page 0 exhausts"
    assert ("open_feed", "Shorts") in screen.trace, "Must leave room for Shorts feed after seed phase"
    assert driver.writes == 0 and not any(t[0] == "FORBIDDEN_WRITE" for t in screen.trace)


def test_long_session_rejects_unverified_handle_and_never_invents_player(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Hidden handle (display title only) must be rejected even if S11_GATE_REPAIRS_ENV=1
    monkeypatch.setenv(S11_GATE_REPAIRS_ENV, "1")
    clock1 = SimClock(start=0.0)
    screen1 = _YouTubeLongSessionScreen(hide_channel_handle=True, chains={"Tile P0-0": [_make_clip(1)]})
    driver1, events1 = _make_driver(
        screen1, clock1, tmp_path=tmp_path / "no_handle", watch_time_s=600,
        seed_and_steer=True, test_mode=False, nsf2_long_session=True,
    )
    worker1 = YouTubeWarmup(driver1)
    assert worker1._run_seed_phase() is False
    assert not any(e.get("t") == "seed_watch" for e in events1)

    # 2. Invalid player (no player controls) even with creator text must NEVER invent a player
    clock2 = SimClock(start=0.0)
    screen2 = _YouTubeLongSessionScreen(
        player_valid=False,
        chains={"Tile P0-0": [_make_clip(1, valid_player=False)]},
    )
    driver2, events2 = _make_driver(
        screen2, clock2, tmp_path=tmp_path / "no_player", watch_time_s=600,
        seed_and_steer=True, test_mode=False, nsf2_long_session=True,
    )
    worker2 = YouTubeWarmup(driver2)
    assert worker2._run_seed_phase() is False
    assert not any(e.get("t") == "seed_watch" for e in events2)


def test_long_session_never_counts_partial_and_respects_must_finish_by(tmp_path: Path) -> None:
    chains = {"Tile P0-0": [_make_clip(i) for i in range(1, 13)]}
    clock = SimClock(start=0.0)
    screen = _YouTubeLongSessionScreen(chains=chains)
    # Tight must_finish_by: 120s total -> leaves ~100s after tail, enough for ~2 full Shorts, never partial
    deadline_dt = _NOW + timedelta(seconds=120)
    driver, events = _make_driver(
        screen, clock, tmp_path=tmp_path, watch_time_s=900,
        seed_and_steer=True, test_mode=False,
        must_finish_by=deadline_dt, nsf2_long_session=True,
    )
    worker = YouTubeWarmup(driver)
    worker._run_seed_phase()

    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert 1 <= len(seed_watches) < 10
    assert all(e["full_watch"] is True for e in seed_watches)
    assert driver.wall_clock() <= deadline_dt


def test_default_behavior_unchanged_without_nsf2_long_session_flag(tmp_path: Path) -> None:
    chains = {"Tile P0-0": [_make_clip(i) for i in range(1, 13)]}
    clock = SimClock(start=0.0)
    screen = _YouTubeLongSessionScreen(
        pages=[["Tile P0-0", "Tile P0-1", "Tile P0-2"]],
        chains={
            "Tile P0-0": [_make_clip(1)],
            "Tile P0-1": [_make_clip(2)],
            "Tile P0-2": [_make_clip(3)],
        },
    )
    driver, events = _make_driver(
        screen, clock, tmp_path=tmp_path, watch_time_s=900,
        seed_and_steer=True, test_mode=False, nsf2_long_session=False,
    )
    worker = YouTubeWarmup(driver)
    assert worker._run_seed_phase() is True
    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert len(seed_watches) == 3
    assert ("scroll_grid", 1) not in screen.trace

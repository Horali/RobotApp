"""Offline guarded YouTube route tests through an UNMODIFIED real GuardedScreen.

Provenance is kept explicit in every test:
- ``original_capture``: loads real saved JSON dumps from ``postland_yt_stream``
  (screen-0018, screen-0028) and ``r3_yt`` (screen-0030, screen-0038-ocr,
  screen-0052). Never fabricates missing captured transitions.
- ``synthetic_illustrative``: models end-to-end offline transitions through an
  unmodified ``robotapp.warmup.nichebench.GuardedScreen`` to prove the guarded
  fallback route and strict negative rejections.
"""

from __future__ import annotations

import json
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
from robotapp.warmup.youtube_route import (
    _safe_channel_row_target,
    element_fingerprint,
    find_authorized_retained_target,
    is_blank_litho_shorts_grid,
    recover_from_blank_shorts_grid,
)
from robotapp.window import WIB

_NOW = datetime(2026, 12, 15, 2, 0, tzinfo=WIB)
_POSTLAND_YT_DIR = Path(
    r"C:\Users\child\PROJECTS\RobotApp\data\nichebench\20261215-134516-895795-youtube-postland_yt_stream"
)
_R3_YT_DIR = Path(
    r"C:\Users\child\PROJECTS\RobotApp-niche\data\nichebench\20261215-044153-249164-youtube-r3_yt"
)
_LITHO_TILE_BOUNDS = (
    (0, 254, 539, 1172),
    (541, 254, 1080, 1172),
    (0, 1176, 539, 2142),
    (541, 1176, 1080, 2142),
)


def _load_capture_elements(path: Path) -> list[Element]:
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data if isinstance(data, list) else data.get("elements", [])
    out: list[Element] = []
    for item in raw:
        row = dict(item)
        if "bounds" in row and isinstance(row["bounds"], list):
            row["bounds"] = tuple(row["bounds"])
        out.append(Element(**row))
    return out


class _GuardedOfflinePhone(FakePhone):
    """Offline phone wired to a stateful screen and controllable foreground package."""

    def __init__(self, screen: Any, *, fore_package: str = "com.google.android.youtube") -> None:
        super().__init__(guard=fake_warmup_guard())
        self._screen = screen
        self.fore_package = fore_package

    def fore_app(self) -> tuple[str, int]:
        return (self.fore_package, 11)

    def focused_window(self) -> str:
        return f"{self.fore_package}/.MainActivity"

    def shell(self, command: str, timeout: int = 60) -> str:
        res = super().shell(command, timeout=timeout)
        if command.strip() == "input keyevent 66" and hasattr(self._screen, "on_submit"):
            self._screen.on_submit()
        return res


def _wrap_guarded(raw: FakeScreen, *, allow_writes: bool = False) -> GuardedScreen:
    """Wrap a screen in the UNMODIFIED production GuardedScreen (no bypasses)."""
    return GuardedScreen(
        raw,
        verify=lambda: None,
        dump=lambda _els, force_ocr=False: None,
        allow_writes=allow_writes,
    )


def _make_guarded_worker(
    raw: FakeScreen,
    *,
    tmp_path: Path,
    fore_package: str = "com.google.android.youtube",
    allow_writes: bool = False,
    watch_time_s: int = 300,
    queries: list[str] | None = None,
    seed_and_steer: bool = True,
    search_stream: bool = False,
    test_mode: bool = False,
) -> tuple[YouTubeWarmup, WarmupSessionDriver, GuardedScreen, _GuardedOfflinePhone, list[dict[str, Any]]]:
    clock = SimClock(start=0.0)
    guarded = _wrap_guarded(raw, allow_writes=allow_writes)
    phone = _GuardedOfflinePhone(raw, fore_package=fore_package)
    spec = build_vtubers_spec(
        "youtube",
        queries=queries if queries is not None else ["hololive"],
        watch_time_s=watch_time_s,
        test_mode=test_mode,
    )
    spec.seed_and_steer = seed_and_steer
    spec.search_stream = search_stream
    spec.recovery_flag_path = tmp_path / "recovery.json"
    spec.day_index = 2
    spec.engage_after_s = 0.0
    events: list[dict[str, Any]] = []
    driver = WarmupSessionDriver(
        spec,
        phone,
        guarded,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: _NOW + timedelta(seconds=clock.now()),
        search_ledger_path=tmp_path / "live_search_ledger.json",
    )
    driver.rng.seed(7)
    return YouTubeWarmup(driver), driver, guarded, phone, events


class _CaptureBackedScreen(FakeScreen):
    """Stateful screen driven by coordinate hit-testing through GuardedScreen.tap_xy."""

    def __init__(
        self,
        states: dict[str, list[Element]],
        *,
        initial: str,
        ocr_states: dict[str, list[Element]] | None = None,
        back_map: dict[str, str] | None = None,
        tap_rules: list[tuple[str, str, str]] | None = None,
        on_back_callback: Any = None,
    ) -> None:
        super().__init__()
        self.states = states
        self.ocr_states = ocr_states or {}
        self.state = initial
        self.back_map = back_map or {}
        self.tap_rules = tap_rules or []
        self.on_back_callback = on_back_callback
        self.tapped_xy: list[tuple[str, int, int]] = []
        self.back_count = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if force_ocr and self.state in self.ocr_states:
            return list(self.ocr_states[self.state])
        return list(self.states.get(self.state, []))

    def tap_xy(self, x: int, y: int, **kwargs: Any) -> None:
        cur_state = self.state
        self.tapped_xy.append((cur_state, x, y))
        els = self.elements()
        for src_state, needle, dst_state in self.tap_rules:
            if src_state != cur_state:
                continue
            low_needle = needle.casefold()
            for e in els:
                if not (e.enabled and e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]):
                    continue
                lbl = f"{e.text} {e.desc}".casefold()
                if low_needle in lbl:
                    self.state = dst_state
                    return

    def press_back(self) -> None:
        self.back_count += 1
        if self.state in self.back_map:
            self.state = self.back_map[self.state]
        if self.on_back_callback is not None:
            self.on_back_callback(self.state)


def _blank_litho_elements(
    *,
    query: str = "hololive",
    extra: list[Element] | None = None,
) -> list[Element]:
    els = [
        Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
        Element(
            text=query,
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
    if extra:
        els.extend(extra)
    els.extend([
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
        Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=False),
    ])
    return els


def _retained_channel_results(
    *,
    query: str = "hololive",
    extra: list[Element] | None = None,
    include_view_channel: bool = True,
    include_subscribe: bool = True,
) -> list[Element]:
    els = [
        Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
        Element(
            text=query,
            resource_id="com.google.android.youtube:id/search_query",
            bounds=(168, 132, 672, 228),
            clickable=True,
        ),
        Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
        Element(
            resource_id="com.google.android.youtube:id/results",
            bounds=(0, 252, 1080, 2196),
            clickable=False,
        ),
    ]
    if include_subscribe:
        els.append(Element(desc="Subscribe to hololive English.", bounds=(36, 564, 528, 684), clickable=True))
    if include_view_channel:
        els.append(Element(desc="View Channel", bounds=(552, 564, 1044, 684), clickable=True))
    if extra:
        els.extend(extra)
    els.append(Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True))
    return els


def _channel_elements(
    *,
    include_handle: bool = True,
    shorts_selected: bool = True,
    include_tiles: bool = True,
) -> list[Element]:
    els = [
        Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
        Element(desc="hololive English, Verified", bounds=(312, 537, 1032, 726), clickable=False),
        Element(desc="Subscribe to hololive English.", bounds=(48, 1009, 1032, 1129), clickable=True),
        Element(
            desc="Home",
            resource_id="com.google.android.youtube:id/tabs_bar_text_tab_view",
            bounds=(48, 1153, 192, 1297),
            clickable=True,
            selected=not shorts_selected,
        ),
        Element(
            desc="Videos",
            resource_id="com.google.android.youtube:id/tabs_bar_text_tab_view",
            bounds=(192, 1153, 412, 1297),
            clickable=True,
            selected=False,
        ),
        Element(
            desc="Shorts",
            resource_id="com.google.android.youtube:id/tabs_bar_text_tab_view",
            bounds=(412, 1153, 628, 1297),
            clickable=True,
            selected=shorts_selected,
        ),
    ]
    if include_handle:
        els.append(Element(text="@hololiveEnglish", bounds=(313, 748, 963, 796), clickable=False))
    if shorts_selected and include_tiles:
        els.extend([
            Element(
                desc="Hololive EN Milkmaids Clip #hololive, 749 thousand views - play Short",
                bounds=(0, 1465, 358, 2062),
                clickable=True,
            ),
            Element(desc="More actions", bounds=(292, 1489, 346, 1543), clickable=True),
            Element(
                desc="Hololive EN Prank Clip #hololive, 615 thousand views - play Short",
                bounds=(361, 1465, 719, 2062),
                clickable=True,
            ),
        ])
    return els


def _shorts_player_elements(
    *,
    valid_player: bool = True,
    creator: str = "@hololiveEnglish",
    caption: str = "Hololive EN highlight #hololive #vtuber",
) -> list[Element]:
    els: list[Element] = []
    if valid_player:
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
    if creator:
        els.append(Element(text=creator, bounds=(48, 1780, 640, 1840), clickable=True))
    if caption:
        els.append(Element(text=caption, bounds=(48, 1860, 820, 1960), clickable=False))
    return els


# ===========================================================================
# A. ORIGINAL CAPTURE TESTS (provenance: original_capture)
# ===========================================================================


@pytest.mark.skipif(
    not (_POSTLAND_YT_DIR / "screen-0028.json").exists()
    or not (_POSTLAND_YT_DIR / "screen-0018.json").exists(),
    reason="original postland_yt_stream capture not present on disk",
)
def test_original_postland_yt_screen0028_blocked_by_guarded_screen_and_unfiltered_screen0018_has_no_authorized_target(
    tmp_path: Path,
) -> None:
    """Original capture negative: screen-0028 blank Litho tiles trigger GuardedScreen write_guard,
    and backing out to real screen-0018 (HoloSimper Ch. + Members only) yields no authorized target.
    """
    els_0028 = _load_capture_elements(_POSTLAND_YT_DIR / "screen-0028.json")
    els_0018 = _load_capture_elements(_POSTLAND_YT_DIR / "screen-0018.json")

    assert is_blank_litho_shorts_grid(els_0028, (1080, 2460), expected_query="hololive") is True
    assert is_blank_litho_shorts_grid(els_0018, (1080, 2460), expected_query="hololive") is False

    # 1. Prove unmodified GuardedScreen blocks tapping the real screen-0028 blank Litho tile.
    raw_0028 = _CaptureBackedScreen({"grid": els_0028}, initial="grid")
    worker, driver, _, _, _ = _make_guarded_worker(raw_0028, tmp_path=tmp_path / "guard_check")
    tiles = worker._litho_shorts_grid_tiles(driver.screen.elements(), 1080, 2460, expected_query="hololive")
    assert tiles is not None and len(tiles) == 4
    with pytest.raises(SessionCutoff) as exc_info:
        driver.safe_tap(tiles[0].element)
    assert exc_info.value.reason_code == "write_guard"
    assert raw_0028.tapped_xy == []

    # 2. Prove backing out to real screen-0018 refuses non-allowlisted HoloSimper Ch. & Members-only cards.
    raw_back = _CaptureBackedScreen(
        {"grid": els_0028, "retained": els_0018},
        initial="grid",
        back_map={"grid": "retained"},
    )
    worker2, _, _, _, _ = _make_guarded_worker(raw_back, tmp_path=tmp_path / "back_to_0018")
    res = recover_from_blank_shorts_grid(
        worker2,
        expected_query="hololive",
        allow_channel_refilter=False,
        provenance="original_capture:postland_yt_stream",
    )
    assert res.ok is False
    assert res.backed_out is True
    assert res.reason == "no_authorized_target"
    assert res.verified_handle == ""
    assert res.player_verified is False
    assert res.search_credit is False
    assert raw_back.tapped_xy == [], "Must never tap blank tiles or unauthorized channels"


@pytest.mark.skipif(
    not (_R3_YT_DIR / "screen-0030.json").exists()
    or not (_R3_YT_DIR / "screen-0038-ocr.json").exists()
    or not (_R3_YT_DIR / "screen-0052.json").exists(),
    reason="original r3_yt capture not present on disk",
)
def test_original_r3_yt_guarded_channel_and_shorts_tab_blocks_subscribe_and_never_fakes_missing_player(
    tmp_path: Path,
) -> None:
    """Original capture proof on r3_yt:
    - screen-0030: GuardedScreen blocks Subscribe, allows View Channel.
    - screen-0052: GuardedScreen blocks Subscribe (historical r3_yt write_guard), allows clickable Shorts tiles.
    - Missing captured player after screen-0052: verify_player=True MUST fail closed with search_credit=False.
    """
    els_0030 = _load_capture_elements(_R3_YT_DIR / "screen-0030.json")
    els_0038_ocr = _load_capture_elements(_R3_YT_DIR / "screen-0038-ocr.json")
    els_0052 = _load_capture_elements(_R3_YT_DIR / "screen-0052.json")

    # 1. On real r3_yt screen-0030: Subscribe is blocked; View Channel is selected and allowed.
    raw_30 = _CaptureBackedScreen({"res": els_0030}, initial="res")
    worker30, driver30, _, _, _ = _make_guarded_worker(raw_30, tmp_path=tmp_path / "r3_30")
    sub_30 = next(e for e in els_0030 if "subscribe to hololive english" in (e.desc or "").casefold())
    with pytest.raises(SessionCutoff) as exc30:
        driver30.safe_tap(sub_30)
    assert exc30.value.reason_code == "write_guard"

    target = find_authorized_retained_target(
        worker30, els_0030, expected_query="hololive", filtered=True
    )
    assert target is not None
    assert target.kind == "channel"
    assert target.handle == "hololiveenglish"
    assert target.element.says("View Channel")
    assert driver30.safe_tap(target.element) is True

    # 2. On real r3_yt screen-0052: Subscribe triggers write_guard; 6 clickable Shorts tiles pass GuardedScreen.
    raw_52 = _CaptureBackedScreen({"ch": els_0052}, initial="ch")
    worker52, driver52, _, _, _ = _make_guarded_worker(raw_52, tmp_path=tmp_path / "r3_52")
    sub_52 = next(e for e in els_0052 if "subscribe to hololive english" in (e.desc or "").casefold())
    with pytest.raises(SessionCutoff) as exc52:
        driver52.safe_tap(sub_52)
    assert exc52.value.reason_code == "write_guard"

    tiles = worker52._channel_shorts_tiles(els_0052, 1080, 2460, min_tile_top=1297)
    assert len(tiles) == 6
    assert all(t.bounds[1] >= 1465 and "play short" in t.desc.casefold() for t in tiles)
    assert driver52.safe_tap(tiles[0]) is True

    # 3. Real capture boundary: r3_yt has NO captured Shorts player frame after screen-0052.
    #    Provenance: screen-0028 (postland_yt_stream) -> screen-0030 -> screen-0052 (with screen-0038-ocr header),
    #    with tapping a Shorts tile staying on screen-0052 (no fabricated player).
    els_0028 = _load_capture_elements(_POSTLAND_YT_DIR / "screen-0028.json")
    raw_boundary = _CaptureBackedScreen(
        {"grid": els_0028, "retained": els_0030, "channel": els_0052},
        ocr_states={"channel": els_0038_ocr},
        initial="grid",
        back_map={"grid": "retained"},
        tap_rules=[("retained", "view channel", "channel")],
    )
    worker_b, _, _, _, _ = _make_guarded_worker(raw_boundary, tmp_path=tmp_path / "r3_boundary")
    res_no_player = recover_from_blank_shorts_grid(
        worker_b,
        expected_query="hololive",
        verify_player=True,
        provenance="original_capture:r3_yt_no_player_frame",
    )
    assert res_no_player.ok is False
    assert res_no_player.reason == "no_verified_player"
    assert res_no_player.verified_handle == "hololiveenglish"
    assert res_no_player.playable_tiles == 6
    assert res_no_player.player_verified is False
    assert res_no_player.search_credit is False


# ===========================================================================
# B. SYNTHETIC ILLUSTRATIVE GUARDED ROUTE TESTS (provenance: synthetic_illustrative)
# ===========================================================================


def test_synthetic_guarded_recovery_blank_grid_to_channel_shorts_tab_and_verified_player(
    tmp_path: Path,
) -> None:
    """Illustrative offline synthetic route through UNMODIFIED GuardedScreen:
    blank Litho grid -> press_back -> retained same-query results -> View Channel
    -> verified @hololiveEnglish -> Shorts tab -> clickable Shorts tile -> real player.
    """
    raw = _CaptureBackedScreen(
        states={
            "blank_grid": _blank_litho_elements(query="hololive"),
            "retained": _retained_channel_results(query="hololive"),
            "channel_home": _channel_elements(include_handle=True, shorts_selected=False),
            "channel_shorts": _channel_elements(include_handle=True, shorts_selected=True),
            "shorts_player": _shorts_player_elements(valid_player=True),
        },
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
        tap_rules=[
            ("retained", "view channel", "channel_home"),
            ("channel_home", "shorts", "channel_shorts"),
            ("channel_shorts", "play short", "shorts_player"),
        ],
    )
    worker, driver, _, _, _ = _make_guarded_worker(raw, tmp_path=tmp_path)

    res = recover_from_blank_shorts_grid(
        worker,
        expected_query="hololive",
        verify_player=True,
        provenance="synthetic_illustrative",
    )

    assert res.ok is True
    assert res.reason == "shorts_player_verified"
    assert res.route_kind == "channel_shorts_tab"
    assert res.backed_out is True
    assert res.verified_handle == "hololiveenglish"
    assert res.target_tapped is True
    assert res.player_verified is True
    assert res.search_credit is True
    assert res.playable_tiles == 2
    assert raw.back_count == 1
    assert not any(state == "blank_grid" for state, _, _ in raw.tapped_xy), "Must never tap blank grid"
    assert driver.writes == 0


def test_synthetic_guarded_recovery_clickable_shorts_shelf_fallback(tmp_path: Path) -> None:
    """Illustrative offline synthetic route: retained same-query results expose a clickable
    authorized Shorts shelf tile directly (no channel card needed), passing GuardedScreen.
    """
    retained_with_shelf = [
        Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
        Element(
            text="hololive",
            resource_id="com.google.android.youtube:id/search_query",
            bounds=(168, 132, 672, 228),
            clickable=True,
        ),
        Element(
            resource_id="com.google.android.youtube:id/results",
            bounds=(0, 252, 1080, 2196),
            clickable=False,
        ),
        # Unauthorized Short must be ignored:
        Element(
            desc="Random Cooking Clip @randomchef - play Short",
            bounds=(12, 420, 360, 1020),
            clickable=True,
        ),
        # Authorized Short from allowlisted @hololiveEnglish:
        Element(
            desc="Hololive EN Karaoke Clip @hololiveEnglish - play Short",
            bounds=(372, 420, 720, 1020),
            clickable=True,
        ),
    ]
    raw = _CaptureBackedScreen(
        states={
            "blank_grid": _blank_litho_elements(query="hololive"),
            "retained": retained_with_shelf,
            "shorts_player": _shorts_player_elements(valid_player=True),
        },
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
        tap_rules=[("retained", "@hololiveenglish", "shorts_player")],
    )
    worker, driver, _, _, _ = _make_guarded_worker(raw, tmp_path=tmp_path)

    res = recover_from_blank_shorts_grid(
        worker,
        expected_query="hololive",
        verify_player=True,
        allow_channel_refilter=False,
        provenance="synthetic_illustrative",
    )

    assert res.ok is True
    assert res.reason == "shorts_player_verified"
    assert res.route_kind == "shorts_shelf"
    assert res.verified_handle == "hololiveenglish"
    assert res.player_verified is True
    assert res.search_credit is True
    assert driver.writes == 0


def test_synthetic_existing_seed_phase_one_search_channel_route_passes_unmodified_guarded_screen(
    tmp_path: Path,
) -> None:
    """Illustrative offline synthetic check: existing YouTubeWarmup._run_seed_phase() 1-search
    channel route works end-to-end through an UNMODIFIED real GuardedScreen(allow_writes=False).
    """

    class _GuardedSeedPhaseScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.state = "home"
            self.tapped_tiles: list[str] = []

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.state == "home":
                return [
                    Element(desc="Search", bounds=(816, 108, 960, 252), clickable=True),
                    Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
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
            if self.state == "results":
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
                        desc="Go to channel hololive English",
                        text="@hololiveEnglish",
                        bounds=(40, 460, 1020, 700),
                        clickable=True,
                    ),
                ]
            if self.state == "channel_shorts":
                return _channel_elements(include_handle=True, shorts_selected=True)
            if self.state == "shorts_player":
                return _shorts_player_elements(valid_player=True)
            return []

        def on_submit(self) -> None:
            if self.state == "search_edit":
                self.state = "results"

        def tap_xy(self, x: int, y: int, **kwargs: Any) -> None:
            for e in self.elements():
                if not (e.enabled and e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]):
                    continue
                low = f"{e.text} {e.desc}".casefold()
                if self.state == "home" and "search" in low:
                    self.state = "search_edit"
                    return
                if self.state == "results" and "go to channel" in low:
                    self.state = "channel_shorts"
                    return
                if self.state == "channel_shorts" and "play short" in low:
                    self.tapped_tiles.append(e.desc)
                    self.state = "shorts_player"
                    return

        def press_back(self) -> None:
            if self.state == "shorts_player":
                self.state = "channel_shorts"
            elif self.state == "channel_shorts":
                self.state = "results"
            elif self.state == "results":
                self.state = "home"

    raw = _GuardedSeedPhaseScreen()
    worker, driver, _, _, events = _make_guarded_worker(
        raw,
        tmp_path=tmp_path,
        allow_writes=False,
        watch_time_s=120,
        seed_and_steer=True,
        search_stream=False,
        test_mode=True,
    )
    assert worker._run_seed_phase() is True
    assert summary(driver.search_ledger_path, driver.wall_clock())["youtube"]["today_count"] == 1
    assert any(e.get("t") == "seed_profile" and e.get("ok") is True and e.get("actual") == "hololiveenglish" for e in events)
    assert any(e.get("t") == "seed_watch" and e.get("full_watch") is True for e in events)
    assert driver.writes == 0


# ===========================================================================
# C. STRICT NEGATIVE / REJECTION TESTS (never grant credit without real post-state)
# ===========================================================================


@pytest.mark.parametrize(
    "case,fore_pkg,initial_query,retained_els,expected_reason",
    [
        (
            "unrelated_app",
            "com.android.settings",
            "hololive",
            _retained_channel_results(query="hololive"),
            "unrelated_app",
        ),
        (
            "wrong_query_initial",
            "com.google.android.youtube",
            "cooking",
            _retained_channel_results(query="cooking"),
            "wrong_query",
        ),
        (
            "wrong_query_retained",
            "com.google.android.youtube",
            "hololive",
            _retained_channel_results(query="cooking"),
            "wrong_query",
        ),
        (
            "ad_in_retained_results",
            "com.google.android.youtube",
            "hololive",
            _retained_channel_results(
                query="hololive",
                extra=[Element(text="Sponsored", bounds=(40, 320, 280, 380), clickable=False)],
            ),
            "overlay_or_ad",
        ),
        (
            "overlay_open_with",
            "com.google.android.youtube",
            "hololive",
            _retained_channel_results(
                query="hololive",
                extra=[Element(text="Open with", bounds=(200, 900, 800, 1000), clickable=False)],
            ),
            "overlay_or_ad",
        ),
        (
            "overlay_play_store",
            "com.google.android.youtube",
            "hololive",
            _retained_channel_results(
                query="hololive",
                extra=[Element(text="Google Play Store", bounds=(200, 900, 800, 1000), clickable=False)],
            ),
            "overlay_or_ad",
        ),
        (
            "filter_dialog_overlay",
            "com.google.android.youtube",
            "hololive",
            _retained_channel_results(
                query="hololive",
                extra=[
                    Element(
                        resource_id="com.google.android.youtube:id/filter_dialog_content",
                        bounds=(60, 400, 1020, 1800),
                        clickable=False,
                    )
                ],
            ),
            "overlay_or_ad",
        ),
        (
            "protected_control_only_subscribe",
            "com.google.android.youtube",
            "hololive",
            _retained_channel_results(query="hololive", include_view_channel=False, include_subscribe=True),
            "no_authorized_target",
        ),
        (
            "no_evidence_empty_retained",
            "com.google.android.youtube",
            "hololive",
            [],
            "wrong_query",
        ),
    ],
)
def test_guarded_recovery_rejects_wrong_query_unrelated_app_ads_overlays_and_no_evidence(
    tmp_path: Path,
    case: str,
    fore_pkg: str,
    initial_query: str,
    retained_els: list[Element],
    expected_reason: str,
) -> None:
    raw = _CaptureBackedScreen(
        states={
            "blank_grid": _blank_litho_elements(query=initial_query),
            "retained": retained_els,
        },
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
    )
    worker, _, _, _, _ = _make_guarded_worker(raw, tmp_path=tmp_path / case, fore_package=fore_pkg)

    res = recover_from_blank_shorts_grid(
        worker,
        expected_query="hololive",
        verify_player=True,
        allow_channel_refilter=False,
        provenance=f"negative:{case}",
    )
    assert res.ok is False, f"must reject {case}"
    assert res.reason == expected_reason
    assert res.verified_handle == ""
    assert res.player_verified is False
    assert res.search_credit is False
    assert raw.tapped_xy == []


def test_guarded_recovery_rejects_missing_identity_even_with_s11_env_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(S11_GATE_REPAIRS_ENV, "1")
    raw = _CaptureBackedScreen(
        states={
            "blank_grid": _blank_litho_elements(query="hololive"),
            "retained": _retained_channel_results(query="hololive"),
            "channel_no_handle": _channel_elements(include_handle=False, shorts_selected=True),
        },
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
        tap_rules=[("retained", "view channel", "channel_no_handle")],
    )
    worker, _, _, _, _ = _make_guarded_worker(raw, tmp_path=tmp_path)

    res = recover_from_blank_shorts_grid(
        worker,
        expected_query="hololive",
        verify_player=True,
        provenance="negative:missing_identity",
    )
    assert res.ok is False
    assert res.reason == "missing_identity"
    assert res.verified_handle == ""
    assert res.player_verified is False
    assert res.search_credit is False


def test_guarded_recovery_rejects_stale_rows_and_protected_overlap(tmp_path: Path) -> None:
    retained = _retained_channel_results(query="hololive")
    view_el = next(e for e in retained if e.says("View Channel"))
    stale = {element_fingerprint(view_el)}

    # 1. Stale row rejected with 0 taps:
    raw_stale = _CaptureBackedScreen(
        states={"blank_grid": _blank_litho_elements(query="hololive"), "retained": retained},
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
    )
    worker_stale, _, _, _, _ = _make_guarded_worker(raw_stale, tmp_path=tmp_path / "stale")
    res_stale = recover_from_blank_shorts_grid(
        worker_stale,
        expected_query="hololive",
        stale_fingerprints=stale,
        allow_channel_refilter=False,
        provenance="negative:stale_rows",
    )
    assert res_stale.ok is False
    assert res_stale.reason == "stale_rows"
    assert res_stale.search_credit is False
    assert raw_stale.tapped_xy == []

    # 2. Target whose center overlaps a protected Subscribe control is rejected before tap:
    overlapping_retained = _retained_channel_results(
        query="hololive",
        extra=[Element(desc="Subscribe", bounds=(700, 580, 900, 660), clickable=True)],
    )
    raw_prot = _CaptureBackedScreen(
        states={"blank_grid": _blank_litho_elements(query="hololive"), "retained": overlapping_retained},
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
    )
    worker_prot, _, _, _, _ = _make_guarded_worker(raw_prot, tmp_path=tmp_path / "protected_overlap")
    res_prot = recover_from_blank_shorts_grid(
        worker_prot,
        expected_query="hololive",
        allow_channel_refilter=False,
        provenance="negative:protected_overlap",
    )
    assert res_prot.ok is False
    assert res_prot.reason == "protected_control"
    assert res_prot.search_credit is False
    assert raw_prot.tapped_xy == []


@pytest.mark.parametrize(
    "case,player_els",
    [
        ("no_player_controls", _shorts_player_elements(valid_player=False)),
        ("wrong_creator", _shorts_player_elements(valid_player=True, creator="@randomchef")),
        ("missing_caption", _shorts_player_elements(valid_player=True, caption="")),
        ("sponsored_player", _shorts_player_elements(valid_player=True, caption="Sponsored Install Now")),
    ],
)
def test_guarded_recovery_never_grants_player_or_search_credit_without_real_post_state(
    tmp_path: Path, case: str, player_els: list[Element]
) -> None:
    raw = _CaptureBackedScreen(
        states={
            "blank_grid": _blank_litho_elements(query="hololive"),
            "retained": _retained_channel_results(query="hololive"),
            "channel_shorts": _channel_elements(include_handle=True, shorts_selected=True),
            "bad_player": player_els,
        },
        initial="blank_grid",
        back_map={"blank_grid": "retained"},
        tap_rules=[
            ("retained", "view channel", "channel_shorts"),
            ("channel_shorts", "play short", "bad_player"),
        ],
    )
    worker, _, _, _, _ = _make_guarded_worker(raw, tmp_path=tmp_path / case)

    res = recover_from_blank_shorts_grid(
        worker,
        expected_query="hololive",
        verify_player=True,
        provenance=f"negative:{case}",
    )
    assert res.ok is False
    assert res.reason == "no_verified_player"
    assert res.player_verified is False
    assert res.search_credit is False

def test_safe_channel_row_target_trims_right_side_subscribe_control() -> None:
    """A full-width channel row overlapping a right-side Subscribe button trims left of it."""
    row = Element(desc="hololive English", bounds=(0, 400, 1080, 580), clickable=True)
    subscribe = Element(desc="Subscribe to hololive English.", bounds=(800, 440, 1040, 530), clickable=True)
    safe = _safe_channel_row_target(row, [row, subscribe])
    assert safe is not None
    assert safe.bounds[0] == 0
    assert safe.bounds[1] == 400
    assert safe.bounds[3] == 580
    assert safe.bounds[2] <= 760
    assert safe.bounds[2] <= subscribe.bounds[0] - 40
    assert not (
        safe.bounds[0] < subscribe.bounds[2]
        and subscribe.bounds[0] < safe.bounds[2]
        and safe.bounds[1] < subscribe.bounds[3]
        and subscribe.bounds[1] < safe.bounds[3]
    )


def test_safe_channel_row_target_rejects_direct_narrow_and_left_protected_controls() -> None:
    """A direct Subscribe element, a narrow row, or a left-overlapping control returns None."""
    subscribe = Element(desc="Subscribe to hololive English.", bounds=(800, 440, 1040, 530), clickable=True)
    direct = Element(desc="Subscribe", bounds=(800, 440, 1040, 530), clickable=True)
    assert _safe_channel_row_target(direct, [direct, subscribe]) is None

    narrow = Element(desc="hololive English", bounds=(620, 400, 940, 580), clickable=True)
    assert _safe_channel_row_target(narrow, [narrow, subscribe]) is None

    left_protected = Element(desc="Subscribe to hololive English.", bounds=(120, 440, 420, 530), clickable=True)
    row = Element(desc="hololive English", bounds=(0, 400, 1080, 580), clickable=True)
    assert _safe_channel_row_target(row, [row, left_protected]) is None

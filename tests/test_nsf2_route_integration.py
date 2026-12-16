"""Integration tests wiring guarded blank-grid recovery into YouTubeWarmup.

Provenance is explicit in every test:
- ``original_capture``: replays real saved UI dumps from ``postland_yt_stream``
  (screen-0018, screen-0028) and ``r3_yt`` (screen-0030, screen-0033-ocr,
  screen-0038-ocr, screen-0052) through an UNMODIFIED ``GuardedScreen``.
- ``synthetic_illustrative``: models end-to-end YouTube warmup sessions through
  an UNMODIFIED ``GuardedScreen``, including ``a09785b`` verified continuation
  to 10 verified watches on a single logged search.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup import youtube as youtube_mod
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.creators import platform_seed_allowlist
from robotapp.warmup.nichebench import GuardedScreen
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.search_budget import summary
from robotapp.warmup.youtube import YouTubeWarmup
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


class _OfflineGuardedPhone(FakePhone):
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


def _make_guarded_worker(
    raw: FakeScreen,
    *,
    tmp_path: Path,
    watch_time_s: int = 900,
    queries: list[str] | None = None,
    seed_and_steer: bool = False,
    search_stream: bool = True,
    test_mode: bool = False,
    nsf2_long_session: bool = False,
) -> tuple[YouTubeWarmup, WarmupSessionDriver, GuardedScreen, list[dict[str, Any]], Path]:
    clock = SimClock(start=0.0)
    guarded = GuardedScreen(
        raw,
        verify=lambda: None,
        dump=lambda _els, force_ocr=False: None,
        allow_writes=False,
    )
    phone = _OfflineGuardedPhone(raw)
    spec = build_vtubers_spec(
        "youtube",
        queries=queries if queries is not None else ["hololive", "vtuber"],
        watch_time_s=watch_time_s,
        test_mode=test_mode,
    )
    spec.seed_and_steer = seed_and_steer
    spec.search_stream = search_stream
    spec.niche_searches = 2
    spec.recovery_flag_path = tmp_path / "recovery.json"
    spec.day_index = 2
    spec.engage_after_s = 0.0
    events: list[dict[str, Any]] = []
    ledger_path = tmp_path / "live_search_ledger.json"
    driver = WarmupSessionDriver(
        spec,
        phone,
        guarded,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: _NOW + timedelta(seconds=clock.now()),
        search_ledger_path=ledger_path,
    )
    driver.rng.seed(7)
    driver.nsf2_long_session = nsf2_long_session  # type: ignore[attr-defined]
    return YouTubeWarmup(driver), driver, guarded, events, ledger_path


def _home_elements() -> list[Element]:
    return [
        Element(desc="Search", bounds=(816, 108, 960, 252), clickable=True),
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
        Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=False),
    ]


def _search_edit_elements() -> list[Element]:
    return [
        Element(
            text="Search YouTube",
            resource_id="com.google.android.youtube:id/search_edit_text",
            bounds=(168, 108, 960, 252),
            clickable=True,
        ),
    ]


def _more_menu_elements() -> list[Element]:
    return [Element(text="Search filters", bounds=(500, 140, 1020, 240), clickable=True)]


def _filter_dialog_elements(selected_type: str = "All") -> list[Element]:
    return [
        Element(
            resource_id="com.google.android.youtube:id/filter_dialog_content",
            bounds=(60, 400, 1020, 1800),
            clickable=False,
        ),
        Element(text="Type", bounds=(100, 620, 320, 700), clickable=False),
        Element(text=selected_type, bounds=(560, 620, 940, 700), clickable=True),
        Element(text="Apply", bounds=(760, 1680, 980, 1770), clickable=True),
    ]


def _filter_type_picker_elements() -> list[Element]:
    return [
        Element(text="All", bounds=(120, 600, 960, 700), clickable=True),
        Element(text="Shorts", bounds=(120, 720, 960, 820), clickable=True),
        Element(text="Channel", bounds=(120, 840, 960, 940), clickable=True),
    ]


def _blank_litho_elements(query: str = "hololive") -> list[Element]:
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
    els.extend([
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
        Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=False),
    ])
    return els


def _retained_channel_results(query: str = "hololive") -> list[Element]:
    return [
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
        Element(desc="Subscribe to hololive English.", bounds=(36, 564, 528, 684), clickable=True),
        Element(desc="View Channel", bounds=(552, 564, 1044, 684), clickable=True),
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
    ]


def _channel_elements(*, shorts_selected: bool = True, page: int = 0) -> list[Element]:
    els = [
        Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
        Element(desc="hololive English, Verified", bounds=(312, 537, 1032, 726), clickable=False),
        Element(text="@hololiveEnglish", bounds=(313, 748, 963, 796), clickable=False),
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
    if shorts_selected:
        base = page * 3 + 1
        els.extend([
            Element(
                desc=f"Hololive EN Highlight #{base} #hololive, 500 thousand views - play Short",
                bounds=(0, 1465, 358, 2062),
                clickable=True,
            ),
            Element(desc="More actions", bounds=(292, 1489, 346, 1543), clickable=True),
            Element(
                desc=f"Hololive EN Highlight #{base + 1} #hololive, 420 thousand views - play Short",
                bounds=(361, 1465, 719, 2062),
                clickable=True,
            ),
            Element(
                desc=f"Hololive EN Highlight #{base + 2} #hololive, 310 thousand views - play Short",
                bounds=(722, 1465, 1080, 2062),
                clickable=True,
            ),
        ])
    return els


def _shorts_player_elements(*, creator: str = "@hololiveEnglish", caption: str = "Hololive EN #hololive") -> list[Element]:
    return [
        Element(
            desc="Pause video",
            resource_id="com.google.android.youtube:id/reel_play_pause_button",
            bounds=(440, 1050, 640, 1250),
            clickable=True,
        ),
        Element(desc="like this video", bounds=(920, 1300, 1040, 1420), clickable=True),
        Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
        Element(text=creator, bounds=(48, 1780, 640, 1840), clickable=True),
        Element(text=caption, bounds=(48, 1860, 820, 1960), clickable=False),
    ]


class _RouteScreen(FakeScreen):
    """Stateful offline screen driven by real coordinate hit-testing under GuardedScreen."""

    def __init__(
        self,
        states: dict[str, list[Element]],
        *,
        initial: str = "home",
        ocr_states: dict[str, list[Element]] | None = None,
        back_map: dict[str, str] | None = None,
        tap_rules: list[tuple[str, str, str]] | None = None,
        submit_to: str = "results_all",
        clips: list[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__()
        self.states = states
        self.ocr_states = ocr_states or {}
        self.state = initial
        self.back_map = back_map or {}
        self.tap_rules = tap_rules or []
        self.submit_to = submit_to
        self.clips = list(clips or [])
        self.clip_idx = 0
        self.channel_page = 0
        self.tapped_log: list[tuple[str, str, tuple[int, int]]] = []
        self.typed_queries: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "shorts_player" and self.clips:
            creator, caption = self.clips[self.clip_idx % len(self.clips)]
            return _shorts_player_elements(creator=creator, caption=caption)
        if self.state == "channel_shorts_paged":
            return _channel_elements(shorts_selected=True, page=self.channel_page)
        if force_ocr and self.state in self.ocr_states:
            return list(self.ocr_states[self.state])
        return list(self.states.get(self.state, []))

    def type_text(self, text: str, index: int = 0) -> None:
        self.typed_queries.append(text)

    def on_submit(self) -> None:
        if self.state == "search_edit":
            self.state = self.submit_to

    def tap_xy(self, x: int, y: int, **kwargs: Any) -> None:
        cur = self.state
        els = self.elements()
        hit_label = ""
        for e in els:
            if e.enabled and e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]:
                lbl = (e.desc or e.text or "").strip()
                if lbl:
                    hit_label = lbl
                    break
        self.tapped_log.append((cur, hit_label, (x, y)))
        for src, needle, dst in self.tap_rules:
            if src != cur:
                continue
            low_needle = needle.casefold()
            for e in els:
                if not (e.enabled and e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]):
                    continue
                if low_needle in f"{e.text} {e.desc}".casefold():
                    self.state = dst
                    return

    def press_back(self) -> None:
        if self.state in self.back_map:
            self.state = self.back_map[self.state]

    def swipe_curve(self, plan: Any) -> None:
        if self.state == "shorts_player" and self.clips:
            self.clip_idx += 1
        elif self.state == "channel_shorts_paged":
            self.channel_page += 1

    def swipe_up(self) -> None:
        if self.state == "shorts_player" and self.clips:
            self.clip_idx += 1


# ===========================================================================
# 1. ORIGINAL CAPTURE ROUTES (provenance: original_capture)
# ===========================================================================


@pytest.mark.skipif(
    not (_POSTLAND_YT_DIR / "screen-0028.json").exists()
    or not (_POSTLAND_YT_DIR / "screen-0018.json").exists(),
    reason="original postland_yt_stream capture not present on disk",
)
def test_captured_postland_yt_stream_blank_grid_unfiltered_screen0018_fails_closed_via_guarded_runner(
    tmp_path: Path,
) -> None:
    """Real postland_yt_stream screen-0028 -> back -> screen-0018 (no authorized target)
    must recover without tapping blank grid, fail closed, and never spend a second query.
    """
    els_0018 = _load_capture_elements(_POSTLAND_YT_DIR / "screen-0018.json")
    els_0028 = _load_capture_elements(_POSTLAND_YT_DIR / "screen-0028.json")
    raw = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_all": els_0018,
            "more_menu": _more_menu_elements(),
            "filter_dialog": _filter_dialog_elements("All"),
            "filter_type_picker": _filter_type_picker_elements(),
            "filter_ready": _filter_dialog_elements("Shorts"),
            "blank_grid": els_0028,
        },
        initial="home",
        submit_to="results_all",
        back_map={"blank_grid": "results_all"},
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_all", "more options", "more_menu"),
            ("more_menu", "search filters", "filter_dialog"),
            ("filter_dialog", "all", "filter_type_picker"),
            ("filter_type_picker", "shorts", "filter_ready"),
            ("filter_ready", "apply", "blank_grid"),
        ],
    )
    worker, driver, _, events, ledger_path = _make_guarded_worker(
        raw, tmp_path=tmp_path, queries=["hololive", "vtuber"], search_stream=True, seed_and_steer=False,
    )

    ok = worker._run_search_stream()

    assert ok is False
    assert driver.watch_s == 0
    assert not any(state == "blank_grid" for state, _, _ in raw.tapped_log), "Must never tap blank Litho grid"
    assert not any(e.get("t") in ("search_stream_item", "seed_watch") for e in events)
    assert [e for e in events if e.get("t") == "search"] and all(
        e.get("ok") is False for e in events if e.get("t") == "search"
    )
    assert raw.typed_queries == ["hololive"], "Must never run a second query after fail-closed recovery"
    assert summary(ledger_path, now=_NOW)["youtube"]["today_count"] == 1


@pytest.mark.skipif(
    not (_POSTLAND_YT_DIR / "screen-0028.json").exists()
    or not (_R3_YT_DIR / "screen-0030.json").exists()
    or not (_R3_YT_DIR / "screen-0038-ocr.json").exists()
    or not (_R3_YT_DIR / "screen-0052.json").exists(),
    reason="original postland_yt_stream / r3_yt captures not present on disk",
)
def test_captured_postland_to_r3_yt_missing_player_fails_closed_without_watch_credit(
    tmp_path: Path,
) -> None:
    """Real captured boundary: postland screen-0028 -> back -> r3_yt screen-0030 (View Channel)
    -> r3_yt screen-0052 (Shorts tab, OCR header from screen-0038-ocr) -> missing player frame.
    Must never tap blank grid or Subscribe, must fail closed with 0 watch credit and 1 logged search.
    """
    els_0028 = _load_capture_elements(_POSTLAND_YT_DIR / "screen-0028.json")
    els_0030 = _load_capture_elements(_R3_YT_DIR / "screen-0030.json")
    els_0038_ocr = _load_capture_elements(_R3_YT_DIR / "screen-0038-ocr.json")
    els_0052 = _load_capture_elements(_R3_YT_DIR / "screen-0052.json")

    raw = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_all": els_0030,
            "more_menu": _more_menu_elements(),
            "filter_dialog": _filter_dialog_elements("All"),
            "filter_type_picker": _filter_type_picker_elements(),
            "filter_ready": _filter_dialog_elements("Shorts"),
            "blank_grid": els_0028,
            "channel_shorts": els_0052,
        },
        ocr_states={"channel_shorts": els_0038_ocr},
        initial="home",
        submit_to="results_all",
        back_map={"blank_grid": "results_all"},
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_all", "more options", "more_menu"),
            ("more_menu", "search filters", "filter_dialog"),
            ("filter_dialog", "all", "filter_type_picker"),
            ("filter_type_picker", "shorts", "filter_ready"),
            ("filter_ready", "apply", "blank_grid"),
            ("results_all", "view channel", "channel_shorts"),
        ],
    )
    worker, driver, _, events, ledger_path = _make_guarded_worker(
        raw, tmp_path=tmp_path, queries=["hololive", "vtuber"], search_stream=True, seed_and_steer=False,
    )

    ok = worker._run_search_stream()

    assert ok is False
    assert driver.watch_s == 0
    assert not any(state == "blank_grid" for state, _, _ in raw.tapped_log)
    assert any(state == "results_all" and "view channel" in lbl.casefold() for state, lbl, _ in raw.tapped_log)
    assert not any("subscribe" in lbl.casefold() for _, lbl, _ in raw.tapped_log)
    assert any(state == "channel_shorts" and "play short" in lbl.casefold() for state, lbl, _ in raw.tapped_log)
    assert not any(e.get("t") in ("search_stream_item", "seed_watch") for e in events)
    assert all(e.get("ok") is False for e in events if e.get("t") == "search")
    assert raw.typed_queries == ["hololive"]
    assert summary(ledger_path, now=_NOW)["youtube"]["today_count"] == 1


@pytest.mark.skipif(
    not (_R3_YT_DIR / "screen-0030.json").exists()
    or not (_R3_YT_DIR / "screen-0033-ocr.json").exists()
    or not (_R3_YT_DIR / "screen-0038-ocr.json").exists()
    or not (_R3_YT_DIR / "screen-0052.json").exists(),
    reason="original r3_yt capture not present on disk",
)
def test_captured_r3_yt_primary_channel_search_opens_view_channel_not_subscribe_and_picks_safe_shorts(
    tmp_path: Path,
) -> None:
    """Primary channel search (_run_seed_phase) on real r3_yt screen-0030 + screen-0033-ocr
    must open View Channel (not Subscribe, not OCR fallback), reach screen-0052, and pick safe
    clickable Shorts through unmodified GuardedScreen. Missing player -> 0 watch credit;
    illustrative player -> verified watch credit on 1 logged search.
    """
    els_0030 = _load_capture_elements(_R3_YT_DIR / "screen-0030.json")
    els_0033_ocr = _load_capture_elements(_R3_YT_DIR / "screen-0033-ocr.json")
    els_0038_ocr = _load_capture_elements(_R3_YT_DIR / "screen-0038-ocr.json")
    els_0052 = _load_capture_elements(_R3_YT_DIR / "screen-0052.json")

    # Part A: Missing captured player after screen-0052 -> fail closed with 0 watch credit.
    raw_missing = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_ch": els_0030,
            "channel_shorts": els_0052,
        },
        ocr_states={"results_ch": els_0033_ocr, "channel_shorts": els_0038_ocr},
        initial="home",
        submit_to="results_ch",
        back_map={"channel_shorts": "results_ch", "results_ch": "home"},
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_ch", "view channel", "channel_shorts"),
        ],
    )
    worker_a, driver_a, _, events_a, ledger_a = _make_guarded_worker(
        raw_missing,
        tmp_path=tmp_path / "r3_missing",
        watch_time_s=300,
        queries=["hololive", "vtuber"],
        seed_and_steer=True,
        search_stream=False,
    )

    seeded_a = worker_a._run_seed_phase()

    assert seeded_a is False
    assert driver_a.watch_s == 0
    assert any(state == "results_ch" and "view channel" in lbl.casefold() for state, lbl, _ in raw_missing.tapped_log)
    assert not any("subscribe" in lbl.casefold() for _, lbl, _ in raw_missing.tapped_log)
    assert any(state == "channel_shorts" and "play short" in lbl.casefold() for state, lbl, _ in raw_missing.tapped_log)
    assert not any(e.get("t") == "seed_watch" for e in events_a)
    assert summary(ledger_a, now=_NOW)["youtube"]["today_count"] == 1

    # Part B: Positive illustrative player after real r3_yt screen-0052 -> verified watch credit.
    raw_pos = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_ch": els_0030,
            "channel_shorts": els_0052,
        },
        ocr_states={"results_ch": els_0033_ocr, "channel_shorts": els_0038_ocr},
        initial="home",
        submit_to="results_ch",
        back_map={"shorts_player": "channel_shorts", "channel_shorts": "results_ch", "results_ch": "home"},
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_ch", "view channel", "channel_shorts"),
            ("channel_shorts", "play short", "shorts_player"),
        ],
        clips=[
            ("@hololiveEnglish", "Hololive EN Milkmaids highlight #hololive"),
            ("@hololiveEnglish", "Hololive EN Prank clip #hololive"),
            ("@hololiveEnglish", "Hololive EN Live stage #hololive"),
        ],
    )
    worker_b, driver_b, _, events_b, ledger_b = _make_guarded_worker(
        raw_pos,
        tmp_path=tmp_path / "r3_pos",
        watch_time_s=300,
        queries=["hololive", "vtuber"],
        seed_and_steer=True,
        search_stream=False,
        test_mode=True,
    )

    seeded_b = worker_b._run_seed_phase()

    assert seeded_b is True
    assert driver_b.watch_s > 0
    assert driver_b.writes == 0
    assert any(state == "results_ch" and "view channel" in lbl.casefold() for state, lbl, _ in raw_pos.tapped_log)
    assert not any("subscribe" in lbl.casefold() for _, lbl, _ in raw_pos.tapped_log)
    assert any(e.get("t") == "seed_watch" and e.get("handle") == "hololiveenglish" for e in events_b)
    assert summary(ledger_b, now=_NOW)["youtube"]["today_count"] == 1


# ===========================================================================
# 2. SYNTHETIC ILLUSTRATIVE GUARDED TRACES (provenance: synthetic_illustrative)
# ===========================================================================


def test_illustrative_blank_grid_recovery_preserves_verified_continuation_10_watches_one_search(
    tmp_path: Path,
) -> None:
    """Illustrative guarded trace: blank Litho grid -> back -> View Channel -> verified channel
    Shorts tab -> real player -> continues through 2 rejected proofs until 10 verified watches
    (a09785b continuation) on exactly ONE logged search and zero blank-grid taps.
    """
    clips = [
        ("@hololiveEnglish", f"Hololive EN karaoke clip #{i} #hololive #vtuber")
        for i in range(1, 16)
    ]
    raw = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_all": _retained_channel_results("hololive"),
            "more_menu": _more_menu_elements(),
            "filter_dialog": _filter_dialog_elements("All"),
            "filter_type_picker": _filter_type_picker_elements(),
            "filter_ready": _filter_dialog_elements("Shorts"),
            "blank_grid": _blank_litho_elements("hololive"),
            "channel_home": _channel_elements(shorts_selected=False),
        },
        initial="home",
        submit_to="results_all",
        back_map={
            "blank_grid": "results_all",
            "shorts_player": "channel_shorts_paged",
        },
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_all", "more options", "more_menu"),
            ("more_menu", "search filters", "filter_dialog"),
            ("filter_dialog", "all", "filter_type_picker"),
            ("filter_type_picker", "shorts", "filter_ready"),
            ("filter_ready", "apply", "blank_grid"),
            ("results_all", "view channel", "channel_home"),
            ("channel_home", "shorts", "channel_shorts_paged"),
            ("channel_shorts_paged", "play short", "shorts_player"),
        ],
        clips=clips,
    )
    worker, driver, _, events, ledger_path = _make_guarded_worker(
        raw,
        tmp_path=tmp_path,
        watch_time_s=1500,
        queries=["hololive", "vtuber"],
        search_stream=True,
        seed_and_steer=False,
        nsf2_long_session=True,
    )

    # Simulate a09785b PlaybackProofObserver rejecting watches #2 and #5:
    verified_count = {"n": 0, "raw": 0}
    orig_end_item = driver.end_item

    def tracked_end_item() -> None:
        item = driver.item
        orig_end_item()
        if item is not None and item.get("kind") == "niche":
            verified_count["raw"] += 1
            if verified_count["raw"] not in (2, 5):
                verified_count["n"] += 1

    driver.end_item = tracked_end_item  # type: ignore[method-assign]
    driver.nsf2_verified_count = lambda: verified_count["n"]  # type: ignore[attr-defined]

    ok = worker._run_search_stream()

    assert ok is True
    assert verified_count["n"] == 10
    assert verified_count["raw"] == 12
    assert not any(state == "blank_grid" for state, _, _ in raw.tapped_log), "Must never tap blank Litho grid"
    assert any(state == "results_all" and "view channel" in lbl.casefold() for state, lbl, _ in raw.tapped_log)
    assert driver.writes == 0
    assert raw.typed_queries == ["hololive"], "Must retain single search and never submit second query"
    assert summary(ledger_path, now=_NOW)["youtube"]["today_count"] == 1
    assert [e.get("ok") for e in events if e.get("t") == "search"] == [True]


def test_illustrative_blank_grid_recovery_shorts_shelf_positive_and_off_niche_negative(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Illustrative guarded trace: retained clickable authorized Shorts shelf tile works when
    creator+player+is_niche are verified, and fails closed with 0 watch credit on off-niche caption.
    """
    retained_shelf = [
        Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
        Element(
            text="hololive",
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
        Element(
            desc="Hololive EN Karaoke Clip @hololiveEnglish - play Short",
            bounds=(372, 420, 720, 1020),
            clickable=True,
        ),
    ]

    # Positive: verified @hololiveEnglish + niche caption.
    raw_pos = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_all": retained_shelf,
            "more_menu": _more_menu_elements(),
            "filter_dialog": _filter_dialog_elements("All"),
            "filter_type_picker": _filter_type_picker_elements(),
            "filter_ready": _filter_dialog_elements("Shorts"),
            "blank_grid": _blank_litho_elements("hololive"),
        },
        initial="home",
        submit_to="results_all",
        back_map={"blank_grid": "results_all"},
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_all", "more options", "more_menu"),
            ("more_menu", "search filters", "filter_dialog"),
            ("filter_dialog", "all", "filter_type_picker"),
            ("filter_type_picker", "shorts", "filter_ready"),
            ("filter_ready", "apply", "blank_grid"),
            ("results_all", "@hololiveenglish", "shorts_player"),
        ],
        clips=[("@hololiveEnglish", "Hololive EN karaoke clip #hololive #vtuber")],
    )
    worker_pos, driver_pos, _, events_pos, ledger_pos = _make_guarded_worker(
        raw_pos,
        tmp_path=tmp_path / "shelf_pos",
        watch_time_s=90,
        queries=["hololive", "vtuber"],
        search_stream=True,
        seed_and_steer=False,
        test_mode=True,
    )
    assert worker_pos._run_search_stream() is True
    assert driver_pos.watch_s > 0
    assert not any(state == "blank_grid" for state, _, _ in raw_pos.tapped_log)
    assert summary(ledger_pos, now=_NOW)["youtube"]["today_count"] == 1
    assert [e.get("ok") for e in events_pos if e.get("t") == "search"] == [True]

    # Negative: real player + authorized creator, but OFF-NICHE caption -> 0 watch credit, fail closed.
    orig_allow = platform_seed_allowlist
    monkeypatch.setattr(
        youtube_mod,
        "platform_seed_allowlist",
        lambda b, p: {
            **orig_allow(b, p),
            "plaincreator": {
                "name": "Plain Creator",
                "handle": "plaincreator",
                "verified_title": "Plain Creator",
                "role": "related",
            },
        },
    )
    retained_shelf_off = [
        *retained_shelf[:-1],
        Element(
            desc="Plain Cooking Clip @plaincreator - play Short",
            bounds=(372, 420, 720, 1020),
            clickable=True,
        ),
    ]
    raw_off = _RouteScreen(
        states={
            "home": _home_elements(),
            "search_edit": _search_edit_elements(),
            "results_all": retained_shelf_off,
            "more_menu": _more_menu_elements(),
            "filter_dialog": _filter_dialog_elements("All"),
            "filter_type_picker": _filter_type_picker_elements(),
            "filter_ready": _filter_dialog_elements("Shorts"),
            "blank_grid": _blank_litho_elements("hololive"),
        },
        initial="home",
        submit_to="results_all",
        back_map={"blank_grid": "results_all"},
        tap_rules=[
            ("home", "search", "search_edit"),
            ("results_all", "more options", "more_menu"),
            ("more_menu", "search filters", "filter_dialog"),
            ("filter_dialog", "all", "filter_type_picker"),
            ("filter_type_picker", "shorts", "filter_ready"),
            ("filter_ready", "apply", "blank_grid"),
            ("results_all", "@plaincreator", "shorts_player"),
        ],
        clips=[("@plaincreator", "Baking sourdough bread at home recipe")],
    )
    worker_off, driver_off, _, events_off, ledger_off = _make_guarded_worker(
        raw_off,
        tmp_path=tmp_path / "shelf_off",
        watch_time_s=90,
        queries=["hololive", "vtuber"],
        search_stream=True,
        seed_and_steer=False,
        test_mode=True,
    )
    assert worker_off._run_search_stream() is False
    assert driver_off.watch_s == 0
    assert not any(e.get("t") in ("search_stream_item", "seed_watch") for e in events_off)
    assert [e.get("ok") for e in events_off if e.get("t") == "search"] == [False]
    assert raw_off.typed_queries == ["hololive"]
    assert summary(ledger_off, now=_NOW)["youtube"]["today_count"] == 1

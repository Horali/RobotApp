"""Regression tests for a stale or mid-tap Google Play sheet over TikTok (nsf2_tt_seed1/2).

Live geometry from data/nichebench/20261215-164342-433966-tiktok-nsf2_tt_seed1 and
data/nichebench/20261215-170144-136347-tiktok-nsf2_tt_seed2:
- screen-0005: TikTok home with Profile at [864, 2193, 1080, 2340].
- screen-0006/0007: Play sheet with Dismiss update dialog at [918, 1224, 1080, 1386]
  and Download from Play at [558, 2184, 1008, 2304].
- nsf2_tt_seed2 screen-0006 (still sliding up): Dismiss update dialog at [918, 1331, 1080, 1493];
  settled screen-0007 moved it up 107 px to [918, 1224, 1080, 1386] with the non-clickable
  "Download additional files from Google Play?\\n" heading at [72, 1386, 1080, 1630].
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.play_sheet import PLAY_PACKAGE, close_play_sheet
from robotapp.ui import Element
from robotapp.warmup import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.nichebench import GuardedScreen

PKG = "com.zhiliaoapp.musically"

# Exact capture geometry from screen-0005 (TikTok home) and screen-0006/0007 (Play sheet).
HOME = [
    Element(desc="Home", bounds=(0, 2193, 216, 2340), clickable=True),
    Element(desc="Friends", bounds=(216, 2193, 432, 2340), clickable=True),
    Element(desc="Create", bounds=(432, 2193, 648, 2340), clickable=True),
    Element(desc="Inbox", bounds=(648, 2193, 864, 2340), clickable=True),
    Element(desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
]

PLAY_SHEET = [
    Element(desc="Dismiss update dialog", bounds=(918, 1224, 1080, 1386), clickable=True),
    Element(desc="Download additional files from Google Play?\n", bounds=(72, 1386, 1080, 1630)),
    Element(
        text="TikTok needs to download additional files to add features to the app.",
        bounds=(72, 1630, 1008, 1994),
    ),
    Element(desc="Learn more", bounds=(72, 2184, 522, 2304), clickable=True),
    Element(text="Download from Play", bounds=(558, 2184, 1008, 2304), clickable=True),
]

PROFILE_POINT = (972, 2266)  # Profile center, overlapping old Download from Play [558..1008, 2184..2304]
DISMISS_POINT = (999, 1305)  # Dismiss update dialog center

# Exact nsf2_tt_seed2 screen-0006: the same Play sheet 107 px lower while still sliding up.
PLAY_ANIM = [
    Element(desc="Dismiss update dialog", bounds=(918, 1331, 1080, 1493), clickable=True),
    Element(desc="Download additional files from Google Play?\n", bounds=(72, 1493, 1080, 1737)),
    Element(
        text="TikTok needs to download additional files to add features to the app.",
        bounds=(72, 1737, 1008, 2101),
    ),
    Element(desc="Learn more", bounds=(72, 2291, 522, 2411), clickable=True),
    Element(text="Download from Play", bounds=(558, 2291, 1008, 2411), clickable=True),
]
ANIMATED_DISMISS_POINT = (999, 1412)  # Dismiss center in screen-0006, now under settled heading

# A second upward shift: the settled heading now covers the previous settled Dismiss center (999, 1305).
PLAY_SHIFT2 = [
    Element(desc="Dismiss update dialog", bounds=(918, 1117, 1080, 1279), clickable=True),
    Element(desc="Download additional files from Google Play?\n", bounds=(72, 1279, 1080, 1523)),
    Element(
        text="TikTok needs to download additional files to add features to the app.",
        bounds=(72, 1523, 1008, 1887),
    ),
    Element(desc="Learn more", bounds=(72, 2077, 522, 2197), clickable=True),
    Element(text="Download from Play", bounds=(558, 2077, 1008, 2197), clickable=True),
]


def _in_bounds(x: int, y: int, bounds: tuple[int, int, int, int]) -> bool:
    return bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]


class _OfflinePhone(FakePhone):
    def __init__(self, screen: "_StateScreen", fore_package: str = PKG) -> None:
        super().__init__(guard=fake_warmup_guard())
        self._screen = screen
        self.fore_package = fore_package

    def fore_app(self) -> tuple[str, int]:
        return (self.fore_package, 11)


class _StateScreen:
    """Stateful offline screen driven through GuardedScreen.tap_xy / press_back."""

    def __init__(
        self,
        states: dict[str, list[Element]],
        *,
        initial: str,
        stuck_play: bool = False,
        back_map: dict[str, str] | None = None,
    ) -> None:
        self.states = states
        self.state = initial
        self.stuck_play = stuck_play
        self.back_map = back_map or {}
        self.phone: _OfflinePhone | None = None
        self.hijack_pending = False
        self.taps: list[tuple[int, int]] = []
        self.hit_labels: list[str] = []
        self.backs = 0
        self.human = SimpleNamespace(
            tap_point=lambda bounds: ((bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2)
        )

    def attach(self, phone: _OfflinePhone) -> None:
        self.phone = phone

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.hijack_pending:
            self.hijack_pending = False
            self.state = "play"
            if self.phone is not None:
                self.phone.fore_package = PLAY_PACKAGE
        return list(self.states[self.state])

    def tap_xy(self, x: int, y: int, **kwargs) -> None:
        before = self.state
        self.taps.append((x, y))
        hit = ""
        for element in self.states[before]:
            if _in_bounds(x, y, element.bounds):
                hit = element.text or element.desc
                break
        self.hit_labels.append(hit.strip() if hit else "")
        if before == "play":
            if self.stuck_play:
                return
            if hit.strip() == "Dismiss update dialog":
                self.state = "home"
                if self.phone is not None:
                    self.phone.fore_package = PKG
            return
        if before == "home" and hit.strip() == "Profile":
            self.state = "profile"

    def press_back(self) -> None:
        self.backs += 1
        target = self.back_map.get(self.state)
        if target is not None:
            self.state = target
            if target != "play" and self.phone is not None:
                self.phone.fore_package = PKG


class _AdvancingPlayScreen(_StateScreen):
    """Advance Play sheet frames after each elements() read to model an upward slide."""

    def __init__(
        self,
        states: dict[str, list[Element]],
        *,
        initial: str,
        on_read_next: dict[str, str] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(states, initial=initial, **kwargs)
        self.on_read_next = on_read_next or {}

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        elements = super().elements(force_ocr=force_ocr)
        following = self.on_read_next.get(self.state)
        if following is not None:
            self.state = following
        return elements


def _spec() -> WarmupSpec:
    return WarmupSpec.from_json({
        "proto": 1,
        "job_id": "t-play-guard",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "p",
        "profile_id": "prof-tt",
        "platform": "tiktok",
        "account_handle": "vtubersclips70",
        "day_index": 1,
        "targets": {"watch_time_s": 40},
        "test_mode": True,
    })


def _guard(raw: _StateScreen, *, allow_writes: bool = False, forbid_search: bool = False) -> GuardedScreen:
    return GuardedScreen(
        raw,
        verify=lambda: None,
        dump=lambda _els, force_ocr=False: None,
        allow_writes=allow_writes,
        forbid_search=forbid_search,
    )


def _download_taps(raw: _StateScreen) -> list[tuple[int, int]]:
    """Taps that actually landed on the Play sheet's Download from Play control."""
    return [p for p, label in zip(raw.taps, raw.hit_labels) if label == "Download from Play"]


# --- stale Play sheet regression -------------------------------------------------------------------------------


def test_close_play_sheet_refreshes_guarded_current_so_profile_tap_succeeds() -> None:
    raw = _StateScreen({"home": HOME, "play": PLAY_SHEET}, initial="play")
    phone = _OfflinePhone(raw, fore_package=PLAY_PACKAGE)
    raw.attach(phone)
    guard = _guard(raw)
    driver = WarmupSessionDriver(_spec(), phone, guard, lambda _ev: None, sleep=lambda _s: None)
    driver.app_package = PKG

    play_elements = guard.elements()
    assert guard.current is play_elements
    driver._close_play_sheet(play_elements)

    assert raw.state == "home"
    assert raw.hit_labels == ["Dismiss update dialog"]
    assert guard.current == HOME  # post-dismiss screen, not the stale Play sheet

    profile = next(e for e in HOME if e.desc == "Profile")
    guard.tap(profile)

    assert raw.state == "profile"
    assert raw.taps[0] == DISMISS_POINT
    assert raw.taps[1] == PROFILE_POINT
    assert "Download from Play" not in raw.hit_labels
    assert _download_taps(raw) == []


def test_close_play_sheet_animation_shift_taps_settled_dismiss_not_stale_coordinate() -> None:
    raw = _AdvancingPlayScreen(
        {"home": HOME, "play_anim": PLAY_ANIM, "play": PLAY_SHEET},
        initial="play_anim",
        on_read_next={"play_anim": "play"},
        back_map={"play": "home"},
    )
    phone = _OfflinePhone(raw, fore_package=PLAY_PACKAGE)
    raw.attach(phone)
    guard = _guard(raw)
    driver = WarmupSessionDriver(_spec(), phone, guard, lambda _ev: None, sleep=lambda _s: None)
    driver.app_package = PKG

    animating_elements = guard.elements()
    assert guard.current is animating_elements
    driver._close_play_sheet(animating_elements)

    assert raw.state == "home"
    assert raw.backs == 0
    assert raw.taps == [DISMISS_POINT]
    assert ANIMATED_DISMISS_POINT not in raw.taps
    assert raw.hit_labels == ["Dismiss update dialog"]
    assert "Download from Play" not in raw.hit_labels
    assert _download_taps(raw) == []
    assert guard.current == HOME
    assert phone.fore_package == PKG


def test_close_play_sheet_double_shift_write_guard_falls_back_to_back() -> None:
    raw = _AdvancingPlayScreen(
        {"home": HOME, "play_anim": PLAY_ANIM, "play": PLAY_SHEET, "play2": PLAY_SHIFT2},
        initial="play_anim",
        on_read_next={"play_anim": "play", "play": "play2"},
        back_map={"play2": "home"},
    )
    phone = _OfflinePhone(raw, fore_package=PLAY_PACKAGE)
    raw.attach(phone)
    guard = _guard(raw)
    driver = WarmupSessionDriver(_spec(), phone, guard, lambda _ev: None, sleep=lambda _s: None)
    driver.app_package = PKG

    animating_elements = guard.elements()
    driver._close_play_sheet(animating_elements)

    assert raw.state == "home"
    assert raw.backs == 1
    assert raw.taps == []
    assert raw.hit_labels == []
    assert _download_taps(raw) == []
    assert guard.current == HOME
    assert phone.fore_package == PKG


# --- mid-tap Play hijack self-healing --------------------------------------------------------------------------


def test_mid_tap_play_sheet_hijack_presses_back_and_taps_profile_not_download() -> None:
    raw = _StateScreen({"home": HOME, "play": PLAY_SHEET}, initial="home")
    phone = _OfflinePhone(raw)
    raw.attach(phone)
    raw.back_map = {"play": "home"}
    guard = _guard(raw)

    guard.elements()  # current is TikTok home
    assert guard.current == HOME
    raw.hijack_pending = True  # Play pops up between home read and tap_xy re-read

    guard.tap(next(e for e in HOME if e.desc == "Profile"))

    assert raw.backs == 1
    assert raw.state == "profile"
    assert raw.taps == [PROFILE_POINT]
    assert raw.hit_labels == ["Profile"]
    assert "Download from Play" not in raw.hit_labels
    assert _download_taps(raw) == []


def test_mid_tap_play_sheet_that_stays_after_back_and_dismiss_raises_write_guard() -> None:
    raw = _StateScreen({"home": HOME, "play": PLAY_SHEET}, initial="home", stuck_play=True)
    phone = _OfflinePhone(raw)
    raw.attach(phone)
    raw.back_map = {"play": "play"}
    guard = _guard(raw)

    guard.elements()  # current is TikTok home
    raw.hijack_pending = True  # Play pops up mid-tap and refuses to leave

    with pytest.raises(SessionCutoff) as stop:
        guard.tap(next(e for e in HOME if e.desc == "Profile"))

    assert stop.value.reason_code == "write_guard"
    assert "Play sheet remained" in str(stop.value)
    assert raw.backs == 1
    assert raw.taps == [DISMISS_POINT]
    assert PROFILE_POINT not in raw.taps
    assert _download_taps(raw) == []
    assert "Download from Play" not in raw.hit_labels


# --- security negative controls: protections must stay strictly blocked ----------------------------------------


def test_current_play_sheet_blocks_download_tap_and_coordinate_immediately() -> None:
    raw1 = _StateScreen({"home": HOME, "play": PLAY_SHEET}, initial="play")
    phone1 = _OfflinePhone(raw1, fore_package=PLAY_PACKAGE)
    raw1.attach(phone1)
    guard1 = _guard(raw1)
    guard1.elements()  # current already has Play sheet

    download = next(e for e in PLAY_SHEET if e.text == "Download from Play")
    with pytest.raises(SessionCutoff) as stop1:
        guard1.tap(download)
    assert stop1.value.reason_code == "write_guard"
    assert raw1.taps == []
    assert raw1.backs == 0

    raw2 = _StateScreen({"home": HOME, "play": PLAY_SHEET}, initial="play")
    phone2 = _OfflinePhone(raw2, fore_package=PLAY_PACKAGE)
    raw2.attach(phone2)
    guard2 = _guard(raw2)
    guard2.elements()  # current already has Play sheet

    with pytest.raises(SessionCutoff) as stop2:
        guard2.tap_xy(750, 2240)
    assert stop2.value.reason_code == "write_guard"
    assert raw2.taps == []
    assert raw2.backs == 0


def test_download_tap_on_animating_play_sheet_is_refused_immediately_with_zero_taps_and_backs() -> None:
    raw = _StateScreen({"play_anim": PLAY_ANIM}, initial="play_anim")
    phone = _OfflinePhone(raw, fore_package=PLAY_PACKAGE)
    raw.attach(phone)
    guard = _guard(raw)
    guard.elements()

    download = next(e for e in PLAY_ANIM if e.text == "Download from Play")
    with pytest.raises(SessionCutoff) as stop:
        guard.tap(download)

    assert stop.value.reason_code == "write_guard"
    assert raw.taps == []
    assert raw.hit_labels == []
    assert raw.backs == 0


@pytest.mark.parametrize("code", ["user_guard", "thermal_pause"])
def test_close_play_sheet_never_swallows_non_write_guard_cutoffs(code: str) -> None:
    class _RaisingScreen:
        def __init__(self) -> None:
            self.backs = 0
            self.elements_reads = 0

        def elements(self) -> list[Element]:
            self.elements_reads += 1
            return PLAY_SHEET

        def tap(self, element: Element) -> None:
            raise SessionCutoff(code, "stop from elsewhere")

        def press_back(self) -> None:
            self.backs += 1

    phone = FakePhone(guard=fake_warmup_guard())
    phone._fore = PLAY_PACKAGE
    screen = _RaisingScreen()
    with pytest.raises(SessionCutoff) as stop:
        close_play_sheet(phone, screen, PLAY_SHEET, package=PKG, user=11, sleep=lambda _s: None)

    assert stop.value.reason_code == code
    assert screen.backs == 0


def test_empty_current_with_play_sheet_from_elements_blocks_coordinate_with_zero_raw_taps() -> None:
    raw = _StateScreen({"home": HOME, "play": PLAY_SHEET}, initial="play")
    phone = _OfflinePhone(raw, fore_package=PLAY_PACKAGE)
    raw.attach(phone)
    guard = _guard(raw)
    assert guard.current == []

    with pytest.raises(SessionCutoff) as stop:
        guard.tap_xy(750, 2240)

    assert stop.value.reason_code == "write_guard"
    assert raw.taps == []
    assert raw.backs == 0


@pytest.mark.parametrize(
    "label,bounds,code",
    [
        ("Post", (0, 0, 100, 100), "write_guard"),
        ("Share", (120, 0, 220, 100), "write_guard"),
        ("Upload", (240, 0, 340, 100), "write_guard"),
        ("Follow", (360, 0, 460, 100), "write_guard"),
        ("Search", (480, 0, 580, 100), "search_guard"),
    ],
)
def test_protected_controls_stay_blocked_for_element_and_coordinate_taps(
    label: str, bounds: tuple[int, int, int, int], code: str
) -> None:
    controls = [
        Element(text="Post", bounds=(0, 0, 100, 100), clickable=True),
        Element(text="Share", bounds=(120, 0, 220, 100), clickable=True),
        Element(text="Upload", bounds=(240, 0, 340, 100), clickable=True),
        Element(text="Follow", bounds=(360, 0, 460, 100), clickable=True),
        Element(text="Search", bounds=(480, 0, 580, 100), clickable=True),
    ]
    raw = _StateScreen({"controls": controls}, initial="controls")
    phone = _OfflinePhone(raw)
    raw.attach(phone)
    guard = _guard(raw, allow_writes=False, forbid_search=True)

    target = next(e for e in controls if e.text == label)
    with pytest.raises(SessionCutoff) as tap_stop:
        guard.tap(target)
    assert tap_stop.value.reason_code == code

    guard.elements()
    x = (bounds[0] + bounds[2]) // 2
    y = (bounds[1] + bounds[3]) // 2
    with pytest.raises(SessionCutoff) as xy_stop:
        guard.tap_xy(x, y)
    assert xy_stop.value.reason_code == code

    assert raw.taps == []
    assert raw.backs == 0

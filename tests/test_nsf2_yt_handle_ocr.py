"""Regression tests for YouTube OCR handle-merge stripping and You-tab OCR fallback."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup.base import PROTO, SessionCutoff, WarmupSpec
from robotapp.warmup.probe_device import PINNED_HANDLES, PINNED_USER, verify_probe_account
from robotapp.warmup.replay_screen import ReplayPhone, ReplayWarmupDriver, SimClock
from robotapp.warmup.seed_steer import norm_handle_strict
from robotapp.warmup.youtube import YouTubeWarmup, extract_youtube_handle


def _make_phone(active_user: int = PINNED_USER):
    return SimpleNamespace(shell=lambda cmd: str(active_user) if "am get-current-user" in cmd else "")


def _make_spec(account_handle: str = PINNED_HANDLES["youtube"]):
    return SimpleNamespace(
        platform="youtube",
        user=PINNED_USER,
        account_handle=account_handle,
    )


def test_extract_youtube_handle_strips_exact_nsf2_pre4_overlapping_video_count():
    """Exact screen-0011-ocr.json geometry: '@vtubersclips905' + overlapping '5 videos' -> '@vtubersclips90'."""
    elements = [
        Element(desc="VTubers Clips", bounds=(312, 568, 1032, 682)),
        Element(bounds=(312, 694, 1008, 748), clickable=True),
        Element(bounds=(312, 694, 630, 748)),
        Element(bounds=(654, 703, 690, 739)),
        Element(desc="5 videos", bounds=(696, 694, 720, 748)),
        Element(
            text="@vtubersclips905",
            desc="@vtubersclips905",
            resource_id="vision:ocr",
            bounds=(312, 699, 724, 752),
            clickable=True,
        ),
    ]
    got = extract_youtube_handle(elements, height=2460)
    assert got == "@vtubersclips90"
    assert norm_handle_strict(got or "") == "vtubersclips90"


@pytest.mark.parametrize(
    ("ocr_text", "ocr_bounds", "stat_desc", "stat_bounds", "expected"),
    [
        (
            "@hololiveEnglish1.06M",
            (312, 699, 820, 752),
            "1.06M subscribers",
            (720, 694, 825, 748),
            "@hololiveEnglish",
        ),
        (
            "@ahoyvtuber12",
            (312, 699, 710, 752),
            "12 videos",
            (668, 694, 712, 748),
            "@ahoyvtuber",
        ),
        (
            "@clipperchannel42K",
            (312, 699, 780, 752),
            "42k shorts",
            (710, 694, 775, 748),
            "@clipperchannel",
        ),
    ],
)
def test_extract_youtube_handle_strips_overlapping_seed_channel_stat_suffix(
    ocr_text: str,
    ocr_bounds: tuple[int, int, int, int],
    stat_desc: str,
    stat_bounds: tuple[int, int, int, int],
    expected: str,
):
    elements = [
        Element(desc=stat_desc, bounds=stat_bounds),
        Element(text=ocr_text, desc=ocr_text, resource_id="vision:ocr", bounds=ocr_bounds, clickable=True),
    ]
    assert extract_youtube_handle(elements, height=2460) == expected


def test_extract_youtube_handle_never_strips_without_overlapping_stat_sibling():
    """Negative control 1: no overlapping '5 videos' sibling -> must stay '@vtubersclips905'."""
    elements = [
        Element(desc="VTubers Clips", bounds=(312, 568, 1032, 682)),
        Element(
            text="@vtubersclips905",
            desc="@vtubersclips905",
            resource_id="vision:ocr",
            bounds=(312, 699, 724, 752),
            clickable=True,
        ),
    ]
    got = extract_youtube_handle(elements, height=2460)
    assert got == "@vtubersclips905"
    assert norm_handle_strict(got or "") != "vtubersclips90"


def test_extract_youtube_handle_never_strips_when_stat_is_on_different_row():
    """Negative control 2: '5 videos' on a different vertical row -> must stay '@vtubersclips905'."""
    elements = [
        Element(desc="5 videos", bounds=(696, 860, 720, 914)),
        Element(
            text="@vtubersclips905",
            desc="@vtubersclips905",
            resource_id="vision:ocr",
            bounds=(312, 699, 724, 752),
            clickable=True,
        ),
    ]
    got = extract_youtube_handle(elements, height=2460)
    assert got == "@vtubersclips905"
    assert norm_handle_strict(got or "") != "vtubersclips90"


def test_extract_youtube_handle_never_strips_non_ocr_accessibility_handle():
    """Non-OCR accessibility handle must never be altered even if a stat box sits nearby."""
    elements = [
        Element(desc="5 videos", bounds=(696, 694, 720, 748)),
        Element(text="@vtubersclips905", bounds=(312, 699, 724, 752)),
    ]
    assert extract_youtube_handle(elements, height=2460) == "@vtubersclips905"


def _build_nsf2_pre4_probe_worker(
    *,
    view_channel_ocr_els: list[Element],
    you_tab_ocr_els: list[Element],
    expected_handle: str = PINNED_HANDLES["youtube"],
):
    actions: list[str] = []
    state = {"page": "you"}
    you_base = [
        Element(desc="View channel", bounds=(48, 300, 264, 516), clickable=False),
        Element(desc="VTubers Clips", bounds=(312, 324, 1032, 414), clickable=True),
        Element(desc="View channel", bounds=(48, 546, 528, 666), clickable=True),
        Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
    ]
    channel_base = [
        Element(desc="VTubers Clips", bounds=(312, 568, 1032, 682)),
        Element(desc="5 videos", bounds=(696, 694, 720, 748)),
        Element(desc="Edit channel", bounds=(552, 949, 1032, 1069), clickable=True),
    ]

    def elements(*, force_ocr: bool = False):
        if state["page"] == "you":
            return you_base + (you_tab_ocr_els if force_ocr else [])
        return channel_base + (view_channel_ocr_els if force_ocr else [])

    def press_back():
        actions.append("back")
        state["page"] = "you"

    screen = SimpleNamespace(elements=elements, size=lambda: (1080, 2460), press_back=press_back)

    def safe_tap(el: Element) -> bool:
        lbl = (el.desc or el.text or "").strip()
        actions.append(f"safe_tap:{lbl}")
        if lbl == "View channel":
            state["page"] = "channel"
        elif lbl == "Home":
            state["page"] = "home"
        return True

    driver = SimpleNamespace(
        phone=_make_phone(PINNED_USER),
        screen=screen,
        check_environment=lambda _els=None: actions.append("check_env"),
        safe_tap=safe_tap,
        sleep=lambda _s: None,
    )
    poster = SimpleNamespace(
        _open_you=lambda: (actions.append("open_you"), state.__setitem__("page", "you")),
        _channel_in=lambda _els, _h: "VTubers Clips",
        _clear_dialog=lambda _els: False,
        _back_to_feed=lambda: actions.append("back_to_feed"),
    )

    def with_optional_ocr(finder):
        els = screen.elements(force_ocr=False)
        found = finder(els)
        if found is not None:
            return found, els, False
        actions.append(f"ocr:{state['page']}")
        ocr_els = screen.elements(force_ocr=True)
        return finder(ocr_els), ocr_els, True

    worker = SimpleNamespace(
        spec=_make_spec(expected_handle),
        driver=driver,
        phone=driver.phone,
        screen=screen,
        poster=poster,
        _with_optional_ocr=with_optional_ocr,
    )
    return worker, actions


def test_verify_probe_account_youtube_nsf2_pre4_verifies_exact_and_rejects_wrong():
    """Exact nsf2_yt_pre4 layout: '@vtubersclips905' + '5 videos' verifies 'vtubersclips90', rejects wrong."""
    merged_ocr = [
        Element(
            text="@vtubersclips905",
            desc="@vtubersclips905",
            resource_id="vision:ocr",
            bounds=(312, 699, 724, 752),
            clickable=True,
        ),
    ]
    clean_you_ocr = [
        Element(
            text="@vtubersclips90",
            desc="@vtubersclips90",
            resource_id="vision:ocr",
            bounds=(311, 425, 583, 472),
            clickable=True,
        ),
    ]
    worker, actions = _build_nsf2_pre4_probe_worker(
        view_channel_ocr_els=merged_ocr,
        you_tab_ocr_els=clean_you_ocr,
    )
    got = verify_probe_account(worker)
    assert got == "@vtubersclips90"
    assert "safe_tap:Home" in actions

    # Wrong handle on both screens MUST still fail closed with account_guard and zero Home tap.
    wrong_ocr = [
        Element(
            text="@wrongchannel99",
            desc="@wrongchannel99",
            resource_id="vision:ocr",
            bounds=(312, 699, 724, 752),
            clickable=True,
        ),
    ]
    wrong_worker, wrong_actions = _build_nsf2_pre4_probe_worker(
        view_channel_ocr_els=wrong_ocr,
        you_tab_ocr_els=[
            Element(
                text="@wrongchannel99",
                desc="@wrongchannel99",
                resource_id="vision:ocr",
                bounds=(311, 425, 583, 472),
                clickable=True,
            ),
        ],
    )
    with pytest.raises(SessionCutoff) as exc_info:
        verify_probe_account(wrong_worker)
    assert exc_info.value.reason_code == "account_guard"
    assert "safe_tap:Home" not in wrong_actions
    assert "back_to_feed" not in wrong_actions


def test_verify_probe_account_youtube_falls_back_to_you_tab_ocr_on_corrupted_channel_ocr():
    """If View channel OCR returns a corrupted handle, You-tab header OCR recovers the clean exact handle."""
    corrupted_channel_ocr = [
        Element(
            text="@vtubersclips90x",
            desc="@vtubersclips90x",
            resource_id="vision:ocr",
            bounds=(312, 699, 724, 752),
            clickable=True,
        ),
    ]
    clean_you_ocr = [
        Element(
            text="@vtubersclips90",
            desc="@vtubersclips90",
            resource_id="vision:ocr",
            bounds=(311, 425, 583, 472),
            clickable=True,
        ),
    ]
    worker, actions = _build_nsf2_pre4_probe_worker(
        view_channel_ocr_els=corrupted_channel_ocr,
        you_tab_ocr_els=clean_you_ocr,
    )
    got = verify_probe_account(worker)
    assert got == "@vtubersclips90"
    assert "ocr:channel" in actions
    assert "ocr:you" in actions
    assert "safe_tap:Home" in actions


def test_read_you_channel_and_handle_falls_back_to_you_tab_ocr_when_view_channel_mismatches(monkeypatch):
    """YouTubeWarmup._read_you_channel_and_handle falls back to You-tab OCR when View channel OCR mismatches."""
    monkeypatch.setattr("time.sleep", lambda _s: None)

    class CorruptedChannelScreen:
        def __init__(self) -> None:
            self.page = "home"
            self.ocr_pages: list[str] = []

        def size(self) -> tuple[int, int]:
            return 1080, 2460

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.page == "home":
                return [
                    Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
                    Element(desc="You", bounds=(810, 2196, 1080, 2340), clickable=True),
                ]
            if self.page == "channel":
                base = [
                    Element(desc="VTubers Clips", bounds=(312, 568, 1032, 682)),
                    Element(desc="Edit channel", bounds=(552, 949, 1032, 1069), clickable=True),
                ]
                if force_ocr:
                    self.ocr_pages.append("channel")
                    return base + [
                        Element(
                            text="@vtubersclips90x",
                            desc="@vtubersclips90x",
                            resource_id="vision:ocr",
                            bounds=(312, 699, 724, 752),
                            clickable=True,
                        ),
                    ]
                return base
            base = [
                Element(desc="View channel", bounds=(48, 300, 264, 516), clickable=True),
                Element(desc="VTubers Clips", bounds=(312, 324, 1032, 414), clickable=True),
                Element(desc="View channel", bounds=(48, 546, 528, 666), clickable=True),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
            ]
            if force_ocr:
                self.ocr_pages.append("you")
                return base + [
                    Element(
                        text="@vtubersclips90",
                        desc="@vtubersclips90",
                        resource_id="vision:ocr",
                        bounds=(311, 425, 583, 472),
                        clickable=True,
                    ),
                ]
            return base

        def tap(self, element: Element) -> None:
            lbl = (element.desc or element.text or "").strip()
            if lbl == "You":
                self.page = "you"
            elif lbl == "View channel":
                self.page = "channel"
            elif lbl == "Home":
                self.page = "home"

        def press_back(self) -> None:
            if self.page == "channel":
                self.page = "you"

    clock = SimClock()
    phone = ReplayPhone("youtube", clock)
    spec = WarmupSpec.from_json({
        "proto": PROTO,
        "job_id": "nsf2-yt-ocr-fallback",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "profile_id": "vtubers-yt-ocr-fallback",
        "account_handle": "vtubersclips90",
        "platform": "youtube",
        "user": 11,
        "day_index": 1,
        "targets": {"watch_time_s": 0},
        "test_mode": True,
    })
    screen = CorruptedChannelScreen()
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    yt = YouTubeWarmup(driver)
    channel, handle = yt._read_you_channel_and_handle()
    assert channel == "VTubers Clips"
    assert handle == "@vtubersclips90"
    assert screen.ocr_pages == ["channel", "you"]

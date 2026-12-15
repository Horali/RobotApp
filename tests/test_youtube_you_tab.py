"""A late YouTube promo sheet must not hide the bottom bar from the You-tab step (2026-12-04 02:45)."""

from pathlib import Path

import pytest

from robotapp.journal import Journal
from robotapp.post.base import PostSpec
from robotapp.post.youtube import YouTubePoster
from robotapp.ui import Element


@pytest.fixture()
def journal(tmp_path):
    j = Journal(tmp_path / "robot.db")
    j.start_job("job-promo", "post")
    yield j
    j.close()


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


BOTTOM_BAR = [
    el("", desc="Home", bounds=(0, 2196, 270, 2232), clickable=True),
    el("", desc="Shorts", bounds=(270, 2196, 540, 2232), clickable=True),
    el("", desc="Create", bounds=(540, 2196, 810, 2232), clickable=True),
    el("", desc="You", bounds=(810, 2196, 1080, 2232), clickable=True),
]
# The sheet the phone showed at 02:45: a Shorts player with an engagement panel over the bottom bar.
PROMO_SHEET = [
    el("", desc="Pause video", bounds=(468, 380, 612, 524), clickable=True),
    el("", desc="Drag handle", bounds=(480, 108, 600, 144)),
    el("", desc="Close", bounds=(936, 144, 1080, 288), clickable=True),
    el("", desc="Remind me again", bounds=(36, 2160, 1044, 2232), clickable=True),
]


class LatePromoSheet:
    """The first read shows the promo sheet; closing it brings the bottom bar back."""

    def __init__(self) -> None:
        self.frames = [PROMO_SHEET, BOTTOM_BAR]
        self.taps: list[str] = []

    def elements(self) -> list[Element]:
        return self.frames[0]

    def tap(self, element: Element) -> None:
        self.taps.append((element.text or element.desc or "").strip())
        if (element.desc or "").strip() == "Close" and len(self.frames) > 1:
            self.frames.pop(0)

    def size(self) -> tuple[int, int]:
        return 1080, 2232


class StuckPhone:
    """Just enough of the phone for `_open_you`: it is always in front."""

    def fore_app(self):
        return "com.google.android.youtube", ""


def test_open_you_dismisses_a_late_promo_sheet_then_taps_the_tab(journal, monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    screen = LatePromoSheet()
    poster = YouTubePoster(StuckPhone(), screen, journal, "job-promo")
    poster._open_you()
    assert screen.taps == ["Close", "You"]


def test_open_you_still_fails_when_no_tab_ever_draws(journal, monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)

    class NoBar(LatePromoSheet):
        def elements(self) -> list[Element]:
            return [e for e in PROMO_SHEET if (e.desc or "") != "Close"]

    screen = NoBar()
    poster = YouTubePoster(StuckPhone(), screen, journal, "job-nobar")
    try:
        poster._open_you()
    except RuntimeError as exc:
        assert "You" in str(exc)
    else:  # pragma: no cover - the step must not pass silently
        raise AssertionError("_open_you must fail when the bottom bar never draws")
    assert "You" not in screen.taps


def test_read_you_channel_and_handle_falls_back_to_force_ocr(monkeypatch) -> None:
    from robotapp.warmup.base import PROTO, WarmupSpec
    from robotapp.warmup.replay_screen import ReplayPhone, ReplayWarmupDriver, SimClock
    from robotapp.warmup.youtube import YouTubeWarmup

    monkeypatch.setattr("time.sleep", lambda _s: None)

    class YouWithoutAtHandleScreen:
        def __init__(self) -> None:
            self.on_you = False
            self.force_ocr_called = False
            self.taps: list[str] = []

        def size(self) -> tuple[int, int]:
            return 1080, 2460

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if not self.on_you:
                return [
                    Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
                    Element(desc="You", bounds=(810, 2196, 1080, 2340), clickable=True),
                ]
            base = [
                Element(desc="View channel", bounds=(48, 300, 264, 516)),
                Element(desc="VTubers Clips", bounds=(312, 324, 1032, 414), clickable=True),
                Element(desc="View channel", bounds=(48, 546, 528, 666), clickable=True),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
            ]
            if force_ocr:
                self.force_ocr_called = True
                return base + [Element(text="@vtubersclips90", bounds=(312, 415, 620, 455))]
            return base

        def tap(self, element: Element) -> None:
            lbl = (element.desc or element.text or "").strip()
            self.taps.append(lbl)
            if lbl == "You":
                self.on_you = True
            elif lbl == "Home":
                self.on_you = False

    c = SimClock()
    p = ReplayPhone("youtube", c)
    sp = WarmupSpec.from_json({
        "proto": PROTO,
        "job_id": "s11-yt-ocr",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "profile_id": "vtubers-yt-ocr-test",
        "account_handle": "vtubersclips90",
        "platform": "youtube",
        "user": 11,
        "day_index": 1,
        "targets": {"watch_time_s": 0},
        "test_mode": True,
    })
    screen = YouWithoutAtHandleScreen()
    driver = ReplayWarmupDriver(sp, p, screen, c)
    yt = YouTubeWarmup(driver)
    channel, handle = yt._read_you_channel_and_handle()
    assert screen.force_ocr_called is True
    assert channel == "VTubers Clips"
    assert handle == "@vtubersclips90"


def test_u2_screen_elements_force_ocr_appends_ocr_elements(monkeypatch) -> None:
    import numpy as np
    from types import SimpleNamespace
    import robotapp.vision_screen as vs
    from robotapp.fake import fake_guard
    from robotapp.ui import U2Screen

    screen = U2Screen(
        device=None,
        guard=fake_guard(),
        serial="192.168.1.8:43661",
        phone=SimpleNamespace(serial="192.168.1.8:43661", adb="adb.exe"),
    )
    screen._read_elements_once = lambda: [Element(text="VTubers Clips", bounds=(10, 10, 100, 50))]  # type: ignore[method-assign]
    ocr_calls = {"n": 0}

    def fake_capture(adb, serial):
        return np.zeros((100, 100, 3), dtype=np.uint8), 1.0, "fake"

    def fake_ocr(frame, **_kw):
        ocr_calls["n"] += 1
        return [Element(text="@vtubersclips90", bounds=(10, 60, 120, 90))], 1.0

    monkeypatch.setattr(vs, "capture_frame_adb", fake_capture)
    monkeypatch.setattr(vs, "ocr_frame", fake_ocr)

    plain = screen.elements()
    assert len(plain) == 1 and ocr_calls["n"] == 0
    with_ocr = screen.elements(force_ocr=True)
    assert ocr_calls["n"] == 1
    assert [e.text for e in with_ocr] == ["VTubers Clips", "@vtubersclips90"]

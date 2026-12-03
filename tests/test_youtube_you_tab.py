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

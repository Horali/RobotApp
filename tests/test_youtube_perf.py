"""Focused regression tests for YouTube adaptive polling, Chrome fallback, and CLI/leakcheck fast paths."""

from __future__ import annotations

from pathlib import Path

from robotapp import clip as clip_mod
from robotapp import leakcheck
from robotapp.fake import FakePhone, FakeScreen
from robotapp.journal import Journal
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.ui import Element


def _el(text: str = "", desc: str = "", bounds: tuple[int, int, int, int] = (0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, resource_id="", clickable=clickable, enabled=True)


def test_youtube_read_link_falls_back_to_paste_in_chrome_in_secondary_space(tmp_path: Path, monkeypatch, gate_on) -> None:
    gate_on("youtube_chrome_link_fallback")   # the Chrome-paste route is OFF by default (risk 4); this covers it ON
    phone = FakePhone()
    j = Journal(tmp_path / "robot.db")
    j.start_job("j-yt-chrome", "post")

    class _NoClipNoSearchScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__([
                _el("Home", desc="Home", bounds=(0, 2200, 200, 2360), clickable=True),
                _el("You", desc="You", bounds=(820, 2200, 1080, 2360), clickable=True),
            ])
            self.state = "home"

        def elements(self) -> list[Element]:
            if self.state == "you":
                return [_el("View channel", bounds=(40, 300, 500, 360), clickable=True)]
            if self.state == "channel":
                return [_el(desc="More actions", bounds=(900, 900, 1040, 1000), clickable=True)]
            if self.state == "menu":
                return [_el("Share", bounds=(100, 1400, 900, 1500), clickable=True)]
            if self.state == "share":
                return [_el("Copy link", bounds=(100, 1600, 900, 1700), clickable=True), _el("Share to")]
            return super().elements()

        def tap(self, element: Element) -> None:
            lbl = (element.text or element.desc or "").strip()
            if lbl == "You":
                self.state = "you"
            elif lbl == "View channel":
                self.state = "channel"
            elif lbl == "More actions":
                self.state = "menu"
            elif lbl == "Share":
                self.state = "share"

        def clipboard(self) -> str | None:
            return None  # Android 13 secondary space hides clipboard from u2

    called_chrome = [0]

    def _fake_paste(ph, sc, user, pattern):
        called_chrome[0] += 1
        assert user == 11
        return "https://youtube.com/shorts/SpaceClip99"

    monkeypatch.setattr(clip_mod, "paste_in_chrome", _fake_paste)
    poster = YouTubePoster(phone, _NoClipNoSearchScreen(), j, "j-yt-chrome", package=YOUTUBE, user=11)
    url = poster._read_link()
    j.close()

    assert called_chrome[0] == 1
    assert url == "https://youtube.com/shorts/SpaceClip99"


def test_dismiss_chrome_intro_fast_exits_on_loaded_non_intro_page(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(leakcheck.time, "sleep", sleeps.append)

    class _CountingScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__([_el("1.1.1.1"), _el("fl=123 ip=1.2.3.4")])
            self.reads = 0

        def elements(self) -> list[Element]:
            self.reads += 1
            return super().elements()

    screen = _CountingScreen()
    assert leakcheck.dismiss_chrome_intro(screen) == 0
    assert screen.reads == 1
    assert sleeps == []

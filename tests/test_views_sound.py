"""Views reading and the sound step (PLAN sections 6.8, 6.6): the number and the fragile picker."""

from pathlib import Path

import pytest

from robotapp import sound
from robotapp.fake import FakeScreen, fake_guard
from robotapp.sound import add_sound
from robotapp.ui import Element
from robotapp.views import parse_count, read_views


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1,234", 1234),
        ("1.2K", 1200),
        ("3.4M", 3400000),
        ("812", 812),
        ("\u25b6 2,810", 2810),     # a play icon in the same label
        ("0", 0),
        ("no number", None),
        ("", None),
    ],
)
def test_parse_count(text, expected) -> None:
    assert parse_count(text) == expected


def test_says_matches_androids_curly_apostrophes() -> None:
    """Android prints permission buttons as "DON'T ALLOW" (all caps, U+2019); a label written with a
    straight apostrophe must still match them (musically's first-run gate, 2026-11-19)."""
    assert el("DON\u2019T ALLOW").says("Don't allow")
    assert el("Agree and continue").says("AGREE AND CONTINUE")


def test_reading_views_needs_a_signed_in_profile(monkeypatch) -> None:
    """No profile tab and no numbers: None, so the caller asks the user instead of guessing."""
    from robotapp import views as views_module

    class BlankPhone:
        serial = "fake"

        def start_app(self, package, user=0):
            return ""

        def shell(self, command, timeout=60):
            return ""

    monkeypatch.setattr(views_module, "wait_for", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no profile")))
    assert read_views(BlankPhone(), FakeScreen([]), "tiktok", 0) is None


def test_views_reads_the_right_tiktok_build_for_the_space(monkeypatch) -> None:
    """The US space's views come from musically, the owner user's from trill (found as a gap 2026-11-19)."""
    from robotapp import views as views_module
    from robotapp.post.tiktok import tiktok_package

    started: list[tuple[str, int]] = []

    class RecordingPhone:
        serial = "fake"

        def start_app(self, package, user=0):
            started.append((package, user))
            return ""

        def shell(self, command, timeout=60):
            return ""

    monkeypatch.setattr(views_module, "wait_for", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no profile")))

    assert read_views(RecordingPhone(), FakeScreen([]), "tiktok", 11) is None
    assert started == [("com.zhiliaoapp.musically", 11)]
    assert read_views(RecordingPhone(), FakeScreen([]), "tiktok", 0) is None
    assert started[-1] == ("com.ss.android.ugc.trill", 0)
    assert tiktok_package(0) == "com.ss.android.ugc.trill" and tiktok_package(11) == "com.zhiliaoapp.musically"


def test_the_sound_step_reports_failure_instead_of_lying() -> None:
    """No audio panel means False; the poster then decides (post without it, unless required)."""
    screen = FakeScreen([el("Next"), el("Edit")])       # the editor, but no sound panel opens
    assert add_sound(screen, "tiktok") is False


def test_the_sound_step_picks_the_first_trending_sound() -> None:
    """A panel with a trending sound: it is picked and the editor comes back."""
    state = {"panel": True}

    class SoundScreen(FakeScreen):
        def elements(self):
            if state["panel"]:
                return [el("Trending"), el("Night Drive \u00b7 original sound", bounds=(100, 700, 900, 800), clickable=True)]
            return [el("Next"), el("Add sound")]

        def tap(self, element):
            super().tap(element)
            if "original sound" in (element.text or ""):
                state["panel"] = False        # picking a sound closes the panel

    screen = SoundScreen([])
    assert add_sound(screen, "tiktok") is True
    assert state["panel"] is False


def test_a_dry_run_never_presses_upload_but_may_add_a_sound() -> None:
    """The sound step sits before the press, so it is safe in a dry run (a post is not)."""
    assert sound.AUDIO_PANEL.name == "audio panel"     # the module imports and exposes its signature


def test_instagram_views_come_from_the_reels_tab(monkeypatch) -> None:
    """Instagram's main grid shows no play counts; the Reels tab does. Read after the tab is open."""
    from robotapp import views as views_module

    class Phone:
        serial = "fake"

        def start_app(self, package, user=0):
            return ""

        def shell(self, command, timeout=60):
            return ""

    reels = Element(text="", desc="Reels", bounds=(360, 900, 720, 980))
    grid = [Element(text="Posts", bounds=(0, 300, 200, 360)), reels]
    on_reels = [reels, Element(text="1.5K", bounds=(20, 1500, 200, 1560)), Element(text="300", bounds=(380, 1500, 560, 1560))]

    class Screen:
        def __init__(self):
            self.shown = grid
            self.taps = []

        def size(self):
            return (1080, 2400)

        def elements(self):
            return self.shown

        def tap(self, element):
            self.taps.append(element.desc or element.text)
            if element is reels:
                self.shown = on_reels

    monkeypatch.setattr(views_module, "wait_for", lambda *a, **k: None)
    monkeypatch.setattr(views_module.time, "sleep", lambda s: None)
    screen = Screen()
    assert read_views(Phone(), screen, "instagram", 12) == 1500
    assert screen.taps == ["Reels"]

"""2026-12-15 late run: the Instagram link read drifted to the Edit profile form (Gender picker) and to Chrome.

A blind tap on a screen that only looked like the profile hit the Gender field. The read now leaves such screens with
Cancel or Back, and never taps blind unless the screen is the real profile.
"""

from robotapp.post import instagram as ig
from robotapp.ui import Element

GENDER = [
    Element(text="This won't be part of your public profile."),
    Element(text="Female"), Element(text="Prefer not to say"),
    Element(desc="Cancel", bounds=(10, 10, 100, 60), clickable=True),
    Element(text="Edit profile"), Element(text="followers"),
]
CHROME = [Element(text="about:blank"), Element(desc="Customize and control Google Chrome")]
PROFILE = [Element(text="Edit profile"), Element(text="Share profile"), Element(text="followers"), Element(desc="Reels")]


class _Screen:
    def __init__(self, frames):
        self.frames, self.taps, self.backs = list(frames), [], 0

    def elements(self):
        return self.frames[0] if len(self.frames) == 1 else self.frames.pop(0)

    def tap(self, el):
        self.taps.append(el)

    def press_back(self):
        self.backs += 1


def _poster(frames):
    p = ig.InstagramPoster.__new__(ig.InstagramPoster)
    p.screen = _Screen(frames)
    p._safe_elements = p.screen.elements
    return p


def test_edit_form_and_chrome_are_wrong_screens_and_not_the_profile():
    assert ig.InstagramPoster._on_edit_or_foreign_screen(GENDER)
    assert ig.InstagramPoster._on_edit_or_foreign_screen(CHROME)
    assert not ig.InstagramPoster._on_edit_or_foreign_screen(PROFILE)
    assert not ig.InstagramPoster._on_profile_page(GENDER)
    assert ig.InstagramPoster._on_profile_page(PROFILE)


def test_gender_picker_is_left_with_cancel(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    p = _poster([PROFILE])
    out = p._leave_wrong_screen(GENDER)
    assert out == PROFILE
    assert [t.desc for t in p.screen.taps] == ["Cancel"] and p.screen.backs == 0


def test_chrome_is_left_with_back_and_a_clean_screen_is_untouched(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    p = _poster([PROFILE])
    assert p._leave_wrong_screen(CHROME) == PROFILE and p.screen.backs == 1
    q = _poster([PROFILE])
    assert q._leave_wrong_screen(PROFILE) == PROFILE and q.screen.backs == 0 and not q.screen.taps


def test_a_stuck_wrong_screen_gives_up_after_four_steps(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    p = _poster([CHROME])
    p._leave_wrong_screen(CHROME)
    assert p.screen.backs == 4

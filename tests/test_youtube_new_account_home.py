"""A brand-new account's empty Home shows "Search YouTube" in the page (seen on the phone, 2026-12-24)."""
from robotapp.ui import Element
from robotapp.warmup.youtube import YouTubeWarmup

HOME = [
    Element(desc="Search", bounds=(936, 108, 1080, 252), clickable=True),
    Element(desc="Search YouTube", bounds=(213, 753, 867, 873), clickable=True),
    Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True),
]


class _Screen:
    def __init__(self) -> None:
        self.open = False

    def size(self):
        return 1080, 2460

    def elements(self):
        return [Element(text="Search YouTube", bounds=(168, 132, 672, 228), clickable=True)] if self.open else HOME


class _Driver:
    def __init__(self, screen) -> None:
        self.screen, self.tapped = screen, []

    def safe_tap(self, el):
        self.tapped.append(el.bounds)
        self.screen.open = el.bounds[1] < 250
        return True

    def pause(self, _s):
        pass


def test_the_home_button_is_not_the_search_field():
    assert not YouTubeWarmup._has_search_input(HOME)


def test_the_top_search_button_is_tapped_on_an_empty_home():
    w = YouTubeWarmup.__new__(YouTubeWarmup)
    w.screen = _Screen()
    w.driver = _Driver(w.screen)
    assert w._open_search_edit()
    assert w.driver.tapped == [(936, 108, 1080, 252)]

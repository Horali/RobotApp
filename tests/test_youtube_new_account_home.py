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


class _Spin(_Driver):
    def __init__(self, reads_until_ready: int) -> None:
        self.left = reads_until_ready

    def sleep(self, _s):
        self.left -= 1


def _slow(reads: int):
    from types import SimpleNamespace

    w = YouTubeWarmup.__new__(YouTubeWarmup)
    w.spec = SimpleNamespace(test_mode=False)
    w.driver = _Spin(reads)
    spinner = Element(desc="Please Wait", bounds=(468, 1080, 612, 1224))
    w._read_checked_elements = lambda: [spinner] if w.driver.left > 0 else HOME
    return w, [spinner]


def test_a_slow_short_is_waited_for():
    w, spinner = _slow(12)
    assert w._wait_shorts_ready(spinner) == HOME


def test_a_short_that_never_loads_ends_the_session():
    import pytest

    from robotapp.warmup.base import SessionCutoff

    w, spinner = _slow(1000)
    with pytest.raises(SessionCutoff, match="too slow"):
        w._wait_shorts_ready(spinner)

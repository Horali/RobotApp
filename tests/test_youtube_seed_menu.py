"""Search result page of 2026-12-27 (query OverSimplified): the robot opened Help instead of the channel."""
from __future__ import annotations

from robotapp.ui import Element
from robotapp.warmup.replay_screen import SimClock
from robotapp.warmup.youtube import YouTubeWarmup

from test_nsf2_youtube import _make_driver

YT = "com.google.android.youtube:id/"
QUERY = Element(text="OverSimplified", resource_id=YT + "search_query", bounds=(168, 132, 672, 228), clickable=True)
MORE = Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True)
CARD = [
    Element(desc="Subscribe to OverSimplified.", bounds=(36, 564, 528, 684), clickable=True),
    Element(desc="View Channel", bounds=(552, 564, 1044, 684), clickable=True),
]
VIDEO_LINK = Element(desc="Go to channel OverSimplified", bounds=(36, 1447, 144, 1555), clickable=True)
CHIP_BAR = Element(desc="filters", bounds=(0, 252, 1080, 396))
SEARCH_FILTERS = Element(text="Search filters", resource_id=YT + "title", bounds=(528, 147, 1020, 212))
HELP = Element(text="Help & feedback", resource_id=YT + "title", bounds=(528, 291, 1020, 356))
IDS = {"oversimplified": "OverSimplified"}


class _Screen:
    def __init__(self, reads):
        self.reads, self.taps = list(reads), []

    def size(self):
        return (1080, 2460)

    def elements(self, *, force_ocr=False):
        return list(self.reads.pop(0) if len(self.reads) > 1 else self.reads[0])

    def tap(self, el):
        self.taps.append(el)

    def press_back(self):
        pass


def _worker(screen, tmp_path):
    driver, _ = _make_driver(screen, SimClock(start=0.0), tmp_path=tmp_path, watch_time_s=120)
    return YouTubeWarmup(driver)


def test_view_channel_wins_over_the_small_link_in_a_video(tmp_path):
    page = [QUERY, MORE, *CARD, VIDEO_LINK]
    worker = _worker(_Screen([page]), tmp_path)
    assert worker._featured_channel_matches(page, IDS) == [("oversimplified", CARD[1])]
    assert worker._channel_result_matches(page, IDS, filtered=True) == [("oversimplified", CARD[1])]
    assert worker._channel_result_matches(page, IDS, direct_only=True) == [("oversimplified", VIDEO_LINK)]


def test_card_of_another_channel_or_in_an_ad_is_not_used(tmp_path):
    other = Element(desc="Subscribe to OverSimplified Fans.", bounds=CARD[0].bounds, clickable=True)
    worker = _worker(_Screen([[QUERY]]), tmp_path)
    assert worker._featured_channel_matches([other, CARD[1]], IDS) == []
    ad = Element(desc="Sponsored card", bounds=(0, 500, 1080, 800))
    assert worker._featured_channel_matches([ad, *CARD], IDS) == []


def test_chip_bar_is_never_the_menu_row(tmp_path):
    worker = _worker(_Screen([[QUERY]]), tmp_path)
    assert worker._filter_menu_row([QUERY, MORE, CHIP_BAR]) is None
    assert worker._filter_menu_row([CHIP_BAR, HELP, SEARCH_FILTERS]) is SEARCH_FILTERS


def test_slow_menu_is_read_again_and_help_is_not_tapped(tmp_path):
    page = [QUERY, MORE, CHIP_BAR]
    screen = _Screen([page, [SEARCH_FILTERS, HELP], [QUERY]])
    _worker(screen, tmp_path)._open_channel_filter([QUERY, MORE], 2460)
    assert screen.taps[:2] == [MORE, SEARCH_FILTERS]
    assert not any(t.bounds[1] < 324 < t.bounds[3] for t in screen.taps)


def test_blank_channel_page_is_read_again(tmp_path):
    blank = [Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True)]
    page = [
        *blank,
        Element(desc="The Money Guy Show. @MoneyGuyShow", bounds=(36, 500, 900, 640)),
        Element(desc="Home", bounds=(0, 1100, 200, 1220), clickable=True),
        Element(desc="Videos", bounds=(200, 1100, 420, 1220), clickable=True),
    ]
    screen = _Screen([blank, blank, blank, page])
    assert _worker(screen, tmp_path)._channel_page() == page


def test_channel_page_that_never_loads_ends(tmp_path):
    blank = [Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True)]
    assert _worker(_Screen([blank]), tmp_path)._channel_page() == blank

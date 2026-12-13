"""2026-12-13 morning run: 7 of 8 posted, two YouTube links unread, one Instagram share unconfirmed.

1. The YouTube link read ASSUMED the You page. A retry that started on the channel page tapped "You" (a no-op
   there) and gave up; another started on a Short player. Now it looks first and proves the page it acts on.
2. After the Share tap the sheet never came (the tap hit the sliding sheet's scrim). It waited 20 s on a menu
   that was gone. Now the sheet gets 6 s and a miss starts the menu again, three tries in all.
3. The Instagram share wait pressed Back on the Reel editor: that asks "Save draft? ... lose this draft".
4. With stdout closed (`[Errno 22]`) every robot event was thrown away, including why four VPN rebuilds failed.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post import instagram as ig
from robotapp.post import youtube as yt
from robotapp.upload_watch import UploadProgressTracker
from robotapp.ui import Element


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def time(self) -> float:
        return self.now


# What the channel page, a video's menu and a Short player really exposed (incidents 080016 / 080410 / 071921).
GRID = [
    el("Edit channel", clickable=True), el(desc="Drafts", clickable=True),
    el(desc="More actions", bounds=(653, 1447, 707, 1501), clickable=True),
    el(desc="More actions", bounds=(1014, 1447, 1068, 1501), clickable=True),
    el(desc="You", bounds=(800, 2300, 900, 2400), clickable=True),
]
MENU = [
    el("Promote", bounds=(180, 431, 366, 496)), el("Share", bounds=(180, 575, 305, 640)),
    el("Edit", bounds=(180, 863, 262, 928)), el("Delete", bounds=(180, 1151, 317, 1216)),
]
SHEET = [el("Copy link", clickable=True), el("Share to")]
PLAYER = [el(desc="Go to channel", clickable=True), el(desc="Share", clickable=True),
          el(desc="You", bounds=(800, 2300, 900, 2400), clickable=True)]
YOU_PAGE = [el(desc="View channel", clickable=True), el("History")]


class ChannelScreen:
    """A phone that is on the channel grid. Tapping Share misses `misses` times (the scrim eats the tap)."""

    def __init__(self, state: str = "grid", misses: int = 0) -> None:
        self.state = state
        self.misses = misses
        self.taps: list[str] = []
        self.backs = 0

    def elements(self) -> list[Element]:
        return {"grid": GRID, "menu": MENU, "sheet": SHEET, "player": PLAYER, "you": YOU_PAGE}[self.state]

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, element: Element) -> None:
        label = element.text or element.desc
        self.taps.append(label)
        if self.state == "grid" and label == "More actions":
            self.state = "menu"
        elif self.state == "menu" and label == "Share":
            if self.misses > 0:
                self.misses -= 1
                self.state = "grid"            # the tap closed the sheet instead of using it
            else:
                self.state = "sheet"
        elif self.state == "you" and label == "View channel":
            self.state = "grid"

    def press_back(self) -> None:
        self.backs += 1
        if self.state in ("menu", "sheet"):
            self.state = "grid"


def yt_poster(screen: ChannelScreen) -> yt.YouTubePoster:
    p = yt.YouTubePoster(FakePhone(guard=fake_guard()), screen, Journal(Path(":memory:")), "job-yt", user=10)
    p._publish_if_private = lambda els, more: (els, more)
    return p


def test_a_retry_that_starts_on_the_channel_page_does_not_look_for_the_you_page(monkeypatch):
    monkeypatch.setattr(yt, "time", Clock())
    screen = ChannelScreen("grid")
    p = yt_poster(screen)
    p._open_you = lambda: pytest.fail("the read was already on the channel page")
    assert p._reach_channel_page() is not None
    assert screen.taps == []


def test_a_retry_that_starts_on_a_short_player_opens_the_you_tab_and_then_the_channel(monkeypatch):
    monkeypatch.setattr(yt, "time", Clock())
    screen = ChannelScreen("player")
    p = yt_poster(screen)
    p._open_you = lambda: setattr(screen, "state", "you")
    els = p._reach_channel_page()
    assert yt.YouTubePoster._on_channel_grid(els)
    assert screen.taps == ["View channel"]       # nothing on the player page was tapped


def test_the_share_sheet_is_found_when_the_first_tap_misses(monkeypatch):
    monkeypatch.setattr(yt, "time", Clock())
    screen = ChannelScreen("grid", misses=1)
    p = yt_poster(screen)
    sheet = p._open_share_sheet(GRID)
    assert yt.SHARE_SHEET.matches(sheet)
    assert screen.taps.count("More actions") == 2          # the menu was opened again after the miss


def test_the_share_sheet_gives_up_after_three_tries_and_says_so(monkeypatch):
    monkeypatch.setattr(yt, "time", Clock())
    screen = ChannelScreen("grid", misses=9)
    with pytest.raises(RuntimeError, match="share sheet did not open"):
        yt_poster(screen)._open_share_sheet(GRID)
    assert screen.taps.count("More actions") == 3


# -- Instagram share wait -------------------------------------------------------------------------------
class IgScreen:
    def __init__(self, clock: Clock, steps: list[tuple[float, list[Element]]]) -> None:
        self.clock = clock
        self.steps = steps
        self.backs = 0
        self.taps: list[str] = []

    def elements(self) -> list[Element]:
        shown = self.steps[0][1]
        for after, els in self.steps:
            if self.clock.now - 1000.0 >= after:
                shown = els
        return shown

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, element: Element) -> None:
        self.taps.append(element.text or element.desc)

    def press_back(self) -> None:
        self.backs += 1


def _ig_poster(monkeypatch, screen: IgScreen, clock: Clock) -> ig.InstagramPoster:
    monkeypatch.setattr(ig, "time", clock)
    monkeypatch.setattr(UploadProgressTracker, "sample", lambda self, *a, **k: {"stalled": False, "done": False})
    return ig.InstagramPoster(FakePhone(guard=fake_guard()), screen, Journal(Path(":memory:")), "job-ig", user=10)


def test_the_share_wait_never_presses_back_on_the_reel_editor(monkeypatch):
    clock = Clock()
    composer = [el("Share", clickable=True), el("Write a caption")]
    screen = IgScreen(clock, [(0, composer), (60, [el("Your reel has been shared")])])
    _ig_poster(monkeypatch, screen, clock)._wait_shared(timeout_s=300.0)
    assert screen.backs == 0


def test_the_share_wait_answers_the_discard_draft_dialog_with_keep_editing(monkeypatch):
    clock = Clock()
    dialog = [el("Save draft?"), el("Start over", clickable=True), el("Save draft", clickable=True),
              el("Keep editing", clickable=True)]
    screen = IgScreen(clock, [(0, dialog), (5, [el("Your reel has been shared")])])
    _ig_poster(monkeypatch, screen, clock)._wait_shared(timeout_s=300.0)
    assert screen.taps and set(screen.taps) == {"Keep editing"}
    assert screen.backs == 0


# -- events when stdout is gone --------------------------------------------------------------------------
def test_an_event_is_logged_when_stdout_is_closed(monkeypatch, caplog):
    from robotapp import cli

    def broken_print(*args, **kwargs):
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr("builtins.print", broken_print)
    with caplog.at_level("INFO", logger="robotapp"):
        cli.emit({"t": "info", "name": "vpn not up", "detail": "sfa dead"})
    assert any("vpn not up" in r.getMessage() and "sfa dead" in r.getMessage() for r in caplog.records)


# -- the two things to read next time --------------------------------------------------------------------
def test_a_foreign_app_in_front_is_traced_once_a_minute(monkeypatch, caplog):
    from robotapp.post import base

    clock = Clock()
    monkeypatch.setattr(base, "time", clock)
    monkeypatch.setattr(base, "_last_front_trace", -1000.0)
    asked: list[str] = []
    phone = SimpleNamespace(shell=lambda cmd, timeout=20: asked.append(cmd) or
                            "mResumedActivity: com.android.chrome/.Main launchedFromPackage=com.facebook.katana")
    with caplog.at_level("WARNING", logger="robotapp"):
        base.trace_foreign_front(phone, "com.android.chrome", "com.zhiliaoapp.musically", "(tiktok)")
        base.trace_foreign_front(phone, "com.android.chrome", "com.zhiliaoapp.musically", "(tiktok)")
    assert len(asked) == 1
    assert any("launchedFromPackage=com.facebook.katana" in r.getMessage() for r in caplog.records)


def test_a_vpn_that_is_not_ready_is_written_to_the_log(monkeypatch, caplog):
    from robotapp import cli, vpn

    monkeypatch.setattr(vpn, "vpn_state", lambda phone, user: {
        "up": False, "always_on_app": "x", "lockdown": True, "sfa_alive": False, "detail": "no VPN network"})
    monkeypatch.setattr(vpn, "whitelist_doze", lambda *a, **k: None)
    phone = SimpleNamespace(start_app=lambda *a, **k: None)
    with caplog.at_level("WARNING", logger="robotapp"):
        cli.ensure_vpn(phone, None, None, None, 10, "", lambda e: None, wait_s=0.0, sleep=lambda s: None)
    assert any("vpn not ready" in r.getMessage() and "no VPN network" in r.getMessage() for r in caplog.records)

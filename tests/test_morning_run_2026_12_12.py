"""2026-12-12 morning run: one post missed (G2G TikTok) and three links unread. Root causes, all platforms.

1. The editor signatures matched feeds, so a failed route looked like a reached editor.
2. The TikTok share route had no way back to the camera route when it ended on the feed.
3. The link reads acted on pages they had not proven (TikTok Search page, YouTube watch history).
4. One 9 s adb relink round was all a dropped Wi-Fi link got, and it came back 10 s later.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp.adb import AdbPhone
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post import instagram as ig
from robotapp.post import tiktok as tt
from robotapp.post import youtube as yt
from robotapp.sound import IG_EDITOR, TIKTOK_EDITOR
from robotapp.ui import Element


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False, rid: str = "") -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable, resource_id=rid)


# What the For You feed really exposed at 07:36 (incident 073627-tiktok-editor).
TT_FEED = [
    el("For You"), el("Following"), el("Home"), el("Inbox"), el("Profile"),
    el(desc="Sound: DON`T STOP - Slowed++ by GLXXMSTRIDER"), el(desc="Create", clickable=True),
]
TT_EDITOR = [el("Next", clickable=True), el("Add sound"), el(desc="Edit")]
TT_PROFILE = [el("Edit profile"), el("Followers"), el("Inbox"), el("Profile")]


def test_the_tiktok_feed_is_not_the_editor_but_the_editor_is():
    assert not tt.EDITOR.matches(TT_FEED)
    assert not tt.EDITOR.matches(TT_PROFILE)
    assert tt.EDITOR.matches(TT_EDITOR)
    assert not TIKTOK_EDITOR.matches(TT_FEED)
    assert TIKTOK_EDITOR.matches(TT_EDITOR)


def test_a_status_bar_word_never_hides_the_real_editor():
    status_bar = el(desc="Gmail notification: Inbox", rid="com.android.systemui:id/notification_icon")
    assert tt.EDITOR.matches(TT_EDITOR + [status_bar])
    inbox_in_nav = el("For You", rid="com.android.systemui:id/x")
    assert tt.EDITOR.matches(TT_EDITOR + [inbox_in_nav])


def test_instagram_feed_and_profile_are_not_the_editor():
    feed = [el(desc="Your story"), el(desc="Original audio"), el(desc="Reels")]
    profile = [el("Edit profile"), el("Followers")]
    editor = [el("Next", clickable=True), el(desc="Trim"), el(desc="Audio")]
    assert not ig.EDITOR.matches(feed)
    assert not ig.EDITOR.matches(profile)
    assert ig.EDITOR.matches(editor)
    assert not IG_EDITOR.matches(feed)
    assert IG_EDITOR.matches(editor)


def test_youtube_home_and_history_are_not_the_editor():
    home = [el(desc="Home"), el(desc="Shorts"), el(desc="Subscriptions"), el("Next video")]
    history = [el("Search watch history"), el("Next")]
    editor = [el(desc="Exit editor"), el("Next", clickable=True)]
    assert not yt.EDITOR.matches(home)
    assert not yt.EDITOR.matches(history)
    assert yt.EDITOR.matches(editor)


class Clock:
    """A fake `time` for the poster: sleeping moves the clock, nothing really waits."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Screen:
    def __init__(self, shows: list[list[Element]]) -> None:
        self.shows = shows
        self.reads = 0
        self.taps: list[str] = []
        self.backs = 0

    def elements(self) -> list[Element]:
        index = min(self.reads, len(self.shows) - 1)
        self.reads += 1
        return self.shows[index]

    def tap(self, element: Element) -> None:
        self.taps.append(element.text or element.desc)

    def press_back(self) -> None:
        self.backs += 1

    def size(self) -> tuple[int, int]:
        return (1080, 2400)


def poster(screen: Screen) -> tt.TikTokPoster:
    return tt.TikTokPoster(
        FakePhone(guard=fake_guard()), screen, Journal(Path(":memory:")), "job-0612",
        package="com.ss.android.ugc.trill", user=0,
    )


def test_the_share_route_that_ends_on_the_feed_gives_up_so_the_camera_route_can_run(monkeypatch):
    monkeypatch.setattr(tt, "time", Clock())
    screen = Screen([TT_FEED])
    p = poster(screen)
    monkeypatch.setattr(p, "_left_the_app", lambda: False)
    assert p._share_reached_editor(timeout_s=60) is False


def test_the_share_route_that_reaches_the_editor_is_kept(monkeypatch):
    monkeypatch.setattr(tt, "time", Clock())
    screen = Screen([TT_FEED, TT_EDITOR])     # the feed shows once while the editor loads
    p = poster(screen)
    monkeypatch.setattr(p, "_left_the_app", lambda: False)
    assert p._share_reached_editor(timeout_s=60) is True


def test_a_chrome_tab_on_top_of_tiktok_is_backed_out_of():
    screen = Screen([TT_FEED])
    p = poster(screen)
    p.phone.focused_window = lambda: "Window{1 u0 com.android.chrome/org.chromium.chrome.browser.customtabs.CustomTabActivity}"
    p.phone.start_app = lambda *a, **k: None
    assert p._left_the_app() is True
    assert screen.backs == 1


def test_tiktok_link_read_backs_out_of_the_search_page_before_it_opens_the_profile(monkeypatch):
    monkeypatch.setattr(tt, "time", Clock())
    search_page = [el("Search"), el("See more"), el("Ask Tako")]
    screen = Screen([search_page, search_page, TT_FEED, TT_FEED, TT_PROFILE, TT_PROFILE])
    p = poster(screen)
    monkeypatch.setattr(p, "_tap_nav", lambda label: label == "Profile" and screen.reads >= 3)
    monkeypatch.setattr(p, "_back_to_feed", lambda: screen.shows.__setitem__(slice(None), [TT_FEED]) or setattr(screen, "reads", 3))
    monkeypatch.setattr(tt, "wait_for", lambda *a, **k: TT_PROFILE)
    p._open_profile()


# -- adb ---------------------------------------------------------------------------------------------
def test_a_dropped_link_gets_more_than_one_relink_round(monkeypatch):
    calls = []
    outcomes = [(1, "adb: device '192.168.1.8:5555' not found"), (0, "")]

    def run(cmd, capture_output=True, timeout=None):
        calls.append(cmd)
        code, err = outcomes.pop(0)
        return SimpleNamespace(returncode=code, stdout=b"ok" if code == 0 else b"", stderr=err.encode())

    monkeypatch.setattr(adb_mod.subprocess, "run", run)
    phone = AdbPhone(Path("adb"), "192.168.1.8:5555", guard=SimpleNamespace(check=lambda a: None))
    rounds = iter([False, False, True])
    monkeypatch.setattr(phone, "_relink", lambda: next(rounds))
    assert phone.shell("am get-current-user") == "ok"
    assert len(calls) == 2          # the command ran once more, after the third round only


def test_relink_rounds_stop_when_the_two_minute_limit_is_reached(monkeypatch):
    phone = AdbPhone(Path("adb"), "192.168.1.8:5555", guard=SimpleNamespace(check=lambda a: None))
    seen = []
    monkeypatch.setattr(phone, "_relink", lambda: seen.append(1) or False)
    monkeypatch.setattr(phone, "link_dead_exceeded", lambda: True)
    assert phone._relink_rounds() is False
    assert len(seen) == 1


# -- YouTube link read -------------------------------------------------------------------------------
def _yt_poster(screen: Screen) -> yt.YouTubePoster:
    p = yt.YouTubePoster(FakePhone(guard=fake_guard()), screen, Journal(Path(":memory:")), "job-yt", user=12)
    p._open_you = lambda: None
    p._still_uploading = lambda els: False
    return p


def test_the_youtube_link_read_never_taps_a_history_row_when_the_channel_entry_is_missing(monkeypatch):
    monkeypatch.setattr(yt, "time", Clock())
    you_page = [el("History"), el(desc="More actions", clickable=True), el(desc="Playlists")]
    screen = Screen([you_page])
    with pytest.raises(RuntimeError, match="View channel"):
        _yt_poster(screen)._read_link()
    assert screen.taps == []          # nothing on the You page was tapped


def test_the_youtube_link_read_backs_out_of_the_watch_history(monkeypatch):
    monkeypatch.setattr(yt, "time", Clock())
    you_page = [el(desc="View channel", clickable=True), el("History")]
    history = [el("Search watch history"), el(desc="More actions", clickable=True)]
    screen = Screen([you_page, you_page, history])   # read 1 is the upload check, 2 the You page, 3 after the tap
    with pytest.raises(RuntimeError, match="watch history"):
        _yt_poster(screen)._read_link()
    assert screen.backs == 1

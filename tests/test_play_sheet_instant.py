"""Play's "TikTok needs to download additional files" sheet closes AT ONCE in every TikTok flow (owner 2026-12-14).

Rules under test: never tap Download from Play, never wait for the Dismiss control to load, close it on a cold
start / mid browse / after Create, keep the stop-after-a-loop safety, and bring the app back after a VPN restart.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from robotapp import play_sheet
from robotapp.fake import FakePhone, fake_guard, fake_warmup_guard
from robotapp.journal import Journal
from robotapp.post.tiktok import TikTokPoster
from robotapp.ui import Element
from robotapp.warmup import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.fake_screen import FakeWarmupScreen

PKG = "com.zhiliaoapp.musically"
SFA = "io.nekohasekai.sfa"


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


SHEET = [
    el("TikTok needs to download additional files to add features", bounds=(25, 900, 1055, 1000)),
    el("Download from Play", bounds=(100, 1400, 900, 1500), clickable=True),
    el("Dismiss update dialog", bounds=(100, 1600, 900, 1700), clickable=True),
]
SHEET_NO_CONTROL = SHEET[:2]  # the Dismiss control has not loaded yet
HOME = [
    el("For You", bounds=(0, 2200, 200, 2300)),
    el(desc="Create", bounds=(480, 2200, 600, 2320), clickable=True),
    el(desc="Profile", bounds=(900, 2200, 1080, 2320), clickable=True),
]


class PlayScreen:
    """Shows the sheet while `phone._fore` is Play; Dismiss/Back hand the screen back to `then`."""

    def __init__(self, phone: FakePhone, sheet: list[Element], then: list[Element], *, sheet_reads: int = 1) -> None:
        self.phone, self.sheet, self.then = phone, sheet, then
        self.sheet_reads = sheet_reads
        self.taps: list[str] = []
        self.shots: list[Path] = []

    def elements(self) -> list[Element]:
        if self.sheet_reads > 0:
            self.sheet_reads -= 1
            self.phone._fore = play_sheet.PLAY_PACKAGE
            return self.sheet
        return self.then

    def tap(self, element: Element) -> None:
        self.taps.append(element.text or element.desc)
        if "Dismiss" in (element.text or element.desc):
            self.phone._fore = PKG

    def press_back(self) -> None:
        self.taps.append("back")
        self.phone._fore = PKG

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def screenshot(self, path: Path) -> None:
        self.shots.append(path)


def _poster(screen, phone) -> TikTokPoster:
    return TikTokPoster(phone, screen, Journal(Path(":memory:")), "job-instant", package=PKG, user=11)


# --- the shared close routine -------------------------------------------------------------------------------------


def test_close_taps_dismiss_and_never_download() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=0)
    phone._fore = play_sheet.PLAY_PACKAGE
    assert play_sheet.close_play_sheet(phone, screen, SHEET, package=PKG, user=11, sleep=lambda _s: None) is True
    assert screen.taps == ["Dismiss update dialog"]


def test_close_presses_back_at_once_when_the_dismiss_control_has_not_loaded() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = PlayScreen(phone, SHEET_NO_CONTROL, HOME, sheet_reads=0)
    phone._fore = play_sheet.PLAY_PACKAGE
    slept: list[float] = []
    assert play_sheet.close_play_sheet(phone, screen, SHEET_NO_CONTROL, package=PKG, user=11, sleep=slept.append)
    assert screen.taps == ["back"]  # never "Download from Play"
    assert sum(slept) < 2.0  # no 12 s poll for the control


def test_close_catches_play_in_front_even_when_the_tree_has_no_sheet_words() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = PlayScreen(phone, [el("Google Play")], HOME, sheet_reads=0)
    phone._fore = play_sheet.PLAY_PACKAGE
    assert play_sheet.close_play_sheet(phone, screen, [el("Google Play")], package=PKG, user=11, sleep=lambda _s: None)
    assert screen.taps == ["back"]


def test_close_does_nothing_on_a_normal_screen() -> None:
    phone = FakePhone(guard=fake_guard())
    phone._fore = PKG
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=0)
    assert play_sheet.close_play_sheet(phone, screen, HOME, package=PKG, user=11, sleep=lambda _s: None) is False
    assert screen.taps == []


def test_close_resumes_the_app_when_back_does_not_take() -> None:
    phone = FakePhone(guard=fake_guard())
    phone._fore = play_sheet.PLAY_PACKAGE

    class Stuck(PlayScreen):
        def press_back(self) -> None:
            self.taps.append("back")  # Play stays in front

    screen = Stuck(phone, SHEET_NO_CONTROL, HOME, sheet_reads=0)
    assert play_sheet.close_play_sheet(phone, screen, SHEET_NO_CONTROL, package=PKG, user=11, sleep=lambda _s: None)
    assert screen.taps == ["back", "back"]
    assert any(f"-p {PKG}" in c for c in phone.commands)


# --- cold start, mid flow ------------------------------------------------------------------------------------------


def test_cold_start_closes_the_sheet_and_opens_the_app() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=2)
    _poster(screen, phone)._open()
    assert "Dismiss update dialog" in screen.taps
    assert "Download from Play" not in screen.taps


def test_sheet_without_a_dismiss_control_does_not_time_out_the_open() -> None:
    phone = FakePhone(guard=fake_guard())
    screen = PlayScreen(phone, SHEET_NO_CONTROL, HOME, sheet_reads=2)
    _poster(screen, phone)._open()
    assert "back" in screen.taps and "Download from Play" not in screen.taps


def test_the_four_times_safety_still_stops_the_post() -> None:
    from robotapp.errors import AbortPost

    phone = FakePhone(guard=fake_guard())
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=1000)
    with pytest.raises(AbortPost, match="keeps covering TikTok"):
        _poster(screen, phone)._open()


# --- warmup driver (browse, search, seed, gate reads all call check_environment) ----------------------------------


def _driver(phone: FakePhone, screen, events: list[dict]) -> WarmupSessionDriver:
    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "t-play", "brand": "vtubers Clips", "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11, "proxy_id": "p", "profile_id": "prof-tt", "platform": "tiktok", "account_handle": "vtubersclips70",
        "day_index": 1, "targets": {"watch_time_s": 40}, "test_mode": True,
    })
    d = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)
    d.app_package = PKG
    return d


def test_mid_browse_the_driver_closes_the_sheet_in_the_next_check() -> None:
    phone = FakePhone(guard=fake_warmup_guard())
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=5)
    events: list[dict] = []
    driver = _driver(phone, screen, events)
    driver.check_environment(screen.elements())  # the sheet is on the screen it just read
    assert screen.taps == ["Dismiss update dialog"]
    assert any(e.get("name") == "play sheet closed" for e in events)


def test_the_driver_catches_the_sheet_by_package_when_no_elements_were_read() -> None:
    phone = FakePhone(guard=fake_warmup_guard())
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=1)
    screen.elements()  # puts Play in front
    driver = _driver(phone, screen, [])
    driver.check_environment()
    assert screen.taps and "Download from Play" not in screen.taps


def test_a_sheet_that_keeps_coming_back_ends_the_session_with_a_clear_reason() -> None:
    phone = FakePhone(guard=fake_warmup_guard())
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=1000)
    driver = _driver(phone, screen, [])
    ticks = iter(range(10_000))
    driver.clock = lambda: float(next(ticks))
    with pytest.raises(SessionCutoff) as stop:
        for _ in range(20):
            driver.check_environment(screen.elements())
    assert stop.value.reason_code == "play_sheet_loop"
    assert "dynamic module" in str(stop.value)


def test_other_apps_are_left_alone() -> None:
    phone = FakePhone(guard=fake_warmup_guard())
    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "t-ig", "brand": "vtubers Clips", "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11, "proxy_id": "p", "profile_id": "prof-ig", "platform": "instagram", "account_handle": "x",
        "day_index": 1, "targets": {"watch_time_s": 40}, "test_mode": True,
    })
    screen = PlayScreen(phone, SHEET, HOME, sheet_reads=0)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _e: None, sleep=lambda _s: None)
    driver.app_package = "com.instagram.android"
    driver.check_environment(SHEET)
    assert screen.taps == []


# --- the VPN restart left the sing-box app in front (live 2026-12-14: YouTube read sing-box's screen) -------------


def test_after_a_vpn_restart_the_app_is_brought_back_to_the_front() -> None:
    phone = FakePhone(guard=fake_warmup_guard())
    phone._fore = SFA
    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "t-yt", "brand": "vtubers Clips", "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11, "proxy_id": "p", "profile_id": "prof-yt", "platform": "youtube", "account_handle": "x",
        "day_index": 1, "targets": {"watch_time_s": 40}, "test_mode": True,
    })
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _e: None, sleep=lambda _s: None, ensure_vpn=lambda: True)
    driver.app_package = "com.google.android.youtube"
    ticks = iter(range(0, 100_000, 100))
    driver.clock = lambda: float(next(ticks))
    driver._last_vpn = -1000.0
    driver.check_environment()
    assert any("-p com.google.android.youtube" in c for c in phone.commands)


# --- seed handle check: TikTok's verified badge is an inline image (U+FFFC) after the handle ----------------------


def test_a_handle_with_the_verified_badge_mark_still_matches() -> None:
    """Live 2026-12-14: the re-seed opened the right profile "@hololive_official￼" and backed out as 'wrong'."""
    from robotapp.warmup.seed_steer import handles_equal

    assert handles_equal("@hololive_official￼", "hololive_official")
    assert handles_equal("‎@Hololive_Official‏", "hololive_official")
    assert not handles_equal("@hololive_jp￼", "hololive_official")
    assert not handles_equal("￼", "")


# --- YouTube: a half-loaded You tab must not raise a hard logout flag at the first miss ---------------------------


def test_youtube_channel_check_restarts_the_app_once_before_it_says_logged_out(monkeypatch) -> None:
    from robotapp.errors import NonRecoverableStop
    from robotapp.warmup import YouTubeWarmup

    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "t-yt2", "brand": "vtubers Clips", "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11, "proxy_id": "p", "profile_id": "prof-yt2", "platform": "youtube", "account_handle": "x",
        "day_index": 1, "targets": {"watch_time_s": 40}, "test_mode": True,
    })
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _e: None, sleep=lambda _s: None)
    worker = YouTubeWarmup(driver, journal=Journal(Path(":memory:")))
    calls = {"open": 0, "you": 0}
    monkeypatch.setattr(worker.poster, "_open", lambda *a, **k: calls.__setitem__("open", calls["open"] + 1))
    monkeypatch.setattr(worker.poster, "_open_you", lambda *a, **k: calls.__setitem__("you", calls["you"] + 1))
    monkeypatch.setattr(worker.poster, "_back_to_feed", lambda *a, **k: None)
    monkeypatch.setattr(worker.poster, "_clear_dialog", lambda *a, **k: False)
    answers = iter([None] * 6 + ["VTubers Clips"])
    monkeypatch.setattr(worker.poster, "_channel_in", lambda els, h: next(answers, None))
    channel, _handle = worker._read_you_channel_and_handle()
    assert channel == "VTubers Clips" and calls["open"] == 1

    answers2 = iter([])
    monkeypatch.setattr(worker.poster, "_channel_in", lambda els, h: next(answers2, None))
    with pytest.raises(NonRecoverableStop, match="no account name"):
        worker._read_you_channel_and_handle()

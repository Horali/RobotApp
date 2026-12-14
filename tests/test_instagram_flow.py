"""The Instagram Reel flow and login on a scripted screen (PLAN sections 6.5, 5.3).

Like the TikTok scripted tests: a screen that moves when the right thing is tapped catches a
wrong label or a signature that never arrives, without touching the phone or any account.
"""

from pathlib import Path

import pytest

from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import PRESSED, Journal
from robotapp.log import Secret
from robotapp.login.instagram import InstagramLogin
from robotapp.post.base import PostSpec
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.ui import Element

PASSWORD = "fake-IG-Pass-99!"


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


NAV = [
    el(desc="Home", bounds=(0, 2193, 216, 2340), clickable=True),
    el(desc="Search", bounds=(216, 2193, 432, 2340), clickable=True),
    el(desc="Create", bounds=(432, 2193, 648, 2340), clickable=True),
    el(desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
]

SCREENS = {
    "home": [el("For you"), el("Following"), *NAV],
    "profile": [el("Edit profile"), el("Followers"), el("@g2g.clips"), el("Reels", bounds=(100, 1200, 300, 1300)), *NAV],
    # IG 456 (measured 2026-11-21): the top-left Create goes straight to the post picker, the newest
    # video is already selected, and there is no REEL tab anywhere in this flow.
    "new_post": [
        el("Cancel", bounds=(20, 60, 140, 200), clickable=True),
        el("New post", bounds=(300, 60, 700, 200)),
        el("Next", bounds=(900, 60, 1050, 200), clickable=True),
        el("Recents", bounds=(40, 1300, 300, 1400), clickable=True),
        el("Select", bounds=(40, 600, 300, 700), clickable=True),
        el("1:02", bounds=(40, 2100, 200, 2160)),
        el("", desc="Selected Video thumbnail created on November 21, 2026 6:01 AM",
           bounds=(0, 1450, 353, 1750), clickable=True),
        el("", desc="Unselected Video thumbnail created on November 21, 2026 5:34 AM",
           bounds=(360, 1450, 713, 1750), clickable=True),
    ],
    "editor": [el("Next", bounds=(900, 2200, 1050, 2320), clickable=True), el("Edit"), el("Audio")],
    "caption": [
        el("Write a caption", bounds=(100, 1800, 900, 1900), clickable=True),
        el("Share", bounds=(900, 2200, 1050, 2320), clickable=True),
    ],
    "shared": [el("Your reel has been shared", bounds=(300, 1200, 800, 1300)), *NAV],
    "reel": [el(desc="More options", bounds=(900, 150, 1050, 300), clickable=True), el("Like")],
    "share_sheet": [el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True), el("Share to")],
    # an older build's way in, kept tested: a create sheet with a REEL tab, then the reel camera
    "create_sheet": [el("REEL", bounds=(100, 1800, 400, 1900), clickable=True), el("POST"), el("LIVE")],
    "reel_camera": [el("Preview"), el("Recents", bounds=(100, 2100, 400, 2200), clickable=True), el("Gallery")],
    "gallery": [
        el("Select", bounds=(100, 200, 300, 300), clickable=True),
        el("1:02", bounds=(100, 400, 200, 450)),
        el("", desc="video thumbnail", bounds=(100, 500, 540, 900), clickable=True),
    ],
    # login screens
    "login": [el("Log in", bounds=(100, 2000, 900, 2100), clickable=True), el("Sign up"), el("Log in with Facebook")],
    "login_form": [el("Username", bounds=(100, 900, 900, 1000), clickable=True), el("Phone"), el("Email"),
                   el("Log in", bounds=(100, 1500, 900, 1600), clickable=True)],
    "password_form": [el("Password", bounds=(100, 1100, 900, 1200), clickable=True), el("Log in", bounds=(100, 1600, 900, 1700), clickable=True)],
    "captcha": [el("Confirm you're human"), el("Slide to verify")],
    "code_form": [el("Enter code", bounds=(100, 900, 900, 1000), clickable=True), el("Confirm", bounds=(100, 1400, 900, 1500), clickable=True)],
    "save_info": [el("Save your login info?"), el("Not now", bounds=(100, 1800, 500, 1900), clickable=True)],
    "logged_in_feed": [el("For you"), el("Following"), *NAV],
}


class ScriptedScreen:
    """A fake screen that moves to the next screen when the right thing is tapped.

    ``legacy`` replays the older way in (create sheet -> REEL -> the reel camera -> its gallery), so
    both routes stay covered while the real app moves on.
    """

    def __init__(self, state: str = "home", captcha_after_password: bool = False, legacy: bool = False) -> None:
        self.state = state
        self.captcha_after_password = captcha_after_password
        self.legacy = legacy
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.secrets: list[str] = []
        self.shots: list[Path] = []
        self._clipboard = "https://www.instagram.com/reel/C1xYzAbCdEf/"

    def elements(self) -> list[Element]:
        return SCREENS[self.state]

    def tap(self, element: Element) -> None:
        label = element.text or element.desc
        self.taps.append(label)
        if self.state == "password_form" and label == "Log in" and self.captcha_after_password:
            self.state = "captcha"
            return
        moves = {
            ("home", "Profile"): "profile",
            ("profile", "Home"): "home",
            ("home", "Create"): "create_sheet" if self.legacy else "new_post",
            ("create_sheet", "REEL"): "reel_camera",
            ("reel_camera", "Recents"): "gallery",
            ("reel_camera", "Gallery"): "gallery",
            ("gallery", "video thumbnail"): "editor",
            ("new_post", "Next"): "editor",
            ("editor", "Next"): "caption",
            ("caption", "Share"): "shared",
            ("reel", "More options"): "share_sheet",
            ("login", "Log in"): "login_form",
            ("login_form", "Log in"): "password_form",
            ("password_form", "Log in"): "code_form",
            ("code_form", "Confirm"): "save_info",
            ("save_info", "Not now"): "logged_in_feed",
            ("logged_in_feed", "Profile"): "profile",
            ("shared", "Profile"): "profile",
        }
        target = moves.get((self.state, label))
        if target:
            self.state = target

    def tap_point(self, x: int, y: int) -> None:
        self.taps.append(f"point:{x},{y}")
        if self.state == "profile":
            self.state = "reel"      # the newest Reel tile
        elif self.state == "gallery":
            self.state = "editor"

    def long_press(self, element: Element) -> None:
        self.taps.append(f"long:{element.text or element.desc}")

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110) -> None:
        self.typed.append(text)

    def type_secret(self, secret) -> None:
        self.secrets.append(secret.reveal())

    def set_text(self, text: str) -> None:
        self.typed.append(text)
        if self.state == "caption":
            self.typed.append(text)   # the field reports it back on the next read

    def clear_field(self) -> None:
        self.typed.clear()

    def hide_keyboard(self) -> None:
        self.taps.append("hide_keyboard")

    def press_back(self) -> None:
        self.taps.append("back")
        if self.state == "caption":
            self.state = "editor"
        elif self.state == "profile":
            self.state = "home"      # back from the profile returns to the feed
        elif self.state == "share_sheet":
            self.state = "reel"
        elif self.state in ("editor", "gallery", "reel_camera", "create_sheet", "reel"):
            self.state = "home"

    def swipe_up(self) -> None:
        self.taps.append("swipe")

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG fake")
        self.shots.append(path)

    def size(self) -> tuple[int, int]:
        return 1080, 2400

    def clipboard(self) -> str | None:
        # Empty until "Copy link" is tapped, like a real phone: the poster reads it BEFORE the tap too and
        # must not record a link that was already there (risk 3, 2026-12-12 review).
        return self._clipboard if "Copy link" in self.taps else None

    def focused_text(self) -> str | None:
        return self.typed[-1] if self.typed else None


class LinkedPhone(FakePhone):
    def __init__(self, screen: ScriptedScreen) -> None:
        super().__init__(guard=fake_guard())
        self.screen = screen

    def tap(self, x: int, y: int) -> None:
        super().tap(x, y)
        self.screen.tap_point(x, y)


@pytest.fixture()
def journal(tmp_path):
    j = Journal(tmp_path / "robot.db")
    j.start_job("job-1", "post")
    yield j
    j.close()


def spec() -> PostSpec:
    return PostSpec(upload_id="u1", platform="instagram", video=Path("x.mp4"), length_s=62.0,
                    caption="nice one", hashtags=["#g2g"])


def test_the_reel_flow_walks_instagram_screens_and_stops_before_share(journal) -> None:
    screen = ScriptedScreen()
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-1")
    result = poster.post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert screen.state == "caption"           # the caption screen, nothing pressed
    assert "Share" not in screen.taps
    # the handle check (Profile -> Home), then create: Create -> the picker (newest preselected)
    # -> Next -> the editor's Next -> the caption field. No REEL tab exists on this build.
    assert screen.taps[:6] == ["Profile", "Home", "Create", "Next", "Next", "Write a caption"]
    assert "REEL" not in screen.taps
    assert journal.pressed("job-1", "u1") is False


def test_an_older_build_still_walks_the_reel_sheet(journal) -> None:
    """The way in the plan described (a REEL tab, then the reel camera's gallery) must keep working."""
    screen = ScriptedScreen(legacy=True)
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-1")
    result = poster.post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert screen.taps[:6] == ["Profile", "Home", "Create", "REEL", "Gallery", "video thumbnail"]


def test_a_wrong_length_video_is_refused_before_share(journal) -> None:
    screen = ScriptedScreen()
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-1")
    bad = PostSpec(upload_id="u2", platform="instagram", video=Path("x.mp4"), length_s=9.0, caption="c")
    result = poster.post(bad)
    assert result.outcome == "failed_before_post"
    assert "the gallery shows" in (result.reason or "")
    assert "Share" not in screen.taps


def test_share_is_pressed_once_and_the_link_is_read(journal, monkeypatch) -> None:
    monkeypatch.setattr("robotapp.post.instagram.engage", lambda phone: 4.0)
    # The fixture's link is made up: its shortcode's time is years old (the old-link guard has its own tests).
    monkeypatch.setattr("robotapp.post.instagram.shortcode_time", lambda url: None)
    screen = ScriptedScreen()
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-1")
    result = poster.post(spec())
    assert result.outcome == "posted"
    assert result.url == "https://www.instagram.com/reel/C1xYzAbCdEf/"
    assert result.handle == "@g2g.clips"
    assert screen.taps.count("Share") == 1
    assert journal.pressed("job-1", "u1") is True
    assert journal.outcome("job-1", "u1") == "posted"


def test_a_logged_out_app_stops_the_post(journal) -> None:
    screen = ScriptedScreen("login")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-1")
    result = poster.post(spec())
    assert result.outcome == "failed_before_post"
    assert "logged out" in (result.reason or "")
    assert "Share" not in screen.taps


class FakeChameleon:
    def platform_password(self, profile_id: str, platform: str) -> Secret:
        assert platform == "instagram"
        return Secret(PASSWORD)


def test_a_login_walks_the_screens_and_never_prints_the_password(caplog) -> None:
    import logging

    screen = ScriptedScreen("login")
    login = InstagramLogin(FakePhone(guard=fake_guard()), screen, FakeChameleon(),
                           code_provider=lambda: "123456")
    with caplog.at_level(logging.DEBUG):
        result = login.login("profile-1", "g2g.clips", INSTAGRAM)

    assert result.logged_in is True
    assert result.handle == "@g2g.clips"
    assert "g2g.clips" in screen.typed
    assert screen.secrets == [PASSWORD]      # typed through the secret path, once
    assert PASSWORD not in caplog.text
    assert "123456" in screen.typed


def test_a_captcha_stops_the_login_and_asks_for_a_human() -> None:
    screen = ScriptedScreen("login", captcha_after_password=True)
    login = InstagramLogin(FakePhone(guard=fake_guard()), screen, FakeChameleon(),
                           code_provider=lambda: "123456")
    with pytest.raises(NeedsHuman) as caught:
        login.login("profile-1", "g2g.clips", INSTAGRAM)
    assert "CAPTCHA" in str(caught.value)


def test_single_page_instagram_form_and_topbar_handle_fallback(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)

    class SinglePageScreen(ScriptedScreen):
        def __init__(self) -> None:
            super().__init__(state="single_page")

        def elements(self) -> list[Element]:
            extra = {
                "single_page": [
                    el("Username, email or mobile number", bounds=(100, 900, 980, 1000), clickable=True),
                    el("Password", bounds=(100, 1050, 980, 1150), clickable=True),
                    el("Log in", bounds=(100, 1250, 980, 1360), clickable=True),
                    el("Forgot password?", bounds=(300, 1400, 780, 1480), clickable=True),
                ],
                "profile_no_at": [
                    el("Edit profile"),
                    el("Followers"),
                    el("speedexpediaclips", bounds=(80, 130, 500, 190)),
                    *NAV,
                ],
            }
            return extra[self.state] if self.state in extra else super().elements()

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            if self.state == "single_page" and label == "Log in":
                self.taps.append(label)
                self.state = "logged_in_feed"
                return
            if self.state == "logged_in_feed" and label == "Profile":
                self.taps.append(label)
                self.state = "profile_no_at"
                return
            super().tap(element)

    screen = SinglePageScreen()
    login = InstagramLogin(FakePhone(guard=fake_guard()), screen, FakeChameleon())
    result = login.login("profile-1", "faizchess55@gmail.com", INSTAGRAM)
    assert result.logged_in is True
    assert result.handle == "@speedexpediaclips"
    assert screen.secrets == [PASSWORD]
    assert screen.taps.count("Log in") == 1


def test_mobile_number_or_email_placeholder_is_tapped_before_typing(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)

    class MetaBloksScreen(ScriptedScreen):
        def __init__(self) -> None:
            super().__init__(state="meta_login")
            self.field_tapped = False

        def elements(self) -> list[Element]:
            extra = {
                "meta_login": [
                    el("Mobile number or email", bounds=(96, 1038, 607, 1095)),
                    el("Password", bounds=(96, 1254, 312, 1311)),
                    el("Log in", bounds=(48, 1410, 1032, 1542), clickable=True),
                    el("Create new account", bounds=(48, 2058, 1032, 2190), clickable=True),
                ],
                "profile_no_at": [
                    el("Edit profile"),
                    el("Followers"),
                    el("timmy.clips", bounds=(80, 130, 500, 190)),
                    *NAV,
                ],
            }
            return extra[self.state] if self.state in extra else super().elements()

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            if label == "Mobile number or email":
                self.taps.append(label)
                self.field_tapped = True
                return
            if self.state == "meta_login" and label == "Log in":
                self.taps.append(label)
                self.state = "logged_in_feed"
                return
            if self.state == "logged_in_feed" and label == "Profile":
                self.taps.append(label)
                self.state = "profile_no_at"
                return
            super().tap(element)

        def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110) -> None:
            assert self.field_tapped is True
            super().type_text(text, min_ms=min_ms, max_ms=max_ms)

    screen = MetaBloksScreen()
    login = InstagramLogin(FakePhone(guard=fake_guard()), screen, FakeChameleon())
    result = login.login("profile-1", "horalixscripts6@gmail.com", INSTAGRAM)
    assert result.logged_in is True
    assert result.handle == "@timmy.clips"
    assert "Mobile number or email" in screen.taps
    assert "hide_keyboard" in screen.taps


def test_instagram_character_captcha_stops_immediately(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    screen = ScriptedScreen("login")
    orig_elements = screen.elements

    def elements_with_chars() -> list[Element]:
        if screen.state == "code_form":
            return [el("Enter the characters you see"), el("We just need to make sure there's a real human behind this login attempt.")]
        return orig_elements()

    screen.elements = elements_with_chars  # type: ignore[method-assign]
    login = InstagramLogin(FakePhone(guard=fake_guard()), screen, FakeChameleon())
    with pytest.raises(NeedsHuman, match="CAPTCHA"):
        login.login("profile-1", "g2g.clips", INSTAGRAM)


def _fake_clock(monkeypatch) -> None:
    from types import SimpleNamespace
    from robotapp import ui as ui_module
    from robotapp.post import instagram as ig_module

    now = [0.0]

    def monotonic() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    clock = SimpleNamespace(monotonic=monotonic, sleep=sleep, time=monotonic)
    monkeypatch.setattr(ig_module, "time", clock)
    monkeypatch.setattr(ui_module, "time", clock)


def test_read_link_does_not_dismiss_share_sheet_and_falls_back_to_share_button(journal, monkeypatch) -> None:
    """2026-12-02 06:05: More lacked Copy link and wait_for tapped Dismiss; try Share without dismissing."""
    _fake_clock(monkeypatch)

    class ReelSheetsScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            extra = {
                "reel": [
                    el(desc="More", bounds=(900, 1400, 1050, 1500), clickable=True),
                    el(desc="Share", bounds=(900, 1200, 1050, 1300), clickable=True),
                    el("Like"),
                ],
                "more_sheet": [
                    el("Dismiss", bounds=(100, 1800, 900, 1900), clickable=True),
                    el("Insights", bounds=(100, 1920, 900, 2020), clickable=True),
                ],
                "share_sheet": [
                    el("Dismiss", bounds=(100, 1700, 900, 1790), clickable=True),
                    el("Copy link", bounds=(100, 1800, 900, 1900), clickable=True),
                    el("Share to"),
                ],
            }
            return extra[self.state] if self.state in extra else super().elements()

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            if self.state == "reel" and label == "More":
                self.taps.append(label)
                self.state = "more_sheet"
                return
            if self.state == "reel" and label == "Share":
                self.taps.append(label)
                self.state = "share_sheet"
                return
            super().tap(element)

        def press_back(self) -> None:
            self.taps.append("back")
            if self.state == "more_sheet":
                self.state = "reel"
                return
            super().press_back()

    screen = ReelSheetsScreen("home")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-sheet")
    url = poster._read_link()

    assert url == "https://www.instagram.com/reel/C1xYzAbCdEf/"
    assert "Dismiss" not in screen.taps
    # [NFP] 2026-12-13: a bare "More" is the caption's "more" on a real reel, never a menu opener: it is not tapped.
    assert screen.taps.count("More") == 0
    assert screen.taps.count("Share") == 1
    assert "Copy link" in screen.taps


def test_link_read_retries_after_engage_when_reel_still_uploading(journal, monkeypatch) -> None:
    """2026-12-02 06:05: Reel uploading... kept the new reel off profile until engage ran."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.instagram.shortcode_time", lambda url: None)
    state = {"uploading": False}

    def fake_engage(_phone) -> float:
        state["uploading"] = False
        return 5.0

    monkeypatch.setattr("robotapp.post.instagram.engage", fake_engage)

    class UploadingScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            els = list(super().elements())
            if state["uploading"] and self.state in ("home", "shared", "profile"):
                els.append(el(desc="Instagram notification: Reel uploading…"))
            return els

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            if self.state == "caption" and label == "Share":
                # Upload starts once Share is pressed (not before open app, which is a resumed upload).
                state["uploading"] = True
            if self.state == "reel" and label == "More options" and state["uploading"]:
                # Should never even get here while still uploading, and if it did it has no link.
                self.taps.append(label)
                return
            super().tap(element)

    screen = UploadingScreen("home")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-retry")
    result = poster.post(spec())

    assert state["uploading"] is False
    assert result.outcome == "posted"
    assert result.url == "https://www.instagram.com/reel/C1xYzAbCdEf/"
    assert journal.outcome("job-ig-retry", "u1") == "posted"


def test_existing_uploading_banner_on_open_refuses_share_and_returns_unsure(journal, monkeypatch) -> None:
    """2026-12-10 a6a0079 guard: if 'Reel uploading…' is already on screen at app open, never tap Share."""
    _fake_clock(monkeypatch)
    monkeypatch.setattr("robotapp.post.instagram.shortcode_time", lambda url: None)
    state = {"uploading": True}
    engage_called = [0]

    def fake_engage(_phone) -> float:
        engage_called[0] += 1
        state["uploading"] = False
        return 5.0

    monkeypatch.setattr("robotapp.post.instagram.engage", fake_engage)

    class AlreadyUploadingScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            els = list(super().elements())
            if state["uploading"] and self.state in ("home", "shared", "profile"):
                els.append(el(desc="Instagram notification: Reel uploading…"))
            return els

    screen = AlreadyUploadingScreen("home")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-resumed-banner")
    result = poster.post(spec())

    assert result.outcome == "unsure_after_post"
    assert "refused second publish" in (result.reason or "")
    assert "Share" not in screen.taps
    assert engage_called[0] == 0
    assert journal.outcome("job-ig-resumed-banner", "u1") == "unsure_after_post"


def test_backs_out_of_google_play_edits_install_sheet_without_tapping_install(journal, monkeypatch) -> None:
    """2026-12-03 03:40: Google Play 'Edits: Video Editor' half-sheet covered Instagram; Back dismisses it."""
    _fake_clock(monkeypatch)
    seen = {"play": True}

    class PlaySheetScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            if self.state == "play_sheet":
                return [
                    el("Google Play"),
                    el("Edits: Video Editor"),
                    el("Instagram"),
                    el("In-app purchases"),
                    el("Install", bounds=(40, 1200, 1040, 1320), clickable=True),
                    el("About this app"),
                ]
            return super().elements()

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            super().tap(element)
            if self.state == "caption" and seen["play"]:
                # Simulate Google Play sheet popping right after editor Next before caption appears.
                seen["play"] = False
                self.state = "play_sheet"

        def press_back(self) -> None:
            self.taps.append("back")
            if self.state == "play_sheet":
                self.state = "caption"
                return
            super().press_back()

    screen = PlaySheetScreen("home")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-play")
    result = poster.post(spec(), dry_run=True)

    assert result.outcome == "dry_run"
    assert seen["play"] is False
    assert "Install" not in screen.taps
    assert "back" in screen.taps
    assert "Share" not in screen.taps


def test_open_taps_continue_on_saved_profile_chooser(journal, monkeypatch) -> None:
    """2026-12-05: Space 12 opened on Meta's saved-profile chooser ('timmyclips92 / Continue')."""
    _fake_clock(monkeypatch)

    class SavedProfileScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            if self.state == "chooser":
                return [
                    el("timmyclips92", bounds=(200, 1200, 800, 1280)),
                    el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
                    el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
                    el("Create new account", bounds=(100, 2000, 980, 2120), clickable=True),
                    el("Meta"),
                ]
            return super().elements()

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            if self.state == "chooser" and label == "Continue":
                self.taps.append("Continue")
                self.state = "home"
                return
            super().tap(element)

    screen = SavedProfileScreen("chooser")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-chooser")
    poster._expect_handle = "@timmyclips92"
    poster._open()
    assert screen.state == "home"
    assert "Continue" in screen.taps


def test_saved_profile_chooser_rejects_wrong_handle(journal, monkeypatch) -> None:
    _fake_clock(monkeypatch)
    from robotapp.errors import NonRecoverableStop

    class WrongChooserScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            return [
                el("otheraccount", bounds=(200, 1200, 800, 1280)),
                el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
                el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
            ]

    screen = WrongChooserScreen("home")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-wrong")
    poster._expect_handle = "@timmyclips92"
    with pytest.raises(NonRecoverableStop) as caught:
        poster._handle_saved_profile_chooser(screen.elements())
    assert caught.value.scope == "brand" and caught.value.kind == "logged_out"


def test_play_install_sheet_ignores_google_play_services_notification(journal, monkeypatch) -> None:
    """2026-12-05: Status bar 'Google Play services notification' must not trigger Play-sheet Back loop."""
    _fake_clock(monkeypatch)

    class PlayNotifyScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            base = list(super().elements())
            if self.state == "caption":
                return base + [el(desc="Google Play services notification: Akun Google diperbarui")]
            return base

    screen = PlayNotifyScreen("home")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-play-notify")
    assert poster._is_play_install_sheet([el(desc="Google Play services notification: Akun Google diperbarui")]) is False
    assert poster._is_play_install_sheet([el("Google Play"), el("Updates available")]) is False
    assert poster._is_play_install_sheet([el("Google Play"), el("Edits: Video Editor"), el("Install")]) is True

    result = poster.post(spec(), dry_run=True)
    assert result.outcome == "dry_run"
    assert screen.taps.count("back") == 0  # Profile -> Home uses Home tab, never a Play-sheet Back loop during caption


def test_open_triggers_auto_login_when_logged_out(journal, monkeypatch) -> None:
    """2026-12-05: Logged-out Instagram runs auto_login once inside _open before aborting."""
    _fake_clock(monkeypatch)
    screen = ScriptedScreen("login")
    poster = InstagramPoster(LinkedPhone(screen), screen, journal, "job-ig-autologin")
    calls = [0]

    def fake_auto_login() -> bool:
        calls[0] += 1
        screen.state = "home"
        return True

    poster.auto_login = fake_auto_login
    poster._auto_login_tried = False
    poster._open()
    assert calls[0] == 1
    assert screen.state == "home"


def test_login_taps_use_another_profile_and_save(monkeypatch) -> None:
    """2026-12-05: Meta saved chooser taps 'Use another profile', 'Save login info' prefers 'Save' over 'Not now'."""
    from types import SimpleNamespace
    from robotapp.login import instagram as ig_login_mod

    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(ig_login_mod, "time", clock)
    _fake_clock(monkeypatch)

    class MetaChooserScreen(ScriptedScreen):
        def elements(self) -> list[Element]:
            extra = {
                "meta_chooser": [
                    el("timmyclips92", bounds=(200, 1200, 800, 1280)),
                    el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
                    el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
                    el("Create new account", bounds=(100, 2000, 980, 2120), clickable=True),
                    el("Meta"),
                ],
                "save_login_info": [
                    el("Save your login info?"),
                    el("Save", bounds=(100, 1500, 980, 1620), clickable=True),
                    el("Not now", bounds=(100, 1680, 980, 1800), clickable=True),
                ],
                "home_no_profile": [
                    el("For you"),
                    el("Your story"),
                    el("Create", bounds=(450, 2200, 620, 2320), clickable=True),
                ],
            }
            return extra[self.state] if self.state in extra else super().elements()

        def tap(self, element: Element) -> None:
            label = element.text or element.desc
            if self.state == "meta_chooser" and label == "Use another profile":
                self.taps.append(label)
                self.state = "login"
                return
            if self.state == "password_form" and label == "Log in":
                self.taps.append(label)
                self.state = "save_login_info"
                return
            if self.state == "save_login_info" and label in ("Save", "Not now"):
                self.taps.append(label)
                self.state = "home_no_profile"
                return
            super().tap(element)

    screen = MetaChooserScreen("meta_chooser")
    login = InstagramLogin(FakePhone(guard=fake_guard()), screen, FakeChameleon())
    result = login.login("profile-1", "horalixscripts6@gmail.com", INSTAGRAM)

    assert result.logged_in is True
    assert "Use another profile" in screen.taps
    assert "Save" in screen.taps
    assert "Not now" not in screen.taps
    assert "horalixscripts6@gmail.com" in screen.typed
    assert screen.secrets == [PASSWORD]


def test_profile_handle_is_read_from_the_top_bar_when_it_has_no_at_sign(journal, monkeypatch) -> None:
    """Live 2026-12-14: the IG profile shows `horalixscripts8` in `action_bar_title`, no "@" anywhere."""
    from robotapp.fake import FakeScreen
    from robotapp.post import instagram as ig

    profile = [
        Element(text="Edit profile"),
        Element(text="horalixscripts8", desc="horalixscripts8", resource_id="com.instagram.android:id/action_bar_title"),
        Element(text="4", resource_id="com.instagram.android:id/row_profile_header_textview_post_count"),
    ]
    poster = InstagramPoster.__new__(InstagramPoster)
    poster.screen = FakeScreen(profile)
    monkeypatch.setattr(poster, "_take_cached_elements", lambda: None, raising=False)
    monkeypatch.setattr(poster, "_tap_nav", lambda label: True, raising=False)
    monkeypatch.setattr(poster, "_back_to_feed", lambda initial_elements=None: None, raising=False)
    monkeypatch.setattr(ig, "wait_for", lambda screen, sig, timeout: profile)
    assert poster._handle() == "horalixscripts8"

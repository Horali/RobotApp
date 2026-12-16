"""Offline fixture-replay tests for Google, YouTube, TikTok, and Instagram account flows."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import pytest

import robotapp.cli as cli_mod
from robotapp.config import Settings, load_dotenv
from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, fake_account_guard
from robotapp.journal import ABORTED_BEFORE_SUBMIT, Journal
from robotapp.log import Secret
from robotapp.login.common import GmailCodeReader, account_in_space
from robotapp.login.google import GoogleLogin
from robotapp.login.instagram import INSTAGRAM as INSTAGRAM_PKG
from robotapp.login.instagram import InstagramLogin
from robotapp.login.tiktok import TIKTOK as TIKTOK_PKG
from robotapp.login.tiktok import TikTokLogin
from robotapp.login.youtube import YOUTUBE as YOUTUBE_PKG
from robotapp.login.youtube import YouTubeAccount
from robotapp.ui import Element, load_xml_fixture

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "accounts"


def el(
    text: str = "",
    *,
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (48, 400, 980, 520),
    enabled: bool = True,
    clickable: bool = False,
) -> Element:
    return Element(
        text=text,
        desc=desc,
        resource_id=rid,
        bounds=bounds,
        enabled=enabled,
        clickable=clickable,
    )


class ScriptedPhone(FakePhone):
    """FakePhone with configurable foreground package, AccountManager output, and notifications."""

    def __init__(self, *, fore: str = "", accounts_user11: list[str] | None = None) -> None:
        super().__init__(guard=fake_account_guard())
        self.current = 11
        self._fore = fore
        self.accounts_user11 = list(accounts_user11 or [])
        self.notification_dump = ""
        self.stopped: list[tuple[str, int]] = []
        self.started: list[tuple[str, int]] = []
        self.on_start = None

    def fore_app(self) -> tuple[str, str]:
        return (self._fore, "MainActivity")

    def start_app(self, package: str, user: int = 0) -> None:
        super().start_app(package, user)
        self.started.append((package, user))
        self._fore = package
        if self.on_start is not None:
            self.on_start(package, user)

    def force_stop(self, package: str, user: int = 0) -> None:
        super().force_stop(package, user)
        self.stopped.append((package, user))

    def shell(self, command: str, timeout: float = 30.0) -> str:
        if command.startswith("dumpsys account"):
            lines = ["User UserInfo{0:Owner:13} serialNo=0:", "User UserInfo{11:US 1:410} serialNo=11:"]
            for acct in self.accounts_user11:
                lines.append(f"  Account {{name={acct}, type=com.google}}")
            return "\n".join(lines)
        if command.startswith("dumpsys notification"):
            return self.notification_dump
        return super().shell(command, timeout=timeout)


class ReplayScreen:
    """Fixture-driven Screen simulator supporting real XML dumps and dynamic callbacks."""

    def __init__(self, initial_state: str, states: dict[str, object], phone: ScriptedPhone) -> None:
        self.state = initial_state
        self.states = states
        self.phone = phone
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.secrets_typed: list[tuple[int, int]] = []
        self._focused_text = ""
        self.last_xml = ""
        self.cleared = 0
        self.hid = 0
        self.enable_buttons_after_typing = True
        self._on_tap = None

    def set_transitions(self, *, on_tap=None, on_swipe=None, on_back=None) -> None:
        self._on_tap = on_tap
        self._on_swipe = on_swipe
        self._on_back = on_back

    def elements(self) -> list[Element]:
        spec = self.states[self.state]
        if callable(spec):
            els = list(spec(self))
            self.last_xml = "<hierarchy>" + "".join(
                f'<node text="{e.text}" content-desc="{e.desc}" resource-id="{e.resource_id}" bounds="[0,0][100,100]" />'
                for e in els
            ) + "</hierarchy>"
            return els
        if isinstance(spec, str):
            path = FIXTURES / spec
            self.last_xml = path.read_text(encoding="utf-8-sig")
            els = load_xml_fixture(path)
            if self._focused_text and self.enable_buttons_after_typing:
                updated: list[Element] = []
                for e in els:
                    if not e.enabled and e.text in ("Continue", "Next", "Log in"):
                        updated.append(
                            Element(
                                text=e.text,
                                desc=e.desc,
                                resource_id=e.resource_id,
                                bounds=e.bounds,
                                enabled=True,
                                clickable=e.clickable,
                            )
                        )
                    else:
                        updated.append(e)
                return updated
            return els
        els = list(spec)
        self.last_xml = "<hierarchy>" + "".join(
            f'<node text="{e.text}" content-desc="{e.desc}" resource-id="{e.resource_id}" bounds="[0,0][100,100]" />'
            for e in els
        ) + "</hierarchy>"
        return els

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or element.resource_id or "unnamed").strip()
        self.taps.append(label)
        if self._on_tap is not None:
            self._on_tap(label, element, self)

    def long_press(self, element: Element) -> None:
        self.taps.append(f"long:{element.text or element.desc}")

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.typed.append(text)
        self._focused_text = text

    def type_secret(self, secret: Secret, index: int = 1) -> None:
        val = secret.reveal()
        self.secrets_typed.append((index, len(val)))
        del val

    def set_text(self, text: str) -> None:
        self.type_text(text)

    def clear_field(self) -> None:
        self._focused_text = ""
        self.cleared += 1

    def press_back(self) -> None:
        self.taps.append("back")
        if getattr(self, "_on_back", None) is not None:
            self._on_back(self)

    def hide_keyboard(self) -> None:
        self.hid += 1

    def swipe_up(self) -> None:
        self.taps.append("swipe_up")
        if getattr(self, "_on_swipe", None) is not None:
            self._on_swipe(self)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.taps.append(f"drag:{x1},{y1}->{x2},{y2}")

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"PNG")

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def clipboard(self) -> str | None:
        return None

    def focused_text(self) -> str | None:
        return self._focused_text or None

    def dump_xml(self) -> str:
        return self.last_xml


def test_fixtures_contain_no_secrets_or_real_otps() -> None:
    env = load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    secret = os.environ.get("ROBOT_TEST_PASSWORD") or env.get("ROBOT_TEST_PASSWORD") or ""
    xmls = sorted(FIXTURES.glob("*.xml"))
    assert len(xmls) >= 20
    for xml_path in xmls:
        raw = xml_path.read_text(encoding="utf-8")
        if secret:
            assert secret not in raw, f"Password leaked in {xml_path.name}"
        assert len(load_xml_fixture(xml_path)) > 0


def test_google_add_account_dry_run_and_live_from_fixtures(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore="com.android.settings", accounts_user11=["horalixscripts7@gmail.com"])
    pending_picker = {"polls": 0}

    def settings_or_lagged_add(_scr: ReplayScreen) -> list[Element]:
        if pending_picker["polls"] > 0:
            pending_picker["polls"] -= 1
            if pending_picker["polls"] == 0:
                _scr.state = "picker"
                return load_xml_fixture(FIXTURES / "google_account_type_picker.xml")
        return load_xml_fixture(FIXTURES / "google_settings_accounts.xml")

    states = {
        "settings": settings_or_lagged_add,
        "picker": "google_account_type_picker.xml",
        "email": lambda _scr: load_xml_fixture(FIXTURES / "google_email_form.xml") + [el("Next", clickable=True, bounds=(756, 2160, 1020, 2304))],
        "password": "google_password_form.xml",
        "terms": [el("Google Terms of Service"), el("I agree", clickable=True)],
        "services": [el("Google services"), el("Backup to Google Drive"), el("ON"), el("Accept", clickable=True)],
        "done": [el("Account sync"), el("Remove account", clickable=True)],
        "gmail_inbox": [el("Search in mail"), el("Primary"), el("Compose")],
    }
    screen = ReplayScreen("settings", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "settings" and label == "Add account":
            # Simulate Android Settings showing stale Users & Accounts (which already has "Google") for 1 poll before opening picker
            pending_picker["polls"] = 2
        elif scr.state == "settings" and label == "Google":
            raise AssertionError("GoogleLogin tapped 'Google' on Users & Accounts instead of waiting for Add An Account")
        elif scr.state == "picker" and label == "Google":
            scr._focused_text = ""
            scr.state = "email"
        elif scr.state == "email" and label in ("Next", "Continue"):
            scr._focused_text = ""
            scr.state = "password"
        elif scr.state == "password" and label == "Next":
            scr.state = "terms"
        elif scr.state == "terms" and label == "I agree":
            scr.state = "services"
        elif scr.state == "services" and label == "Accept":
            phone.accounts_user11.append("horalixscripts8@gmail.com")
            scr.state = "done"

    screen.set_transitions(on_tap=on_tap)
    phone.on_start = lambda pkg, _u: setattr(screen, "state", "gmail_inbox") if pkg == "com.google.android.gm" else None
    g = GoogleLogin(phone, screen, None)  # type: ignore[arg-type]

    # Dry run stops before Next on google_password_form
    res_dry = g.add_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=True, incidents_dir=tmp_path)
    assert res_dry.ok is True
    assert res_dry.dry_run is True
    assert res_dry.logged_in is False
    assert res_dry.stopped_on == "google_password_form:Next"
    assert screen.state == "password"
    assert not account_in_space(phone, 11, "horalixscripts8@gmail.com")
    assert (0, 9) in screen.secrets_typed

    # Live run completes Google add + opens Gmail once
    screen.state = "settings"
    res_live = g.add_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=False, incidents_dir=tmp_path)
    assert res_live.ok is True
    assert res_live.logged_in is True
    assert res_live.stopped_on == "google_account_added"
    assert account_in_space(phone, 11, "horalixscripts8@gmail.com")
    assert any(pkg == "com.google.android.gm" for pkg, _ in phone.started)

    # Repeating when already present short-circuits
    res_again = g.add_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=False, incidents_dir=tmp_path)
    assert res_again.stopped_on == "already_present"


def test_youtube_logout_login_signup_and_dry_run_from_fixtures(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(
        fore=YOUTUBE_PKG,
        accounts_user11=["horalixscripts7@gmail.com", "horalixscripts8@gmail.com"],
    )
    active = {"email": "horalixscripts7@gmail.com", "handle": "@vtubersclips90", "incognito": False}

    def sheet_for(_scr: ReplayScreen) -> list[Element]:
        base = load_xml_fixture(FIXTURES / "youtube_accounts_sheet.xml")
        if active["email"] == "horalixscripts7@gmail.com":
            return base + [el("horalixscripts8@gmail.com", bounds=(180, 1210, 720, 1260), clickable=True)]
        return [
            el("Accounts", rid="com.google.android.youtube:id/title"),
            el("Horali Eight", rid="com.google.android.youtube:id/name", bounds=(180, 667, 500, 769)),
            el("horalixscripts8@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 769, 693, 868)),
            el(active["handle"], rid="com.google.android.youtube:id/channel_handle", bounds=(357, 959, 828, 1008))
            if active["handle"]
            else el("Create a channel", clickable=True, bounds=(180, 960, 720, 1030)),
            el("Turn on Incognito", rid="com.google.android.youtube:id/footer_text", bounds=(108, 1540, 972, 1684)),
            el("Manage accounts", rid="com.google.android.youtube:id/manage_account_footer", clickable=True),
        ]

    def you_for(_scr: ReplayScreen) -> list[Element]:
        if active["email"] == "horalixscripts7@gmail.com":
            return load_xml_fixture(FIXTURES / "youtube_you_tab.xml")
        items = [
            el("Accounts", desc="Accounts", clickable=True, bounds=(36, 120, 406, 240)),
            el("Settings", desc="Settings", clickable=True, bounds=(936, 108, 1080, 252)),
            el("Horali Eight"),
            el("View channel", clickable=True),
        ]
        if active["handle"]:
            items.append(el(active["handle"]))
        else:
            items.append(el("Create a channel", clickable=True, bounds=(180, 960, 720, 1030)))
        return items

    states = {
        "home": "youtube_home.xml",
        "you": you_for,
        "sheet": sheet_for,
        "incog_home": "youtube_incognito_home.xml",
        "incog_you": "youtube_incognito_you.xml",
        "create_modal": [
            el("How you'll appear"),
            el("Name"),
            el("Handle"),
            el("Create channel", clickable=True, bounds=(120, 1700, 960, 1820)),
        ],
        "g_settings": "google_settings_accounts.xml",
        "g_picker": "google_account_type_picker.xml",
        "g_email": lambda _scr: load_xml_fixture(FIXTURES / "google_email_form.xml") + [el("Next", clickable=True, bounds=(756, 2160, 1020, 2304))],
        "g_pw": "google_password_form.xml",
    }
    screen = ReplayScreen("home", states, phone)

    def on_back(scr: ReplayScreen) -> None:
        if scr.state == "sheet":
            scr.state = "you"

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if label == "You" and elem.bounds[1] >= 1800:
            scr.state = "incog_you" if active["incognito"] else "you"
        elif label == "Accounts" and scr.state == "you":
            scr.state = "sheet"
        elif label == "Turn on Incognito":
            active["incognito"] = True
            scr.state = "incog_home"
        elif label == "Turn off Incognito":
            active["incognito"] = False
            scr.state = "home"
        elif label == "horalixscripts8@gmail.com":
            active["email"] = "horalixscripts8@gmail.com"
            active["handle"] = ""
            scr.state = "home"
        elif label == "Create a channel":
            scr.state = "create_modal"
        elif label == "Create channel":
            active["handle"] = "@horalixscripts8"
            scr.state = "you"
        elif scr.state == "g_settings" and label == "Add account":
            scr.state = "g_picker"
        elif scr.state == "g_picker" and label == "Google":
            scr.state = "g_email"
        elif scr.state == "g_email" and label in ("Next", "Continue"):
            scr.state = "g_pw"

    screen.set_transitions(on_tap=on_tap, on_back=on_back)
    yt = YouTubeAccount(phone, screen, incidents_dir=tmp_path)

    # Logout dry-run stops before Turn on Incognito
    out_dry = yt.logout_account(11, dry_run=True)
    assert out_dry.stopped_on == "youtube_accounts_sheet:Turn on Incognito"
    assert active["incognito"] is False

    # Live logout -> incognito home
    screen.state = "home"
    out_live = yt.logout_account(11, dry_run=False)
    assert out_live.ok is True and out_live.logged_in is False and out_live.stopped_on == "youtube_incognito_home"

    # Login dry-run while incognito -> stops before Turn off Incognito
    in_dry = yt.login_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=True)
    assert in_dry.stopped_on == "youtube_incognito_you:Turn off Incognito"

    # Live login switches off incognito and picks horalixscripts8
    in_live = yt.login_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=False)
    assert in_live.ok is True and in_live.logged_in is True
    assert active["email"] == "horalixscripts8@gmail.com"

    # Signup dry-run on horalixscripts9 (absent from space 11) stops at google_password_form:Next
    screen.state = "g_settings"
    su_dry_9 = yt.signup_account("horalixscripts9@gmail.com", Secret("testpw123"), 11, dry_run=True)
    assert su_dry_9.ok is True and su_dry_9.dry_run is True
    assert su_dry_9.stopped_on == "google_password_form:Next"
    assert not account_in_space(phone, 11, "horalixscripts9@gmail.com")

    # Signup dry-run & live channel creation for horalixscripts8
    screen.state = "home"
    su_dry_8 = yt.signup_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=True)
    assert su_dry_8.stopped_on == "youtube_create_channel:Create channel"

    screen.state = "home"
    su_live_8 = yt.signup_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=False, capture_dir=tmp_path)
    assert su_live_8.ok is True and su_live_8.handle == "@horalixscripts8"
    assert (tmp_path / "youtube_create_channel.xml").is_file()


def test_tiktok_logout_login_signup_from_fixtures(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    signed_in_profile = [el("For You"), el("Edit profile"), el("@horalixscripts8")]
    play_popup = [el("TikTok needs to download additional files"), el("", desc="Dismiss update dialog", clickable=True)]
    play_seen = {"shown": False}

    def profile_or_play(_scr: ReplayScreen) -> list[Element]:
        return load_xml_fixture(FIXTURES / "tiktok_profile_tab.xml")

    def menu_or_play(_scr: ReplayScreen) -> list[Element]:
        if not play_seen["shown"]:
            play_seen["shown"] = True
            phone._fore = "com.android.vending"
            return play_popup
        phone._fore = TIKTOK_PKG
        return load_xml_fixture(FIXTURES / "tiktok_profile_menu.xml")

    states = {
        "profile_in": profile_or_play,
        "menu": menu_or_play,
        "settings_top": "tiktok_settings_privacy.xml",
        "settings_bottom": "tiktok_settings_bottom.xml",
        "logout_dialog": "tiktok_logout_dialog.xml",
        "welcome_back": "tiktok_welcome_back.xml",
        "login_choice": "tiktok_login_choice.xml",
        "login_phone": "tiktok_login_phone_tab.xml",
        "login_email": "tiktok_login_email.xml",
        "pw_form": [el("Enter password", clickable=True), el("Password"), el("Log in", clickable=True)],
        "code_form": [el("Verify email"), el("Resend code"), el("Enter 6-digit code")],
        "signup_choice": "tiktok_signup_choice.xml",
        "gms_signin": "tiktok_gms_signin_sheet.xml",
        "signup_phone": "tiktok_signup_phone_tab.xml",
        "signup_email": "tiktok_signup_email_tab.xml",
        "su_pw": [el("Create password"), el("8 to 20 characters"), el("Password"), el("Next", clickable=True)],
        "su_name": [el("Create nickname"), el("Nickname"), el("Sign up", clickable=True)],
        "profile_out": signed_in_profile,
    }
    screen = ReplayScreen("profile_in", states, phone)
    login_mode = {"path": "pw"}
    gms_seen = {"shown": False}

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if label == "Dismiss update dialog":
            phone._fore = TIKTOK_PKG
            # Must stay on menu without calling start_app
            assert len(phone.started) == 1
        elif scr.state == "gms_signin" and label == "Cancel":
            phone._fore = TIKTOK_PKG
            scr.state = "signup_choice"
        elif scr.state == "profile_in" and label == "Profile menu":
            scr.state = "menu"
        elif scr.state == "menu" and label == "Settings and privacy":
            scr.state = "settings_top"
        elif scr.state == "settings_bottom" and label == "Log out":
            scr.state = "logout_dialog"
        elif scr.state == "logout_dialog" and label == "Log out":
            scr.state = "welcome_back"
        elif scr.state == "welcome_back" and label == "Add another account":
            scr.state = "login_choice"
        elif label == "Use phone / email / username":
            scr._focused_text = ""
            scr.state = "login_phone"
        elif scr.state == "login_phone" and label == "Email / Username":
            scr._focused_text = ""
            scr.state = "login_email"
        elif scr.state == "login_email" and label == "Continue":
            scr.state = "code_form" if login_mode["path"] == "otp" else "pw_form"
        elif scr.state == "pw_form" and label == "Log in":
            scr.state = "profile_out"
        elif "Sign up" in label and scr.state in ("welcome_back", "login_choice"):
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and label == "Use phone or email":
            if not gms_seen["shown"]:
                gms_seen["shown"] = True
                phone._fore = "com.google.android.gms"
                scr.state = "gms_signin"
            else:
                scr.state = "signup_phone"
        elif scr.state == "signup_phone" and label == "Email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif scr.state == "signup_email" and label == "Continue":
            scr.state = "code_form"
        elif scr.state == "su_pw" and label == "Next":
            scr.state = "su_name"
        elif scr.state == "su_name" and label == "Sign up":
            scr.state = "profile_out"

    def on_swipe(scr: ReplayScreen) -> None:
        if scr.state == "settings_top":
            scr.state = "settings_bottom"

    screen.set_transitions(on_tap=on_tap, on_swipe=on_swipe)
    tt = TikTokLogin(
        phone,
        screen,
        None,
        user=11,
        incidents_dir=tmp_path,
        code_provider=lambda: "774422" if screen.state == "code_form" else "",
    )

    # Logout live (dismisses Play popup without calling start_app again)
    out = tt.logout_account(TIKTOK_PKG, dry_run=False)
    assert out.ok is True and out.logged_in is False and out.stopped_on == "tiktok_welcome_back"
    assert play_seen["shown"] is True

    # Login dry-run on password screen stops before Log in
    phone.started.clear()
    login_mode["path"] = "pw"
    in_dry_pw = tt.login_account("horalixscripts8@gmail.com", Secret("testpw123"), TIKTOK_PKG, dry_run=True)
    assert in_dry_pw.dry_run is True and in_dry_pw.logged_in is False
    assert in_dry_pw.stopped_on == "tiktok_password_form:Log in"

    # Login dry-run on OTP screen never types 6th digit
    screen.state = "welcome_back"
    screen.typed.clear()
    login_mode["path"] = "otp"
    in_dry_otp = tt.login_account("horalixscripts8@gmail.com", Secret("testpw123"), TIKTOK_PKG, dry_run=True)
    assert in_dry_otp.stopped_on == "tiktok_code_form:6digit_auto_submit"
    assert "774422" not in screen.typed

    # Signup dry-run on horalixscripts9 stops cleanly at code screen after dismissing GMS sheet
    screen.state = "welcome_back"
    screen.typed.clear()
    su_dry = tt.signup_account("horalixscripts9@gmail.com", Secret("testpw123"), TIKTOK_PKG, dry_run=True)
    assert su_dry.ok is True and su_dry.stopped_on == "tiktok_signup_code_form"
    assert gms_seen["shown"] is True and "Cancel" in screen.taps
    assert "774422" not in screen.typed


def test_instagram_logout_login_signup_from_fixtures(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=INSTAGRAM_PKG)
    spinner_polls = {"count": 0}
    save_login_seen = {"done": False}

    def logout_spin_or_done(_scr: ReplayScreen) -> list[Element]:
        spinner_polls["count"] += 1
        if spinner_polls["count"] < 3:
            return load_xml_fixture(FIXTURES / "instagram_after_logout.xml")
        return load_xml_fixture(FIXTURES / "instagram_logged_out.xml")

    states = {
        "feed": "instagram_initial.xml",
        "profile_in": "instagram_profile_logged_in.xml",
        "settings_top": "instagram_settings_menu.xml",
        "settings_bottom": "instagram_settings_bottom.xml",
        "logout_dialog": "instagram_logout_dialog.xml",
        "logging_out": logout_spin_or_done,
        "logged_out": "instagram_logged_out.xml",
        "gms_overlay": [el("Choose an account")],
        "login_form": "instagram_login_form.xml",
        "save_login": [el("Save your login info?"), el("Save", clickable=True), el("Not now", clickable=True)],
        "signup_phone": "instagram_signup_phone.xml",
        "signup_email": "instagram_signup_email.xml",
        "su_code": [el("Enter the confirmation code"), el("Confirmation code", clickable=True), el("Next", clickable=True)],
        "su_pw": [el("Create a password"), el("Password", clickable=True), el("Next", clickable=True)],
        "su_bday": [el("What's your birthday?"), el("1999 years old"), el("25 years old"), el("2001"), el("Next", clickable=True)],
        "su_name": [el("What's your name?"), el("Full name", clickable=True), el("Next", clickable=True)],
        "su_user": [el("Create a username"), el("Next", clickable=True)],
        "su_terms": [el("Agree to Instagram's terms and policies"), el("I agree", clickable=True)],
    }
    screen = ReplayScreen("feed", states, phone)
    inbox_code = {"val": ""}

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if label == "Profile" and scr.state == "feed":
            scr.state = "profile_in"
        elif label == "Options" and scr.state == "profile_in":
            scr.state = "settings_top"
        elif label == "Log out" and scr.state == "settings_bottom":
            scr.state = "logout_dialog"
        elif label == "Log out" and scr.state == "logout_dialog":
            scr.state = "logging_out"
        elif label == "Use another profile":
            phone._fore = "com.google.android.gms"
            scr.state = "gms_overlay"
        elif scr.state == "login_form" and label == "Log in":
            if not save_login_seen["done"]:
                save_login_seen["done"] = True
                scr.state = "save_login"
            else:
                scr.state = "profile_in"
        elif scr.state == "save_login" and label == "Not now":
            scr.state = "profile_in"
        elif label == "Create new account":
            scr.state = "signup_phone"
        elif scr.state == "signup_phone" and label == "Sign up with email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif scr.state == "signup_email" and label in ("Next", "Continue"):
            scr.state = "su_code"
        elif scr.state == "su_code" and label == "Next":
            scr.state = "su_pw"
        elif scr.state == "su_pw" and label == "Next":
            scr.state = "su_bday"
        elif scr.state == "su_bday" and label == "Next":
            scr.state = "su_name"
        elif scr.state == "su_name" and label == "Next":
            scr.state = "su_user"
        elif scr.state == "su_user" and label == "Next":
            scr.state = "su_terms"
        elif scr.state == "su_terms" and label == "I agree":
            scr.state = "profile_in"

    def on_swipe(scr: ReplayScreen) -> None:
        if scr.state == "settings_top":
            scr.state = "settings_bottom"

    def on_back(scr: ReplayScreen) -> None:
        if scr.state == "gms_overlay":
            phone._fore = INSTAGRAM_PKG
            scr.state = "login_form"

    screen.set_transitions(on_tap=on_tap, on_swipe=on_swipe, on_back=on_back)
    ig = InstagramLogin(
        phone,
        screen,
        None,
        user=11,
        incidents_dir=tmp_path,
        code_provider=lambda: inbox_code["val"],
    )

    # Logout waits past spinner without premature abort
    out = ig.logout_account(INSTAGRAM_PKG, dry_run=False)
    assert out.ok is True and out.logged_in is False and out.stopped_on == "instagram_logged_out"
    assert spinner_polls["count"] >= 3

    # Login dry-run dismisses GMS, clears cached username, stops before Log in
    screen.state = "logged_out"
    in_dry = ig.login_account("horalixscripts8@gmail.com", Secret("testpw123"), INSTAGRAM_PKG, dry_run=True)
    assert in_dry.dry_run is True and in_dry.stopped_on == "instagram_login_form:Log in"
    assert "back" in screen.taps
    assert screen.cleared >= 1

    # Login live taps Not now on Save login info and reads handle from action_bar_title
    screen.state = "logged_out"
    in_live = ig.login_account("horalixscripts8@gmail.com", Secret("testpw123"), INSTAGRAM_PKG, dry_run=False)
    assert in_live.ok is True and in_live.logged_in is True and in_live.handle == "@vtubersclips90"
    assert "Not now" in screen.taps

    # Signup dry-run stops at code screen when inbox empty (horalixscripts9)
    screen.state = "logged_out"
    inbox_code["val"] = ""
    su_dry_code = ig.signup_account("horalixscripts9@gmail.com", Secret("testpw123"), INSTAGRAM_PKG, dry_run=True)
    assert su_dry_code.ok is True and su_dry_code.stopped_on == "instagram_signup_code_form"

    # Signup dry-run still stops at code screen even when code is provided (never mutates signup)
    screen.state = "logged_out"
    inbox_code["val"] = "552211"
    su_dry_with_code = ig.signup_account("horalixscripts9@gmail.com", Secret("testpw123"), INSTAGRAM_PKG, dry_run=True)
    assert su_dry_with_code.ok is True and su_dry_with_code.stopped_on == "instagram_signup_code_form"
    assert "552211" not in screen.typed
    assert "I agree" not in screen.taps


def test_captcha_and_phone_wall_raise_needs_human_with_sanitized_dump(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=INSTAGRAM_PKG)
    secret_val = "SuperSecret!42"
    states = {
        "signup_phone_only": [el("What's your mobile number?"), el("Next", clickable=True)],
        "captcha": [el("Slide to verify"), el(secret_val)],
    }
    screen = ReplayScreen("signup_phone_only", states, phone)
    ig = InstagramLogin(phone, screen, None, user=11, incidents_dir=tmp_path)

    with pytest.raises(NeedsHuman):
        ig._stop_if_blocked(screen.elements(), step="phone_gate", secrets=(secret_val,))

    dumps = list(tmp_path.rglob("hierarchy.xml"))
    assert len(dumps) == 1

    screen.state = "captcha"
    with pytest.raises(NeedsHuman):
        ig._stop_if_blocked(screen.elements(), step="captcha", secrets=(secret_val,))
    for p in tmp_path.rglob("hierarchy.xml"):
        assert secret_val not in p.read_text(encoding="utf-8")


def test_gmail_code_reader_ignores_preexisting_codes() -> None:
    phone = ScriptedPhone()
    phone.notification_dump = (
        "  NotificationRecord(0x1: pkg=com.google.android.gm user=11)\n"
        "    android.title=Instagram\n"
        "    android.text=111111 is your Instagram code\n"
    )
    existing = GmailCodeReader.snapshot_existing(phone, app="instagram")
    assert existing == {"111111"}

    phone.notification_dump += (
        "  NotificationRecord(0x2: pkg=com.google.android.gm user=11)\n"
        "    android.title=Instagram\n"
        "    android.text=482910 is your Instagram code\n"
    )
    fresh = GmailCodeReader.poll_fresh_code(
        phone,
        user=11,
        email="horalixscripts8@gmail.com",
        app="instagram",
        existing=existing,
        wait_s=1.0,
        sleep=lambda s: None,
    )
    assert fresh == "482910"


def test_cmd_account_guards_owner_blocked_profile_and_daily_limit(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROBOT_TEST_PASSWORD", "testpw123")
    monkeypatch.setattr(cli_mod, "build", lambda args, settings, mode="account": (ScriptedPhone(), "fake"))
    monkeypatch.setattr(cli_mod, "screen_for", lambda ph, settings: ReplayScreen("ok", {"ok": []}, ph))

    settings = Settings(data_dir=tmp_path)

    # Refuses owner user 0
    owner_args = argparse.Namespace(account_action="login", app="tiktok", user=0, email="a@b.com", profile_id="", dry_run=False, password_env="ROBOT_TEST_PASSWORD")
    assert cli_mod.cmd_account(owner_args, settings) == cli_mod.EXIT_ERROR

    # Refuses GTA 6 Clips protected profile
    blocked_args = argparse.Namespace(
        account_action="login",
        app="tiktok",
        user=11,
        email="a@b.com",
        profile_id="a71775cde9e44208b00c71b2be00fdce",
        dry_run=False,
        password_env="ROBOT_TEST_PASSWORD",
    )
    assert cli_mod.cmd_account(blocked_args, settings) == cli_mod.EXIT_ERROR

    # Daily limit (3 live tries max)
    j = Journal(settings.db_path)
    for i in range(3):
        j.start_job(f"prev-{i}", "account_login", payload={"platform": "tiktok", "user": 11, "dry_run": False})

    live_capped = argparse.Namespace(
        account_action="login",
        app="tiktok",
        user=11,
        email="horalixscripts8@gmail.com",
        profile_id="",
        dry_run=False,
        password_env="ROBOT_TEST_PASSWORD",
        package="",
        code="",
        code_file="",
        capture_fixtures=False,
        job="",
    )
    assert cli_mod.cmd_account(live_capped, settings) == cli_mod.EXIT_ERROR


def test_youtube_sheet_scrolls_account_list_and_picks_clickable_row_below_header(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(
        fore=YOUTUBE_PKG,
        accounts_user11=["horalixscripts7@gmail.com", "horalixscripts8@gmail.com"],
    )
    sheet_phase = {"scrolled": False, "active": "horalixscripts7@gmail.com"}

    def sheet_elements(_scr: ReplayScreen) -> list[Element]:
        if sheet_phase["active"] == "horalixscripts8@gmail.com":
            return [
                el("Accounts", rid="com.google.android.youtube:id/title"),
                el("horalixscripts8@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 769, 693, 868)),
                el("@horalixscripts8", rid="com.google.android.youtube:id/channel_handle", bounds=(357, 959, 828, 1008)),
                el("Turn on Incognito", bounds=(108, 1540, 972, 1684), clickable=True),
                el("Manage accounts", rid="com.google.android.youtube:id/manage_account_footer", clickable=True),
            ]
        base = load_xml_fixture(FIXTURES / "youtube_accounts_sheet.xml")
        if not sheet_phase["scrolled"]:
            return base
        return [
            el("Accounts", rid="com.google.android.youtube:id/title"),
            el("", rid="com.google.android.youtube:id/account_list", bounds=(108, 667, 972, 1252)),
            el("Horali Eight", rid="com.google.android.youtube:id/name", bounds=(180, 740, 420, 810), clickable=False),
            el("horalixscripts8@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 810, 693, 900), clickable=False),
            el("", desc="Horali Eight, No channel", bounds=(108, 920, 972, 1140), clickable=True),
            el("Edit channel", rid="com.google.android.youtube:id/edit_channel", bounds=(354, 1150, 645, 1240), clickable=True),
            el("Turn on Incognito", bounds=(108, 1540, 972, 1684), clickable=True),
            el("Manage accounts", rid="com.google.android.youtube:id/manage_account_footer", clickable=True),
        ]

    states = {
        "home": "youtube_home.xml",
        "you": [
            el("Accounts", desc="Accounts", clickable=True, bounds=(36, 120, 406, 240)),
            el("Settings", desc="Settings", clickable=True, bounds=(936, 108, 1080, 252)),
            el("@horalixscripts8") if sheet_phase["active"] == "horalixscripts8@gmail.com" else el("@vtubersclips90"),
        ],
        "sheet": sheet_elements,
    }
    screen = ReplayScreen("home", states, phone)

    def on_drag(x1: int, y1: int, x2: int, y2: int, _steps: int, _scr: ReplayScreen) -> None:
        if 108 <= x1 <= 972 and 667 <= y1 <= 1252:
            sheet_phase["scrolled"] = True

    screen.drag = lambda x1, y1, x2, y2, steps=20: (  # type: ignore[method-assign]
        screen.taps.append(f"drag:{x1},{y1}->{x2},{y2}"),
        on_drag(x1, y1, x2, y2, steps, screen),
    )[0]

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if label == "You" and elem.bounds[1] >= 1800:
            scr.state = "you"
        elif label == "Accounts" and scr.state == "you":
            scr.state = "sheet"
        elif label == "Horali Eight, No channel":
            sheet_phase["active"] = "horalixscripts8@gmail.com"
            scr.state = "home"

    def on_back(scr: ReplayScreen) -> None:
        if scr.state == "sheet":
            scr.state = "you"

    screen.set_transitions(on_tap=on_tap, on_back=on_back)
    yt = YouTubeAccount(phone, screen, incidents_dir=tmp_path)
    res = yt.login_account("horalixscripts8@gmail.com", Secret("testpw123"), 11, dry_run=False)
    assert res.ok is True and res.logged_in is True
    assert "Horali Eight, No channel" in screen.taps
    assert "horalixscripts8@gmail.com" not in screen.taps
    assert any(t.startswith("drag:") for t in screen.taps)


def test_cmd_account_wakes_inside_space_and_exempts_pre_submit_abort(tmp_path, monkeypatch) -> None:
    from robotapp.login.common import stop_with_dump

    monkeypatch.setenv("ROBOT_TEST_PASSWORD", "testpw123")
    monkeypatch.setattr(cli_mod, "build", lambda args, settings, mode="account": (ScriptedPhone(), "fake"))
    events_order: list[str] = []
    monkeypatch.setattr(cli_mod, "enter_space", lambda ph, u: events_order.append(f"enter:{u}"))
    monkeypatch.setattr(cli_mod, "_wake_screen", lambda ph: events_order.append("wake"))
    monkeypatch.setattr(cli_mod, "screen_for", lambda ph, settings: (events_order.append("screen"), ReplayScreen("ok", {"ok": []}, ph))[1])
    monkeypatch.setattr(cli_mod, "_ensure_vpn_up", lambda ph, sc, u, emit: events_order.append("vpn"))
    monkeypatch.setattr(cli_mod.timezone, "to_us", lambda ph: events_order.append("tz_us"))
    monkeypatch.setattr(cli_mod.timezone, "to_jakarta", lambda ph: events_order.append("tz_id"))

    def fake_signup(self, *a, **kw):
        raise stop_with_dump("blank splash", incidents_dir=tmp_path, shots_dir=None, app="tiktok", step="signup_choice_timeout", screen=self.screen, user=11, before_submit=True)

    monkeypatch.setattr("robotapp.login.tiktok.TikTokLogin.signup_account", fake_signup)

    settings = Settings(data_dir=tmp_path)
    args = argparse.Namespace(
        account_action="signup",
        app="tiktok",
        user=11,
        email="horalixscripts8@gmail.com",
        profile_id="",
        dry_run=False,
        password_env="ROBOT_TEST_PASSWORD",
        package="",
        code="",
        code_file="",
        username="",
        display_name="",
        birth_year=2001,
        birth_month=5,
        birth_day=14,
        capture_fixtures=False,
        job="pre-submit-test-1",
    )
    assert cli_mod.cmd_account(args, settings) == cli_mod.EXIT_NEEDS
    assert events_order.index("enter:11") < events_order.index("screen")
    assert events_order.index("wake") < events_order.index("screen")
    j = Journal(settings.db_path)
    assert j.account_tries_today("tiktok", 11, dry_run=False) == 0
    assert j.has("pre-submit-test-1", ABORTED_BEFORE_SUBMIT)
    j.close()


def test_gmail_code_reader_extracts_textlines_spaced_and_falls_back_to_ui(monkeypatch) -> None:
    GmailCodeReader._CONSUMED_CODES.clear()
    dump = (
        "  NotificationRecord(0x1: pkg=com.google.android.gm user=UserHandle{11})\n"
        "    android.title=2 new messages\n"
        "    android.textLines=[Instagram: 618 420 is your Instagram code]\n"
    )
    assert GmailCodeReader.extract_all_gmail_codes(dump, app="instagram") == ["618420"]

    fake_clock = {"t": 100.0}
    monkeypatch.setattr("robotapp.login.common.time.monotonic", lambda: fake_clock["t"])

    def advance_sleep(secs: float) -> None:
        fake_clock["t"] += secs

    phone = ScriptedPhone(fore=TIKTOK_PKG, accounts_user11=["horalixscripts7@gmail.com", "horalixscripts8@gmail.com"])
    switched = {"email": "horalixscripts7@gmail.com", "refreshed": False}

    states = {
        "tiktok_code": "tiktok_signup_code_form.xml",
        "gmail_inbox": lambda _scr: (
            [
                el("", desc=f"Signed in as Horali {switched['email']}", rid="com.google.android.gm:id/selected_account_disc_gmail", bounds=(927, 132, 1080, 276), clickable=True),
                el("Search in mail", rid="com.google.android.gm:id/open_search", clickable=True),
            ]
            + (
                [el("Unread, TikTok, Code inside", bounds=(24, 459, 1056, 808), clickable=True)]
                if switched["email"] == "horalixscripts8@gmail.com" and switched["refreshed"]
                else [el("Unread, ChatGPT, Old msg", bounds=(24, 459, 1056, 808), clickable=True)]
            )
        ),
        "gmail_picker": [
            el("Close", desc="Close", rid="com.google.android.gm:id/og_bento_toolbar_close_button", clickable=True),
            el("horalixscripts8@gmail.com", rid="com.google.android.gm:id/og_secondary_account_information", clickable=True),
        ],
        "gmail_thread": [
            el("", desc="Navigate up", clickable=True, bounds=(0, 120, 168, 288)),
            el("", desc="Delete", rid="com.google.android.gm:id/delete", clickable=True, bounds=(672, 132, 816, 276)),
            el("Your TikTok verification code is 739 204."),
        ],
    }
    screen = ReplayScreen("tiktok_code", states, phone)
    orig_start = phone.start_app

    def on_start(pkg: str, user: int = 0) -> None:
        if pkg == "com.google.android.gm":
            screen.state = "gmail_inbox"

    phone.on_start = on_start

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if elem.resource_id == "com.google.android.gm:id/selected_account_disc_gmail":
            scr.state = "gmail_picker"
        elif "horalixscripts8@gmail.com" in label:
            switched["email"] = "horalixscripts8@gmail.com"
            scr.state = "gmail_inbox"
        elif "Unread, TikTok" in label:
            scr.state = "gmail_thread"
        elif label == "Delete":
            scr.state = "gmail_inbox"

    def on_back(scr: ReplayScreen) -> None:
        if scr.state == "gmail_inbox":
            phone._fore = TIKTOK_PKG
            scr.state = "tiktok_code"

    orig_drag = screen.drag

    def custom_drag(x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        orig_drag(x1, y1, x2, y2, steps=steps)
        if y2 > y1 and screen.state == "gmail_inbox":
            switched["refreshed"] = True

    screen.drag = custom_drag  # type: ignore[method-assign]
    screen.set_transitions(on_tap=on_tap, on_back=on_back)

    code = GmailCodeReader.poll_fresh_code(
        phone,
        user=11,
        email="horalixscripts8@gmail.com",
        app="tiktok",
        existing=set(),
        dry_run=False,
        wait_s=60.0,
        code_provider=lambda: "",
        sleep=advance_sleep,
        screen=screen,
        return_package=TIKTOK_PKG,
    )
    assert code == "739204"
    assert switched["email"] == "horalixscripts8@gmail.com"
    assert switched["refreshed"] is True
    assert "Delete" in screen.taps
    assert phone.fore_app()[0] == TIKTOK_PKG
    assert GmailCodeReader._first_fresh(["739204"], set()) == ""
    GmailCodeReader._CONSUMED_CODES.clear()


def test_tiktok_signup_email_tab_retries_swallowed_first_tap(monkeypatch, tmp_path) -> None:
    fake_clock = {"t": 100.0}
    monkeypatch.setattr("robotapp.login.tiktok.time.monotonic", lambda: fake_clock["t"])

    def advance_sleep(secs: float) -> None:
        fake_clock["t"] += secs

    monkeypatch.setattr("robotapp.login.tiktok.time.sleep", advance_sleep)

    phone = ScriptedPhone(fore=TIKTOK_PKG)
    email_taps: list[Element] = []
    states = {
        "welcome_back": "tiktok_welcome_back.xml",
        "signup_choice": "tiktok_signup_choice.xml",
        "signup_phone": "tiktok_signup_phone_tab.xml",
        "signup_email": "tiktok_signup_email_tab.xml",
        "code_form": "tiktok_signup_code_form.xml",
    }
    screen = ReplayScreen("welcome_back", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "welcome_back" and label == "Sign up":
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and "Use phone or email" in label:
            scr.state = "signup_phone"
        elif scr.state == "signup_phone" and label == "Email":
            email_taps.append(elem)
            if len(email_taps) >= 2:
                scr._focused_text = ""
                scr.state = "signup_email"
        elif scr.state == "signup_email" and label == "Continue":
            scr.state = "code_form"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    res = tt.signup_account("horalixscripts9@gmail.com", Secret("testpw123"), TIKTOK_PKG, dry_run=True)

    assert res.ok is True
    assert res.dry_run is True
    assert res.stopped_on == "tiktok_signup_code_form"
    assert len(email_taps) >= 2
    assert all(e.clickable for e in email_taps)


def test_tiktok_create_password_ignores_header_signup_and_detects_disabled_next(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    su_pw_els = [
        el("Sign up", desc="Sign up", bounds=(448, 153, 633, 219), enabled=True, clickable=False),
        el("Create password", bounds=(96, 372, 984, 486)),
        el("8 to 20 characters", bounds=(96, 510, 984, 580)),
        el("Password", bounds=(96, 620, 984, 740), clickable=True),
        el("Next", bounds=(96, 1279, 984, 1435), enabled=False, clickable=True),
    ]
    states = {
        "welcome_back": "tiktok_welcome_back.xml",
        "signup_choice": "tiktok_signup_choice.xml",
        "signup_phone": "tiktok_signup_phone_tab.xml",
        "signup_email": "tiktok_signup_email_tab.xml",
        "code_form": lambda scr: su_pw_els if "774422" in scr.typed else load_xml_fixture(FIXTURES / "tiktok_signup_code_form.xml"),
    }
    screen = ReplayScreen("welcome_back", states, phone)

    def on_tap(label: str, _elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "welcome_back" and label == "Sign up":
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and "Use phone or email" in label:
            scr.state = "signup_phone"
        elif scr.state == "signup_phone" and label == "Email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif scr.state == "signup_email" and label == "Continue":
            scr.state = "code_form"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(
        phone,
        screen,
        None,
        user=11,
        incidents_dir=tmp_path,
        code_provider=lambda: "774422" if screen.state == "code_form" else "",
    )
    with pytest.raises(NeedsHuman, match="password rejected by complexity rules"):
        tt.signup_account("horalixscripts8@gmail.com", Secret("weakpw"), TIKTOK_PKG, dry_run=False)
    assert screen.taps.count("Sign up") == 1


def test_tiktok_signup_stops_immediately_on_phone_wall(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    states = {
        "welcome_back": "tiktok_welcome_back.xml",
        "signup_choice": "tiktok_signup_choice.xml",
        "signup_phone": "tiktok_signup_phone_tab.xml",
        "signup_email": "tiktok_signup_email_tab.xml",
        "code_form": lambda scr: (
            load_xml_fixture(FIXTURES / "tiktok_signup_phone_wall.xml")
            if "774422" in scr.typed
            else load_xml_fixture(FIXTURES / "tiktok_signup_code_form.xml")
        ),
    }
    screen = ReplayScreen("welcome_back", states, phone)

    def on_tap(label: str, _elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "welcome_back" and label == "Sign up":
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and "Use phone or email" in label:
            scr.state = "signup_phone"
        elif scr.state == "signup_phone" and label == "Email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif scr.state == "signup_email" and label == "Continue":
            scr.state = "code_form"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(
        phone,
        screen,
        None,
        user=11,
        incidents_dir=tmp_path,
        code_provider=lambda: "774422" if screen.state == "code_form" else "",
    )
    with pytest.raises(NeedsHuman, match="link your phone number"):
        tt.signup_account("horalixscripts8@gmail.com", Secret("testpw123"), TIKTOK_PKG, dry_run=False)


def test_tiktok_signup_fallback_phone_dry_run_and_live(monkeypatch, tmp_path) -> None:
    from robotapp.login.common import sanitize_hierarchy_xml

    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setenv("ROBOT_FALLBACK_PHONE_COUNTRY", "Indonesia")
    monkeypatch.setenv("ROBOT_FALLBACK_PHONE_PREFIX", "+62")
    monkeypatch.setenv("ROBOT_FALLBACK_PHONE_NUMBER", "000111222")

    phone = ScriptedPhone(fore=TIKTOK_PKG)
    flow_state = {"prefix": "+1", "phone_typed": False, "direct_wall": True}

    def phone_wall_els(_scr: ReplayScreen) -> list[Element]:
        out: list[Element] = []
        for e in load_xml_fixture(FIXTURES / "tiktok_signup_phone_wall.xml"):
            if e.text == "+1":
                out.append(el(flow_state["prefix"], rid=e.resource_id, bounds=e.bounds))
            elif e.text == "Continue":
                out.append(
                    Element(
                        text="Continue",
                        resource_id=e.resource_id,
                        bounds=e.bounds,
                        enabled=flow_state["phone_typed"],
                        clickable=True,
                    )
                )
            else:
                out.append(e)
        return out

    states = {
        "welcome_back": "tiktok_welcome_back.xml",
        "signup_choice": "tiktok_signup_choice.xml",
        "signup_phone": "tiktok_signup_phone_tab.xml",
        "signup_email": "tiktok_signup_email_tab.xml",
        "code_form": lambda scr: phone_wall_els(scr) if "774422" in scr.typed else load_xml_fixture(FIXTURES / "tiktok_signup_code_form.xml"),
        "picker": [
            el("Search", bounds=(96, 200, 984, 300), clickable=True),
            el("Indonesia", desc="+62", bounds=(96, 420, 984, 520), clickable=True),
        ],
        "phone_wall": phone_wall_els,
        "sms_code": lambda scr: (
            [
                el("Create password"),
                el("8 to 20 characters"),
                el("Password", bounds=(96, 620, 984, 740), clickable=True),
                el("Next", bounds=(96, 1279, 984, 1435), enabled=True, clickable=True),
            ]
            if "889900" in scr.typed
            else load_xml_fixture(FIXTURES / "tiktok_signup_code_form.xml")
        ),
        "su_pw": [
            el("Create password"),
            el("8 to 20 characters"),
            el("Password", bounds=(96, 620, 984, 740), clickable=True),
            el("Next", bounds=(96, 1279, 984, 1435), enabled=True, clickable=True),
        ],
        "su_name": [
            el("Create nickname"),
            el("Nickname", bounds=(96, 620, 984, 740), clickable=True),
            el("Sign up", bounds=(96, 1279, 984, 1435), enabled=True, clickable=True),
        ],
        "profile_out": "tiktok_profile_tab.xml",
    }
    screen = ReplayScreen("welcome_back", states, phone)
    orig_type_secret = screen.type_secret

    def custom_type_secret(sec, index: int = 1) -> None:
        orig_type_secret(sec, index=index)
        if sec.reveal() == "000111222":
            flow_state["phone_typed"] = True

    screen.type_secret = custom_type_secret  # type: ignore[method-assign]

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "welcome_back" and label == "Sign up":
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and "Use phone or email" in label:
            scr.state = "signup_phone"
        elif scr.state == "signup_phone" and label == "Email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif scr.state == "signup_email" and label == "Continue":
            scr.state = "phone_wall" if flow_state["direct_wall"] else "code_form"
        elif elem.resource_id == "com.zhiliaoapp.musically:id/r_l":
            scr.state = "picker"
        elif scr.state == "picker" and "Indonesia" in label:
            flow_state["prefix"] = "+62"
            scr.state = "phone_wall"
        elif scr.state == "phone_wall" and label == "Continue":
            scr.state = "sms_code"
        elif scr.state == "sms_code" and label == "Next":
            scr.state = "su_name"
        elif scr.state == "su_name" and label == "Sign up":
            scr.state = "profile_out"

    screen.set_transitions(on_tap=on_tap)

    def provide_code() -> str:
        if screen.state == "code_form":
            return "774422"
        if screen.state == "sms_code":
            return "889900"
        return ""

    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path, code_provider=provide_code)
    dry_res = tt.signup_account(
        "horalixscripts8@gmail.com",
        Secret("testpw123"),
        TIKTOK_PKG,
        dry_run=True,
        use_fallback_phone=True,
    )
    assert dry_res.ok is True and dry_res.dry_run is True
    assert dry_res.stopped_on == "tiktok_signup_phone_wall:Continue"
    assert flow_state["prefix"] == "+62"
    assert (0, 9) in screen.secrets_typed
    assert "000111222" not in sanitize_hierarchy_xml("<node text='000111222'/>", ["000111222"])

    flow_state["prefix"] = "+1"
    flow_state["phone_typed"] = False
    flow_state["direct_wall"] = False
    screen.state = "welcome_back"
    screen.typed.clear()
    screen._focused_text = ""
    live_res = tt.signup_account(
        "horalixscripts8@gmail.com",
        Secret("testpw123"),
        TIKTOK_PKG,
        dry_run=False,
        use_fallback_phone=True,
    )
    assert live_res.ok is True and live_res.logged_in is True and live_res.handle == "@vtubersclips70"


def test_chameleon_email_lookup_and_blocked_brand_guard() -> None:
    from robotapp.errors import RobotError
    from robotapp.login.common import check_account_allowed
    from robotapp.secrets import Chameleon

    class FakeCham(Chameleon):
        def _get(self, path: str) -> dict:
            if path == "/v1/email-accounts":
                return {
                    "items": [
                        {
                            "id": "email-h7",
                            "address": "horalixscripts7@gmail.com",
                            "assignments": [
                                {"brand_profile_id": "prof-tt-7", "platform": "tiktok", "ended_at": None},
                                {"brand_profile_id": "prof-ig-7", "platform": "instagram", "ended_at": None},
                                {"brand_profile_id": "prof-yt-7", "platform": "youtube", "ended_at": None},
                            ],
                        }
                    ]
                }
            raise AssertionError(f"unexpected path {path}")

    c = FakeCham("http://127.0.0.1:38100", "tok")
    assert c.resolve_account_from_chameleon(email="HoralixScripts7@gmail.com", platform="tiktok") == (
        "HoralixScripts7@gmail.com",
        "email-h7",
        "prof-tt-7",
    )
    assert c.resolve_account_from_chameleon(email="horalixscripts7@gmail.com", platform="instagram") == (
        "horalixscripts7@gmail.com",
        "email-h7",
        "prof-ig-7",
    )
    assert c.resolve_account_from_chameleon(email="horalixscripts7@gmail.com", platform="youtube") == (
        "horalixscripts7@gmail.com",
        "email-h7",
        "prof-yt-7",
    )
    for bad_pid in (
        "a71775cde9e44208b00c71b2be00fdce",
        "c106b70d-b162-45bb-a1e7-66a4bf2ebf95",
        "dca591f5-0173-4d6e-80b5-8c616fc380f5",
        "a6ceb338-d517-46f6-8879-ac48f8dfccf9",
    ):
        with pytest.raises(RobotError):
            check_account_allowed(profile_id=bad_pid)
    for bad_em in ("kokoronapi@gmail.com", "HORAMARACHII@GMAIL.COM"):
        with pytest.raises(RobotError):
            check_account_allowed(email=bad_em)


def test_cmd_account_switch_ensures_gmail_and_preserves_tries_when_already_logged_in(tmp_path, monkeypatch) -> None:
    from robotapp.login.common import AccountResult

    monkeypatch.setenv("ROBOT_TEST_PASSWORD", "fallback_pw")

    class FakeCham:
        def __init__(self, _url: str, _token: str) -> None:
            pass

        def resolve_account_from_chameleon(self, *, email: str = "", profile_id: str = "", platform: str = ""):
            pids = {"tiktok": "pid-tt-7", "instagram": "pid-ig-7", "youtube": "pid-yt-7"}
            return (email, "acct-h7", pids.get(platform, ""))

        def email_password(self, _aid: str) -> Secret:
            return Secret("gmail_pw_7")

        def platform_password(self, _pid: str, _plat: str) -> Secret:
            return Secret("plat_pw_7")

    phone = ScriptedPhone(accounts_user11=[])
    monkeypatch.setattr(cli_mod, "Chameleon", FakeCham)
    monkeypatch.setattr(cli_mod, "build", lambda args, settings, mode="account": (phone, "fake"))
    monkeypatch.setattr(cli_mod, "enter_space", lambda ph, u: None)
    monkeypatch.setattr(cli_mod, "_wake_screen", lambda ph: None)
    monkeypatch.setattr(cli_mod, "screen_for", lambda ph, settings: ReplayScreen("ok", {"ok": []}, ph))
    monkeypatch.setattr(cli_mod, "_ensure_vpn_up", lambda ph, sc, u, emit: None)
    monkeypatch.setattr(cli_mod.timezone, "to_us", lambda ph: None)
    monkeypatch.setattr(cli_mod.timezone, "to_jakarta", lambda ph: None)

    gmail_calls: list[str] = []

    def fake_add(self, email, secret, user, **kw):
        gmail_calls.append(email)
        phone.accounts_user11.append(email)
        return AccountResult(True, "google-add", "google", user, email, True, False, "google_account_added")

    mode = {"already": False}

    def fake_yt(self, email, secret, user, **kw):
        stopped = "already_logged_in" if mode["already"] else "youtube_you_tab"
        return AccountResult(True, "switch", "youtube", user, email, True, False, stopped, handle="@vtubersclips90")

    def fake_tt(self, email, secret, pkg, **kw):
        stopped = "already_logged_in" if mode["already"] else "tiktok_profile"
        return AccountResult(True, "switch", "tiktok", 11, email, True, False, stopped, handle="@vtubersclips70")

    def fake_ig(self, email, secret, pkg, **kw):
        stopped = "already_logged_in" if mode["already"] else "instagram_profile"
        return AccountResult(True, "switch", "instagram", 11, email, True, False, stopped, handle="@vtubersclips90")

    monkeypatch.setattr("robotapp.login.google.GoogleLogin.add_account", fake_add)
    monkeypatch.setattr("robotapp.login.youtube.YouTubeAccount.login_account", fake_yt)
    monkeypatch.setattr("robotapp.login.tiktok.TikTokLogin.login_account", fake_tt)
    monkeypatch.setattr("robotapp.login.instagram.InstagramLogin.login_account", fake_ig)

    settings = Settings(data_dir=tmp_path, chameleon_token="tok")

    def make_args(job: str) -> argparse.Namespace:
        return argparse.Namespace(
            account_action="switch",
            app="all",
            user=11,
            email="horalixscripts7@gmail.com",
            profile_id="",
            expected_handle="",
            dry_run=False,
            ensure_gmail=True,
            password_env="ROBOT_TEST_PASSWORD",
            package="",
            code="",
            code_file="",
            job=job,
        )

    assert cli_mod.cmd_account(make_args("sw-live"), settings) == cli_mod.EXIT_OK
    assert gmail_calls == ["horalixscripts7@gmail.com"]

    j = Journal(settings.db_path)
    assert j.account_tries_today("youtube", 11) == 1
    assert j.account_tries_today("tiktok", 11) == 1
    assert j.account_tries_today("instagram", 11) == 1

    # Already logged in on all 3 apps: idempotent verify does NOT consume extra daily tries
    mode["already"] = True
    assert cli_mod.cmd_account(make_args("sw-noop"), settings) == cli_mod.EXIT_OK
    assert gmail_calls == ["horalixscripts7@gmail.com"]
    assert j.account_tries_today("youtube", 11) == 1
    assert j.account_tries_today("tiktok", 11) == 1
    assert j.account_tries_today("instagram", 11) == 1
    j.close()


def test_instagram_skips_post_signup_onboarding_and_scrubs_split_otp(monkeypatch, tmp_path) -> None:
    from robotapp.login.common import sanitize_hierarchy_xml

    monkeypatch.setattr("time.sleep", lambda s: None)
    raw = (
        "<hierarchy>"
        '<node text="Enter the confirmation code" content-desc="Enter the confirmation code"/>'
        '<node content-desc="Code input entry field"/>'
        '<node text="7" content-desc="7"/>'
        '<node text="4" content-desc="4"/>'
        '<node text="9" content-desc="9"/>'
        "</hierarchy>"
    )
    cleaned = sanitize_hierarchy_xml(raw)
    for d in ("7", "4", "9"):
        assert f'text="{d}"' not in cleaned
        assert f'content-desc="{d}"' not in cleaned

    phone = ScriptedPhone(fore=INSTAGRAM_PKG)
    states = {
        "add_pfp": [
            el("Add a profile picture", bounds=(48, 264, 1032, 369)),
            el("Skip", desc="Skip", bounds=(48, 2160, 1032, 2292), clickable=True),
        ],
        "home": "instagram_initial.xml",
        "profile": "instagram_profile_logged_in.xml",
        "settings": "instagram_settings_bottom.xml",
        "confirm": "instagram_logout_dialog.xml",
        "logged_out": "instagram_logged_out.xml",
    }
    screen = ReplayScreen("add_pfp", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "add_pfp" and label == "Skip":
            scr.state = "home"
        elif scr.state == "home" and elem.resource_id == "com.instagram.android:id/profile_tab":
            scr.state = "profile"
        elif scr.state == "profile" and label == "Options":
            scr.state = "settings"
        elif scr.state == "settings" and label == "Log out":
            scr.state = "confirm"
        elif scr.state == "confirm" and label == "Log out":
            scr.state = "logged_out"

    screen.set_transitions(on_tap=on_tap)
    ig = InstagramLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    out = ig.logout_account(INSTAGRAM_PKG, dry_run=False)
    assert out.ok is True and out.logged_in is False and out.stopped_on == "instagram_logged_out"
    assert "Skip" in screen.taps


def test_u2screen_type_text_retries_set_text_before_send_keys(monkeypatch) -> None:
    from robotapp.ui import U2Screen

    monkeypatch.setattr("time.sleep", lambda s: None)

    class FakeField:
        exists = True

        def __init__(self, calls: list[str]) -> None:
            self.calls = calls

        def set_text(self, val: str) -> None:
            self.calls.append(f"set_text:{val}")

    class FakeDevice:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.send_keys_calls: list[str] = []

        def __call__(self, **_kw):
            return FakeField(self.calls)

        def send_keys(self, txt: str) -> None:
            self.send_keys_calls.append(txt)

    dev = FakeDevice()
    scr = U2Screen(dev, fake_account_guard())
    monkeypatch.setattr(scr, "_stream_keystrokes", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("blip")))
    scr.type_text("horalixscripts8@gmail.com")
    assert "set_text:horalixscripts8@gmail.com" in dev.calls
    assert dev.send_keys_calls == []


def test_youtube_dismisses_premium_promo_before_you_tab(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=YOUTUBE_PKG, accounts_user11=["horalixscripts8@gmail.com"])
    states = {
        "promo": "youtube_premium_promo.xml",
        "home": "youtube_home.xml",
        "you": "youtube_you_tab.xml",
    }
    screen = ReplayScreen("promo", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "promo" and label == "Close":
            scr.state = "home"
        elif scr.state == "home" and label == "You" and elem.bounds[1] >= 1800:
            scr.state = "you"

    screen.set_transitions(on_tap=on_tap)
    yt = YouTubeAccount(phone, screen, incidents_dir=tmp_path)
    els = yt._open_you_tab(11)
    assert any(e.says("Accounts") for e in els)
    assert "Close" in screen.taps


def test_u2screen_tap_raises_timeout_instead_of_hanging(monkeypatch) -> None:
    import threading

    import robotapp.ui as ui_mod

    gate = threading.Event()
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(ui_mod, "ACTION_TIMEOUT", 0.05)

    class HangingDevice:
        def click(self, x: int, y: int) -> None:
            gate.wait(timeout=1.0)

    scr = ui_mod.U2Screen(HangingDevice(), fake_account_guard())
    with pytest.raises(TimeoutError, match="tap"):
        scr.tap(el("Continue", bounds=(100, 100, 300, 200)))
    gate.set()


def test_u2screen_editable_prefers_focused_edittext_over_offscreen_instance0(monkeypatch) -> None:
    import robotapp.ui as ui_mod

    monkeypatch.setattr("time.sleep", lambda s: None)

    class TrackedField:
        exists = True

        def __init__(self) -> None:
            self.writes: list[str] = []
            self.cleared = 0

        def set_text(self, val: str) -> None:
            self.writes.append(val)

        def clear_text(self) -> None:
            self.cleared += 1

    email_field = TrackedField()
    phone_field = TrackedField()
    pw_field = TrackedField()

    class PagedDevice:
        def __call__(self, **kw):
            if kw.get("focused") and kw.get("className") == "android.widget.EditText":
                return email_field
            if kw.get("instance") == 0:
                return phone_field
            if kw.get("instance") == 1:
                return pw_field
            return email_field

        def send_keys(self, txt: str) -> None:
            raise AssertionError(f"unexpected send_keys fallback: {txt}")

    scr = ui_mod.U2Screen(PagedDevice(), fake_account_guard())
    scr.type_text("horalixscripts7@gmail.com")
    assert email_field.writes and email_field.writes[-1] == "horalixscripts7@gmail.com"
    assert phone_field.writes == []

    scr.type_secret(Secret("pw123456"), index=1)
    assert pw_field.cleared == 1
    assert pw_field.writes and pw_field.writes[-1] == "pw123456"
    assert phone_field.writes == []


def test_tiktok_phone_tab_guard_matches_phone_and_allows_email_fixtures() -> None:
    from robotapp.login.tiktok import _is_phone_tab_active

    assert _is_phone_tab_active(load_xml_fixture(FIXTURES / "tiktok_login_phone_tab.xml")) is True
    assert _is_phone_tab_active(load_xml_fixture(FIXTURES / "tiktok_login_email.xml")) is False
    assert _is_phone_tab_active(load_xml_fixture(FIXTURES / "tiktok_signup_email_tab.xml")) is False


def test_u2screen_editable_skips_offscreen_viewpager_edittext(monkeypatch) -> None:
    import robotapp.ui as ui_mod

    monkeypatch.setattr("time.sleep", lambda s: None)

    class FieldProxy:
        exists = True

        def __init__(self, info: dict | None = None, count: int = 0) -> None:
            self.info = info or {}
            self.count = count
            self.writes: list[str] = []

        def set_text(self, val: str) -> None:
            self.writes.append(val)

    phone_field = FieldProxy(
        info={
            "focused": True,
            "bounds": {"left": -699, "top": 498, "right": -138, "bottom": 562},
            "visibleBounds": {"left": 0, "top": 0, "right": 0, "bottom": 0},
        }
    )
    email_field = FieldProxy(
        info={
            "focused": False,
            "bounds": {"left": 138, "top": 498, "right": 942, "bottom": 562},
            "visibleBounds": {"left": 138, "top": 498, "right": 942, "bottom": 562},
        }
    )
    all_edits = FieldProxy(count=2)

    class ViewPagerDevice:
        def window_size(self) -> tuple[int, int]:
            return (1080, 2460)

        def __call__(self, **kw):
            if kw.get("className") == "android.widget.EditText":
                if "instance" not in kw and not kw.get("focused"):
                    return all_edits
                if kw.get("instance") == 0:
                    return phone_field
                if kw.get("instance") == 1:
                    return email_field
            return phone_field

        def send_keys(self, txt: str) -> None:
            raise AssertionError(f"unexpected send_keys fallback: {txt}")

    scr = ui_mod.U2Screen(ViewPagerDevice(), fake_account_guard())
    scr.type_text("horalixscripts7@gmail.com")
    assert email_field.writes and email_field.writes[-1] == "horalixscripts7@gmail.com"
    assert phone_field.writes == []


def test_tiktok_tap_any_dismisses_play_store_overlay_and_recovers(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore="com.android.vending")
    states: dict[str, object] = {
        "play": [],
        "landing": "tiktok_login_choice.xml",
    }
    screen = ReplayScreen("play", states, phone)

    def on_back(scr: ReplayScreen) -> None:
        phone._fore = TIKTOK_PKG
        scr.state = "landing"

    screen.set_transitions(on_back=on_back)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    tt._tap_any(("Use phone / email / username", "Log in with email"), package=TIKTOK_PKG)
    assert "back" in screen.taps
    assert "Use phone / email / username" in screen.taps


def test_tiktok_email_login_form_rejects_login_choice_and_retries_until_phone_tab(monkeypatch, tmp_path) -> None:
    from robotapp.login.tiktok import _is_email_login_form

    assert _is_email_login_form(load_xml_fixture(FIXTURES / "tiktok_login_choice.xml")) is False
    assert _is_email_login_form(load_xml_fixture(FIXTURES / "tiktok_login_phone_tab.xml")) is True
    assert _is_email_login_form(load_xml_fixture(FIXTURES / "tiktok_login_email.xml")) is True

    clock = {"t": 100.0}
    monkeypatch.setattr("time.monotonic", lambda: clock["t"])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__("t", clock["t"] + max(float(s), 2.0)))

    phone = ScriptedPhone(fore=TIKTOK_PKG)
    states: dict[str, object] = {
        "choice": "tiktok_login_choice.xml",
        "phone_tab": "tiktok_login_phone_tab.xml",
        "email_tab": "tiktok_login_email.xml",
        "pw": [
            el("Password", bounds=(138, 498, 942, 562)),
            el("Log in", clickable=True, bounds=(96, 1399, 984, 1555)),
        ],
    }
    screen = ReplayScreen("choice", states, phone)
    choice_taps = {"n": 0}

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "choice" and label == "Use phone / email / username":
            choice_taps["n"] += 1
            if choice_taps["n"] >= 2:
                scr.state = "phone_tab"
        elif scr.state == "phone_tab" and label == "Email / Username":
            scr.state = "email_tab"
        elif scr.state == "email_tab" and label == "Continue":
            scr.state = "pw"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    out = tt.login_account("horalixscripts7@gmail.com", Secret("pw123456"), dry_run=True)
    assert out.ok is True
    assert out.dry_run is True
    assert screen.typed == ["horalixscripts7@gmail.com"]
    assert choice_taps["n"] == 2


def test_tiktok_login_switches_from_signup_choice_landing_to_login_choice(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    states: dict[str, object] = {
        "signup_choice": "tiktok_signup_choice.xml",
        "login_choice": "tiktok_login_choice.xml",
        "phone_tab": "tiktok_login_phone_tab.xml",
        "email_tab": "tiktok_login_email.xml",
        "pw": [
            el("Password", bounds=(138, 498, 942, 562)),
            el("Log in", clickable=True, bounds=(96, 1399, 984, 1555)),
        ],
    }
    screen = ReplayScreen("signup_choice", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "signup_choice" and label == "Log in":
            scr.state = "login_choice"
        elif scr.state == "login_choice" and label == "Use phone / email / username":
            scr.state = "phone_tab"
        elif scr.state == "phone_tab" and label == "Email / Username":
            scr.state = "email_tab"
        elif scr.state == "email_tab" and label == "Continue":
            scr.state = "pw"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    out = tt.login_account("horalixscripts7@gmail.com", Secret("pw123456"), dry_run=True)
    assert out.ok is True
    assert out.dry_run is True
    assert screen.typed == ["horalixscripts7@gmail.com"]
    assert "Log in" in screen.taps


def test_tiktok_type_into_field_dismisses_play_sheet_and_retries(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    states: dict[str, object] = {
        "email_tab": "tiktok_signup_email_tab.xml",
        "play": [
            el("Download additional files from Google Play?"),
            el("Dismiss update dialog", desc="Dismiss update dialog", clickable=True, bounds=(918, 1224, 1080, 1386)),
        ],
    }
    screen = ReplayScreen("email_tab", states, phone)
    orig_type_text = screen.type_text
    calls = {"n": 0}

    def wrapped_type_text(text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            phone._fore = "com.android.vending"
            screen.state = "play"
            screen._focused_text = ""
            return
        orig_type_text(text, min_ms=min_ms, max_ms=max_ms, index=index)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "play" and label == "Dismiss update dialog":
            phone._fore = TIKTOK_PKG
            scr.state = "email_tab"

    monkeypatch.setattr(screen, "type_text", wrapped_type_text)
    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    tt._type_into_field("horalixscripts9@gmail.com", label="Email address", package=TIKTOK_PKG)
    assert calls["n"] == 2
    assert "Dismiss update dialog" in screen.taps
    assert screen._focused_text == "horalixscripts9@gmail.com"


def test_tiktok_tap_any_waits_through_transient_overlays_and_header_only_frames(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    idx = {"i": 0}
    play_frame = [
        el("Download additional files from Google Play?"),
        el("Dismiss update dialog", desc="Dismiss update dialog", clickable=True),
    ]
    onetap_frame = [
        el("Sign in with Google", rid="com.google.android.gms:id/title"),
        el("Cancel", rid="com.google.android.gms:id/cancel", clickable=True),
    ]
    header_only = [el("Log in to TikTok")]
    choice_els = load_xml_fixture(FIXTURES / "tiktok_login_choice.xml")

    def seq(_scr: ReplayScreen):
        step = idx["i"]
        idx["i"] += 1
        if step < 2:
            phone._fore = "com.android.vending"
            return play_frame
        if step < 4:
            phone._fore = "com.google.android.gms"
            return onetap_frame
        phone._fore = TIKTOK_PKG
        if step < 6:
            return header_only
        return choice_els

    screen = ReplayScreen("seq", {"seq": seq}, phone)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    tt._tap_any(("Use phone / email / username", "Log in with email"), package=TIKTOK_PKG)
    assert "Dismiss update dialog" in screen.taps
    assert "Use phone / email / username" in screen.taps


def test_tiktok_v48_compose_logout_retries_settings_row_and_confirms_dialog(monkeypatch, tmp_path) -> None:
    """TikTok v48.1.4 ComposeView uses desc='Log out' (text='') on Settings and privacy;
    if tap #1 does not open the dialog yet, logout_account must NOT treat the Settings row
    as the confirmation button — it must re-tap the row, dismiss Save login info, then confirm.
    """
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    settings_compose = [
        el("Settings and privacy", bounds=(288, 150, 792, 217)),
        el("Login", desc="Login", bounds=(48, 1674, 249, 1821)),
        el("", desc="Switch account", bounds=(24, 1821, 1056, 1998), clickable=False),
        el("", desc="Log out", bounds=(24, 1998, 1056, 2175), clickable=False),
    ]
    save_sheet = settings_compose + [
        el("", desc="Save login info?", bounds=(100, 1400, 980, 1500)),
        el("", desc="Not now", bounds=(100, 1900, 980, 2020), clickable=True),
    ]
    confirm_sheet = settings_compose + [
        el("Are you sure you want to log out?", bounds=(48, 1727, 1032, 1847)),
        el("", desc="Log out", bounds=(0, 2004, 1080, 2160), clickable=True),
        el("Cancel", desc="Cancel", bounds=(0, 2184, 1080, 2340), clickable=True),
    ]
    states = {
        "profile": "tiktok_profile_tab.xml",
        "menu": "tiktok_profile_menu.xml",
        "settings": settings_compose,
        "save_sheet": save_sheet,
        "confirm_sheet": confirm_sheet,
        "welcome_back": "tiktok_welcome_back.xml",
    }
    screen = ReplayScreen("profile", states, phone)
    row_taps = {"count": 0}

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "profile" and label == "Profile menu":
            scr.state = "menu"
        elif scr.state == "menu" and label == "Settings and privacy":
            scr.state = "settings"
        elif scr.state == "settings" and label == "Log out":
            row_taps["count"] += 1
            # Simulate tap #1 swallowed during scroll settle; tap #2 opens Save login info!
            if row_taps["count"] >= 2:
                scr.state = "save_sheet"
        elif scr.state == "save_sheet" and label == "Not now":
            scr.state = "confirm_sheet"
        elif scr.state == "confirm_sheet" and label == "Log out" and elem.bounds == (0, 2004, 1080, 2160):
            scr.state = "welcome_back"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    res = tt.logout_account(TIKTOK_PKG, email="horalixscripts7@gmail.com", dry_run=False)
    assert res.ok is True
    assert res.logged_in is False
    assert res.stopped_on == "tiktok_welcome_back"
    assert row_taps["count"] == 2


def test_tiktok_welcome_back_uses_one_tap_only_on_matching_handle(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    wb_els = [
        el("Welcome back", rid="com.zhiliaoapp.musically:id/zk2"),
        el("vtubersclips70", rid="com.zhiliaoapp.musically:id/zk6"),
        el("Log in", rid="com.zhiliaoapp.musically:id/zk3", clickable=True),
        el("Add another account", rid="com.zhiliaoapp.musically:id/zk5", clickable=True),
    ]
    home_els = [el("For You"), el("Profile", bounds=(860, 2240, 1040, 2360), clickable=True)]
    profile_els = [el("Edit profile"), el("@vtubersclips70")]
    states = {"wb": wb_els, "home": home_els, "profile": profile_els}
    screen = ReplayScreen("wb", states, phone)

    def on_tap(label: str, _elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "wb" and label == "Log in":
            scr.state = "home"
        elif scr.state == "home" and label == "Profile":
            scr.state = "profile"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    res = tt.login_account(
        "horalixscripts7@gmail.com",
        Secret("testpw123"),
        TIKTOK_PKG,
        switch=True,
        expected_handle="vtubersclips70",
        method="email",
    )
    assert res.ok is True and res.logged_in is True
    assert res.handle == "@vtubersclips70"
    assert res.stopped_on == "tiktok_welcome_back_logged_in"

    # When expected_handle does NOT match Welcome back, NEVER tap Log in — must tap Add another account!
    screen2 = ReplayScreen(
        "wb",
        {
            "wb": wb_els,
            "signup_choice": "tiktok_signup_choice.xml",
            "login_choice": "tiktok_login_choice.xml",
            "login_phone": "tiktok_login_phone_tab.xml",
            "login_email": "tiktok_login_email.xml",
            "pw_form": [el("Enter password", clickable=True), el("Password"), el("Log in", clickable=True)],
        },
        phone,
    )

    def on_tap2(label: str, _elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "wb":
            assert label == "Add another account", f"must not tap {label!r} on wrong cached account"
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and "Log in" in label:
            scr.state = "login_choice"
        elif scr.state == "login_choice" and "Use phone" in label:
            scr.state = "login_phone"
        elif scr.state == "login_phone" and "Email" in label:
            scr.state = "login_email"
        elif scr.state == "login_email" and label == "Continue":
            scr.state = "pw_form"

    screen2.set_transitions(on_tap=on_tap2)
    tt2 = TikTokLogin(phone, screen2, None, user=11, incidents_dir=tmp_path)
    dry_res = tt2.login_account(
        "other@gmail.com",
        Secret("testpw123"),
        TIKTOK_PKG,
        dry_run=True,
        switch=True,
        expected_handle="otherbrand",
        method="email",
    )
    assert dry_res.ok is True and dry_res.dry_run is True
    assert dry_res.stopped_on == "tiktok_password_form:Log in"


def test_tiktok_guest_foryou_profile_welcome_back_guards_expected_handle(monkeypatch, tmp_path) -> None:
    """When TikTok launches on guest For You and tapping Profile opens Welcome back,
    only tap one-tap Log in when the cached handle matches expected_handle; otherwise tap Add another account.
    """
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = ScriptedPhone(fore=TIKTOK_PKG)
    guest_home = [el("For You"), el("Profile", bounds=(864, 2193, 1080, 2340), clickable=True)]
    wb_els = [
        el("Welcome back", rid="com.zhiliaoapp.musically:id/zk2"),
        el("vtubersclips70", rid="com.zhiliaoapp.musically:id/zk6"),
        el("Log in", rid="com.zhiliaoapp.musically:id/zk3", clickable=True),
        el("Add another account", rid="com.zhiliaoapp.musically:id/zk5", clickable=True),
    ]
    logged_home = [el("For You"), el("Inbox"), el("Profile", bounds=(864, 2193, 1080, 2340), clickable=True)]
    profile_els = [el("Edit profile"), el("@vtubersclips70")]

    # Matching handle -> one-tap Log in -> For You -> Profile verifies @vtubersclips70!
    logged = {"in": False}
    screen = ReplayScreen(
        "home",
        {
            "home": lambda _s: logged_home if logged["in"] else guest_home,
            "wb": wb_els,
            "profile": profile_els,
        },
        phone,
    )

    def on_tap(label: str, _elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "home" and label == "Profile":
            scr.state = "profile" if logged["in"] else "wb"
        elif scr.state == "wb" and label == "Log in":
            logged["in"] = True
            scr.state = "home"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    res = tt.login_account(
        "horalixscripts7@gmail.com",
        Secret("testpw123"),
        TIKTOK_PKG,
        switch=True,
        expected_handle="vtubersclips70",
        method="email",
    )
    assert res.ok is True and res.logged_in is True and res.handle == "@vtubersclips70"

    # Mismatched handle -> NEVER taps Log in on Welcome back!
    screen2 = ReplayScreen(
        "home",
        {
            "home": guest_home,
            "wb": wb_els,
            "login_choice": "tiktok_login_choice.xml",
            "login_phone": "tiktok_login_phone_tab.xml",
            "login_email": "tiktok_login_email.xml",
            "pw_form": [el("Enter password", clickable=True), el("Password"), el("Log in", clickable=True)],
        },
        phone,
    )

    def on_tap2(label: str, _elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "home" and label == "Profile":
            scr.state = "wb"
        elif scr.state == "wb":
            assert label == "Add another account", f"must not tap {label!r} on wrong Welcome back account"
            scr.state = "login_choice"
        elif scr.state == "login_choice" and "Use phone" in label:
            scr.state = "login_phone"
        elif scr.state == "login_phone" and "Email" in label:
            scr.state = "login_email"
        elif scr.state == "login_email" and label == "Continue":
            scr.state = "pw_form"

    screen2.set_transitions(on_tap=on_tap2)
    tt2 = TikTokLogin(phone, screen2, None, user=11, incidents_dir=tmp_path)
    res2 = tt2.login_account(
        "other@gmail.com",
        Secret("testpw123"),
        TIKTOK_PKG,
        dry_run=True,
        switch=True,
        expected_handle="differentbrand",
        method="email",
    )
    assert res2.ok is True and res2.dry_run is True and res2.stopped_on == "tiktok_password_form:Log in"

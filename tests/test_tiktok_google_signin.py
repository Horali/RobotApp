"""Offline fixture-replay and unit tests for TikTok 'Continue with Google' signup and login."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

import robotapp.cli as cli_mod
from robotapp.config import Settings
from robotapp.errors import NeedsHuman, RobotError
from robotapp.fake import FakePhone, fake_account_guard
from robotapp.journal import Journal
from robotapp.login.common import (
    google_accounts_in_space,
    normalize_auth_method,
    require_google_account_in_space,
    resolve_tiktok_auth_method,
)
from robotapp.login.tiktok import (
    GMS_PACKAGE,
    TIKTOK as TIKTOK_PKG,
    TikTokLogin,
    _find_google_chooser_row,
    _is_google_chooser_screen,
    _is_google_consent_screen,
    _is_google_intro_screen,
)
from robotapp.registry import Registry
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


class GoogleTestPhone(FakePhone):
    """FakePhone with realistic multi-user AccountManager output and foreground tracking."""

    def __init__(
        self,
        *,
        fore: str = TIKTOK_PKG,
        accounts_by_user: dict[int, list[str]] | None = None,
        dumpsys_error: bool = False,
    ) -> None:
        super().__init__(guard=fake_account_guard())
        self.current = 11
        self._fore = fore
        self.accounts_by_user = {k: list(v) for k, v in (accounts_by_user or {}).items()}
        self.dumpsys_error = dumpsys_error
        self.started: list[tuple[str, int]] = []
        self.stopped: list[tuple[str, int]] = []
        self.shell_calls: list[str] = []

    def fore_app(self) -> tuple[str, str]:
        return (self._fore, "MainActivity")

    def start_app(self, package: str, user: int = 0) -> None:
        super().start_app(package, user)
        self.started.append((package, user))
        self._fore = package

    def force_stop(self, package: str, user: int = 0) -> None:
        super().force_stop(package, user)
        self.stopped.append((package, user))

    def shell(self, command: str, timeout: float = 30.0) -> str:
        self.shell_calls.append(command)
        if command.startswith("dumpsys account"):
            if self.dumpsys_error:
                raise RuntimeError("adb transport error")
            lines: list[str] = []
            for uid, accts in sorted(self.accounts_by_user.items()):
                lines.append(f"User UserInfo{{{uid}:Space {uid}:410}} serialNo={uid}:")
                lines.append(f"  Accounts: {len(accts)}")
                for addr in accts:
                    lines.append(f"    Account {{name={addr}, type=com.google}}")
                lines.append("  AccountId, Action_Type, timestamp, UID, TableName, Key")
                lines.append("    1, action_account_remove, 2026-12-01 01:00:00, 1000, accounts, Account {name=deleted@gmail.com, type=com.google}")
            return "\n".join(lines)
        return super().shell(command, timeout=timeout)


class GoogleReplayScreen:
    """State-machine Screen supporting saved XML dumps, dynamic transitions, and birthdate wheels."""

    def __init__(self, initial_state: str, states: dict[str, object], phone: GoogleTestPhone) -> None:
        self.state = initial_state
        self.states = states
        self.phone = phone
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.secrets_typed: list[tuple[int, int]] = []
        self.drags: list[str] = []
        self._focused_text = ""
        self.last_xml = ""
        self._on_tap = None
        self._on_drag = None
        self._on_back = None

    def set_transitions(self, *, on_tap=None, on_drag=None, on_back=None) -> None:
        self._on_tap = on_tap
        self._on_drag = on_drag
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
            return load_xml_fixture(path)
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

    def type_secret(self, secret, index: int = 1) -> None:
        val = secret.reveal()
        self.secrets_typed.append((index, len(val)))
        del val

    def set_text(self, text: str) -> None:
        self.type_text(text)

    def clear_field(self) -> None:
        self._focused_text = ""

    def press_back(self) -> None:
        self.taps.append("back")
        if self._on_back is not None:
            self._on_back(self)

    def hide_keyboard(self) -> None:
        pass

    def swipe_up(self) -> None:
        self.taps.append("swipe_up")

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.drags.append(f"{x1},{y1}->{x2},{y2}")
        if self._on_drag is not None:
            self._on_drag(x1, y1, x2, y2, self)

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


# -- 1. Read-only space pre-check and method resolution -------------------------------------------

def test_google_accounts_in_space_isolates_user_and_ignores_audit_trail() -> None:
    phone = GoogleTestPhone(
        accounts_by_user={
            0: ["owner@gmail.com"],
            1: ["user1@gmail.com"],
            11: ["Other.Clips@gmail.com", "une.clips@gmail.com", "une.clips@gmail.com"],
        }
    )
    assert google_accounts_in_space(phone, 1) == ["user1@gmail.com"]
    assert google_accounts_in_space(phone, 11) == ["other.clips@gmail.com", "une.clips@gmail.com"]
    assert "deleted@gmail.com" not in google_accounts_in_space(phone, 11)


def test_require_google_account_in_space_guards_missing_devloop_and_adb_error() -> None:
    phone_empty = GoogleTestPhone(accounts_by_user={0: ["owner@gmail.com"], 11: []})
    with pytest.raises(NeedsHuman) as caught_empty:
        require_google_account_in_space(phone_empty, 11, "une.clips@gmail.com")
    assert "add the Gmail by hand in Settings > Accounts of user 11" in str(caught_empty.value)
    assert getattr(caught_empty.value, "before_submit", False) is True

    phone_other = GoogleTestPhone(accounts_by_user={11: ["other.clips@gmail.com"]})
    with pytest.raises(NeedsHuman) as caught_other:
        require_google_account_in_space(phone_other, 11, "une.clips@gmail.com")
    assert "other.clips@gmail.com" in str(caught_other.value)
    assert "add the Gmail by hand in Settings > Accounts of user 11" in str(caught_other.value)
    assert getattr(caught_other.value, "before_submit", False) is True

    phone_err = GoogleTestPhone(dumpsys_error=True)
    with pytest.raises(NeedsHuman) as caught_err:
        require_google_account_in_space(phone_err, 11, "une.clips@gmail.com")
    assert "add the Gmail by hand in Settings > Accounts of user 11" in str(caught_err.value)

    phone_ok = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})
    assert require_google_account_in_space(phone_ok, 11, "UNE.CLIPS@gmail.com") == ["une.clips@gmail.com"]

    with pytest.raises(RobotError, match="@devloop.store"):
        require_google_account_in_space(phone_ok, 11, "oak.vale21@devloop.store")

    with pytest.raises(RobotError, match="GTA 6 Clips"):
        require_google_account_in_space(phone_ok, 11, "kokoronapi@gmail.com")


def test_resolve_tiktok_auth_method_and_registry_email_type(tmp_path: Path) -> None:
    assert normalize_auth_method("google") == "google"
    assert normalize_auth_method("google-signin") == "google"
    assert normalize_auth_method("email") == "email"
    assert normalize_auth_method("auto") == "auto"
    with pytest.raises(RobotError):
        normalize_auth_method("sms")

    assert resolve_tiktok_auth_method("google") == "google"
    assert resolve_tiktok_auth_method("email", account_record={"email_type": "google-signin"}) == "email"
    assert resolve_tiktok_auth_method("auto", account_record={"email_type": "google-signin"}) == "google"
    assert resolve_tiktok_auth_method("auto", account_record={"email_type": "gmail"}) == "email"
    assert resolve_tiktok_auth_method(
        "auto",
        chameleon_email_item={"address": "une.clips@gmail.com", "provider": "gmail"},
    ) == "email"
    assert resolve_tiktok_auth_method(
        "auto",
        chameleon_email_item={"address": "une.clips@gmail.com", "email_type": "google-signin"},
    ) == "google"
    assert resolve_tiktok_auth_method(
        "auto",
        chameleon_email_item={
            "address": "une.clips@gmail.com",
            "provider": "gmail",
            "assignments": [{"platform": "tiktok", "brand_profile_id": "p1", "email_type": "google-signin"}],
        },
        profile_id="p1",
    ) == "google"

    reg = Registry(tmp_path / "robot.db")
    try:
        reg.add_brand("une-brand", "Une Brand", {"proxy": "px-1"})
        reg.link_account_email(
            "une-brand",
            platform="tiktok",
            email_account_id="em-1",
            email="une.clips@gmail.com",
            profile_id="prof-tt-1",
            email_type="google-signin",
        )
        rec = reg.find_account_record(platform="tiktok", email="une.clips@gmail.com")
        assert rec is not None
        assert rec["email_type"] == "google-signin"
        assert resolve_tiktok_auth_method("auto", account_record=rec) == "google"
    finally:
        reg.close()


def test_gms_fixture_classifiers_and_exact_email_matching() -> None:
    intro_els = load_xml_fixture(FIXTURES / "tiktok_gms_signin_sheet.xml")
    one_els = load_xml_fixture(FIXTURES / "tiktok_gms_chooser_one_account.xml")
    two_els = load_xml_fixture(FIXTURES / "tiktok_gms_chooser_two_accounts.xml")
    consent_els = load_xml_fixture(FIXTURES / "tiktok_gms_consent.xml")
    welcome_els = load_xml_fixture(FIXTURES / "tiktok_welcome_back.xml")

    assert _is_google_intro_screen(intro_els, GMS_PACKAGE) is True
    assert _is_google_chooser_screen(intro_els, GMS_PACKAGE) is False
    assert _is_google_consent_screen(intro_els, GMS_PACKAGE) is False

    assert _is_google_chooser_screen(one_els, GMS_PACKAGE) is True
    assert _is_google_chooser_screen(two_els, GMS_PACKAGE) is True
    assert _is_google_chooser_screen(welcome_els, TIKTOK_PKG) is False

    assert _is_google_consent_screen(consent_els, GMS_PACKAGE) is True
    assert _is_google_chooser_screen(consent_els, GMS_PACKAGE) is False

    # Substring prefix must never match another email (e.g. clips@gmail.com must not match une.clips@gmail.com)
    row_bad, visible = _find_google_chooser_row(one_els, "clips@gmail.com")
    assert row_bad is None
    assert visible == ["une.clips@gmail.com"]

    row_good, visible2 = _find_google_chooser_row(two_els, "une.clips@gmail.com")
    assert row_good is not None
    assert row_good.text == "une.clips@gmail.com"
    assert visible2 == ["other.clips@gmail.com", "une.clips@gmail.com"]


# -- 2. Chooser with 1 account (dry-run + live signup) --------------------------------------------

def test_tiktok_google_signup_one_account_dry_run_and_live(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})
    year_state = {"year": 2026}

    def birthday_screen(_scr: GoogleReplayScreen) -> list[Element]:
        return [
            el("When’s your birthday?", bounds=(72, 260, 1008, 360)),
            el(f"May 14, {year_state['year']}", bounds=(72, 420, 1008, 520)),
            el("", desc="Month picker", bounds=(120, 1400, 360, 2000)),
            el("", desc="Year picker", bounds=(720, 1400, 960, 2000)),
            el("Next", clickable=True, bounds=(72, 1100, 1008, 1220)),
        ]

    states = {
        "signup_choice": "tiktok_signup_choice.xml",
        "chooser_one": "tiktok_gms_chooser_one_account.xml",
        "birthday": birthday_screen,
        "nickname": [
            el("Create nickname", bounds=(72, 260, 1008, 340)),
            el("Add your nickname", clickable=True, bounds=(72, 520, 1008, 640)),
            el("Confirm", clickable=True, bounds=(72, 1100, 1008, 1220)),
        ],
        "profile": [
            el("@une_vtuber", bounds=(120, 500, 600, 580)),
            el("Edit profile", clickable=True, bounds=(120, 680, 520, 780)),
            el("Followers", bounds=(120, 820, 380, 900)),
        ],
    }

    # A. Dry-run: stops at GMS chooser BEFORE tapping the account row (never creates an account)
    screen_dry = GoogleReplayScreen("signup_choice", states, phone)

    def on_tap_dry(label: str, _elem: Element, scr: GoogleReplayScreen) -> None:
        if scr.state == "signup_choice" and "google" in label.lower():
            scr.state = "chooser_one"
            phone._fore = GMS_PACKAGE
        elif scr.state == "chooser_one" and label == "une.clips@gmail.com":
            raise AssertionError("dry-run must stop before tapping the Google account row")

    screen_dry.set_transitions(on_tap=on_tap_dry)
    tt_dry = TikTokLogin(phone, screen_dry, chameleon=None, user=11, incidents_dir=tmp_path)
    dry_res = tt_dry.signup_account("une.clips@gmail.com", None, dry_run=True, method="google")
    assert dry_res.ok is True
    assert dry_res.dry_run is True
    assert dry_res.logged_in is False
    assert dry_res.stopped_on == "tiktok_google_chooser:select_account"
    assert "une.clips@gmail.com" not in screen_dry.taps
    assert screen_dry.secrets_typed == []
    assert (TIKTOK_PKG, 11) in phone.stopped

    # B. Live signup with 1-account chooser -> birthday -> nickname -> profile
    screen_live = GoogleReplayScreen("signup_choice", states, phone)
    phone._fore = TIKTOK_PKG

    def on_tap_live(label: str, _elem: Element, scr: GoogleReplayScreen) -> None:
        if scr.state == "signup_choice" and "google" in label.lower():
            scr.state = "chooser_one"
            phone._fore = GMS_PACKAGE
        elif scr.state == "chooser_one" and label == "une.clips@gmail.com":
            scr.state = "birthday"
            phone._fore = TIKTOK_PKG
        elif scr.state == "birthday" and label == "Next":
            assert year_state["year"] <= 2004
            scr.state = "nickname"
        elif scr.state == "nickname" and label == "Confirm":
            scr.state = "profile"

    def on_drag_live(x1: int, _y1: int, _x2: int, _y2: int, _scr: GoogleReplayScreen) -> None:
        if 720 <= x1 <= 960:
            year_state["year"] -= 1

    screen_live.set_transitions(on_tap=on_tap_live, on_drag=on_drag_live)
    tt_live = TikTokLogin(phone, screen_live, chameleon=None, user=11, incidents_dir=tmp_path)
    live_res = tt_live.signup_account(
        "une.clips@gmail.com",
        None,
        dry_run=False,
        display_name="Une Clips",
        method="google",
    )
    assert live_res.ok is True
    assert live_res.logged_in is True
    assert live_res.handle == "@une_vtuber"
    assert live_res.stopped_on == "tiktok_profile"
    assert "une.clips@gmail.com" in screen_live.taps
    assert "Une Clips" in screen_live.typed
    assert screen_live.secrets_typed == []


# -- 3. Chooser with 2 accounts + GMS intro + consent screen --------------------------------------

def test_tiktok_google_signup_two_accounts_intro_and_consent(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["other.clips@gmail.com", "une.clips@gmail.com"]})
    states = {
        "login_choice": "tiktok_login_choice.xml",
        "signup_choice": "tiktok_signup_choice.xml",
        "intro": "tiktok_gms_signin_sheet.xml",
        "chooser_two": "tiktok_gms_chooser_two_accounts.xml",
        "consent": "tiktok_gms_consent.xml",
        "nickname": [
            el("Create username", bounds=(72, 260, 1008, 340)),
            el("Username", clickable=True, bounds=(72, 520, 1008, 640)),
            el("Sign up", clickable=True, bounds=(72, 1100, 1008, 1220)),
        ],
        "profile": [
            el("@une_two_acct", bounds=(120, 500, 600, 580)),
            el("Edit profile", clickable=True, bounds=(120, 680, 520, 780)),
        ],
    }
    screen = GoogleReplayScreen("login_choice", states, phone)

    def on_tap(label: str, _elem: Element, scr: GoogleReplayScreen) -> None:
        if scr.state == "login_choice" and label == "Sign up":
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and "google" in label.lower():
            scr.state = "intro"
            phone._fore = GMS_PACKAGE
        elif scr.state == "intro" and label == "Continue":
            scr.state = "chooser_two"
            phone._fore = GMS_PACKAGE
        elif scr.state == "chooser_two":
            assert label != "other.clips@gmail.com", "must never tap the other Google account"
            assert "add another" not in label.lower(), "must never tap Add another account"
            if label == "une.clips@gmail.com":
                scr.state = "consent"
                phone._fore = GMS_PACKAGE
        elif scr.state == "consent" and label == "Continue":
            scr.state = "nickname"
            phone._fore = TIKTOK_PKG
        elif scr.state == "nickname" and label == "Sign up":
            scr.state = "profile"

    screen.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, screen, chameleon=None, user=11, incidents_dir=tmp_path)
    res = tt.signup_account("une.clips@gmail.com", None, username="une_two_acct", method="google")
    assert res.ok is True
    assert res.logged_in is True
    assert res.handle == "@une_two_acct"
    assert res.stopped_on == "tiktok_profile"
    assert "other.clips@gmail.com" not in screen.taps
    assert "une.clips@gmail.com" in screen.taps
    assert screen.taps.count("Continue") == 2  # intro + consent
    assert "une_two_acct" in screen.typed
    assert screen.secrets_typed == []


def test_tiktok_google_dry_run_stops_on_intro_and_consent_sheets(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})

    # Dry-run stop on GMS intro ("How it works")
    states_intro = {
        "signup_choice": "tiktok_signup_choice.xml",
        "intro": "tiktok_gms_signin_sheet.xml",
    }
    scr_intro = GoogleReplayScreen("signup_choice", states_intro, phone)
    scr_intro.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "intro"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "signup_choice" and "google" in lbl.lower()
        else None
    )
    res_intro = TikTokLogin(phone, scr_intro, None, user=11, incidents_dir=tmp_path).signup_account(
        "une.clips@gmail.com", None, dry_run=True, method="google"
    )
    assert res_intro.ok is True
    assert res_intro.dry_run is True
    assert res_intro.stopped_on == "tiktok_google_intro:Continue"
    assert "Continue" not in scr_intro.taps

    # Dry-run stop on GMS consent screen
    phone._fore = TIKTOK_PKG
    states_consent = {
        "login_choice": "tiktok_login_choice.xml",
        "consent": "tiktok_gms_consent.xml",
    }
    scr_consent = GoogleReplayScreen("login_choice", states_consent, phone)
    scr_consent.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "consent"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "login_choice" and "google" in lbl.lower()
        else None
    )
    res_consent = TikTokLogin(phone, scr_consent, None, user=11, incidents_dir=tmp_path).login_account(
        "une.clips@gmail.com", None, dry_run=True, method="google"
    )
    assert res_consent.ok is True
    assert res_consent.dry_run is True
    assert res_consent.stopped_on == "tiktok_google_consent:Continue"
    assert "Continue" not in scr_consent.taps


# -- 4. Wrong account guard (chooser + consent + ambiguous single-button card) --------------------

def test_tiktok_google_wrong_account_guard_on_chooser_and_consent(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    # A. AccountManager says expected email exists, but GMS chooser only displays another email -> REFUSE
    phone = GoogleTestPhone(accounts_by_user={11: ["expected.une@gmail.com", "une.clips@gmail.com"]})
    states = {
        "signup_choice": "tiktok_signup_choice.xml",
        "chooser_wrong": "tiktok_gms_chooser_one_account.xml",  # only lists une.clips@gmail.com
    }
    screen = GoogleReplayScreen("signup_choice", states, phone)
    screen.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "chooser_wrong"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "signup_choice" and "google" in lbl.lower()
        else None
    )
    tt = TikTokLogin(phone, screen, None, user=11, incidents_dir=tmp_path)
    with pytest.raises(NeedsHuman) as caught:
        tt.signup_account("expected.une@gmail.com", None, method="google")
    assert "refusing to pick another account" in str(caught.value).lower()
    assert getattr(caught.value, "before_submit", False) is True
    assert "une.clips@gmail.com" not in screen.taps
    assert list(tmp_path.rglob("hierarchy.xml"))  # sanitized dump saved

    # A2. 2-account chooser where NEITHER row matches expected email -> NEVER tap first account, stop and report
    phone._fore = TIKTOK_PKG
    states_two_wrong = {
        "login_choice": "tiktok_login_choice.xml",
        "chooser_two_wrong": "tiktok_gms_chooser_two_accounts.xml",  # other.clips + une.clips
    }
    scr_tw = GoogleReplayScreen("login_choice", states_two_wrong, phone)
    scr_tw.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "chooser_two_wrong"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "login_choice" and "google" in lbl.lower()
        else None
    )
    with pytest.raises(NeedsHuman) as caught_tw:
        TikTokLogin(phone, scr_tw, None, user=11, incidents_dir=tmp_path).login_account(
            "expected.une@gmail.com", None, method="google"
        )
    assert "refusing to pick another account" in str(caught_tw.value).lower()
    assert "other.clips@gmail.com" in str(caught_tw.value).lower()
    assert "une.clips@gmail.com" in str(caught_tw.value).lower()
    assert "other.clips@gmail.com" not in scr_tw.taps
    assert "une.clips@gmail.com" not in scr_tw.taps
    assert "Add another account" not in scr_tw.taps

    # B. Consent screen displays wrong email -> REFUSE
    phone._fore = TIKTOK_PKG
    states_consent_wrong = {
        "login_choice": "tiktok_login_choice.xml",
        "consent_wrong": "tiktok_gms_consent.xml",  # lists une.clips@gmail.com
    }
    scr_cw = GoogleReplayScreen("login_choice", states_consent_wrong, phone)
    scr_cw.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "consent_wrong"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "login_choice" and "google" in lbl.lower()
        else None
    )
    with pytest.raises(NeedsHuman) as caught_cw:
        TikTokLogin(phone, scr_cw, None, user=11, incidents_dir=tmp_path).login_account(
            "expected.une@gmail.com", None, method="google"
        )
    assert "wrong account" in str(caught_cw.value).lower()
    assert "Continue" not in scr_cw.taps

    # C. "Continue as Creator" card with NO email shown while 2 accounts exist in user space -> REFUSE
    phone._fore = TIKTOK_PKG
    states_ambig = {
        "login_choice": "tiktok_login_choice.xml",
        "ambig": [
            el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
            el("Continue as Creator", rid="com.google.android.gms:id/continue_button", clickable=True),
        ],
    }
    scr_amb = GoogleReplayScreen("login_choice", states_ambig, phone)
    scr_amb.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "ambig"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "login_choice" and "google" in lbl.lower()
        else None
    )
    with pytest.raises(NeedsHuman) as caught_amb:
        TikTokLogin(phone, scr_amb, None, user=11, incidents_dir=tmp_path).login_account(
            "expected.une@gmail.com", None, method="google"
        )
    assert "refusing to guess" in str(caught_amb.value).lower()
    assert "Continue as Creator" not in scr_amb.taps


# -- 5. Existing account (login instead of signup) + login flow + no-account login guard ----------

def test_tiktok_google_signup_existing_account_logs_in_instead(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})

    # Case A: TikTok OAuth skips birthday/nickname and lands straight on feed/profile
    states_direct = {
        "signup_choice": "tiktok_signup_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "consent": "tiktok_gms_consent.xml",
        "feed": [
            el("For You", bounds=(400, 120, 680, 180)),
            el("Profile", clickable=True, bounds=(860, 2240, 1040, 2360)),
        ],
        "profile": [
            el("@une_existing", bounds=(120, 500, 600, 580)),
            el("Edit profile", clickable=True, bounds=(120, 680, 520, 780)),
        ],
    }
    scr = GoogleReplayScreen("signup_choice", states_direct, phone)

    def on_tap(label: str, _elem: Element, s: GoogleReplayScreen) -> None:
        if s.state == "signup_choice" and "google" in label.lower():
            s.state = "chooser"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser" and label == "une.clips@gmail.com":
            s.state = "consent"
            phone._fore = GMS_PACKAGE
        elif s.state == "consent" and label == "Continue":
            s.state = "feed"
            phone._fore = TIKTOK_PKG
        elif s.state == "feed" and label == "Profile":
            s.state = "profile"

    scr.set_transitions(on_tap=on_tap)
    events: list[dict] = []
    res = TikTokLogin(phone, scr, None, emit=events.append, user=11, incidents_dir=tmp_path).signup_account(
        "une.clips@gmail.com", None, method="google"
    )
    assert res.ok is True
    assert res.logged_in is True
    assert res.handle == "@une_existing"
    assert res.stopped_on == "tiktok_google_existing_account"
    assert "existing" in (res.reason or "").lower()
    assert any(ev.get("name") == "google_existing_account" for ev in events)

    # Case B: Explicit "You already have a TikTok account" dialog with "Log in"
    phone._fore = TIKTOK_PKG
    states_dialog = {
        "signup_choice": "tiktok_signup_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "already_dialog": [
            el("You already have a TikTok account linked to this Google account", bounds=(72, 600, 1008, 760)),
            el("Log in", clickable=True, bounds=(180, 900, 900, 1020)),
        ],
        "profile": [
            el("@une_existing", bounds=(120, 500, 600, 580)),
            el("Edit profile", clickable=True, bounds=(120, 680, 520, 780)),
        ],
    }
    scr_dlg = GoogleReplayScreen("signup_choice", states_dialog, phone)

    def on_tap_dlg(label: str, _elem: Element, s: GoogleReplayScreen) -> None:
        if s.state == "signup_choice" and "google" in label.lower():
            s.state = "chooser"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser" and label == "une.clips@gmail.com":
            s.state = "already_dialog"
            phone._fore = TIKTOK_PKG
        elif s.state == "already_dialog" and label == "Log in":
            s.state = "profile"

    scr_dlg.set_transitions(on_tap=on_tap_dlg)
    res_dlg = TikTokLogin(phone, scr_dlg, None, user=11, incidents_dir=tmp_path).signup_account(
        "une.clips@gmail.com", None, method="google"
    )
    assert res_dlg.ok is True
    assert res_dlg.logged_in is True
    assert res_dlg.handle == "@une_existing"
    assert res_dlg.stopped_on == "tiktok_google_existing_account"


def test_tiktok_google_login_from_welcome_back_and_blocks_accidental_signup(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["other.clips@gmail.com", "une.clips@gmail.com"]})

    # Happy login from Welcome back -> Add another account -> Login choice -> Continue with Google -> 2-account chooser -> Profile
    states = {
        "welcome": "tiktok_welcome_back.xml",
        "login_choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_two_accounts.xml",
        "profile": [
            el("@une_live", bounds=(120, 500, 600, 580)),
            el("Edit profile", clickable=True, bounds=(120, 680, 520, 780)),
        ],
    }
    scr = GoogleReplayScreen("welcome", states, phone)

    def on_tap(label: str, _elem: Element, s: GoogleReplayScreen) -> None:
        if s.state == "welcome" and label == "Add another account":
            s.state = "login_choice"
        elif s.state == "login_choice" and "google" in label.lower():
            s.state = "chooser"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser" and label == "une.clips@gmail.com":
            s.state = "profile"
            phone._fore = TIKTOK_PKG

    scr.set_transitions(on_tap=on_tap)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "une.clips@gmail.com", None, method="google"
    )
    assert res.ok is True
    assert res.logged_in is True
    assert res.handle == "@une_live"
    assert res.stopped_on == "tiktok_profile"
    assert scr.secrets_typed == []

    # Guard: login must NOT silently create an account if TikTok opens signup birthday screen
    phone._fore = TIKTOK_PKG
    states_no_acct = {
        "login_choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_two_accounts.xml",
        "birthday": [el("When's your birthday?"), el("Continue", clickable=True)],
    }
    scr_na = GoogleReplayScreen("login_choice", states_no_acct, phone)
    scr_na.set_transitions(
        on_tap=lambda lbl, _e, s: (
            (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
            if s.state == "login_choice" and "google" in lbl.lower()
            else (setattr(s, "state", "birthday"), setattr(phone, "_fore", TIKTOK_PKG))
            if s.state == "chooser" and lbl == "une.clips@gmail.com"
            else None
        )
    )
    with pytest.raises(NeedsHuman, match="run signup instead"):
        TikTokLogin(phone, scr_na, None, user=11, incidents_dir=tmp_path).login_account(
            "une.clips@gmail.com", None, method="google"
        )


# -- 6. Stop & log on CAPTCHA, SMS, "verify it's you", and unknown screens ------------------------

@pytest.mark.parametrize(
    ("screen_name", "elements", "expected_snippet"),
    [
        ("captcha", [el("Slide to verify"), el("Drag the slider to fit the puzzle")], "captcha"),
        ("sms", [el("Enter your phone number"), el("Send code via SMS")], "sms"),
        ("verify_you", [el("Verify it\u2019s you"), el("Enter your password")], "verify it's you"),
        ("unknown", [el("Unexpected security notice"), el("Mystery screen 99")], "unrecognized screen"),
    ],
)
def test_tiktok_google_stops_and_logs_on_blocked_or_unknown_screens(
    monkeypatch,
    tmp_path: Path,
    screen_name: str,
    elements: list[Element],
    expected_snippet: str,
) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})
    states = {
        "signup_choice": "tiktok_signup_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "wall": elements,
    }
    scr = GoogleReplayScreen("signup_choice", states, phone)

    def on_tap(label: str, _elem: Element, s: GoogleReplayScreen) -> None:
        if s.state == "signup_choice" and "google" in label.lower():
            s.state = "chooser"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser" and label == "une.clips@gmail.com":
            s.state = "wall"
            phone._fore = TIKTOK_PKG

    scr.set_transitions(on_tap=on_tap)
    inc_dir = tmp_path / screen_name
    tt = TikTokLogin(phone, scr, None, user=11, incidents_dir=inc_dir)
    with pytest.raises(NeedsHuman) as caught:
        tt.signup_account("une.clips@gmail.com", None, method="google")
    assert expected_snippet in str(caught.value).lower()
    assert scr.secrets_typed == []
    dumps = list(inc_dir.rglob("hierarchy.xml"))
    assert dumps, f"expected sanitized incident dump for {screen_name}"


# -- 7. CLI wiring: passwordless Google path, auto-detect from Registry, IG & devloop guards ------

def test_cmd_account_tiktok_google_passwordless_precheck_and_guards(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.delenv("ROBOT_TEST_PASSWORD", raising=False)
    monkeypatch.delenv("CHAMELEON_TOKEN", raising=False)
    settings = Settings(data_dir=tmp_path / "data", chameleon_token="")
    settings.ensure_dirs()
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    monkeypatch.setattr(cli_mod, "_ensure_vpn_up", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod, "_wake_screen", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod, "_cleanup_space", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod.timezone, "to_us", lambda *a, **k: None)

    # A. Instagram explicitly rejects --method google
    ig_args = argparse.Namespace(
        account_action="signup",
        app="instagram",
        user=11,
        email="une.clips@gmail.com",
        profile_id="",
        method="google",
        dry_run=True,
        fake=True,
    )
    assert cli_mod.cmd_account(ig_args, settings) == cli_mod.EXIT_ERROR
    assert any("instagram does not support google" in str(e.get("reason", "")).lower() for e in events)

    # B. TikTok --method google rejects @devloop.store
    events.clear()
    dl_args = argparse.Namespace(
        account_action="signup",
        app="tiktok",
        user=11,
        email="amber.ridge21@devloop.store",
        profile_id="",
        method="google",
        dry_run=True,
        fake=True,
    )
    assert cli_mod.cmd_account(dl_args, settings) == cli_mod.EXIT_ERROR
    assert any("@devloop.store" in str(e.get("reason", "")).lower() for e in events)

    # C. Missing Google account in User 11 stops BEFORE enter_space with clear hand-setup message
    events.clear()
    phone_missing = GoogleTestPhone(accounts_by_user={11: []})
    entered: list[int] = []
    monkeypatch.setattr(cli_mod, "build", lambda a, s, mode="post": (phone_missing, None))
    monkeypatch.setattr(cli_mod, "enter_space", lambda p, u: entered.append(u))
    miss_args = argparse.Namespace(
        account_action="signup",
        app="tiktok",
        user=11,
        email="une.clips@gmail.com",
        profile_id="",
        method="google",
        dry_run=True,
        fake=True,
    )
    assert cli_mod.cmd_account(miss_args, settings) == cli_mod.EXIT_NEEDS
    assert entered == []  # read-only pre-check happened before switching spaces
    assert any("add the gmail by hand in settings > accounts of user 11" in str(e.get("why", "")).lower() for e in events)

    # D. Auto-detection from Registry email_type="google-signin" runs passwordless dry-run cleanly
    reg = Registry(settings.db_path)
    try:
        reg.add_brand("une-brand", "Une Brand", {"proxy": "px-1"})
        reg.link_account_email(
            "une-brand",
            platform="tiktok",
            email_account_id="em-une",
            email="une.clips@gmail.com",
            profile_id="prof-une-tt",
            email_type="google-signin",
        )
    finally:
        reg.close()

    events.clear()
    phone_ok = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})
    states = {
        "signup_choice": "tiktok_signup_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
    }
    scr = GoogleReplayScreen("signup_choice", states, phone_ok)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "chooser"), setattr(phone_ok, "_fore", GMS_PACKAGE))
        if s.state == "signup_choice" and "google" in lbl.lower()
        else None
    )
    monkeypatch.setattr(cli_mod, "build", lambda a, s, mode="post": (phone_ok, None))
    monkeypatch.setattr(cli_mod, "screen_for", lambda p, s: scr)
    monkeypatch.setattr(cli_mod, "enter_space", lambda p, u: entered.append(u))

    auto_args = argparse.Namespace(
        account_action="signup",
        app="tiktok",
        user=11,
        email="une.clips@gmail.com",
        profile_id="",
        method="auto",
        username="",
        display_name="",
        birth_year=2001,
        birth_month=5,
        birth_day=14,
        use_fallback_phone=False,
        package="",
        code="",
        code_file="",
        capture_fixtures=False,
        dry_run=True,
        job="job-tt-google-auto",
        fake=True,
    )
    assert cli_mod.cmd_account(auto_args, settings) == cli_mod.EXIT_OK
    acct_ev = next(e for e in events if e.get("t") == "account")
    assert acct_ev["ok"] is True
    assert acct_ev["dry_run"] is True
    assert acct_ev["stopped_on"] == "tiktok_google_chooser:select_account"
    assert scr.secrets_typed == []
    # Also ensure Journal recorded state='done' and method='google'
    j = Journal(settings.db_path)
    row = j.job("job-tt-google-auto")
    assert row is not None
    assert row["state"] == "done"
    assert '"method": "google"' in str(row.get("payload") or "")


def test_cmd_account_live_google_skips_ensure_gmail_and_cmd_login_supports_method_google(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.delenv("ROBOT_TEST_PASSWORD", raising=False)
    monkeypatch.delenv("CHAMELEON_TOKEN", raising=False)
    settings = Settings(data_dir=tmp_path / "data", chameleon_token="")
    settings.ensure_dirs()
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    monkeypatch.setattr(cli_mod, "_ensure_vpn_up", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod, "_wake_screen", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod, "_cleanup_space", lambda *a, **k: None)
    monkeypatch.setattr(cli_mod.timezone, "to_us", lambda *a, **k: None)

    # Ensure live TikTok Google login NEVER calls GoogleLogin.add_account (even with ensure_gmail=True)
    import robotapp.login.google as google_mod

    monkeypatch.setattr(
        google_mod.GoogleLogin,
        "add_account",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("GoogleLogin.add_account must never run for TikTok Google sign-in")),
    )
    phone = GoogleTestPhone(accounts_by_user={11: ["une.clips@gmail.com"]})
    states = {
        "login_choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "profile": [
            el("@une_live_cli", bounds=(120, 500, 600, 580)),
            el("Edit profile", clickable=True, bounds=(120, 680, 520, 780)),
        ],
    }
    scr = GoogleReplayScreen("login_choice", states, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (
            (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
            if s.state == "login_choice" and "google" in lbl.lower()
            else (setattr(s, "state", "profile"), setattr(phone, "_fore", TIKTOK_PKG))
            if s.state == "chooser" and lbl == "une.clips@gmail.com"
            else None
        )
    )
    monkeypatch.setattr(cli_mod, "build", lambda a, s, mode="post": (phone, None))
    monkeypatch.setattr(cli_mod, "screen_for", lambda p, s: scr)
    monkeypatch.setattr(cli_mod, "enter_space", lambda p, u: None)

    live_args = argparse.Namespace(
        account_action="login",
        app="tiktok",
        user=11,
        email="une.clips@gmail.com",
        profile_id="",
        method="google",
        expected_handle="",
        switch=False,
        ensure_gmail=True,
        package="",
        code="",
        code_file="",
        dry_run=False,
        job="job-tt-google-live",
        fake=True,
    )
    assert cli_mod.cmd_account(live_args, settings) == cli_mod.EXIT_OK
    acct_ev = next(e for e in events if e.get("t") == "account")
    assert acct_ev["logged_in"] is True
    assert acct_ev["handle"] == "@une_live_cli"
    assert scr.secrets_typed == []

    # Legacy `robot login tiktok --method google`: rejects missing Gmail before entering space
    events.clear()
    entered_login: list[int] = []
    phone_missing = GoogleTestPhone(accounts_by_user={11: []})

    class FakeChameleon:
        def __init__(self, *_a, **_k) -> None:
            pass

        def login_identity(self, profile_id: str, platform: str):
            return ("une.clips@gmail.com", "em-1")

    monkeypatch.setattr(cli_mod, "Chameleon", FakeChameleon)
    monkeypatch.setattr(cli_mod, "build", lambda a, s, mode="post": (phone_missing, None))
    monkeypatch.setattr(cli_mod, "screen_for", lambda p, s: scr)
    monkeypatch.setattr(cli_mod, "enter_space", lambda p, u: entered_login.append(u))

    lo_args = argparse.Namespace(
        platform="tiktok",
        user=11,
        profile_id="prof-une",
        email="une.clips@gmail.com",
        package="",
        method="google",
        code="",
        code_file="",
        job="job-legacy-google-miss",
        keep_space=False,
        force=False,
        fake=True,
    )
    assert cli_mod.cmd_login(lo_args, settings) == cli_mod.EXIT_NEEDS
    assert entered_login == []
    assert any("add the gmail by hand in settings > accounts of user 11" in str(e.get("why", "")).lower() for e in events)


def test_cli_parser_accepts_method_google_on_account_and_login_commands() -> None:
    p = cli_mod.parser()
    a1 = p.parse_args(["account", "signup", "--app", "tiktok", "--user", "11", "--email", "u@gmail.com", "--method", "google", "--dry-run"])
    assert a1.method == "google"
    a2 = p.parse_args(["account", "login", "--app", "tiktok", "--user", "11", "--email", "u@gmail.com", "--method", "google-signin"])
    assert a2.method == "google-signin"
    a3 = p.parse_args(["account", "switch", "--app", "all", "--user", "11", "--email", "u@gmail.com", "--method", "google"])
    assert a3.method == "google"
    a4 = p.parse_args(["login", "tiktok", "--user", "11", "--profile-id", "p1", "--email", "u@gmail.com", "--method", "google"])
    assert a4.method == "google"


def test_status_bar_notification_never_matches_tiktok_home_and_launcher_restarts(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """2026-12-16 live User 11 regression: CapCut 'A stunning template for you' in SystemUI must not match HOME."""
    from robotapp.login.tiktok import HOME
    from robotapp.ui import parse_hierarchy_xml

    monkeypatch.setattr("time.sleep", lambda s: None)
    launcher_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node text="Play Store" resource-id="" package="com.transsion.XOSLauncher" content-desc="Play Store" enabled="true" clickable="true" bounds="[786,1074][1032,1368]" />
      <node text="" resource-id="" package="com.android.systemui" content-desc="CapCut notification: A stunning template for you" enabled="true" clickable="false" bounds="[396,30][444,78]" />
    </hierarchy>"""
    launcher_els = parse_hierarchy_xml(launcher_xml)
    assert HOME.matches(launcher_els) is False

    # Self-healing launch: starts on XOSLauncher with CapCut notification, relaunches TikTok, reaches chooser dry-run
    phone = GoogleTestPhone(fore="com.transsion.XOSLauncher", accounts_by_user={11: ["une.clips@gmail.com"]})
    polls = {"launcher_left": 5}

    def dynamic_screen(scr: GoogleReplayScreen) -> list[Element]:
        if polls["launcher_left"] > 0:
            polls["launcher_left"] -= 1
            phone._fore = "com.transsion.XOSLauncher"
            return launcher_els
        phone._fore = TIKTOK_PKG
        return load_xml_fixture(FIXTURES / "tiktok_signup_choice.xml")

    states = {
        "launch": dynamic_screen,
        "chooser": "tiktok_gms_chooser_one_account.xml",
    }
    scr = GoogleReplayScreen("launch", states, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "launch" and "google" in lbl.lower()
        else None
    )
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).signup_account(
        "une.clips@gmail.com", None, dry_run=True, method="google"
    )
    assert res.ok is True
    assert res.dry_run is True
    assert res.stopped_on == "tiktok_google_chooser:select_account"
    assert len(phone.started) >= 2  # initial launch + launcher self-heal relaunch


def test_for_you_following_tab_is_not_profile_and_waits_for_real_profile(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """2026-12-16 live User 11 regression: 'Following' on For You feed must not end the Profile wait early."""
    from robotapp.login.tiktok import _is_profile_screen

    monkeypatch.setattr("time.sleep", lambda s: None)
    feed_els = [
        el("For You", bounds=(500, 120, 680, 180)),
        el("Following", bounds=(300, 120, 480, 180)),
        el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
        el("Profile", bounds=(864, 2284, 1080, 2323), clickable=False),
    ]
    assert _is_profile_screen(feed_els) is False

    profile_els = [
        el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        el("@vtubersclips70", bounds=(120, 500, 600, 580)),
        el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        el("Following", bounds=(120, 820, 320, 880)),
        el("Followers", bounds=(380, 820, 580, 880)),
    ]
    assert _is_profile_screen(profile_els) is True

    # Simulate slow transition: 2 feed polls after tapping Profile, then real Profile appears -> detected as logged in!
    phone = GoogleTestPhone(accounts_by_user={11: ["horalixscripts12@gmail.com"]})
    state = {"tapped": False, "lag": 2}

    def dynamic(_scr: GoogleReplayScreen) -> list[Element]:
        if state["tapped"]:
            if state["lag"] > 0:
                state["lag"] -= 1
                return feed_els
            return profile_els
        return feed_els

    scr = GoogleReplayScreen("s", {"s": dynamic}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, _s: state.__setitem__("tapped", True) if lbl == "Profile" else None
    )
    tt = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path)
    with pytest.raises(RobotError, match="already has a logged-in account"):
        tt.signup_account("horalixscripts12@gmail.com", None, dry_run=True, method="google")

    # Resource-ID '@2131829834' must never be mistaken for a real TikTok @handle; stuck For You reports clear timeout
    from robotapp.login.tiktok import _extract_tiktok_handle

    assert _extract_tiktok_handle([el("@2131829834")]) is None
    assert _extract_tiktok_handle([el("@2131829834"), el("@vtubersclips70")]) == "@vtubersclips70"

    stuck_scr = GoogleReplayScreen("feed", {"feed": feed_els}, phone)
    with pytest.raises(NeedsHuman, match="stayed on For You feed"):
        TikTokLogin(phone, stuck_scr, None, user=11, incidents_dir=tmp_path).signup_account(
            "horalixscripts12@gmail.com", None, dry_run=True, method="google"
        )


def test_google_login_handles_welcome_back_after_profile_tap_and_read_handle_lag(
    monkeypatch,
    tmp_path: Path,
) -> None:
    """Guest For You -> Profile -> Welcome back must tap Add another account, and _read_handle waits past For You lag."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = GoogleTestPhone(accounts_by_user={11: ["other.clips@gmail.com", "une.clips@gmail.com"]})
    feed_els = [
        el("For You", bounds=(500, 120, 680, 180)),
        el("Following", bounds=(300, 120, 480, 180)),
        el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    profile_els = [
        el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        el("@une_restored", bounds=(120, 500, 600, 580)),
        el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        el("Followers", bounds=(380, 820, 580, 880)),
    ]
    lag = {"post_login_feed": 2}

    def post_login_screen(_scr: GoogleReplayScreen) -> list[Element]:
        if lag["post_login_feed"] > 0:
            lag["post_login_feed"] -= 1
            return feed_els
        return profile_els

    states = {
        "guest_feed": feed_els,
        "welcome_back": "tiktok_welcome_back.xml",
        "login_choice": "tiktok_login_choice.xml",
        "chooser_two": "tiktok_gms_chooser_two_accounts.xml",
        "logged_in_feed": feed_els,
        "post_profile": post_login_screen,
    }
    scr = GoogleReplayScreen("guest_feed", states, phone)

    def on_tap(label: str, _e: Element, s: GoogleReplayScreen) -> None:
        if s.state == "guest_feed" and label == "Profile":
            s.state = "welcome_back"
        elif s.state == "welcome_back":
            assert label == "Add another account", f"must tap Add another account on Welcome back, got {label!r}"
            s.state = "login_choice"
        elif s.state == "login_choice" and "google" in label.lower():
            s.state = "chooser_two"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser_two":
            assert label == "une.clips@gmail.com"
            s.state = "logged_in_feed"
            phone._fore = TIKTOK_PKG
        elif s.state == "logged_in_feed" and label == "Profile":
            s.state = "post_profile"

    scr.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path)
    res = tt.login_account("une.clips@gmail.com", None, dry_run=False, method="google")
    assert res.ok is True
    assert res.logged_in is True
    assert res.handle == "@une_restored"
    assert res.stopped_on == "tiktok_profile"
    assert "Add another account" in scr.taps
    assert "Log in" not in scr.taps
    assert "une.clips@gmail.com" in scr.taps


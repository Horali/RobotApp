"""Adversarial red-team regression suite for feat/tiktok-google-signin (RT-024, RT-025, RT-032, RT-033).

All tests are strictly offline (no adb, no phone, no live network, no secrets).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, fake_account_guard
from robotapp.log import Secret
from robotapp.login import tiktok as tiktok_login_mod
from robotapp.login.common import sync_gmail_inbox
from robotapp.login.tiktok import (
    GMS_PACKAGE,
    TIKTOK as TIKTOK_PKG,
    TikTokLogin,
    _is_google_chooser_screen,
    _is_google_consent_screen,
    _is_google_intro_screen,
)
from robotapp.ui import Element, load_xml_fixture

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "accounts"


def _el(
    text: str = "",
    *,
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (48, 400, 980, 520),
    enabled: bool = True,
    clickable: bool = False,
    selected: bool = False,
) -> Element:
    return Element(
        text=text,
        desc=desc,
        resource_id=rid,
        bounds=bounds,
        enabled=enabled,
        clickable=clickable,
        selected=selected,
    )


class _Phone(FakePhone):
    def __init__(self, *, fore: str = TIKTOK_PKG, accounts: list[str] | None = None) -> None:
        super().__init__(guard=fake_account_guard())
        self.current = 11
        self._fore = fore
        self.accounts = list(accounts if accounts is not None else ["une.clips@gmail.com"])
        self.stopped: list[tuple[str, int]] = []

    def fore_app(self) -> tuple[str, str]:
        return (self._fore, "MainActivity")

    def start_app(self, package: str, user: int = 0) -> None:
        super().start_app(package, user)
        self._fore = package

    def force_stop(self, package: str, user: int = 0) -> None:
        super().force_stop(package, user)
        self.stopped.append((package, user))

    def shell(self, command: str, timeout: float = 30.0) -> str:
        if command.startswith("dumpsys account"):
            lines = [
                "User UserInfo{11:Space 11:410} serialNo=11:",
                f"  Accounts: {len(self.accounts)}",
                *(f"    Account {{name={a}, type=com.google}}" for a in self.accounts),
            ]
            return "\n".join(lines)
        return super().shell(command, timeout=timeout)


class _Screen:
    def __init__(self, initial: str, states: dict[str, Any], phone: _Phone) -> None:
        self.state = initial
        self.states = states
        self.phone = phone
        self.taps: list[str] = []
        self.tap_bounds: list[tuple[str, tuple[int, int, int, int]]] = []
        self.typed: list[str] = []
        self.drags: list[str] = []
        self._on_tap = None
        self._on_back = None

    def set_transitions(self, *, on_tap=None, on_back=None) -> None:
        self._on_tap = on_tap
        self._on_back = on_back

    def elements(self) -> list[Element]:
        spec = self.states[self.state]
        if callable(spec):
            return list(spec(self))
        if isinstance(spec, str):
            return load_xml_fixture(FIXTURES / spec)
        return list(spec)

    def tap(self, element: Element) -> None:
        lbl = (element.text or element.desc or element.resource_id or "unnamed").strip()
        self.taps.append(lbl)
        self.tap_bounds.append((lbl, element.bounds))
        if self._on_tap:
            self._on_tap(lbl, element, self)

    def press_back(self) -> None:
        self.taps.append("back")
        if self._on_back:
            self._on_back(self)

    def swipe_up(self) -> None:
        self.taps.append("swipe_up")

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.drags.append(f"{x1},{y1}->{x2},{y2}")

    def type_text(self, text: str, **_kw: Any) -> None:
        self.typed.append(text)

    def type_secret(self, secret: Any, **_kw: Any) -> None:
        pass

    def hide_keyboard(self) -> None:
        pass

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"PNG")

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def dump_xml(self) -> str:
        return "<hierarchy />"


# ================================================================================================
# RT-024 (CRITICAL): Google OAuth consent vs chooser misclassification
# ================================================================================================

def test_rt024_consent_classifier_rejects_two_visible_emails_even_with_continue_as() -> None:
    els = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("other.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 900, 900, 980), clickable=True),
        _el("une.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 1020, 900, 1100), clickable=True),
        _el("Continue as Other", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    assert _is_google_consent_screen(els, GMS_PACKAGE) is False
    assert _is_google_chooser_screen(els, GMS_PACKAGE) is True


def test_rt024_consent_classifier_rejects_multiple_account_name_nodes() -> None:
    els = [
        _el("By continuing, Google will share your name, email", rid="com.google.android.gms:id/consent_text"),
        _el("First User", rid="com.google.android.gms:id/account_name", bounds=(120, 900, 900, 980)),
        _el("Second User", rid="com.google.android.gms:id/account_name", bounds=(120, 1020, 900, 1100)),
        _el("Continue", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    assert _is_google_consent_screen(els, GMS_PACKAGE) is False
    assert _is_google_chooser_screen(els, GMS_PACKAGE) is True


def test_rt024_consent_classifier_accepts_single_account_consent_fixture() -> None:
    consent = load_xml_fixture(FIXTURES / "tiktok_gms_consent.xml")
    assert _is_google_consent_screen(consent, GMS_PACKAGE) is True
    assert _is_google_chooser_screen(consent, GMS_PACKAGE) is False


def test_rt024_two_account_picker_with_continue_taps_exact_email_row(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["other.clips@gmail.com", "une.clips@gmail.com"])
    tricky = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("other.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 900, 900, 980), clickable=True),
        _el("une.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 1020, 900, 1100), clickable=True),
        _el("Continue as Other", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    states = {
        "choice": "tiktok_login_choice.xml",
        "picker": tricky,
        "profile": [
            _el("", desc="Profile menu", bounds=(950, 130, 1050, 230), clickable=True),
            _el("@une_ok", bounds=(120, 500, 600, 580)),
            _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        ],
    }
    scr = _Screen("choice", states, phone)

    def on_tap(lbl: str, _e: Element, s: _Screen) -> None:
        if s.state == "choice" and "google" in lbl.lower():
            s.state = "picker"
            phone._fore = GMS_PACKAGE
        elif s.state == "picker":
            assert lbl == "une.clips@gmail.com", f"must never tap {lbl!r}"
            s.state = "profile"
            phone._fore = TIKTOK_PKG

    scr.set_transitions(on_tap=on_tap)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "une.clips@gmail.com", None, method="google", expected_handle="une_ok"
    )
    assert res.ok and res.logged_in and res.handle == "@une_ok"
    assert "Continue as Other" not in scr.taps


def test_rt024_consent_branch_requires_exact_single_element_email_list(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(tiktok_login_mod, "_is_google_chooser_screen", lambda *a, **k: False)
    monkeypatch.setattr(tiktok_login_mod, "_is_google_consent_screen", lambda *a, **k: True)
    phone = _Phone(accounts=["other.clips@gmail.com", "une.clips@gmail.com"])
    two_emails = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("other.clips@gmail.com", bounds=(120, 900, 900, 980)),
        _el("une.clips@gmail.com", bounds=(120, 1020, 900, 1100)),
        _el("Continue", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    scr = _Screen("choice", {"choice": "tiktok_login_choice.xml", "consent": two_emails}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "consent"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "choice" and "google" in lbl.lower()
        else None
    )
    with pytest.raises(NeedsHuman, match="wrong account"):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account("une.clips@gmail.com", None, method="google")
    assert "Continue" not in scr.taps


# ================================================================================================
# RT-025 (CRITICAL): Port ComposeView logout, Welcome back fast-path/guards, retried_wb, @2131829834
# ================================================================================================

def test_rt025_composeview_logout_distinguishes_modal_confirm_from_settings_row(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone()
    row_bounds = (48, 2100, 1032, 2220)
    dialog_bounds = (560, 1300, 920, 1410)
    settings_els = [
        _el("Settings and privacy", bounds=(120, 120, 800, 200)),
        _el("Log out", bounds=row_bounds, clickable=True),
    ]
    dialog_els = [
        _el("Settings and privacy", bounds=(120, 120, 800, 200)),
        _el("Log out", bounds=row_bounds, clickable=True),  # Settings row stays behind modal in ComposeView!
        _el("Are you sure you want to log out?", bounds=(120, 1100, 960, 1200)),
        _el("Cancel", bounds=(160, 1300, 520, 1410), clickable=True),
        _el("Log out", bounds=dialog_bounds, clickable=True),
    ]
    profile_els = [
        _el("", desc="Profile menu", bounds=(950, 130, 1050, 230), clickable=True),
        _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
    ]
    menu_els = [_el("Settings and privacy", bounds=(120, 1800, 900, 1900), clickable=True)]
    states = {
        "profile": profile_els,
        "menu": menu_els,
        "settings": settings_els,
        "dialog": dialog_els,
        "wb": "tiktok_welcome_back.xml",
    }
    scr = _Screen("profile", states, phone)
    row_taps = {"n": 0}

    def on_tap(lbl: str, elem: Element, s: _Screen) -> None:
        if s.state == "profile" and lbl == "Profile menu":
            s.state = "menu"
        elif s.state == "menu" and lbl == "Settings and privacy":
            s.state = "settings"
        elif s.state == "settings" and lbl == "Log out":
            row_taps["n"] += 1
            if row_taps["n"] >= 2:
                # First tap absorbed by ComposeView inertia; second tap opens modal!
                s.state = "dialog"
        elif s.state == "dialog" and lbl == "Log out":
            assert elem.bounds == dialog_bounds, f"tapped Settings row behind modal instead of dialog button: {elem.bounds}"
            s.state = "wb"

    scr.set_transitions(on_tap=on_tap)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).logout_account(TIKTOK_PKG, dry_run=False)
    assert res.ok and not res.logged_in
    assert ("Log out", dialog_bounds) in scr.tap_bounds


def test_rt025_cold_launch_welcome_back_exact_handle_fast_path_dry_and_live(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone()
    wb_els = [
        _el("Welcome back", bounds=(120, 400, 900, 480)),
        _el("expected_brand", bounds=(120, 560, 900, 620)),
        _el("Log in", bounds=(120, 720, 960, 840), clickable=True),
        _el("Add another account", bounds=(120, 900, 960, 1000), clickable=True),
    ]
    prof_els = [
        _el("", desc="Profile menu", bounds=(950, 130, 1050, 230), clickable=True),
        _el("@expected_brand", bounds=(120, 500, 600, 580)),
        _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
    ]
    # Dry-run stops at tiktok_welcome_back:Log in without tapping Log in
    scr_dry = _Screen("wb", {"wb": wb_els}, phone)
    dry_res = TikTokLogin(phone, scr_dry, None, user=11, incidents_dir=tmp_path).login_account(
        "u@devloop.store", Secret("pw123"), expected_handle="expected_brand", dry_run=True, method="email"
    )
    assert dry_res.ok and dry_res.dry_run and dry_res.stopped_on == "tiktok_welcome_back:Log in"
    assert "Log in" not in scr_dry.taps

    # Live fast-path taps Log in and verifies profile handle
    scr_live = _Screen("wb", {"wb": wb_els, "prof": prof_els}, phone)
    scr_live.set_transitions(on_tap=lambda lbl, _e, s: setattr(s, "state", "prof") if lbl == "Log in" else None)
    live_res = TikTokLogin(phone, scr_live, None, user=11, incidents_dir=tmp_path).login_account(
        "u@devloop.store", Secret("pw123"), expected_handle="expected_brand", dry_run=False, method="email"
    )
    assert live_res.ok and live_res.logged_in and live_res.handle == "@expected_brand"
    assert live_res.stopped_on == "tiktok_welcome_back_logged_in"


def test_rt025_cold_launch_welcome_back_wrong_handle_uses_add_another_and_retries_once(monkeypatch, tmp_path: Path) -> None:
    fake_t = [100.0]

    def _sleep(sec: float) -> None:
        fake_t[0] += max(sec, 1.0)

    monkeypatch.setattr("time.sleep", _sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake_t[0])
    phone = _Phone()
    add_taps = {"n": 0}
    states = {
        "wb": "tiktok_welcome_back.xml",
        "choice": "tiktok_login_choice.xml",
        "email_form": [
            _el("Email / Username", bounds=(120, 320, 500, 400)),
            _el("Email or username", bounds=(120, 520, 900, 620), clickable=True),
            _el("Continue", bounds=(120, 800, 900, 900), clickable=True),
        ],
        "pw": [_el("Enter password", bounds=(120, 520, 900, 620)), _el("Log in", bounds=(120, 800, 900, 900), clickable=True)],
    }
    scr = _Screen("wb", states, phone)

    def on_tap(lbl: str, _e: Element, s: _Screen) -> None:
        if s.state == "wb":
            assert lbl == "Add another account"
            add_taps["n"] += 1
            # Stay on Welcome back on tap 1; advance only on the single retry tap 2!
            if add_taps["n"] == 2:
                s.state = "choice"
        elif s.state == "choice" and "use phone" in lbl.lower():
            s.state = "email_form"
        elif s.state == "email_form" and lbl == "Continue":
            s.state = "pw"

    scr.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path)
    monkeypatch.setattr(tt, "_require_field_contains", lambda *_a, **_k: None)
    res = tt.login_account("u@devloop.store", Secret("pw123"), expected_handle="different_brand", dry_run=True, method="email")
    assert res.ok and res.dry_run
    assert add_taps["n"] == 2, f"retried_wb must retry Add another account once (got {add_taps['n']})"


def test_rt025_retried_wb_stops_after_single_retry_when_welcome_back_stays_stuck(monkeypatch, tmp_path: Path) -> None:
    fake_t = [100.0]

    def _sleep(sec: float) -> None:
        fake_t[0] += max(sec, 1.0)

    monkeypatch.setattr("time.sleep", _sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake_t[0])
    phone = _Phone()
    scr = _Screen("wb", {"wb": "tiktok_welcome_back.xml"}, phone)
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "u@devloop.store", Secret("pw123"), expected_handle="different_brand", dry_run=True, method="email"
        )
    # Initial tap + at most 1 retry (never spams Add another account every poll!)
    assert scr.taps.count("Add another account") == 2


def test_rt025_post_profile_welcome_back_guard_in_email_login_never_taps_wrong_log_in(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone()
    feed_els = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    states = {
        "feed": feed_els,
        "wb": "tiktok_welcome_back.xml",
        "choice": "tiktok_login_choice.xml",
        "email_form": [
            _el("Email / Username", bounds=(120, 320, 500, 400)),
            _el("Email or username", bounds=(120, 520, 900, 620), clickable=True),
            _el("Continue", bounds=(120, 800, 900, 900), clickable=True),
        ],
        "pw": [_el("Enter password", bounds=(120, 520, 900, 620)), _el("Log in", bounds=(120, 800, 900, 900), clickable=True)],
    }
    scr = _Screen("feed", states, phone)

    def on_tap(lbl: str, _e: Element, s: _Screen) -> None:
        if s.state == "feed" and lbl == "Profile":
            s.state = "wb"
        elif s.state == "wb":
            assert lbl == "Add another account", f"must NEVER tap {lbl!r} on Welcome back!"
            s.state = "choice"
        elif s.state == "choice" and "use phone" in lbl.lower():
            s.state = "email_form"
        elif s.state == "email_form" and lbl == "Continue":
            s.state = "pw"

    scr.set_transitions(on_tap=on_tap)
    tt = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path)
    monkeypatch.setattr(tt, "_require_field_contains", lambda *_a, **_k: None)
    res = tt.login_account("u@devloop.store", Secret("pw123"), expected_handle="different_brand", dry_run=True, method="email")
    assert res.ok and res.dry_run
    assert "Add another account" in scr.taps
    assert "Log in" not in scr.taps


def test_rt025_guest_login_refuses_to_tap_log_in_when_welcome_back_missing_add(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone()
    feed_els = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    wb_broken = [
        _el("Welcome back", bounds=(120, 400, 900, 480)),
        _el("@wrong_cached", bounds=(120, 520, 900, 580)),
        _el("Log in", bounds=(120, 720, 900, 820), clickable=True),
    ]
    scr = _Screen("feed", {"feed": feed_els, "wb": wb_broken}, phone)
    scr.set_transitions(on_tap=lambda lbl, _e, s: setattr(s, "state", "wb") if lbl == "Profile" else None)
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "u@devloop.store", Secret("pw123"), expected_handle="wanted_brand", method="email"
        )
    assert "Log in" not in scr.taps


def test_rt025_login_account_ignores_resource_id_2131829834(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone()
    prof = [
        _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        _el("@2131829834", bounds=(120, 300, 500, 360)),
        _el("@real_handle", bounds=(120, 500, 600, 580)),
        _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
    ]
    scr = _Screen("prof", {"prof": prof}, phone)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "u@devloop.store", Secret("pw123"), expected_handle="real_handle", method="email"
    )
    assert res.ok and res.logged_in and res.handle == "@real_handle"


def test_rt025_dead_code_removed() -> None:
    assert not hasattr(tiktok_login_mod, "GOOGLE_SIGNIN_INTRO")
    assert not hasattr(tiktok_login_mod, "GmailCodeReader")
    assert not hasattr(TikTokLogin, "_tap_desc")
    assert not hasattr(TikTokLogin, "_wait_signature")


# ================================================================================================
# RT-032 (HIGH): Exact email token matching in Gmail inbox switcher
# ================================================================================================

def test_rt032_gmail_inbox_switcher_switches_away_from_substring_email(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(fore="com.google.android.gm")
    wrong_inbox = [
        _el(
            "",
            desc="Signed in as myclips@gmail.com Account and settings.",
            rid="com.google.android.gm:id/selected_account_disc_gmail",
            bounds=(900, 120, 1040, 260),
            clickable=True,
        ),
        _el("Search in mail", bounds=(180, 140, 820, 240)),
    ]
    picker = [
        _el("My Clips", desc="myclips@gmail.com", bounds=(120, 500, 900, 620), clickable=True),
        _el("clips@gmail.com", desc="clips@gmail.com", bounds=(120, 660, 900, 780), clickable=True),
    ]
    right_inbox = [
        _el(
            "",
            desc="Signed in as clips@gmail.com Account and settings.",
            rid="com.google.android.gm:id/selected_account_disc_gmail",
            bounds=(900, 120, 1040, 260),
            clickable=True,
        ),
    ]
    scr = _Screen("wrong", {"wrong": wrong_inbox, "picker": picker, "right": right_inbox}, phone)

    def on_tap(lbl: str, elem: Element, s: _Screen) -> None:
        if s.state == "wrong" and "myclips@gmail.com" in lbl:
            s.state = "picker"
        elif s.state == "picker":
            assert "myclips@gmail.com" not in (elem.text + " " + elem.desc).lower()
            if (elem.text or "").strip().lower() == "clips@gmail.com":
                s.state = "right"

    scr.set_transitions(on_tap=on_tap)
    sync_gmail_inbox(phone, scr, 11, email="clips@gmail.com", pull_refresh=False, sleep=lambda _s: None)
    assert scr.state == "right"


def test_rt032_gmail_inbox_switcher_does_not_tap_wrong_substring_row_when_target_missing(monkeypatch) -> None:
    fake_t = [100.0]

    def _sleep(sec: float) -> None:
        fake_t[0] += max(sec, 1.0)

    monkeypatch.setattr("time.sleep", _sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake_t[0])
    phone = _Phone(fore="com.google.android.gm")
    wrong_inbox = [
        _el(
            "",
            desc="Signed in as other@gmail.com Account and settings.",
            rid="com.google.android.gm:id/selected_account_disc_gmail",
            bounds=(900, 120, 1040, 260),
            clickable=True,
        ),
    ]
    picker_only_sub = [
        _el("My Clips", desc="myclips@gmail.com", bounds=(120, 500, 900, 620), clickable=True),
    ]
    scr = _Screen("wrong", {"wrong": wrong_inbox, "picker": picker_only_sub}, phone)
    scr.set_transitions(on_tap=lambda lbl, _e, s: setattr(s, "state", "picker") if s.state == "wrong" else None)
    sync_gmail_inbox(phone, scr, 11, email="clips@gmail.com", pull_refresh=False, sleep=_sleep)
    assert "My Clips" not in scr.taps


# ================================================================================================
# RT-033 (HIGH): TikTok Google Stage 3 dry-run, password/phone walls, stale For You, expected_handle
# ================================================================================================

def test_rt033_gms_intro_no_more_passwords_does_not_false_positive_password_stop(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    intro = load_xml_fixture(FIXTURES / "tiktok_gms_signin_sheet.xml")
    assert _is_google_intro_screen(intro, GMS_PACKAGE) is True
    scr = _Screen("choice", {"choice": "tiktok_signup_choice.xml", "intro": intro}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "intro"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "choice" and "google" in lbl.lower()
        else None
    )
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).signup_account(
        "une.clips@gmail.com", None, dry_run=True, method="google"
    )
    assert res.ok and res.dry_run and res.stopped_on == "tiktok_google_intro:Continue"


@pytest.mark.parametrize(
    ("name", "wall_els"),
    [
        ("password_form", [_el("Password", bounds=(120, 400, 900, 500)), _el("Forgot password?", bounds=(120, 600, 600, 680))]),
        ("phone_number_field", [_el("Phone number", bounds=(120, 400, 900, 500)), _el("Send code", bounds=(120, 620, 900, 720))]),
        ("phone_tab_us_plus1", [_el("US", bounds=(120, 600, 220, 680)), _el("+1", bounds=(240, 600, 340, 680))]),
        ("add_phone_prompt", [_el("Add phone to keep your account safe", bounds=(120, 400, 900, 500))]),
    ],
)
def test_rt033_google_stage3_stops_on_password_and_phone_walls(monkeypatch, tmp_path: Path, name: str, wall_els: list[Element]) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    states = {"choice": "tiktok_login_choice.xml", "chooser": "tiktok_gms_chooser_one_account.xml", "wall": wall_els}
    scr = _Screen("choice", states, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (
            (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
            if s.state == "choice" and "google" in lbl.lower()
            else (setattr(s, "state", "wall"), setattr(phone, "_fore", TIKTOK_PKG))
            if s.state == "chooser" and lbl == "une.clips@gmail.com"
            else None
        )
    )
    with pytest.raises(NeedsHuman) as caught:
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path / name).login_account("une.clips@gmail.com", None, method="google")
    msg = str(caught.value).lower()
    assert "unrecognized screen" not in msg, f"{name} stalled as unknown instead of immediate stop: {msg}"
    assert ("password" in msg) if "password" in name else ("phone" in msg)


@pytest.mark.parametrize("btn_label", ["Agree and continue", "Skip", "Not now"])
def test_rt033_google_stage3_dry_run_never_taps_onboarding_buttons(monkeypatch, tmp_path: Path, btn_label: str) -> None:
    fake_t = [100.0]

    def _sleep(sec: float) -> None:
        fake_t[0] += max(sec, 1.0)

    monkeypatch.setattr("time.sleep", _sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake_t[0])
    phone = _Phone(accounts=["une.clips@gmail.com"])
    popup = [_el("Onboarding notice"), _el(btn_label, bounds=(120, 1200, 960, 1320), clickable=True)]
    scr = _Screen("choice", {"choice": "tiktok_login_choice.xml", "popup": popup}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: setattr(s, "state", "popup") if s.state == "choice" and "google" in lbl.lower() else None
    )
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "une.clips@gmail.com", None, dry_run=True, method="google"
        )
    assert btn_label not in scr.taps


def test_rt033_google_stage3_dry_run_never_reports_logged_in_on_for_you_or_profile(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    feed = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("", desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    scr = _Screen("choice", {"choice": "tiktok_login_choice.xml", "feed": feed}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: setattr(s, "state", "feed") if s.state == "choice" and "google" in lbl.lower() else None
    )
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "une.clips@gmail.com", None, dry_run=True, method="google"
        )
    assert "Profile" not in scr.taps


def test_rt033_google_stage3_live_rejects_stale_guest_for_you_before_account_picked(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    guest_feed = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("", desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    scr = _Screen("choice", {"choice": "tiktok_login_choice.xml", "feed": guest_feed}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: setattr(s, "state", "feed") if s.state == "choice" and "google" in lbl.lower() else None
    )
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "une.clips@gmail.com", None, dry_run=False, method="google"
        )
    assert "Profile" not in scr.taps


def test_rt033_google_stage3_verifies_expected_handle_after_login(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    states = {
        "choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "profile": [
            _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
            _el("@wrong_tiktok_acct", bounds=(120, 500, 600, 580)),
            _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        ],
    }
    scr = _Screen("choice", states, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (
            (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
            if s.state == "choice" and "google" in lbl.lower()
            else (setattr(s, "state", "profile"), setattr(phone, "_fore", TIKTOK_PKG))
            if s.state == "chooser" and lbl == "une.clips@gmail.com"
            else None
        )
    )
    with pytest.raises(NeedsHuman, match="expected @expected_tiktok_acct"):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "une.clips@gmail.com", None, method="google", expected_handle="expected_tiktok_acct"
        )


def test_rt033_google_stage3_expected_handle_match_succeeds(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    states = {
        "choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "profile": [
            _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
            _el("@Expected_TikTok_Acct", bounds=(120, 500, 600, 580)),
            _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        ],
    }
    scr = _Screen("choice", states, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (
            (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
            if s.state == "choice" and "google" in lbl.lower()
            else (setattr(s, "state", "profile"), setattr(phone, "_fore", TIKTOK_PKG))
            if s.state == "chooser" and lbl == "une.clips@gmail.com"
            else None
        )
    )
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "une.clips@gmail.com", None, method="google", expected_handle="expected_tiktok_acct"
    )
    assert res.ok and res.logged_in and res.handle == "@Expected_TikTok_Acct"


def test_rt033_google_login_blocks_accidental_signup_on_birthday_and_nickname_walls(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _Phone(accounts=["une.clips@gmail.com"])
    for wall_name, wall_els in (
        ("birthday", [_el("When's your birthday?"), _el("Continue", clickable=True)]),
        ("nickname", [_el("Create nickname"), _el("Confirm", clickable=True)]),
    ):
        states = {"choice": "tiktok_login_choice.xml", "chooser": "tiktok_gms_chooser_one_account.xml", "wall": wall_els}
        scr = _Screen("choice", states, phone)
        scr.set_transitions(
            on_tap=lambda lbl, _e, s: (
                (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
                if s.state == "choice" and "google" in lbl.lower()
                else (setattr(s, "state", "wall"), setattr(phone, "_fore", TIKTOK_PKG))
                if s.state == "chooser" and lbl == "une.clips@gmail.com"
                else None
            )
        )
        with pytest.raises(NeedsHuman, match="run signup instead"):
            TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path / wall_name).login_account(
                "une.clips@gmail.com", None, method="google"
            )


@pytest.mark.parametrize(
    "wall_text",
    [
        "Verification code",
        "Security code",
        "Enter the code",
        "Two-step verification",
        "Two-factor",
        "2FA",
        "Authenticator",
        "We suspended your account",
        "Account suspended",
        "Confirm you're human",
        "Confirm your info",
    ],
)
def test_rt089_google_stop_blocks_verification_code_and_suspended_account(wall_text: str) -> None:
    tt = TikTokLogin(_Phone(), _Screen("s", {"s": []}, _Phone()), None, user=11)
    with pytest.raises(NeedsHuman):
        tt._stop_if_google_blocked([_el(wall_text)], step="rt089", job_id="j-rt089")

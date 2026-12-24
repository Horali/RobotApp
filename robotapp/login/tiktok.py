"""Signing a TikTok account in on the phone (PLAN §5.2).

The password is fetched from Chameleon at the moment it is typed, typed at human speed through uiautomator2, and
dropped right after: it never touches a file, a log line or a screenshot. One login attempt per account per day.

What the robot does alone: the first-run screens, "Use phone / email / username", the password, "Not now" on the
save-login and notification offers, and a 6-digit code from the account's email. What it refuses to guess: a
slider/puzzle CAPTCHA, an SMS code, "tap Yes on your other device", a selfie check, a wrong password, or a
screen it does not recognise for 60 s (§5.4). Those become `NeedsHuman` / `NeedsCode`.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..adb import Phone
from ..errors import NeedsCode, NeedsHuman, RobotError
from ..log import Secret
from ..post.tiktok import PLAY_PACKAGE, _dismiss_control, _says_play_sheet
from ..secrets import Chameleon
from ..ui import Element, Screen, ScreenTimeout, Signature, find, find_exact, wait_for
from .common import (
    AccountResult,
    DevloopCodeReader,
    code_reader_for_email,
    derive_signup_identity,
    is_devloop_email,
    non_system_elements,
    normalize_auth_method,
    require_google_account_in_space,
    resolve_fallback_phone,
    sanitize_hierarchy_xml,
    stop_with_dump,
)

log = logging.getLogger("robotapp")

TIKTOK = "com.zhiliaoapp.musically"
GMS_PACKAGE = "com.google.android.gms"
HOME = Signature("tiktok home", any_of=("For You", "Following", "Inbox"))
WELCOME_BACK = Signature("tiktok welcome back", any_of=("Welcome back", "Add another account"))
# musically in a fresh space opens straight on its login landing (measured 2026-11-21) - no guest
# feed exists before the first login, so the flow must take this screen as a valid start too.
LANDING = Signature(
    "tiktok login landing", any_of=("Log in to TikTok", "Use phone / email / username", "Continue with Google")
)
LOGIN_CHOICE = Signature("login choice", any_of=("Use phone / email / username", "Continue with Google", "Log in"))
EMAIL_FORM = Signature("email form", any_of=("Email / Username", "Email or username", "Log in with email"))
GOOGLE_ACCOUNT_CHOOSER = Signature("google account chooser", any_of=("Choose an account", "Pick an account"))

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SMS_WORD_RE = re.compile(r"\bsms\b")
_RESOURCE_HANDLE_RE = re.compile(r"^@\d{6,}$")


def _extract_tiktok_handle(elements: list[Element]) -> str | None:
    """Return the first real ``@handle`` from app elements, ignoring numeric Android resource IDs like ``@2131829834``."""
    for elem in non_system_elements(elements):
        txt = (elem.text or "").strip()
        if txt.startswith("@") and len(txt) > 1 and " " not in txt and _RESOURCE_HANDLE_RE.fullmatch(txt) is None:
            return txt
    return None

# Security / verification walls specific to Google OAuth sign-in: never type passwords or guess.
GOOGLE_STOP_WORDS = (
    "verify it's you",
    "verify it's really you",
    "verify your identity",
    "2-step verification",
    "2-step",
    "enter your password",
    "enter password",
    "confirm your password",
    "re-enter your password",
    "couldn't sign you in",
    "couldn't find your google account",
    "this device isn't recognized",
    "confirm your screen lock",
    "use your phone",
    "security key",
    "account has been disabled",
    "your account has been disabled",
    "access blocked",
    "sign-in error",
    "something went wrong",
    "maximum number of attempts",
    "send code via sms",
    "via sms",
    "sms code",
    "sms verification",
    "link your phone number",
    "add your phone number",
    "enter your phone number",
    "phone number verification",
    "verify your phone number",
    "selfie",
    "video selfie",
    "government id",
    "verification code",
    "security code",
    "enter the code",
    "two-step verification",
    "two-factor",
    "2fa",
    "authenticator",
    "suspended your account",
    "account suspended",
    "account has been suspended",
    "account is banned",
    "confirm you're human",
    "confirm you are human",
    "confirm your info",
    "help us confirm",
)

_GOOGLE_CONSENT_PHRASES = (
    "wants to access your google account",
    "wants to access",
    "google will share your",
    "share your name, email",
    "confirm you want to sign in",
    "sign in to tiktok with google",
    "use your google account to sign in",
    "by continuing, google will share",
    "allow tiktok to",
    "signing in to tiktok",
)


def _norm_screen_text(elements: list[Element]) -> str:
    return " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(elements)).lower().replace("\u2019", "'")


def _extract_visible_emails(elements: list[Element]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for elem in non_system_elements(elements):
        for raw in (elem.text, elem.desc):
            for match in _EMAIL_RE.findall(raw or ""):
                addr = match.strip().lower()
                if addr and addr not in seen:
                    seen.add(addr)
                    found.append(addr)
    return found


def _has_gms_elements(elements: list[Element]) -> bool:
    return any((e.resource_id or "").startswith("com.google.android.gms:") for e in elements)


def _find_continue_with_google(elements: list[Element]) -> Element | None:
    """Locate TikTok's 'Continue with Google' button on the login or signup choice screen."""
    exact: list[Element] = []
    partial: list[Element] = []
    for elem in non_system_elements(elements):
        if not elem.enabled:
            continue
        if elem.bounds != (0, 0, 0, 0) and elem.bounds[1] < 280:
            continue
        if elem.says("Continue with Google"):
            exact.append(elem)
            continue
        low = ((elem.text or "") + " " + (elem.desc or "")).lower().replace("\u2019", "'")
        if any(p in low for p in ("continue with google", "sign up with google", "log in with google")):
            partial.append(elem)
    for pool in (exact, partial):
        if not pool:
            continue
        clickable = next((e for e in pool if e.clickable), None)
        return clickable if clickable is not None else pool[0]
    return None


def _find_google_consent_button(elements: list[Element]) -> Element | None:
    """Find the primary consent/confirm button on a GMS or Google OAuth consent screen."""
    gms_btn = next(
        (e for e in non_system_elements(elements) if e.enabled and e.resource_id == "com.google.android.gms:id/continue_button"),
        None,
    )
    if gms_btn is not None:
        return gms_btn
    continue_as: list[Element] = []
    for elem in non_system_elements(elements):
        if not elem.enabled:
            continue
        if elem.bounds != (0, 0, 0, 0) and elem.bounds[1] < 280:
            continue
        for raw in (elem.text, elem.desc):
            if (raw or "").strip().lower().startswith("continue as "):
                continue_as.append(elem)
                break
    if continue_as:
        clickable = next((e for e in continue_as if e.clickable), None)
        return clickable if clickable is not None else continue_as[0]

    for label in ("Continue", "Allow", "Agree and share", "Agree", "Accept", "Confirm"):
        matches = [
            e
            for e in non_system_elements(elements)
            if e.enabled and (e.bounds == (0, 0, 0, 0) or e.bounds[1] >= 280) and e.says(label)
        ]
        if matches:
            clickable = next((e for e in matches if e.clickable), None)
            return clickable if clickable is not None else matches[0]
    return None


def _is_google_intro_screen(elements: list[Element], fore: str = "") -> bool:
    """True on GMS's first-time 'Sign in with Google / How it works' interstitial (no email list)."""
    if fore != GMS_PACKAGE and not _has_gms_elements(elements):
        return False
    txt = _norm_screen_text(elements)
    if "choose an account" in txt or "pick an account" in txt:
        return False
    if _extract_visible_emails(elements):
        return False
    return "sign in with google" in txt and ("how it works" in txt or "no more passwords to remember" in txt)


def _is_google_consent_screen(elements: list[Element], fore: str = "") -> bool:
    """True on a Google OAuth consent screen or single-account 'Continue as ...' confirmation card."""
    if _is_google_intro_screen(elements, fore):
        return False
    visible_emails = _extract_visible_emails(elements)
    if len(visible_emails) > 1:
        return False
    account_name_nodes = [
        e for e in non_system_elements(elements)
        if (e.resource_id or "").endswith(":id/account_name")
    ]
    if len(account_name_nodes) > 1:
        return False
    btn = _find_google_consent_button(elements)
    if btn is None:
        return False
    txt = _norm_screen_text(elements)
    if "choose an account" in txt or "pick an account" in txt:
        return False
    btn_txt = ((btn.text or "") + " " + (btn.desc or "")).strip().lower()
    if btn_txt.startswith("continue as ") and (fore == GMS_PACKAGE or _has_gms_elements(elements) or "google" in txt):
        return True
    if any(phrase in txt for phrase in _GOOGLE_CONSENT_PHRASES):
        return True
    if (fore == GMS_PACKAGE or _has_gms_elements(elements)) and "sign in with google" in txt and visible_emails:
        return True
    return False


def _is_google_chooser_screen(elements: list[Element], fore: str = "") -> bool:
    """True on Google's 'Choose an account' picker (1 or more Android Google accounts)."""
    if _is_google_intro_screen(elements, fore) or _is_google_consent_screen(elements, fore):
        return False
    if WELCOME_BACK.matches(elements) and fore != GMS_PACKAGE and not _has_gms_elements(elements):
        return False
    if GOOGLE_ACCOUNT_CHOOSER.matches(elements):
        return True
    if any((e.resource_id or "").endswith(":id/account_name") for e in elements):
        return True
    if fore == GMS_PACKAGE or _has_gms_elements(elements):
        txt = _norm_screen_text(elements)
        if _extract_visible_emails(elements) or "add another account" in txt or "use another account" in txt:
            return True
    return False


def _find_google_chooser_row(elements: list[Element], expected_email: str) -> tuple[Element | None, list[str]]:
    """Return ``(matching_row, visible_emails)`` verified by exact email text; never returns another account."""
    target = (expected_email or "").strip().lower()
    visible = _extract_visible_emails(elements)
    if not target or target not in visible:
        return None, visible

    candidates: list[tuple[int, int, Element]] = []
    for elem in non_system_elements(elements):
        if not elem.enabled:
            continue
        combined = f"{elem.text or ''} {elem.desc or ''}"
        low = combined.lower()
        if "add another account" in low or "use another account" in low:
            continue
        row_emails = {m.strip().lower() for m in _EMAIL_RE.findall(combined)}
        if row_emails != {target}:
            continue
        rid = (elem.resource_id or "").lower()
        exact_match = (elem.text or "").strip().lower() == target or (elem.desc or "").strip().lower() == target
        if "account_name" in rid or "secondary_account" in rid:
            rank = 0
        elif exact_match:
            rank = 1
        elif elem.clickable:
            rank = 2
        else:
            rank = 3
        area = elem.area if elem.area > 0 else 10**12
        candidates.append((rank, area, elem))

    if not candidates:
        return None, visible
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2], visible


def _is_birthday_screen(elements: list[Element]) -> bool:
    """True on TikTok's launch birthdate wall or post-signup 'When's your birthday?' screen."""
    if BIRTHDAY.matches(elements) or any(e.desc == "Month picker" for e in elements):
        return True
    txt = _norm_screen_text(elements)
    return any(p in txt for p in ("when's your birthday", "what's your birthday", "enter your birthday"))


def _is_profile_screen(elements: list[Element]) -> bool:
    """True on TikTok's Profile tab, never on the For You feed (which also has a 'Following' tab)."""
    if find_exact(elements, "Profile menu") is not None:
        return True
    if find_exact(elements, "Edit profile") is not None or find(elements, "Followers") is not None:
        return True
    return find(elements, "For You") is None and find_exact(elements, "Following") is not None


def _find_profile_tab(elements: list[Element], height: int) -> Element | None:
    """Pick the bottom-bar Profile tab, preferring the clickable container over its inner label."""
    matches = [
        e
        for e in non_system_elements(elements)
        if e.enabled and e.says("Profile") and e.bounds[1] >= height * 0.82
    ]
    clickable = next((e for e in matches if e.clickable), None)
    return clickable if clickable is not None else (matches[0] if matches else None)


def _is_phone_tab_active(elements: list[Element]) -> bool:
    """True when TikTok's Phone tab (not Email / Username) is active on screen."""
    if any(e.selected and e.says("Phone") for e in elements):
        return True
    if find(elements, "Enter a valid phone number") is not None:
        return True
    return find_exact(elements, "US") is not None and find_exact(elements, "+1") is not None


def _is_email_login_form(elements: list[Element]) -> bool:
    """True on TikTok's Phone|Email login form, never on the 'Use phone / email / username' choice screen."""
    if find(elements, "Use phone / email / username") is not None:
        return False
    return (
        find_exact(elements, "Email / Username") is not None
        or find(elements, "Email or username") is not None
        or find(elements, "Log in with email") is not None
    )
PASSWORD_FORM = Signature("password form", any_of=("Password", "Forgot password"))
CODE_FORM = Signature(
    "code form",
    # musically 47.9.1 (2026-11-19): the email's Continue goes straight here, "Verify email",
    # and the entry field carries no label - only "Resend code" names the screen.
    any_of=("Verify it's you", "Enter the code", "We sent a code", "6-digit code", "Verify email", "Resend code"),
)
PROFILE = Signature("profile", any_of=("Edit profile", "Followers", "Following"))
BIRTHDAY = Signature(
    "tiktok birthdate wall",
    any_of=("your birthdate", "Month picker"),        # the title and the body both carry the words
)
# musically 47.9.1 asks for a birthdate before anything else (trill never did: G2G was logged in by
# hand). The three wheels are SeekBars; the field only DISPLAYS their date, and Continue only
# becomes tappable once the wheels hold one (measured 2026-11-19): one drag on any wheel
# initialises them to today, and each ~200px down-drag on the year wheel is one year older.
# The date itself is arbitrary: the flow dials the year back until the age is an adult's, reading
# the field after every drag and never pressing Continue on a guess.
ADULT_YEAR = 2004        # 21+ years old in 2026; the wheels keep today's month and day
CAPTCHA = Signature(
    "captcha",
    any_of=(
        "Confirm you're human",
        "Slide to verify",
        "Verify you are human",
        "puzzle",
        "Rotate the image",
        "drag the slider",
    ),
)

# Screens the robot must not try to clear on its own (§5.4).
STOP_WORDS = (
    "incorrect password",
    "too many attempts",
    "suspicious",
    "try again later",
    "please try again",
    "no internet connection",
    "couldn't find this account",
    "account is disabled",
    "tap yes",
    "send code via sms",
    "sms",
)


@dataclass
class LoginResult:
    handle: str | None
    logged_in: bool
    reason: str | None = None


class TikTokLogin:
    def __init__(
        self,
        phone: Phone,
        screen: Screen,
        chameleon: Chameleon | None,
        emit=None,
        shots_dir: Path | None = None,
        code_provider: Callable[[], str] | None = None,
        user: int = 0,
        incidents_dir: Path | None = None,
    ) -> None:
        self.phone = phone
        self.screen = screen
        self.chameleon = chameleon
        self.emit = emit or (lambda event: None)
        self.shots_dir = shots_dir
        self.code_provider = code_provider or (lambda: "")
        self.user = user
        self.incidents_dir = incidents_dir
        self.handle: str | None = None

    def login(
        self,
        profile_id: str,
        email: str,
        package: str,
        platform: str = "tiktok",
        *,
        method: str = "email",
    ) -> LoginResult:
        if normalize_auth_method(method) == "google":
            res = self._google_auth_account(
                email=email,
                action="login",
                package=package,
                dry_run=False,
            )
            return LoginResult(handle=res.handle, logged_in=res.logged_in, reason=res.reason)
        from ..post.permissions import grant_all

        if is_devloop_email(email):
            DevloopCodeReader.snapshot_existing(self.phone, app=platform, email=email)

        grant_all(self.phone, package, self.user)
        self.phone.force_stop(package, self.user)
        self.phone.start_app(package, self.user)
        self._birthday()
        self._first_run(package)

        # Either the app reaches its guest feed (then the login hides behind the Profile tab), or it
        # opens on the login landing itself, whose "Use phone / email / username" is the way in.
        deadline = time.monotonic() + 45
        elements: list[Element] = []
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            if self._dismiss_google_onetap(elements, package):
                continue
            if HOME.matches(elements) or LANDING.matches(elements):
                break
            time.sleep(1.5)
        else:
            raise ScreenTimeout("waited 45 s for the feed or the login landing")
        self._guard_screen(elements, "the TikTok start screen")

        if LANDING.matches(elements) and not HOME.matches(elements):
            self._tap_any(("Use phone / email / username", "Log in with email"))
        else:
            self._tap_profile_tab()
            time.sleep(1.5)
            elements = self.screen.elements()
            if find(elements, "Log in") is not None:
                self.screen.tap(find(elements, "Log in"))  # type: ignore[arg-type]
            wait_for(self.screen, LOGIN_CHOICE, 30)
            self._tap_any(("Use phone / email / username", "Log in with email"))
        wait_for(self.screen, EMAIL_FORM, 30)
        self._tap_any(("Email / Username", "Email or username"))
        time.sleep(1.0)

        self._type_into_field(email, label="Email")
        self._tap_any(("Continue", "Next", "Log in"))

        # trill asked for the password after the email; musically 47.9.1 goes straight to a code it
        # emails ("Verify email", no password form at all - measured 2026-11-19). Whichever appears.
        deadline = time.monotonic() + 30
        elements: list[Element] = []
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            if PASSWORD_FORM.matches(elements) or self._is_verify_password_choice(elements) or CODE_FORM.matches(elements):
                break
            if CAPTCHA.matches(elements):
                raise NeedsHuman("TikTok shows a CAPTCHA", self._shot("tiktok-captcha"))
            text = " ".join(e.text + " " + e.desc for e in elements).lower()
            for word in STOP_WORDS:
                if word in text:
                    raise NeedsHuman(f"TikTok says: {word}", self._shot("tiktok-stop"))
            time.sleep(1.5)
        else:
            self._shot("tiktok-email-timeout")
            raise ScreenTimeout("waited 30 s for the password or the code form")

        if self._is_verify_password_choice(elements):
            self._enter_verify_password(profile_id, platform)
        elif CODE_FORM.matches(elements) and not PASSWORD_FORM.matches(elements):
            self._enter_code()          # the code path: no secret is fetched at all
        else:
            self._guard_screen(elements, "the password screen")

            # The secret exists only inside this block.
            password = self.chameleon.platform_password(profile_id, platform)
            try:
                field = find(self.screen.elements(), "Password")
                if field is not None:
                    self.screen.tap(field)
                    time.sleep(0.5)
                self._dismiss_keyboard_terms(self.screen.elements())
                self.screen.type_secret(password)
            finally:
                del password
            self._tap_any(("Log in", "Continue", "Next"))

        self._after_password(profile_id, platform)
        handle = self._read_handle()
        return LoginResult(handle=handle, logged_in=handle is not None)

    def _is_wrong_foreground(self, elements: list[Element], package: str) -> bool:
        """True when the screen clearly shows the home launcher or another unrelated app instead of ``package``."""
        if any("launcher" in (e.package or "").lower() for e in non_system_elements(elements)):
            return True
        try:
            raw_fore = self.phone.fore_app()
            fore = (raw_fore[0] if isinstance(raw_fore, tuple) else str(raw_fore or "")).lower()
        except Exception:  # noqa: BLE001
            fore = ""
        if not fore:
            return False
        if package.lower() in fore or GMS_PACKAGE in fore:
            return False
        return "launcher" in fore or "systemui" in fore

    def _nudge_blank_launch(
        self,
        elements: list[Element],
        *,
        package: str,
        elapsed_s: float,
        nudged: bool,
    ) -> bool:
        """Re-launch TikTok if launch dropped back to the launcher/wrong user (>=8s) or stuck blank (>=20s)."""
        if nudged:
            return nudged
        if elapsed_s >= 8.0:
            try:
                cur_user = self.phone.current_user()
            except Exception:  # noqa: BLE001
                cur_user = self.user
            if cur_user != self.user:
                try:
                    self.phone.switch_user(self.user)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self.phone.start_app(package, self.user)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(2.0)
                return True
            try:
                raw_fore = self.phone.fore_app()
                fore = (raw_fore[0] if isinstance(raw_fore, tuple) else str(raw_fore or "")).lower()
            except Exception:  # noqa: BLE001
                fore = ""
            if (
                any("launcher" in (e.package or "").lower() for e in non_system_elements(elements))
                or (
                    fore
                    and package.lower() not in fore
                    and (
                        "launcher" in fore
                        or not any(k in fore for k in ("gms", "vending", "permissioncontroller", "hoffnung", "packageinstaller"))
                    )
                )
            ):
                log.warning("tiktok login: foreground is %r after %.1fs; relaunching %s", fore, elapsed_s, package)
                try:
                    self.phone.start_app(package, self.user)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(2.0)
                return True
        if elapsed_s < 20.0:
            return nudged
        has_readable = any(
            (e.text or "").strip() or (e.desc or "").strip()
            for e in non_system_elements(elements)
        )
        if not has_readable:
            try:
                self.phone.start_app(package, self.user)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2.0)
            return True
        return nudged

    def _tap_signup_entry(self, elements: list[Element]) -> bool:
        """Tap 'Sign up' (standalone or right span of 'Don't have an account? Sign up').

        The Welcome back screen calls it "Create an account" (seen 2026-12-24).
        """
        su = find_exact(elements, "Sign up") or find_exact(elements, "Create an account")
        if su is not None:
            self.screen.tap(su)
            return True
        combo = next((e for e in non_system_elements(elements) if e.enabled and "sign up" in (e.text or "").lower()), None)
        if combo is not None:
            x1, y1, x2, y2 = combo.bounds
            self.screen.tap(
                Element(
                    text="Sign up",
                    desc=combo.desc,
                    resource_id=combo.resource_id,
                    bounds=(x1 + int(0.78 * (x2 - x1)), y1, x2, y2),
                    enabled=True,
                    clickable=True,
                )
            )
            return True
        return False

    def _tap_login_entry(self, elements: list[Element]) -> bool:
        """Tap 'Log in' (standalone or right span of 'Already have an account? Log in')."""
        li = next(
            (
                e for e in non_system_elements(elements)
                if e.enabled and e.says("Log in") and (e.bounds == (0, 0, 0, 0) or e.bounds[1] >= 300)
            ),
            None,
        )
        if li is not None:
            self.screen.tap(li)
            return True
        combo = next(
            (e for e in non_system_elements(elements) if e.enabled and "already have an account" in (e.text or "").lower()),
            None,
        )
        if combo is not None:
            x1, y1, x2, y2 = combo.bounds
            self.screen.tap(
                Element(
                    text="Log in",
                    desc=combo.desc,
                    resource_id=combo.resource_id,
                    bounds=(x1 + int(0.80 * (x2 - x1)), y1, x2, y2),
                    enabled=True,
                    clickable=True,
                )
            )
            return True
        return False

    def logout_account(
        self,
        package: str = TIKTOK,
        *,
        email: str = "",
        dry_run: bool = False,
        job_id: str = "",
    ) -> AccountResult:
        """Log out of an active TikTok session in `self.user` via Settings and privacy."""
        t0 = time.monotonic()
        self._clean_launch(package)
        height = self.screen.size()[1]

        launch_start = time.monotonic()
        deadline = launch_start + 60.0
        nudged = False
        while time.monotonic() < deadline:
            self._dismiss_play_sheet()
            els = self.screen.elements()
            if self._dismiss_google_onetap(els, package):
                continue
            nudged = self._nudge_blank_launch(
                els,
                package=package,
                elapsed_s=time.monotonic() - launch_start,
                nudged=nudged,
            )
            if WELCOME_BACK.matches(els) or LANDING.matches(els) or find(els, "Use phone or email") is not None:
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=dry_run,
                    stopped_on="already_logged_out",
                    elapsed_s=time.monotonic() - t0,
                )
            if find_exact(els, "Profile menu") is not None or find(els, "Profile menu") is not None:
                break
            if PROFILE.matches(els) and find_exact(els, "Log in") is not None and _extract_tiktok_handle(els) is None:
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=dry_run,
                    stopped_on="already_logged_out",
                    elapsed_s=time.monotonic() - t0,
                )
            prof = next(
                (e for e in non_system_elements(els) if e.enabled and e.says("Profile") and e.bounds[1] >= height * 0.82),
                None,
            )
            if prof is not None:
                self.screen.tap(prof)
                time.sleep(2.5)
                continue
            time.sleep(1.2)

        # Open Profile menu -> Settings and privacy (retry if Play's sheet steals focus)
        settings_btn: Element | None = None
        for _ in range(4):
            self._dismiss_play_sheet()
            cur = self.screen.elements()
            settings_btn = find_exact(cur, "Settings and privacy") or find(cur, "Settings and privacy")
            if settings_btn is not None:
                break
            menu = find_exact(cur, "Profile menu") or find(cur, "Profile menu")
            if menu is None and PROFILE.matches(cur) and find_exact(cur, "Log in") is not None:
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=dry_run,
                    stopped_on="already_logged_out",
                    elapsed_s=time.monotonic() - t0,
                )
            if menu is not None:
                self.screen.tap(menu)
                wait_deadline = time.monotonic() + 8.0
                while time.monotonic() < wait_deadline:
                    time.sleep(1.2)
                    self._dismiss_play_sheet()
                    cur = self.screen.elements()
                    settings_btn = find_exact(cur, "Settings and privacy") or find(cur, "Settings and privacy")
                    if settings_btn is not None:
                        break
            if settings_btn is not None:
                break
        if settings_btn is None:
            raise stop_with_dump(
                "TikTok Profile menu did not show 'Settings and privacy'",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="logout_menu_timeout",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        self.screen.tap(settings_btn)
        time.sleep(2.5)
        self._dismiss_play_sheet()

        logout_btn: Element | None = None
        for _ in range(10):
            self._dismiss_play_sheet()
            cur = self.screen.elements()
            logout_btn = find_exact(cur, "Log out")
            if logout_btn is not None:
                break
            self.screen.swipe_up()
            time.sleep(1.0)
        if logout_btn is None:
            raise stop_with_dump(
                "TikTok Settings and privacy did not show 'Log out'",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="logout_button_missing",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        # Wait briefly for scroll inertia to settle before tapping the bottom ComposeView row.
        time.sleep(0.5)
        cur_before_tap = self.screen.elements()
        fresh_btn = find_exact(cur_before_tap, "Log out")
        if fresh_btn is not None:
            logout_btn = fresh_btn
        settings_row_bounds = logout_btn.bounds

        def _is_logout_dialog(els: list[Element]) -> bool:
            txt_all = _norm_screen_text(els)
            if any(p in txt_all for p in ("are you sure", "log out?", "log out anyway", "save login info")):
                return True
            if find_exact(els, "Cancel") is not None and (
                find_exact(els, "Log out") is not None or find_exact(els, "Log out anyway") is not None
            ):
                return True
            return False

        def _pick_dialog_logout(els: list[Element]) -> Element | None:
            anyway = find_exact(els, "Log out anyway")
            if anyway is not None:
                return anyway
            cands = [e for e in non_system_elements(els) if e.enabled and e.says("Log out")]
            if not cands:
                return None
            # Prefer a dialog button whose bounds differ from the Settings row (ComposeView may keep Settings behind modal).
            non_row = [e for e in cands if e.bounds != settings_row_bounds]
            pool = non_row or cands
            clickable = [e for e in pool if e.clickable]
            return clickable[-1] if clickable else pool[-1]

        self.screen.tap(logout_btn)
        time.sleep(2.0)

        retaps = 0
        for _ in range(8):
            self._dismiss_play_sheet()
            els = self.screen.elements()
            if WELCOME_BACK.matches(els) or LANDING.matches(els):
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=dry_run,
                    stopped_on="tiktok_welcome_back" if WELCOME_BACK.matches(els) else "tiktok_logged_out",
                    elapsed_s=time.monotonic() - t0,
                )
            txt = _norm_screen_text(els)
            has_dialog = _is_logout_dialog(els)
            has_settings = find_exact(els, "Settings and privacy") is not None
            not_now = find_exact(els, "Not now") or find_exact(els, "Skip")
            confirm = _pick_dialog_logout(els) if has_dialog else None

            if not_now is not None and ("save" in txt or confirm is None):
                log.info("tiktok logout: dismissing Save login info prompt (%s)", not_now.text or not_now.desc)
                self.screen.tap(not_now)
                time.sleep(2.0)
                continue
            if has_dialog and confirm is not None:
                if dry_run:
                    return AccountResult(
                        ok=True,
                        action="logout",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=True,
                        dry_run=True,
                        stopped_on="tiktok_logout_dialog:Log out",
                        elapsed_s=time.monotonic() - t0,
                    )
                log.info("tiktok logout: tapping dialog confirm (%s bounds=%s)", confirm.text or confirm.desc, confirm.bounds)
                self.screen.tap(confirm)
                break
            if has_settings and not has_dialog and retaps < 3:
                row_btn = find_exact(els, "Log out")
                if row_btn is not None:
                    retaps += 1
                    log.info("tiktok logout: still on Settings and privacy; re-tapping Log out row (%d/3)", retaps)
                    self.screen.tap(row_btn)
                    time.sleep(2.0)
                    continue
            time.sleep(1.2)
        else:
            raise stop_with_dump(
                "TikTok logout confirmation dialog did not appear",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="logout_confirm_missing",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        wait_out = time.monotonic() + 30.0
        while time.monotonic() < wait_out:
            time.sleep(1.5)
            self._dismiss_play_sheet()
            els = self.screen.elements()
            self._dismiss_google_onetap(els, package)
            txt = _norm_screen_text(els)
            not_now = find_exact(els, "Not now") or find_exact(els, "Skip")
            if not_now is not None and "save" in txt:
                log.info("tiktok logout: dismissing post-confirm Save login info prompt")
                self.screen.tap(not_now)
                continue
            if _is_logout_dialog(els):
                follow_confirm = _pick_dialog_logout(els)
                if follow_confirm is not None:
                    log.info("tiktok logout: tapping second-stage dialog confirm")
                    self.screen.tap(follow_confirm)
                    continue
            if WELCOME_BACK.matches(els) or LANDING.matches(els) or HOME.matches(els):
                if WELCOME_BACK.matches(els):
                    return AccountResult(
                        ok=True,
                        action="logout",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=False,
                        stopped_on="tiktok_welcome_back",
                        elapsed_s=time.monotonic() - t0,
                    )
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=False,
                    stopped_on="tiktok_logged_out",
                    elapsed_s=time.monotonic() - t0,
                )
        raise stop_with_dump(
            "TikTok did not finish logging out within 30s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="tiktok",
            step="logout_wait_timeout",
            screen=self.screen,
            user=self.user,
            job_id=job_id,
        )

    def login_account(
        self,
        email: str,
        secret: Secret | None,
        package: str = TIKTOK,
        *,
        profile_id: str = "",
        dry_run: bool = False,
        switch: bool = False,
        expected_handle: str = "",
        method: str = "email",
        job_id: str = "",
    ) -> AccountResult:
        """Log in to TikTok with `email` and `secret` (or Gmail OTP), or via Continue with Google."""
        if normalize_auth_method(method) == "google":
            return self._google_auth_account(
                email=email,
                action="switch" if switch else "login",
                package=package,
                dry_run=dry_run,
                switch=switch,
                expected_handle=expected_handle,
                job_id=job_id,
            )
        t0 = time.monotonic()
        act_name = "switch" if switch else "login"
        sec_strings = (secret.reveal(),) if secret is not None else ()
        existing_codes = code_reader_for_email(email).snapshot_existing(self.phone, app="tiktok", email=email)

        try:
            for _attempt in range(2 if switch else 1):
                self._clean_launch(package)
                self._birthday()

                launch_start = time.monotonic()
                deadline = launch_start + 60.0
                nudged = False
                elements: list[Element] = []
                while time.monotonic() < deadline:
                    self._dismiss_play_sheet(package)
                    elements = self.screen.elements()
                    if self._dismiss_google_onetap(elements, package):
                        continue
                    if self._dismiss_keyboard_terms(elements):
                        continue
                    if self._is_wrong_foreground(elements, package):
                        nudged = self._nudge_blank_launch(
                            elements,
                            package=package,
                            elapsed_s=max(8.0, time.monotonic() - launch_start),
                            nudged=nudged,
                        )
                        time.sleep(1.5)
                        continue
                    nudged = self._nudge_blank_launch(
                        elements,
                        package=package,
                        elapsed_s=time.monotonic() - launch_start,
                        nudged=nudged,
                    )
                    agree = find_exact(elements, "Agree and continue") or find_exact(elements, "Skip") or find_exact(elements, "Don't allow")
                    if agree is not None and not LANDING.matches(elements):
                        self.screen.tap(agree)
                        time.sleep(1.5)
                        continue
                    if WELCOME_BACK.matches(elements) or LANDING.matches(elements) or HOME.matches(elements) or PROFILE.matches(elements):
                        break
                    time.sleep(1.2)
                else:
                    raise stop_with_dump(
                        "TikTok did not reach login landing or feed within 60s",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="login_launch_timeout",
                        screen=self.screen,
                        user=self.user,
                        secrets=sec_strings,
                        job_id=job_id,
                        before_submit=True,
                    )

                self._stop_if_blocked(elements, step="login_start", secrets=sec_strings, job_id=job_id)

                if WELCOME_BACK.matches(elements):
                    # If Welcome back displays the EXACT expected handle (e.g. after logout or re-login of the same
                    # brand), tapping its one-tap "Log in" button signs straight back in without risking an extra form.
                    # Never tap "Log in" when expected_handle is empty or shows another account!
                    clean_exp = (expected_handle or "").strip().lstrip("@").lower()
                    wb_matches_expected = False
                    if clean_exp:
                        for elem in non_system_elements(elements):
                            for raw_v in (elem.text, elem.desc):
                                cand = (raw_v or "").strip().lstrip("@").lower()
                                if cand and cand == clean_exp:
                                    wb_matches_expected = True
                                    break
                            if wb_matches_expected:
                                break
                    wb_login_btn = find_exact(elements, "Log in") if wb_matches_expected else None
                    if wb_matches_expected and wb_login_btn is not None:
                        if dry_run:
                            return AccountResult(
                                ok=True,
                                action=act_name,
                                app="tiktok",
                                user=self.user,
                                email=email,
                                logged_in=False,
                                dry_run=True,
                                stopped_on="tiktok_welcome_back:Log in",
                                elapsed_s=time.monotonic() - t0,
                            )
                        log.info("tiktok login: Welcome back matches expected @%s; tapping one-tap Log in", clean_exp)
                        self.screen.tap(wb_login_btn)
                        wb_login_deadline = time.monotonic() + 25.0
                        while time.monotonic() < wb_login_deadline:
                            time.sleep(1.5)
                            self._dismiss_play_sheet(package)
                            elements = self.screen.elements()
                            self._dismiss_google_onetap(elements, package)
                            self._stop_if_blocked(elements, step="welcome_back_login", secrets=sec_strings, job_id=job_id)
                            not_now = find_exact(elements, "Not now") or find_exact(elements, "Skip")
                            if not_now is not None and not HOME.matches(elements):
                                self.screen.tap(not_now)
                                continue
                            if HOME.matches(elements) or _is_profile_screen(elements) or PROFILE.matches(elements):
                                handle = (_extract_tiktok_handle(elements) if _is_profile_screen(elements) else None) or self._read_handle()
                                if handle:
                                    return AccountResult(
                                        ok=True,
                                        action=act_name,
                                        app="tiktok",
                                        user=self.user,
                                        email=email,
                                        logged_in=True,
                                        dry_run=False,
                                        handle=handle,
                                        stopped_on="tiktok_welcome_back_logged_in",
                                        elapsed_s=time.monotonic() - t0,
                                    )
                            if (
                                find(elements, "Enter password") is not None
                                or find(elements, "Use phone / email / username") is not None
                                or find(elements, "Log in with email") is not None
                                or find(elements, "Use phone or email") is not None
                            ):
                                break
                    if WELCOME_BACK.matches(elements):
                        add_acct = find_exact(elements, "Add another account") or find(elements, "Add another account")
                        if add_acct is None:
                            raise stop_with_dump(
                                "TikTok Welcome back screen missing 'Add another account'",
                                incidents_dir=self.incidents_dir,
                                shots_dir=self.shots_dir,
                                app="tiktok",
                                step="welcome_back_missing_add",
                                screen=self.screen,
                                user=self.user,
                                secrets=sec_strings,
                                job_id=job_id,
                                before_submit=True,
                            )
                        self.screen.tap(add_acct)
                        wb_tap = {"at": time.monotonic(), "retried": False}

                        def _retry_wb_add_email(els: list[Element]) -> None:
                            if not wb_tap["retried"] and WELCOME_BACK.matches(els) and time.monotonic() - wb_tap["at"] >= 3.5:
                                btn = find_exact(els, "Add another account") or find(els, "Add another account")
                                if btn is not None:
                                    self.screen.tap(btn)
                                    wb_tap["retried"] = True
                                    wb_tap["at"] = time.monotonic()

                        elements = self._wait_until(
                            lambda els: (
                                find(els, "Use phone / email / username") is not None
                                or find(els, "Log in with email") is not None
                                or find(els, "Use phone or email") is not None
                                or find(els, "Sign up for TikTok") is not None
                                or find(els, "Already have an account") is not None
                            ),
                            timeout_s=20.0,
                            step="login_choice",
                            package=package,
                            secrets=sec_strings,
                            job_id=job_id,
                            before_submit=True,
                            on_poll=_retry_wb_add_email,
                        )

                if LANDING.matches(elements) and not HOME.matches(elements):
                    if find(elements, "Use phone / email / username") is None and (
                        find(elements, "Sign up for TikTok") is not None
                        or find(elements, "Already have an account") is not None
                    ):
                        self._tap_login_entry(elements)
                        last_su_tap = {"at": time.monotonic()}

                        def _retry_signup_to_login(els: list[Element]) -> None:
                            if time.monotonic() - last_su_tap["at"] < 3.0:
                                return
                            if self._tap_login_entry(els):
                                last_su_tap["at"] = time.monotonic()

                        self._wait_until(
                            lambda els: find(els, "Use phone / email / username") is not None or find(els, "Log in with email") is not None,
                            timeout_s=20.0,
                            step="signup_to_login_choice",
                            package=package,
                            secrets=sec_strings,
                            job_id=job_id,
                            before_submit=True,
                            on_poll=_retry_signup_to_login,
                        )
                    self._tap_any(("Use phone / email / username", "Log in with email"), package=package)
                    break

                if find_exact(elements, "Profile menu") is None and not _is_profile_screen(elements):
                    self._tap_profile_tab()
                    prof_deadline = time.monotonic() + 10.0
                    last_prof_tap = time.monotonic()
                    for _poll in range(8):
                        time.sleep(1.5)
                        self._dismiss_play_sheet(package)
                        elements = self.screen.elements()
                        if (
                            _is_profile_screen(elements)
                            or WELCOME_BACK.matches(elements)
                            or find_exact(elements, "Log in") is not None
                            or find(elements, "Use phone / email / username") is not None
                        ):
                            break
                        if time.monotonic() - last_prof_tap >= 3.0 and find(elements, "For You") is not None:
                            prof_again = _find_profile_tab(elements, self.screen.size()[1])
                            if prof_again is not None:
                                self.screen.tap(prof_again)
                                last_prof_tap = time.monotonic()
                        if time.monotonic() >= prof_deadline:
                            break
                if WELCOME_BACK.matches(elements):
                    # Guest For You -> Profile popped up Welcome back! Never tap "Log in" unless the cached
                    # account matches expected_handle; otherwise tap "Add another account" to reach login_choice.
                    clean_exp = (expected_handle or "").strip().lstrip("@").lower()
                    wb_matches = bool(
                        clean_exp
                        and any(
                            (raw_v or "").strip().lstrip("@").lower() == clean_exp
                            for elem in non_system_elements(elements)
                            for raw_v in (elem.text, elem.desc)
                            if raw_v
                        )
                    )
                    wb_li = find_exact(elements, "Log in") if wb_matches else None
                    if wb_matches and wb_li is not None and not dry_run:
                        log.info("tiktok login: Profile opened Welcome back for @%s; tapping one-tap Log in", clean_exp)
                        self.screen.tap(wb_li)
                        wb_dl = time.monotonic() + 25.0
                        while time.monotonic() < wb_dl:
                            time.sleep(1.5)
                            self._dismiss_play_sheet(package)
                            elements = self.screen.elements()
                            self._dismiss_google_onetap(elements, package)
                            self._stop_if_blocked(elements, step="welcome_back_login", secrets=sec_strings, job_id=job_id)
                            if HOME.matches(elements) or _is_profile_screen(elements) or PROFILE.matches(elements):
                                handle = (_extract_tiktok_handle(elements) if _is_profile_screen(elements) else None) or self._read_handle()
                                if handle:
                                    return AccountResult(
                                        ok=True,
                                        action=act_name,
                                        app="tiktok",
                                        user=self.user,
                                        email=email,
                                        logged_in=True,
                                        dry_run=False,
                                        handle=handle,
                                        stopped_on="tiktok_welcome_back_logged_in",
                                        elapsed_s=time.monotonic() - t0,
                                    )
                    add_btn = find_exact(elements, "Add another account") or find(elements, "Add another account")
                    if add_btn is None:
                        raise stop_with_dump(
                            "TikTok Welcome back screen missing 'Add another account'",
                            incidents_dir=self.incidents_dir,
                            shots_dir=self.shots_dir,
                            app="tiktok",
                            step="welcome_back_missing_add",
                            screen=self.screen,
                            user=self.user,
                            secrets=sec_strings,
                            job_id=job_id,
                            before_submit=True,
                        )
                    self.screen.tap(add_btn)
                    elements = self._wait_until(
                        lambda els: (
                            find(els, "Use phone / email / username") is not None
                            or find(els, "Log in with email") is not None
                            or find(els, "Use phone or email") is not None
                            or find(els, "Sign up for TikTok") is not None
                            or find(els, "Already have an account") is not None
                        ),
                        timeout_s=20.0,
                        step="login_choice",
                        package=package,
                        secrets=sec_strings,
                        job_id=job_id,
                        before_submit=True,
                    )
                    if find(elements, "Use phone / email / username") is None and (
                        find(elements, "Sign up for TikTok") is not None
                        or find(elements, "Already have an account") is not None
                    ):
                        self._tap_login_entry(elements)
                        self._wait_until(
                            lambda els: find(els, "Use phone / email / username") is not None or find(els, "Log in with email") is not None,
                            timeout_s=20.0,
                            step="signup_to_login_choice",
                            package=package,
                            secrets=sec_strings,
                            job_id=job_id,
                            before_submit=True,
                        )
                    self._tap_any(("Use phone / email / username", "Log in with email"), package=package)
                    break
                if find_exact(elements, "Profile menu") is not None:
                    cur_handle = _extract_tiktok_handle(elements) or self._read_handle()
                    if expected_handle and cur_handle and cur_handle.lstrip("@").lower() == expected_handle.lstrip("@").lower():
                        return AccountResult(
                            ok=True,
                            action=act_name,
                            app="tiktok",
                            user=self.user,
                            email=email,
                            logged_in=True,
                            dry_run=dry_run,
                            handle=cur_handle,
                            stopped_on="already_logged_in",
                            elapsed_s=time.monotonic() - t0,
                        )
                    if not switch:
                        raise RobotError("TikTok already has a logged-in account in this space; run logout first (or pass --switch)")
                    if dry_run:
                        lo = self.logout_account(package, email=email, dry_run=True, job_id=job_id)
                        return AccountResult(
                            ok=lo.ok,
                            action="switch",
                            app="tiktok",
                            user=self.user,
                            email=email,
                            logged_in=True,
                            dry_run=True,
                            handle=cur_handle,
                            stopped_on=f"switch_logout->{lo.stopped_on}",
                            elapsed_s=time.monotonic() - t0,
                        )
                    self.logout_account(package, email=email, dry_run=False, job_id=job_id)
                    continue

                assert not WELCOME_BACK.matches(elements), "refusing to tap guest Log in while Welcome back is showing"
                li_btn = find_exact(elements, "Log in") or find(elements, "Log in")
                if li_btn is not None:
                    self.screen.tap(li_btn)
                last_li_tap = time.monotonic()

                def _retry_profile_login(els: list[Element]) -> None:
                    nonlocal last_li_tap
                    if time.monotonic() - last_li_tap < 3.0:
                        return
                    if WELCOME_BACK.matches(els) or find_exact(els, "Profile menu") is not None:
                        return
                    btn = find_exact(els, "Log in") or find(els, "Log in")
                    if btn is not None:
                        self.screen.tap(btn)
                        last_li_tap = time.monotonic()

                self._wait_until(
                    lambda els: find(els, "Use phone / email / username") is not None or find(els, "Log in with email") is not None,
                    timeout_s=20.0,
                    step="login_choice",
                    package=package,
                    secrets=sec_strings,
                    job_id=job_id,
                    before_submit=True,
                    on_poll=_retry_profile_login,
                )
                self._tap_any(("Use phone / email / username", "Log in with email"), package=package)
                break

            choice_tap = {"at": time.monotonic()}

            def _retry_open_email_form(els: list[Element]) -> None:
                if time.monotonic() - choice_tap["at"] < 3.0:
                    return
                for lbl in ("Use phone / email / username", "Log in with email"):
                    btn = find(els, lbl)
                    if btn is not None:
                        self.screen.tap(btn)
                        choice_tap["at"] = time.monotonic()
                        return

            em_init = self._wait_until(
                _is_email_login_form,
                timeout_s=25.0,
                step="email_form",
                package=package,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
                on_poll=_retry_open_email_form,
            )
            em_tab = self._find_top_tab(em_init, ("Email / Username", "Email or username"))
            if em_tab is not None and find(em_init, "Email or username") is None:
                time.sleep(0.4)
                self.screen.tap(em_tab)
                login_tab_tap = {"at": time.monotonic()}

                def _retry_login_email_tab(els: list[Element]) -> None:
                    if time.monotonic() - login_tab_tap["at"] < 2.5:
                        return
                    tab = self._find_top_tab(els, ("Email / Username", "Email or username"))
                    if tab is not None:
                        self.screen.tap(tab)
                        login_tab_tap["at"] = time.monotonic()

                self._wait_until(
                    lambda els: find(els, "Email or username") is not None,
                    timeout_s=15.0,
                    step="login_email_tab",
                    package=package,
                    secrets=sec_strings,
                    job_id=job_id,
                    before_submit=True,
                    on_poll=_retry_login_email_tab,
                )
            self._dismiss_keyboard_terms(self.screen.elements())

            self._type_into_field(email, label="Email", package=package)
            self._require_field_contains(email)
            self._guard_not_phone_tab(secrets=sec_strings, job_id=job_id)
        except Exception as exc:
            if not isinstance(exc, (NeedsHuman, NeedsCode)):
                try:
                    exc.before_submit = True  # type: ignore[attr-defined]
                except Exception:  # noqa: BLE001
                    pass
            raise
        self._tap_any(("Continue", "Next", "Log in"))

        deadline = time.monotonic() + 30.0
        post_els: list[Element] = []
        while time.monotonic() < deadline:
            time.sleep(1.2)
            self._dismiss_play_sheet()
            post_els = self.screen.elements()
            self._stop_if_blocked(post_els, step="after_email", secrets=sec_strings, job_id=job_id)
            if PASSWORD_FORM.matches(post_els) or self._is_verify_password_choice(post_els) or CODE_FORM.matches(post_els):
                break
        else:
            raise stop_with_dump(
                "TikTok did not move from email entry to password or verification code within 30s",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="email_submit_timeout",
                screen=self.screen,
                user=self.user,
                secrets=sec_strings,
                job_id=job_id,
            )

        if self._is_verify_password_choice(post_els):
            stopped = self._handle_verify_password_choice(
                secret,
                profile_id=profile_id,
                platform="tiktok",
                dry_run=dry_run,
                secrets=sec_strings,
                job_id=job_id,
            )
            if stopped is not None:
                self.phone.force_stop(package, self.user)
                return AccountResult(
                    ok=True,
                    action=act_name,
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=True,
                    stopped_on=stopped,
                    elapsed_s=time.monotonic() - t0,
                )
        elif CODE_FORM.matches(post_els) and not PASSWORD_FORM.matches(post_els):
            if dry_run:
                if is_devloop_email(email):
                    DevloopCodeReader.poll_fresh_code(
                        self.phone,
                        user=self.user,
                        email=email,
                        app="tiktok",
                        existing=existing_codes,
                        dry_run=True,
                        wait_s=3.0,
                        emit=self.emit,
                        code_provider=self.code_provider,
                    )
                self.phone.force_stop(package, self.user)
                return AccountResult(
                    ok=True,
                    action=act_name,
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=True,
                    stopped_on="tiktok_code_form:6digit_auto_submit",
                    elapsed_s=time.monotonic() - t0,
                )
            self._enter_code_for_account(email, existing_codes, package=package)
        else:
            self._stop_if_blocked(post_els, step="password_form", secrets=sec_strings, job_id=job_id)
            pw = secret if secret is not None else self.chameleon.platform_password(profile_id, "tiktok")  # type: ignore[union-attr]
            try:
                field = next((e for e in post_els if e.enabled and e.matches("Password") and e.bounds[1] >= 300), None) or find(post_els, "Password")
                if field is not None:
                    self.screen.tap(field)
                    time.sleep(0.5)
                self._dismiss_keyboard_terms(self.screen.elements())
                try:
                    self.screen.type_secret(pw, index=0)
                except TypeError:
                    self.screen.type_secret(pw)
            finally:
                del pw
            self._dismiss_keyboard_terms(self.screen.elements())
            if hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
            if dry_run:
                cur = self.screen.elements()
                btn = find(cur, "Log in") or find(cur, "Continue") or find(cur, "Next")
                if btn is None:
                    raise stop_with_dump(
                        "TikTok password screen missing final Log in button in dry-run",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="dryrun_missing_login_btn",
                        screen=self.screen,
                        user=self.user,
                        secrets=sec_strings,
                        job_id=job_id,
                        take_shot=False,
                    )
                self.phone.force_stop(package, self.user)
                return AccountResult(
                    ok=True,
                    action=act_name,
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=True,
                    stopped_on=f"tiktok_password_form:{btn.text or btn.desc or 'Log in'}",
                    elapsed_s=time.monotonic() - t0,
                )
            self._tap_any(("Log in", "Continue", "Next"))

        self._after_password_account(secret, email, existing_codes, profile_id=profile_id, package=package, secrets=sec_strings, job_id=job_id)
        handle = self._read_handle()
        return AccountResult(
            ok=handle is not None,
            action=act_name,
            app="tiktok",
            user=self.user,
            email=email,
            logged_in=handle is not None,
            dry_run=False,
            handle=handle,
            stopped_on="tiktok_profile" if handle else "tiktok_missing_handle",
            elapsed_s=time.monotonic() - t0,
        )

    def signup_account(
        self,
        email: str,
        secret: Secret | None,
        package: str = TIKTOK,
        *,
        profile_id: str = "",
        dry_run: bool = False,
        username: str = "",
        display_name: str = "",
        birth_year: int = 2001,
        birth_month: int = 5,
        birth_day: int = 14,
        use_fallback_phone: bool = False,
        method: str = "email",
        capture_dir: Path | None = None,
        job_id: str = "",
    ) -> AccountResult:
        """Sign up a new TikTok account by email or Continue with Google. Supports `--dry-run`."""
        if normalize_auth_method(method) == "google":
            return self._google_auth_account(
                email=email,
                action="signup",
                package=package,
                dry_run=dry_run,
                username=username,
                display_name=display_name,
                birth_year=birth_year,
                birth_month=birth_month,
                birth_day=birth_day,
                capture_dir=capture_dir,
                job_id=job_id,
            )
        t0 = time.monotonic()
        identity = derive_signup_identity(
            email,
            username=username,
            display_name=display_name,
            birth_year=birth_year,
            birth_month=birth_month,
            birth_day=birth_day,
        )
        fb_country = ""
        fb_prefix = ""
        fb_secret: Secret | None = None
        if use_fallback_phone:
            fb_country, fb_prefix, fb_secret = resolve_fallback_phone()
        sec_items = [s for s in (secret.reveal() if secret is not None else "", fb_secret.reveal() if fb_secret is not None else "") if s]
        sec_strings = tuple(sec_items)
        existing_codes = code_reader_for_email(email).snapshot_existing(self.phone, app="tiktok", email=email)

        self._clean_launch(package)
        self._birthday()

        # Stage 1 (60s): wait for TikTok cold launch to settle on signup choice, landing, or feed.
        launch_start = time.monotonic()
        deadline = launch_start + 60.0
        nudged = False
        els: list[Element] = []
        height = self.screen.size()[1]
        while time.monotonic() < deadline:
            self._dismiss_play_sheet()
            els = self.screen.elements()
            if self._dismiss_google_onetap(els, package):
                continue
            if self._dismiss_keyboard_terms(els):
                continue
            if self._is_wrong_foreground(els, package):
                nudged = self._nudge_blank_launch(
                    els,
                    package=package,
                    elapsed_s=max(8.0, time.monotonic() - launch_start),
                    nudged=nudged,
                )
                time.sleep(1.5)
                continue
            self._stop_if_blocked(els, step="signup_landing", secrets=sec_strings, job_id=job_id)
            nudged = self._nudge_blank_launch(
                els,
                package=package,
                elapsed_s=time.monotonic() - launch_start,
                nudged=nudged,
            )
            if find(els, "Use phone or email") is not None:
                break
            agree = find_exact(els, "Agree and continue") or find_exact(els, "Skip") or find_exact(els, "Don't allow")
            if agree is not None and not LANDING.matches(els) and not WELCOME_BACK.matches(els):
                self.screen.tap(agree)
                time.sleep(1.5)
                continue
            has_signup_btn = (
                find_exact(els, "Sign up") is not None
                or any(e.enabled and "sign up" in (e.text or "").lower() for e in non_system_elements(els))
            )
            has_profile_tab = any(
                e.enabled and e.says("Profile") and e.bounds[1] >= height * 0.82
                for e in non_system_elements(els)
            )
            if has_signup_btn or has_profile_tab:
                break
            time.sleep(1.2)
        else:
            raise stop_with_dump(
                "TikTok did not reach landing or feed within 60s",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="signup_choice_timeout",
                screen=self.screen,
                user=self.user,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
            )

        # Stage 2 (25s): navigate to "Sign up for TikTok" -> "Use phone or email" without double-tapping.
        if find(els, "Use phone or email") is None:
            has_signup_btn = (
                find_exact(els, "Sign up") is not None
                or any(e.enabled and "sign up" in (e.text or "").lower() for e in non_system_elements(els))
            )
            if not has_signup_btn:
                prof = next(
                    (e for e in non_system_elements(els) if e.enabled and e.says("Profile") and e.bounds[1] >= height * 0.82),
                    None,
                )
                if prof is not None:
                    self.screen.tap(prof)
                    els = self._wait_until(
                        lambda cur: (
                            find(cur, "Use phone or email") is not None
                            or find_exact(cur, "Sign up") is not None
                            or any(e.enabled and "sign up" in (e.text or "").lower() for e in non_system_elements(cur))
                        ),
                        timeout_s=8.0,
                        step="signup_profile_open",
                        package=package,
                        secrets=sec_strings,
                        job_id=job_id,
                        before_submit=True,
                    )

        if find(els, "Use phone or email") is None:
            if not self._tap_signup_entry(els):
                raise stop_with_dump(
                    "TikTok landing missing 'Sign up' control",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_choice_timeout",
                    screen=self.screen,
                    user=self.user,
                    secrets=sec_strings,
                    job_id=job_id,
                    before_submit=True,
                )
            tap_state = {"at": time.monotonic(), "retried": False}

            def _retry_welcome_signup(cur: list[Element]) -> None:
                if (
                    not tap_state["retried"]
                    and WELCOME_BACK.matches(cur)
                    and time.monotonic() - tap_state["at"] >= 6.0
                    and self._tap_signup_entry(cur)
                ):
                    tap_state["retried"] = True
                    tap_state["at"] = time.monotonic()

            self._wait_until(
                lambda cur: find(cur, "Use phone or email") is not None or find(cur, "Use phone / email") is not None,
                timeout_s=15.0,
                step="signup_choice_timeout",
                package=package,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
                on_poll=_retry_welcome_signup,
            )

        last_use_tap = 0.0
        em_wait: list[Element] = []
        tabs_deadline = time.monotonic() + 30.0
        while time.monotonic() < tabs_deadline:
            self._dismiss_play_sheet(package)
            cur_els = self.screen.elements()
            if self._dismiss_google_onetap(cur_els, package):
                continue
            if self._dismiss_keyboard_terms(cur_els):
                continue
            self._stop_if_blocked(cur_els, step="signup_phone_email_tabs", secrets=sec_strings, job_id=job_id)
            if BIRTHDAY.matches(cur_els) or any(e.desc == "Month picker" for e in cur_els):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_signup_birthday.xml", sec_strings)
                self._birthday()
                continue
            if find_exact(cur_els, "Email") is not None or find(cur_els, "Email address") is not None:
                em_wait = cur_els
                break
            use_su = find(cur_els, "Use phone or email") or find(cur_els, "Use phone / email")
            if use_su is not None and (last_use_tap == 0.0 or time.monotonic() - last_use_tap >= 4.0):
                self.screen.tap(use_su)
                last_use_tap = time.monotonic()
                time.sleep(2.0)
                continue
            time.sleep(1.2)
        else:
            raise stop_with_dump(
                "TikTok timed out waiting for signup_phone_email_tabs (30s)",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="signup_phone_email_tabs",
                screen=self.screen,
                user=self.user,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
            )
        em_tab = self._find_top_tab(em_wait, ("Email",))
        if em_tab is not None and find(em_wait, "Email address") is None:
            time.sleep(0.5)
            self.screen.tap(em_tab)
            em_tap_state = {"at": time.monotonic()}

            def _retry_signup_email_tab(els: list[Element]) -> None:
                if time.monotonic() - em_tap_state["at"] < 2.5:
                    return
                tab = self._find_top_tab(els, ("Email",))
                if tab is not None:
                    self.screen.tap(tab)
                    em_tap_state["at"] = time.monotonic()

            self._wait_until(
                lambda els: find(els, "Email address") is not None,
                timeout_s=15.0,
                step="signup_email_tab",
                package=package,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
                on_poll=_retry_signup_email_tab,
            )
        try:
            self._dismiss_keyboard_terms(self.screen.elements())
            self._type_into_field(email, label="Email address", package=package)
            self._require_field_contains(email)
            self._guard_not_phone_tab(secrets=sec_strings, job_id=job_id)
        except Exception as exc:
            if not isinstance(exc, (NeedsHuman, NeedsCode)):
                try:
                    exc.before_submit = True  # type: ignore[attr-defined]
                except Exception:  # noqa: BLE001
                    pass
            raise
        self._tap_any(("Continue", "Next"), package=package)

        # Walk downstream signup steps (code -> optional phone wall -> password -> birthday -> nickname/username)
        code_entered = False
        phone_entered = False
        pw_entered = False
        cand_idx = 0
        last_progress = time.monotonic()
        seen_names_tried: set[str] = set()

        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            time.sleep(1.5)
            self._dismiss_play_sheet()
            els = self.screen.elements()
            self._dismiss_google_onetap(els, package)
            self._dismiss_keyboard_terms(els)
            self._stop_if_blocked(
                els,
                step="signup_step",
                secrets=sec_strings,
                job_id=job_id,
                allow_phone_wall=(use_fallback_phone and not phone_entered),
            )
            txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(els)).lower()

            if PROFILE.matches(els) or find(els, "For You") is not None:
                handle = self._read_handle()
                return AccountResult(
                    ok=handle is not None,
                    action="signup",
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=handle is not None,
                    dry_run=False,
                    handle=handle,
                    stopped_on="tiktok_profile" if handle else "tiktok_feed",
                    elapsed_s=time.monotonic() - t0,
                )

            if not phone_entered and any(p in txt for p in ("link your phone number", "add your phone number", "enter your phone number")):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_signup_phone_wall.xml", sec_strings)
                if not use_fallback_phone or fb_secret is None:
                    raise stop_with_dump(
                        "TikTok says: link your phone number",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="signup_phone_wall",
                        screen=self.screen,
                        user=self.user,
                        secrets=sec_strings,
                        job_id=job_id,
                    )
                dry_res = self._handle_signup_phone_wall(
                    els,
                    country=fb_country,
                    prefix=fb_prefix,
                    phone_secret=fb_secret,
                    email=email,
                    package=package,
                    dry_run=dry_run,
                    secrets=sec_strings,
                    job_id=job_id,
                    t0=t0,
                )
                if dry_res is not None:
                    return dry_res
                phone_entered = True
                last_progress = time.monotonic()
                continue

            if CODE_FORM.matches(els) and not PASSWORD_FORM.matches(els):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_signup_code_form.xml", sec_strings)
                if dry_run:
                    if is_devloop_email(email):
                        DevloopCodeReader.poll_fresh_code(
                            self.phone,
                            user=self.user,
                            email=email,
                            app="tiktok",
                            existing=existing_codes,
                            dry_run=True,
                            wait_s=3.0,
                            emit=self.emit,
                            code_provider=self.code_provider,
                        )
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action="signup",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="tiktok_signup_code_form",
                        elapsed_s=time.monotonic() - t0,
                    )
                if not code_entered:
                    self._enter_code_for_account(email, existing_codes, package=package)
                    code_entered = True
                    last_progress = time.monotonic()
                elif time.monotonic() - last_progress > 35.0:
                    raise stop_with_dump(
                        "TikTok signup stuck on code screen after entering 6-digit code",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="signup_code_stuck",
                        screen=self.screen,
                        user=self.user,
                        secrets=sec_strings,
                        job_id=job_id,
                    )
                continue

            if "create password" in txt or ("8 to 20 characters" in txt) or (PASSWORD_FORM.matches(els) and "log in" not in txt and "verify it" not in txt):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_signup_password.xml", sec_strings)
                if not pw_entered:
                    pw = secret if secret is not None else self.chameleon.platform_password(profile_id, "tiktok")  # type: ignore[union-attr]
                    try:
                        field = next((e for e in els if e.enabled and (e.matches("Password") or e.matches("password")) and e.bounds[1] >= 250), None)
                        if field is not None:
                            self.screen.tap(field)
                            time.sleep(0.5)
                        self._dismiss_keyboard_terms(self.screen.elements())
                        try:
                            self.screen.type_secret(pw, index=0)
                        except TypeError:
                            self.screen.type_secret(pw)
                    finally:
                        del pw
                    self._dismiss_keyboard_terms(self.screen.elements())
                    if hasattr(self.screen, "hide_keyboard"):
                        self.screen.hide_keyboard()
                    pw_entered = True
                    last_progress = time.monotonic()
                cur_pw = self.screen.elements()
                su_final = self._find_action_btn(cur_pw, ("Sign up",))
                if dry_run and su_final is not None:
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action="signup",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="tiktok_signup_password:Sign up",
                        elapsed_s=time.monotonic() - t0,
                    )
                enabled_nxt = self._find_action_btn(cur_pw, ("Next", "Continue", "Sign up"))
                any_nxt = self._find_action_btn(cur_pw, ("Next", "Continue", "Sign up"), include_disabled=True)
                if not dry_run and enabled_nxt is None and any_nxt is not None:
                    time.sleep(1.5)
                    cur_pw = self.screen.elements()
                    if self._find_action_btn(cur_pw, ("Next", "Continue", "Sign up")) is None:
                        raise stop_with_dump(
                            "TikTok Create password left Next disabled (password rejected by complexity rules)",
                            incidents_dir=self.incidents_dir,
                            shots_dir=self.shots_dir,
                            app="tiktok",
                            step="signup_password_rejected",
                            screen=self.screen,
                            user=self.user,
                            secrets=sec_strings,
                            job_id=job_id,
                            take_shot=False,
                        )
                self._tap_any(("Next", "Continue", "Sign up"))
                last_progress = time.monotonic()
                continue

            if BIRTHDAY.matches(els) or any(e.desc == "Month picker" for e in els):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_signup_birthday.xml", sec_strings)
                self._birthday()
                last_progress = time.monotonic()
                continue

            if any(k in txt for k in ("create nickname", "create username", "add your name", "what's your nickname", "nickname")):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_signup_username.xml", sec_strings)
                final_btn = self._find_action_btn(els, ("Sign up", "Confirm", "Next", "Skip"))
                if dry_run and final_btn is not None:
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action="signup",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on=f"tiktok_signup_final:{final_btn.text or final_btn.desc or 'Confirm'}",
                        elapsed_s=time.monotonic() - t0,
                    )
                if "username" in txt:
                    candidates = identity["username_candidates"]
                    val = str(candidates[min(cand_idx, len(candidates) - 1)])
                    if val not in seen_names_tried:
                        seen_names_tried.add(val)
                        cand_idx += 1
                        self._type_into_field(val, label="Username")
                elif find_exact(els, "Confirm") is not None or find_exact(els, "Next") is not None:
                    if not seen_names_tried:
                        seen_names_tried.add(identity["display_name"])
                        self._type_into_field(str(identity["display_name"]), label="Nickname")
                self._tap_any(("Confirm", "Sign up", "Next", "Continue", "Skip"))
                last_progress = time.monotonic()
                continue

            handled_popup = False
            for label in ("Not now", "Don't allow", "Agree and continue", "Later", "Skip"):
                btn = find_exact(els, label)
                if btn is not None:
                    self.screen.tap(btn)
                    handled_popup = True
                    last_progress = time.monotonic()
                    break
            if handled_popup:
                continue

            if time.monotonic() - last_progress > 35.0:
                raise stop_with_dump(
                    "TikTok signup stalled on unrecognized screen for >35s",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_unknown_screen",
                    screen=self.screen,
                    user=self.user,
                    secrets=sec_strings,
                    job_id=job_id,
                )

        raise stop_with_dump(
            "TikTok signup did not complete within 120s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="tiktok",
            step="signup_timeout",
            screen=self.screen,
            user=self.user,
            secrets=sec_strings,
            job_id=job_id,
        )

    def _dismiss_gms_sheet_safely(self, elements: list[Element], package: str) -> None:
        """Close an open GMS account chooser/consent sheet and stop TikTok cleanly (used by --dry-run)."""
        cancel_btn = next(
            (e for e in elements if e.enabled and e.resource_id == "com.google.android.gms:id/cancel"),
            None,
        ) or find_exact(elements, "Cancel")
        try:
            if cancel_btn is not None:
                self.screen.tap(cancel_btn)
            else:
                self.screen.press_back()
            time.sleep(0.8)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.phone.force_stop(package, self.user)
        except Exception:  # noqa: BLE001
            pass

    def _stop_if_google_blocked(
        self,
        elements: list[Element],
        *,
        step: str,
        job_id: str,
        before_submit: bool = False,
    ) -> None:
        """Stop immediately with a sanitized dump on CAPTCHA, SMS, 'verify it's you', or password/code walls."""
        if CAPTCHA.matches(elements):
            raise stop_with_dump(
                f"TikTok Google sign-in hit a CAPTCHA on {step}",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step=f"{step}_captcha",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=before_submit,
            )
        text = _norm_screen_text(elements)
        for word in GOOGLE_STOP_WORDS + STOP_WORDS:
            if word == "sms":
                if _SMS_WORD_RE.search(text) is None:
                    continue
            elif word not in text:
                continue
            raise stop_with_dump(
                f"TikTok Google sign-in stopped: {word}",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step=f"{step}_stop",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=before_submit,
            )
        if CODE_FORM.matches(elements):
            raise stop_with_dump(
                "TikTok Google sign-in stopped: unexpected verification code challenge",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step=f"{step}_code_wall",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=before_submit,
            )
        if not _is_google_intro_screen(elements) and not _is_google_consent_screen(elements) and PASSWORD_FORM.matches(elements):
            raise stop_with_dump(
                "TikTok Google sign-in stopped: unexpected password prompt",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step=f"{step}_password_wall",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=before_submit,
            )
        phone_wall_phrases = (
            "phone number",
            "mobile number",
            "add phone",
            "verify phone",
            "link phone",
            "enter a valid phone",
        )
        if (
            not _is_google_intro_screen(elements)
            and not _is_google_chooser_screen(elements)
            and not _is_google_consent_screen(elements)
            and (_is_phone_tab_active(elements) or any(p in text for p in phone_wall_phrases))
        ):
            raise stop_with_dump(
                "TikTok Google sign-in stopped: unexpected phone number verification wall",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step=f"{step}_phone_wall",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=before_submit,
            )

    def _complete_signup_birthday(self, *, job_id: str = "") -> None:
        """Dial an adult birthday on TikTok's signup birthday gate (supports Continue or Next)."""
        for _ in range(3):
            elements = self._without_play_sheet(self.screen.elements())
            if not _is_birthday_screen(elements):
                return
            has_wheels = self._wheel(elements, "Month picker") is not None or self._wheel(elements, "Year picker") is not None
            if has_wheels and not self._adult_birthday(elements):
                raise stop_with_dump(
                    "TikTok birthdate wheels would not dial to an adult year",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="google_birthday_wheels",
                    screen=self.screen,
                    user=self.user,
                    job_id=job_id,
                )
            cur = self.screen.elements()
            button = (
                self._find_action_btn(cur, ("Continue", "Next"))
                or find_exact(cur, "Continue")
                or find_exact(cur, "Next")
            )
            if button is None:
                raise stop_with_dump(
                    "TikTok birthday screen missing tappable Continue/Next button",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="google_birthday_missing_btn",
                    screen=self.screen,
                    user=self.user,
                    job_id=job_id,
                )
            self.screen.tap(button)
            deadline = time.monotonic() + 20.0
            for _poll in range(15):
                time.sleep(1.5)
                if not _is_birthday_screen(self.screen.elements()):
                    return
                if time.monotonic() >= deadline:
                    break
            raise stop_with_dump(
                "TikTok birthday screen did not clear after tapping Continue/Next",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="google_birthday_stuck",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )
        raise stop_with_dump(
            "TikTok birthday screen kept reappearing during Google signup",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="tiktok",
            step="google_birthday_loop",
            screen=self.screen,
            user=self.user,
            job_id=job_id,
        )

    def _advance_welcome_back_for_google(
        self,
        els: list[Element],
        *,
        action: str,
        package: str,
        job_id: str,
    ) -> list[Element]:
        """Leave TikTok's cached Welcome back sheet and reach the auth choice screen with 'Continue with Google'."""
        if action == "signup":
            if not self._tap_signup_entry(els):
                raise stop_with_dump(
                    "TikTok Welcome back screen missing 'Sign up' control",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="google_welcome_missing_signup",
                    screen=self.screen,
                    user=self.user,
                    job_id=job_id,
                    before_submit=True,
                )
            tap_state = {"at": time.monotonic(), "retried": False}

            def _retry_wb_signup(cur: list[Element]) -> None:
                if (
                    not tap_state["retried"]
                    and WELCOME_BACK.matches(cur)
                    and time.monotonic() - tap_state["at"] >= 4.0
                    and self._tap_signup_entry(cur)
                ):
                    tap_state["retried"] = True
                    tap_state["at"] = time.monotonic()

            # "Create an account" asks for the birthday first, then shows the choices (2026-12-24).
            cur = self._wait_until(
                lambda cur: _find_continue_with_google(cur) is not None or _is_birthday_screen(cur),
                timeout_s=20.0,
                step="google_signup_entry",
                package=package,
                secrets=(),
                job_id=job_id,
                before_submit=True,
                on_poll=_retry_wb_signup,
            )
            if _find_continue_with_google(cur) is not None:
                return cur
            self._complete_signup_birthday(job_id=job_id)
            return self._wait_until(
                lambda cur: _find_continue_with_google(cur) is not None,
                timeout_s=30.0,
                step="google_signup_choice",
                package=package,
                secrets=(),
                job_id=job_id,
                before_submit=True,
                on_poll=_retry_wb_signup,
            )

        add_acct = find_exact(els, "Add another account") or find(els, "Add another account")
        if add_acct is None:
            raise stop_with_dump(
                "TikTok Welcome back screen missing 'Add another account'",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="google_welcome_missing_add",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=True,
            )
        self.screen.tap(add_acct)
        tap_state = {"at": time.monotonic(), "retried": False}

        def _retry_wb_add(cur: list[Element]) -> None:
            if not tap_state["retried"] and WELCOME_BACK.matches(cur) and time.monotonic() - tap_state["at"] >= 3.0:
                btn = find_exact(cur, "Add another account") or find(cur, "Add another account")
                if btn is not None:
                    self.screen.tap(btn)
                    tap_state["retried"] = True
                    tap_state["at"] = time.monotonic()

        return self._wait_until(
            lambda cur: _find_continue_with_google(cur) is not None,
            timeout_s=20.0,
            step="google_login_choice",
            package=package,
            secrets=(),
            job_id=job_id,
            before_submit=True,
            on_poll=_retry_wb_add,
        )

    def _ensure_google_choice_mode(
        self,
        els: list[Element],
        *,
        action: str,
        package: str,
        job_id: str,
    ) -> list[Element]:
        """Ensure TikTok's choice screen matches signup vs login before tapping 'Continue with Google'."""
        if action == "signup" and find(els, "Sign up for TikTok") is None and (
            find(els, "Log in to TikTok") is not None
            or find(els, "Don't have an account") is not None
            or find(els, "Don’t have an account") is not None
        ):
            if self._tap_signup_entry(els):
                su_tap = {"at": time.monotonic()}

                def _retry_to_signup(cur: list[Element]) -> None:
                    if time.monotonic() - su_tap["at"] >= 3.0 and self._tap_signup_entry(cur):
                        su_tap["at"] = time.monotonic()

                return self._wait_until(
                    lambda cur: (
                        find(cur, "Sign up for TikTok") is not None
                        or find(cur, "Use phone or email") is not None
                        or find(cur, "Already have an account") is not None
                    )
                    and _find_continue_with_google(cur) is not None,
                    timeout_s=20.0,
                    step="google_login_to_signup_choice",
                    package=package,
                    secrets=(),
                    job_id=job_id,
                    before_submit=True,
                    on_poll=_retry_to_signup,
                )
        elif action in ("login", "switch") and find(els, "Log in to TikTok") is None and (
            find(els, "Sign up for TikTok") is not None or find(els, "Already have an account") is not None
        ):
            if self._tap_login_entry(els):
                li_tap = {"at": time.monotonic()}

                def _retry_to_login(cur: list[Element]) -> None:
                    if time.monotonic() - li_tap["at"] >= 3.0 and self._tap_login_entry(cur):
                        li_tap["at"] = time.monotonic()

                return self._wait_until(
                    lambda cur: (
                        find(cur, "Log in to TikTok") is not None
                        or find(cur, "Use phone / email / username") is not None
                        or find(cur, "Don't have an account") is not None
                        or find(cur, "Don’t have an account") is not None
                    )
                    and _find_continue_with_google(cur) is not None,
                    timeout_s=20.0,
                    step="google_signup_to_login_choice",
                    package=package,
                    secrets=(),
                    job_id=job_id,
                    before_submit=True,
                    on_poll=_retry_to_login,
                )
        return els

    def _google_auth_account(
        self,
        *,
        email: str,
        action: str,
        package: str = TIKTOK,
        dry_run: bool = False,
        switch: bool = False,
        expected_handle: str = "",
        username: str = "",
        display_name: str = "",
        birth_year: int = 2001,
        birth_month: int = 5,
        birth_day: int = 14,
        capture_dir: Path | None = None,
        job_id: str = "",
    ) -> AccountResult:
        """Sign up or log in to TikTok via 'Continue with Google' using the space's Android Google account.

        Never fetches or types a password. Verifies the expected Google account exists in ``self.user``
        before launching TikTok, verifies the GMS chooser row by exact email text, stops safely on
        CAPTCHA/SMS/verify-it's-you/unknown screens, and stops before the GMS select/consent tap in
        ``--dry-run`` so no real account is created and no live session changes.
        """
        t0 = time.monotonic()
        space_google_accounts = require_google_account_in_space(self.phone, self.user, email)
        identity = (
            derive_signup_identity(
                email,
                username=username,
                display_name=display_name,
                birth_year=birth_year,
                birth_month=birth_month,
                birth_day=birth_day,
            )
            if action == "signup"
            else None
        )

        # Stage 1-2: Launch TikTok and navigate to the login/signup choice screen with "Continue with Google".
        choice_els: list[Element] = []
        height = self.screen.size()[1]
        for _attempt in range(2 if (action in ("login", "switch") and switch) else 1):
            self._clean_launch(package)
            self._birthday()

            launch_start = time.monotonic()
            deadline = launch_start + 60.0
            nudged = False
            els: list[Element] = []
            while time.monotonic() < deadline:
                self._dismiss_play_sheet(package)
                els = self.screen.elements()
                if self._dismiss_google_onetap(els, package):
                    continue
                if self._dismiss_keyboard_terms(els):
                    continue
                if self._is_wrong_foreground(els, package):
                    nudged = self._nudge_blank_launch(
                        els,
                        package=package,
                        elapsed_s=max(8.0, time.monotonic() - launch_start),
                        nudged=nudged,
                    )
                    if nudged and time.monotonic() - launch_start >= 16.0:
                        nudged = False  # allow one retry if launcher persists after first relaunch
                    time.sleep(1.5)
                    continue
                self._stop_if_google_blocked(els, step="google_launch", job_id=job_id, before_submit=True)
                nudged = self._nudge_blank_launch(
                    els,
                    package=package,
                    elapsed_s=time.monotonic() - launch_start,
                    nudged=nudged,
                )
                if _find_continue_with_google(els) is not None:
                    break
                agree = find_exact(els, "Agree and continue") or find_exact(els, "Skip") or find_exact(els, "Don't allow")
                if agree is not None and not LANDING.matches(els) and not WELCOME_BACK.matches(els):
                    self.screen.tap(agree)
                    time.sleep(1.5)
                    continue
                if WELCOME_BACK.matches(els) or LANDING.matches(els) or HOME.matches(els) or PROFILE.matches(els):
                    break
                time.sleep(1.2)
            else:
                raise stop_with_dump(
                    "TikTok did not reach landing or feed within 60s",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="google_launch_timeout",
                    screen=self.screen,
                    user=self.user,
                    job_id=job_id,
                    before_submit=True,
                )

            if WELCOME_BACK.matches(els):
                els = self._advance_welcome_back_for_google(els, action=action, package=package, job_id=job_id)

            if _find_continue_with_google(els) is not None or (LANDING.matches(els) and not HOME.matches(els)):
                choice_els = self._ensure_google_choice_mode(els, action=action, package=package, job_id=job_id)
                break

            # Opened on feed or profile: check whether an account is already signed in.
            if not _is_profile_screen(els):
                prof = _find_profile_tab(els, height)
                if prof is not None:
                    self.screen.tap(prof)
                    prof_deadline = time.monotonic() + 24.0
                    last_prof_tap = time.monotonic()
                    prof_taps = 1
                    backed_once = False
                    for _poll in range(16):
                        time.sleep(1.5)
                        els = self.screen.elements()
                        if self._dismiss_play_sheet(package, elements=els):
                            continue
                        if self._dismiss_google_onetap(els, package):
                            continue
                        if (
                            _is_profile_screen(els)
                            or WELCOME_BACK.matches(els)
                            or _find_continue_with_google(els) is not None
                            or find_exact(els, "Sign up") is not None
                            or find_exact(els, "Log in") is not None
                            or any(e.enabled and "sign up" in (e.text or "").lower() for e in non_system_elements(els))
                        ):
                            break
                        if find(els, "For You") is not None and time.monotonic() - last_prof_tap >= 4.0 and prof_taps < 3:
                            if prof_taps == 1 and not backed_once:
                                self.screen.press_back()
                                backed_once = True
                                time.sleep(0.5)
                                els = self.screen.elements()
                            prof_again = _find_profile_tab(els, height)
                            if prof_again is not None:
                                self.screen.tap(prof_again)
                                prof_taps += 1
                                last_prof_tap = time.monotonic()
                        if time.monotonic() >= prof_deadline:
                            break
            if WELCOME_BACK.matches(els):
                els = self._advance_welcome_back_for_google(els, action=action, package=package, job_id=job_id)
                choice_els = self._ensure_google_choice_mode(els, action=action, package=package, job_id=job_id)
                break
            if _find_continue_with_google(els) is not None:
                choice_els = self._ensure_google_choice_mode(els, action=action, package=package, job_id=job_id)
                break
            if find_exact(els, "Profile menu") is not None or (
                _is_profile_screen(els) and _extract_tiktok_handle(els) is not None
            ):
                if action == "signup":
                    err = RobotError("TikTok already has a logged-in account in this space; run logout first before signup")
                    err.before_submit = True  # type: ignore[attr-defined]
                    raise err
                cur_handle = _extract_tiktok_handle(els) or self._read_handle()
                if expected_handle and cur_handle and cur_handle.lstrip("@").lower() == expected_handle.lstrip("@").lower():
                    return AccountResult(
                        ok=True,
                        action=action,
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=True,
                        dry_run=dry_run,
                        handle=cur_handle,
                        stopped_on="already_logged_in",
                        elapsed_s=time.monotonic() - t0,
                    )
                if not switch:
                    err = RobotError("TikTok already has a logged-in account in this space; run logout first (or pass --switch)")
                    err.before_submit = True  # type: ignore[attr-defined]
                    raise err
                if dry_run:
                    lo = self.logout_account(package, email=email, dry_run=True, job_id=job_id)
                    return AccountResult(
                        ok=lo.ok,
                        action="switch",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=True,
                        dry_run=True,
                        handle=cur_handle,
                        stopped_on=f"switch_logout->{lo.stopped_on}",
                        elapsed_s=time.monotonic() - t0,
                    )
                self.logout_account(package, email=email, dry_run=False, job_id=job_id)
                continue

            if not _is_profile_screen(els) and find(els, "For You") is not None:
                raise stop_with_dump(
                    "TikTok stayed on For You feed after tapping Profile",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="google_profile_open_timeout",
                    screen=self.screen,
                    user=self.user,
                    job_id=job_id,
                    before_submit=True,
                )

            # Guest Profile screen: tap Sign up or Log in to reach the choice screen.
            assert not WELCOME_BACK.matches(els), "refusing to tap guest Log in while Welcome back is showing"
            if action == "signup":
                if not self._tap_signup_entry(els):
                    raise stop_with_dump(
                        "TikTok guest profile missing 'Sign up' control",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_guest_missing_signup",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
            else:
                li_btn = find_exact(els, "Log in") or find(els, "Log in")
                if li_btn is not None:
                    self.screen.tap(li_btn)
            choice_els = self._wait_until(
                lambda cur: _find_continue_with_google(cur) is not None,
                timeout_s=20.0,
                step="google_choice_from_profile",
                package=package,
                secrets=(),
                job_id=job_id,
                before_submit=True,
            )
            break

        if capture_dir is not None:
            self._save_clean_fixture(capture_dir / f"tiktok_google_{action}_choice.xml")

        google_btn = _find_continue_with_google(choice_els) or _find_continue_with_google(self.screen.elements())
        if google_btn is None:
            raise stop_with_dump(
                "TikTok auth choice screen missing 'Continue with Google' button",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="google_button_missing",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
                before_submit=True,
            )
        self.screen.tap(google_btn)
        google_tap_at = time.monotonic()

        # Stage 3: Walk GMS intro / account chooser / consent, then TikTok birthday / nickname / profile.
        account_picked = False
        intro_taps = 0
        consent_taps = 0
        saw_signup_step = False
        existing_account_detected = False
        scrolled_chooser = False
        choice_retry_done = False
        cand_idx = 0
        seen_names_tried: set[str] = set()
        last_progress = time.monotonic()
        unknown_polls = 0
        choice_polls = 0
        chooser_wait_polls = 0
        deadline = time.monotonic() + 120.0

        while time.monotonic() < deadline:
            time.sleep(1.2)
            try:
                raw_fore = self.phone.fore_app()
                fore = raw_fore[0] if isinstance(raw_fore, tuple) else str(raw_fore or "")
            except Exception:  # noqa: BLE001
                fore = ""
            if fore != GMS_PACKAGE:
                self._dismiss_play_sheet(package)
            els = self.screen.elements()
            if self._dismiss_keyboard_terms(els):
                last_progress = time.monotonic()
                unknown_polls = 0
                continue

            self._stop_if_google_blocked(els, step="google_signin", job_id=job_id, before_submit=(not account_picked))
            txt = _norm_screen_text(els)

            # 1. GMS first-time "Sign in with Google / How it works" intro sheet
            if _is_google_intro_screen(els, fore):
                unknown_polls = 0
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_google_intro.xml")
                cont = _find_google_consent_button(els)
                if cont is None:
                    raise stop_with_dump(
                        "Google 'Sign in with Google' intro sheet missing Continue button",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_intro_missing_continue",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                if dry_run:
                    self._dismiss_gms_sheet_safely(els, package)
                    return AccountResult(
                        ok=True,
                        action=action,
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="tiktok_google_intro:Continue",
                        elapsed_s=time.monotonic() - t0,
                    )
                if intro_taps >= 2:
                    raise stop_with_dump(
                        "Google 'Sign in with Google' intro sheet did not advance after tapping Continue",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_intro_stuck",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                self.screen.tap(cont)
                intro_taps += 1
                last_progress = time.monotonic()
                continue

            # 2. GMS Account Chooser (1 or 2+ accounts) - verify expected Gmail by exact text
            if _is_google_chooser_screen(els, fore):
                unknown_polls = 0
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_google_chooser.xml")
                row, visible_emails = _find_google_chooser_row(els, email)
                if row is None:
                    if not scrolled_chooser and len(visible_emails) >= 3 and any((e.resource_id or "").endswith(":id/list") for e in els):
                        self.screen.swipe_up()
                        scrolled_chooser = True
                        last_progress = time.monotonic()
                        continue
                    err = stop_with_dump(
                        f"Google account chooser did not list expected account {email} "
                        f"(visible: {', '.join(visible_emails) or 'none'}); refusing to pick another account",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_chooser_wrong_account",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                    self._dismiss_gms_sheet_safely(els, package)
                    raise err
                if dry_run:
                    self._dismiss_gms_sheet_safely(els, package)
                    return AccountResult(
                        ok=True,
                        action=action,
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="tiktok_google_chooser:select_account",
                        elapsed_s=time.monotonic() - t0,
                    )
                if account_picked:
                    chooser_wait_polls += 1
                    if time.monotonic() - last_progress > 20.0 or chooser_wait_polls >= 15:
                        raise stop_with_dump(
                            "Google account chooser stayed open after tapping the expected account",
                            incidents_dir=self.incidents_dir,
                            shots_dir=self.shots_dir,
                            app="tiktok",
                            step="google_chooser_stuck",
                            screen=self.screen,
                            user=self.user,
                            job_id=job_id,
                        )
                else:
                    self.emit({"t": "info", "name": "google_chooser", "email": email, "visible": len(visible_emails)})
                    self.screen.tap(row)
                    account_picked = True
                    chooser_wait_polls = 0
                    last_progress = time.monotonic()
                continue

            # 3. Google OAuth Consent / Single-Account Confirm ("Continue as ...", "Allow", "Continue")
            if _is_google_consent_screen(els, fore):
                unknown_polls = 0
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_google_consent.xml")
                visible_emails = _extract_visible_emails(els)
                if visible_emails and visible_emails != [email.lower()]:
                    err = stop_with_dump(
                        f"Google consent screen shows wrong account ({', '.join(visible_emails)}) "
                        f"instead of expected {email}; refusing to continue",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_consent_wrong_account",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                    self._dismiss_gms_sheet_safely(els, package)
                    raise err
                if not visible_emails and not account_picked and len(space_google_accounts) != 1:
                    err = stop_with_dump(
                        f"Google consent screen hides email address while user {self.user} has "
                        f"{len(space_google_accounts)} Google accounts; refusing to guess",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_consent_ambiguous_account",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                    self._dismiss_gms_sheet_safely(els, package)
                    raise err
                consent_btn = _find_google_consent_button(els)
                if consent_btn is None:
                    unknown_polls += 1
                    continue
                btn_lbl = (consent_btn.text or consent_btn.desc or "Continue").strip()
                if dry_run:
                    self._dismiss_gms_sheet_safely(els, package)
                    return AccountResult(
                        ok=True,
                        action=action,
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on=f"tiktok_google_consent:{btn_lbl}",
                        elapsed_s=time.monotonic() - t0,
                    )
                if consent_taps >= 3:
                    raise stop_with_dump(
                        "Google consent screen repeated more than 3 times without advancing",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_consent_stuck",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                    )
                self.emit({"t": "info", "name": "google_consent", "email": email, "button": btn_lbl})
                self.screen.tap(consent_btn)
                consent_taps += 1
                account_picked = True
                last_progress = time.monotonic()
                continue

            # 4. Still sitting on TikTok's choice screen waiting for GMS to open
            if not account_picked and fore != GMS_PACKAGE and _find_continue_with_google(els) is not None:
                choice_polls += 1
                if not choice_retry_done and (time.monotonic() - google_tap_at >= 4.0 or choice_polls >= 4):
                    retry_btn = _find_continue_with_google(els)
                    if retry_btn is not None:
                        self.screen.tap(retry_btn)
                        choice_retry_done = True
                        google_tap_at = time.monotonic()
                        last_progress = time.monotonic()
                        continue
                if time.monotonic() - google_tap_at >= 18.0 or choice_polls >= 15:
                    raise stop_with_dump(
                        "TikTok did not open the Google sign-in chooser after tapping 'Continue with Google'",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_chooser_timeout",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                continue

            # 5. Explicit existing-account prompt (e.g. Google already linked to a TikTok account)
            if any(
                k in txt
                for k in (
                    "already have a tiktok account",
                    "already linked to an existing",
                    "already associated with an existing",
                    "existing tiktok account",
                )
            ):
                unknown_polls = 0
                login_btn = self._find_action_btn(els, ("Log in", "Continue"))
                if dry_run and login_btn is not None:
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action=action,
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on=f"tiktok_google_existing_account:{login_btn.text or login_btn.desc or 'Log in'}",
                        elapsed_s=time.monotonic() - t0,
                    )
                if login_btn is not None:
                    existing_account_detected = True
                    self.screen.tap(login_btn)
                    last_progress = time.monotonic()
                    continue

            # 6. Post-Google Birthday gate. A sign-up that stopped on the wheels comes back with a box
            # "Add birthday to enjoy TikTok" (2026-12-24); its button opens the wheels again.
            add_birthday = find_exact(els, "Add birthday")
            if add_birthday is not None and action == "signup" and not dry_run:
                unknown_polls = 0
                self.screen.tap(add_birthday)
                last_progress = time.monotonic()
                time.sleep(2.0)
                continue
            if _is_birthday_screen(els):
                unknown_polls = 0
                if action in ("login", "switch"):
                    raise stop_with_dump(
                        f"Google account {email} opened TikTok signup birthday screen during {action}; "
                        "no existing TikTok account is linked (run signup instead)",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_login_no_account",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                    )
                saw_signup_step = True
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_google_signup_birthday.xml")
                self._complete_signup_birthday(job_id=job_id)
                last_progress = time.monotonic()
                deadline = max(deadline, last_progress + 90.0)      # ~25 wheel drags use most of the 120 s
                continue

            # 7. Post-Google Nickname / Username creation screen
            if any(k in txt for k in ("create nickname", "create username", "add your name", "what's your nickname", "nickname")):
                unknown_polls = 0
                if action in ("login", "switch"):
                    raise stop_with_dump(
                        f"Google account {email} opened TikTok signup nickname/username screen during {action}; "
                        "no existing TikTok account is linked (run signup instead)",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_login_no_account",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                    )
                saw_signup_step = True
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "tiktok_google_signup_username.xml")
                final_btn = self._find_action_btn(els, ("Sign up", "Confirm", "Next", "Skip"))
                if dry_run and final_btn is not None:
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action="signup",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on=f"tiktok_signup_final:{final_btn.text or final_btn.desc or 'Confirm'}",
                        elapsed_s=time.monotonic() - t0,
                    )
                assert identity is not None
                if "username" in txt:
                    candidates = identity["username_candidates"]
                    val = str(candidates[min(cand_idx, len(candidates) - 1)])
                    if val not in seen_names_tried:
                        seen_names_tried.add(val)
                        cand_idx += 1
                        self._type_into_field(val, label="Username", package=package, dismiss_google_onetap=False)
                elif find_exact(els, "Confirm") is not None or find_exact(els, "Next") is not None:
                    if not seen_names_tried:
                        seen_names_tried.add(str(identity["display_name"]))
                        self._type_into_field(str(identity["display_name"]), label="Nickname", package=package, dismiss_google_onetap=False)
                self._tap_any(("Confirm", "Sign up", "Next", "Continue", "Skip"), package=package, dismiss_google_onetap=False)
                last_progress = time.monotonic()
                continue

            # 8. Reached logged-in TikTok Feed or Profile (ONLY valid after account_picked and not dry_run!)
            if _is_profile_screen(els) or find(els, "For You") is not None:
                if not account_picked:
                    raise stop_with_dump(
                        "TikTok returned to feed/profile before a Google account was selected; refusing stale/guest session",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="tiktok",
                        step="google_unexpected_feed_before_pick",
                        screen=self.screen,
                        user=self.user,
                        job_id=job_id,
                        before_submit=True,
                    )
                if dry_run:
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action=action,
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="tiktok_google_dry_run_guard",
                        elapsed_s=time.monotonic() - t0,
                    )
                handle = (_extract_tiktok_handle(els) if _is_profile_screen(els) else None) or self._read_handle()
                clean_exp = (expected_handle or "").strip().lstrip("@").lower()
                if clean_exp:
                    clean_act = (handle or "").strip().lstrip("@").lower()
                    if not clean_act or clean_act != clean_exp:
                        raise stop_with_dump(
                            f"TikTok Google sign-in landed on @{clean_act or 'unreadable'}, "
                            f"expected @{clean_exp} for {email}",
                            incidents_dir=self.incidents_dir,
                            shots_dir=self.shots_dir,
                            app="tiktok",
                            step="google_wrong_account_handle",
                            screen=self.screen,
                            user=self.user,
                            job_id=job_id,
                        )
                if action == "signup" and (existing_account_detected or not saw_signup_step):
                    self.emit({"t": "info", "name": "google_existing_account", "email": email, "handle": handle})
                    return AccountResult(
                        ok=handle is not None,
                        action="signup",
                        app="tiktok",
                        user=self.user,
                        email=email,
                        logged_in=handle is not None,
                        dry_run=False,
                        handle=handle,
                        stopped_on="tiktok_google_existing_account" if handle else "tiktok_missing_handle",
                        elapsed_s=time.monotonic() - t0,
                        reason="existing TikTok account linked to Google; logged in instead of signup",
                    )
                stopped = "tiktok_profile" if handle else ("tiktok_feed" if action == "signup" else "tiktok_missing_handle")
                return AccountResult(
                    ok=handle is not None,
                    action=action,
                    app="tiktok",
                    user=self.user,
                    email=email,
                    logged_in=handle is not None,
                    dry_run=False,
                    handle=handle,
                    stopped_on=stopped,
                    elapsed_s=time.monotonic() - t0,
                )

            # 9. Routine benign TikTok onboarding / permission dialogs (ONLY after account_picked, never during dry_run or on GMS)
            if account_picked and not dry_run and fore != GMS_PACKAGE and not _has_gms_elements(els):
                handled_popup = False
                for label in ("Not now", "Don't allow", "Agree and continue", "Later", "Skip"):
                    btn = find_exact(els, label)
                    if btn is not None:
                        self.screen.tap(btn)
                        handled_popup = True
                        last_progress = time.monotonic()
                        unknown_polls = 0
                        break
                if handled_popup:
                    continue

            # 10. Unknown / stalled screen -> stop and save sanitized dump
            unknown_polls += 1
            if time.monotonic() - last_progress > 35.0 or unknown_polls >= 30:
                raise stop_with_dump(
                    "TikTok Google sign-in stalled on unrecognized screen",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="google_unknown_screen",
                    screen=self.screen,
                    user=self.user,
                    job_id=job_id,
                    before_submit=(not account_picked),
                )

        raise stop_with_dump(
            "TikTok Google sign-in did not complete within 120s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="tiktok",
            step="google_signin_timeout",
            screen=self.screen,
            user=self.user,
            job_id=job_id,
            before_submit=(not account_picked),
        )

    # -- screens -----------------------------------------------------------------------------------
    _DATE = re.compile(r"^\s*[A-Za-z]+\s+\d{1,2},\s*(\d{4})\s*$")

    def _birthday(self) -> None:
        """musically's birthdate wall, before anything else: dial the wheels to an adult date.

        The field takes typed text but the wheels are the real input - typing alone leaves Continue
        disabled (measured 2026-11-19). The flow drags a wheel once to initialise them, then the year
        wheel down until the field shows an adult year, presses Continue once and waits for the wall
        to clear (it takes ~8 s) before moving on.
        """
        for _ in range(3):
            time.sleep(1.5)
            elements = self.screen.elements()
            if not BIRTHDAY.matches(elements):
                return
            if not self._adult_birthday(elements):
                raise NeedsHuman("TikTok's birthdate wheels would not dial to an adult year",
                                 self._shot("tiktok-birthday"))
            button = find_exact(self.screen.elements(), "Continue")
            if button is None:
                raise NeedsHuman("TikTok's birthdate Continue is not tappable",
                                 self._shot("tiktok-birthday"))
            self.screen.tap(button)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                time.sleep(1.5)
                if not BIRTHDAY.matches(self.screen.elements()):
                    return              # the wall is accepted; the terms dialog follows in ~8 s
            raise NeedsHuman("TikTok's birthdate wall did not clear after Continue",
                             self._shot("tiktok-birthday"))
        raise NeedsHuman("TikTok's birthdate wall keeps coming back", self._shot("tiktok-birthday"))

    def _adult_birthday(self, elements: list[Element]) -> bool:
        """True once the field shows a date old enough. One drag on any wheel initialises an unset
        wall; one drag on the year wheel is a year older. Every drag is verified by reading the
        field - a wheel that does not move stops the login instead of spinning forever."""
        moved = False
        for _ in range(45):
            elements = self._without_play_sheet(elements)
            before = self._field_year(elements)
            if before is not None and before <= ADULT_YEAR:
                return True
            wheel = self._wheel(elements, "Month picker") if before is None and not moved \
                else self._wheel(elements, "Year picker")
            if wheel is None:
                return False
            self._drag_wheel(wheel)
            moved = True
            time.sleep(1.2)
            elements = self._without_play_sheet(self.screen.elements())
            after = self._field_year(elements)
            if before is not None and after == before:
                return False        # the wheel did not move: a stuck wheel is a human's problem
        return False

    def _without_play_sheet(self, elements: list[Element]) -> list[Element]:
        """The screen without Play's "download additional files" sheet (2026-12-24: it covered the birthday wheels)."""
        if _says_play_sheet(elements) and self._dismiss_play_sheet(elements=elements):
            return self.screen.elements()
        return elements

    def _drag_wheel(self, wheel: Element) -> None:
        """A ~200px drag inside the wheel, downward = older (measured: -1 year per drag)."""
        x1, y1, x2, y2 = wheel.bounds
        centre = x1 + (x2 - x1) // 2
        self.screen.drag(centre, y1 + (y2 - y1) // 4, centre, y1 + 3 * (y2 - y1) // 4, steps=20)

    def _field_year(self, elements: list[Element]) -> int | None:
        for element in elements:
            match = self._DATE.match(element.text or "")
            if match:
                return int(match.group(1))
        return None

    def _wheel(self, elements: list[Element], desc: str) -> Element | None:
        return next((e for e in elements if e.desc == desc and e.enabled), None)

    def _first_run(self, package: str = "") -> None:
        """The whole onboarding, with a deadline: dismiss every first-run gate until the feed.

        musically's measured sequence (2026-11-19): birthdate wall (another method) -> Terms of
        Service dialog ("Agree and continue", ~8 s after Continue) -> the notifications permission
        ("ALLOW" / "DON'T ALLOW" - all caps and a curly apostrophe, so `says` normalises them) ->
        the feed. Interests screens and the swipe tutorial still answer to Skip or a swipe.
        """
        deadline = time.monotonic() + 40
        idle = 0
        landing_seen = 0
        while time.monotonic() < deadline:
            time.sleep(1.5)
            elements = self.screen.elements()
            # Play's "TikTok needs to download additional files" sheet sits over the app until dismissed
            play_sheet = next((e for e in elements if e.enabled and "Dismiss" in (e.desc or "")), None)
            if play_sheet is not None:
                self.screen.tap(play_sheet)
                idle = 0
                landing_seen = 0
                continue
            if self._dismiss_google_onetap(elements, package):
                idle = 0
                landing_seen = 0
                continue
            for label in ("Skip", "Not now", "Don't allow", "Cancel", "Agree and continue"):
                button = find_exact(elements, label)
                if button is not None:
                    self.screen.tap(button)
                    idle = 0
                    landing_seen = 0
                    break
            else:
                if find(elements, "For You") is not None:
                    return
                if LANDING.matches(elements):
                    landing_seen += 1
                    if landing_seen >= 3:
                        return
                    continue
                landing_seen = 0
                idle += 1
                if idle >= 3:      # nothing to dismiss and no feed: the tutorial wants a swipe
                    if package:
                        try:
                            fore, _ = self.phone.fore_app()
                        except Exception:  # noqa: BLE001
                            fore = package
                        if fore and fore != package:
                            self.phone.start_app(package, self.user)
                            idle = 0
                            continue
                    self.screen.swipe_up()
                    idle = 0
        log.warning("tiktok: the first-run screens did not reach the feed in 40 s")

    def _after_password(self, profile_id: str = "", platform: str = "tiktok") -> None:
        """The code screen, the save-login offer, and the things only a human can clear."""
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            time.sleep(1.5)
            elements = self.screen.elements()
            text = " ".join(e.text + " " + e.desc for e in elements).lower()
            if CAPTCHA.matches(elements):
                raise NeedsHuman("TikTok shows a CAPTCHA", self._shot("tiktok-captcha"))
            for word in STOP_WORDS:
                if word in text:
                    raise NeedsHuman(f"TikTok says: {word}", self._shot("tiktok-stop"))
            if profile_id and self._is_verify_password_choice(elements):
                self._enter_verify_password(profile_id, platform)
                continue
            if CODE_FORM.matches(elements):
                self._enter_code()
                continue
            for label in ("Not now", "Skip", "Don't allow", "Later", "Agree and continue"):
                button = find_exact(elements, label)
                if button is not None:
                    self.screen.tap(button)
                    break
            if PROFILE.matches(elements) or find(elements, "For You") is not None:
                return
        raise NeedsHuman("TikTok did not reach the profile in 90 s", self._shot("tiktok-login-timeout"))

    def _is_verify_password_choice(self, elements: list[Element]) -> bool:
        text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower().replace("\u2019", "'")
        return "verify it's really you" in text and find_exact(elements, "Password") is not None

    def _enter_verify_password(self, profile_id: str, platform: str) -> None:
        """Handle TikTok's SparkActivity `Verify it's really you -> Password` WebView."""
        pw_btn = find_exact(self.screen.elements(), "Password")
        if pw_btn is None:
            return
        self.screen.tap(pw_btn)
        deadline = time.monotonic() + 20.0
        elements: list[Element] = []
        while time.monotonic() < deadline:
            time.sleep(1.5)
            elements = self.screen.elements()
            text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower().replace("\u2019", "'")
            if CAPTCHA.matches(elements):
                raise NeedsHuman("TikTok shows a CAPTCHA", self._shot("tiktok-captcha"))
            for word in STOP_WORDS:
                if word in text:
                    raise NeedsHuman(f"TikTok says: {word}", self._shot("tiktok-stop"))
            if "verify it's really you" not in text and ("enter password" in text or "password" in text):
                break
        else:
            raise ScreenTimeout("waited 20 s for TikTok's Verify identity password screen")

        field = find(elements, "Enter password") or next(
            (e for e in elements if e.enabled and e.matches("Password") and e.bounds[1] >= 300),
            None,
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.6)
        self._dismiss_keyboard_terms(self.screen.elements())
        password = self.chameleon.platform_password(profile_id, platform)
        try:
            try:
                self.screen.type_secret(password, index=0)
            except TypeError:  # some test fakes define type_secret(secret) without index
                self.screen.type_secret(password)
        finally:
            del password
        self._dismiss_keyboard_terms(self.screen.elements())
        if hasattr(self.screen, "hide_keyboard"):
            self.screen.hide_keyboard()
        time.sleep(0.5)
        self._tap_any(("Next", "Continue", "Log in", "Verify", "Confirm"))
        time.sleep(3.5)

    def _enter_code(self) -> None:
        """The emailed code. musically's field carries no label and "Resend code" does - so the
        code is typed straight into the screen's editable (index 0), never tapped at by name."""
        code = self.code_provider()
        if not code:
            raise NeedsCode("tiktok")
        digits = re.sub(r"\D", "", code)
        if len(digits) != 6:
            raise NeedsCode("tiktok")
        self.screen.type_text(digits, min_ms=120, max_ms=300)
        time.sleep(2.0)      # a full 6 boxes submits itself

    def _read_handle(self) -> str | None:
        cur = self.screen.elements()
        if _is_profile_screen(cur):
            direct = _extract_tiktok_handle(cur)
            if direct:
                return direct
        try:
            self._tap_profile_tab()
        except ScreenTimeout:
            return None
        deadline = time.monotonic() + 20.0
        last_tap = time.monotonic()
        taps = 1
        height = self.screen.size()[1]
        for _poll in range(16):
            elements = self.screen.elements()
            if self._dismiss_play_sheet(elements=elements):
                time.sleep(1.0)
                continue
            if _is_profile_screen(elements):
                return _extract_tiktok_handle(elements)
            if find(elements, "For You") is not None and time.monotonic() - last_tap >= 4.0 and taps < 3:
                prof = _find_profile_tab(elements, height)
                if prof is not None:
                    self.screen.tap(prof)
                    taps += 1
                    last_tap = time.monotonic()
            if time.monotonic() >= deadline:
                break
            time.sleep(1.2)
        return None

    # -- helpers -----------------------------------------------------------------------------------
    def _tap_profile_tab(self) -> None:
        """The bottom bar's Profile tab: exact label, lower part of the screen only.

        A video author's profile link also says 'profile' and opens someone else's page - the trap
        the post flow already fixed (2026-11-19, musically: the login opened @spryzen.ae instead).
        """
        height = self.screen.size()[1]
        prof = _find_profile_tab(self.screen.elements(), height)
        if prof is not None:
            self.screen.tap(prof)
            return
        raise ScreenTimeout("the Profile tab is not on screen")

    def _dismiss_keyboard_terms(self, elements: list[Element]) -> bool:
        """Dismiss the Emoji Keyboard privacy modal that hijacks EditText focus in fresh spaces."""
        text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower()
        if "emoji keyboard" not in text and "using this keyboard" not in text:
            return False
        agree = (
            find_exact(elements, "Agree And Continue")
            or find(elements, "Agree And Continue")
            or find_exact(elements, "Close")
        )
        if agree is not None:
            self.screen.tap(agree)
            time.sleep(1.5)
            return True
        return False

    def _dismiss_google_onetap(self, elements: list[Element], package: str = "") -> bool:
        """Dismiss Google's One Tap chooser or 'Sign in with Google' sheet when TikTok opens."""
        text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower()
        try:
            fore, _ = self.phone.fore_app()
        except Exception:  # noqa: BLE001
            fore = ""
        has_gms_id = any((e.resource_id or "").startswith("com.google.android.gms:") for e in elements)
        is_legacy_onetap = "choose an account" in text and "to continue to tiktok" in text
        is_gms_sheet = fore == "com.google.android.gms" or (
            has_gms_id and ("sign in with google" in text or "google account" in text or "choose an account" in text)
        )
        if not (is_legacy_onetap or is_gms_sheet):
            return False
        cancel_btn = next(
            (e for e in elements if e.enabled and e.resource_id == "com.google.android.gms:id/cancel"),
            None,
        ) or (find_exact(elements, "Cancel") if fore == "com.google.android.gms" else None)
        if cancel_btn is not None:
            self.screen.tap(cancel_btn)
        else:
            self.screen.press_back()
        time.sleep(1.5)
        if package:
            try:
                fore2, _ = self.phone.fore_app()
            except Exception:  # noqa: BLE001
                fore2 = package
            if fore2 == "com.google.android.gms":
                self.screen.press_back()
                time.sleep(1.2)
                try:
                    fore2, _ = self.phone.fore_app()
                except Exception:  # noqa: BLE001
                    fore2 = package
            if fore2 and fore2 != package:
                self.phone.start_app(package, self.user)
                time.sleep(2.0)
        return True

    def _type_into_field(
        self,
        value: str,
        label: str,
        package: str = "",
        *,
        dismiss_google_onetap: bool = True,
    ) -> None:
        for attempt in range(2):
            self._dismiss_play_sheet(package)
            if dismiss_google_onetap:
                self._dismiss_google_onetap(self.screen.elements(), package)
            self._dismiss_keyboard_terms(self.screen.elements())
            elements = self.screen.elements()
            if self._dismiss_play_sheet(package, elements=elements):
                elements = self.screen.elements()
            # Avoid re-tapping the top "Email / Username" tab (y < 420); tap the lower EditText field if needed.
            field = next(
                (
                    e for e in elements
                    if e.bounds[1] >= 420
                    and "use phone" not in ((e.text or "") + " " + (e.desc or "")).lower()
                    and "learn more" not in ((e.text or "") + " " + (e.desc or "")).lower()
                    and (e.matches(label) or e.matches("email"))
                ),
                None,
            )
            log.debug(
                "tiktok _type_into_field pre-type: label=%s field_bounds=%s phone_tab=%s",
                label,
                field.bounds if field else None,
                _is_phone_tab_active(elements),
            )
            if field is not None:
                self.screen.tap(field)
                time.sleep(0.6)
                self._dismiss_play_sheet(package)
                if dismiss_google_onetap:
                    self._dismiss_google_onetap(self.screen.elements(), package)
                self._dismiss_keyboard_terms(self.screen.elements())
            post_tap = self.screen.elements()
            log.debug(
                "tiktok _type_into_field after-tap: label=%s phone_tab=%s",
                label,
                _is_phone_tab_active(post_tap),
            )
            self.screen.type_text(value, min_ms=60, max_ms=160)
            post_type = self.screen.elements()
            if self._dismiss_play_sheet(package, elements=post_type) and attempt == 0:
                continue
            self._dismiss_keyboard_terms(post_type)
            if hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
            return

    def _find_top_tab(self, els: list[Element], labels: tuple[str, ...]) -> Element | None:
        """Pick the clickable top tab control above y=450 matching one of `labels`."""
        matches: list[Element] = []
        for elem in non_system_elements(els):
            if not elem.enabled or elem.bounds[1] >= 450:
                continue
            for lbl in labels:
                if elem.says(lbl) if lbl.strip().lower() == "email" else elem.matches(lbl):
                    matches.append(elem)
                    break
        clickable = next((e for e in matches if e.clickable), None)
        return clickable if clickable is not None else (matches[0] if matches else None)

    def _find_action_btn(
        self,
        els: list[Element],
        labels: tuple[str, ...],
        *,
        include_disabled: bool = False,
    ) -> Element | None:
        """Find a body-area button for `labels`, ignoring top-bar titles (y < 300 on real screens)."""
        matches: list[Element] = []
        for elem in non_system_elements(els):
            if not include_disabled and not elem.enabled:
                continue
            if elem.bounds != (0, 0, 0, 0) and elem.bounds[1] < 300:
                continue
            if any(elem.says(lbl) for lbl in labels):
                matches.append(elem)
        clickable = next((e for e in matches if e.clickable), None)
        return clickable if clickable is not None else (matches[0] if matches else None)

    def _tap_any(
        self,
        labels: tuple[str, ...],
        package: str = "",
        *,
        dismiss_google_onetap: bool = True,
    ) -> None:
        for attempt in range(10):
            elements = self.screen.elements()
            if self._dismiss_play_sheet(package, elements=elements):
                continue
            if self._dismiss_keyboard_terms(elements):
                continue
            if dismiss_google_onetap and self._dismiss_google_onetap(elements, package):
                continue
            agree = find_exact(elements, "Agree and continue")
            if agree is not None:
                self.screen.tap(agree)
                time.sleep(1.5)
                continue
            for label in labels:
                button = self._find_action_btn(elements, (label,))
                if button is None:
                    button = next(
                        (
                            e for e in non_system_elements(elements)
                            if e.enabled and (e.bounds == (0, 0, 0, 0) or e.bounds[1] >= 280) and e.matches(label)
                        ),
                        None,
                    )
                if button is None and label not in ("Sign up", "Log in"):
                    button = find(elements, label)
                if button is not None:
                    if label in ("Continue", "Next", "Log in") and hasattr(self.screen, "hide_keyboard") and button.bounds[1] > 1400:
                        self.screen.hide_keyboard()
                        time.sleep(0.5)
                        refreshed = self._find_action_btn(self.screen.elements(), (label,)) or (
                            find(self.screen.elements(), label) if label not in ("Sign up", "Log in") else None
                        )
                        if refreshed is not None:
                            button = refreshed
                    self.screen.tap(button)
                    return
            if attempt < 9:
                time.sleep(1.0)
        raise RuntimeError(f"none of {labels} is on screen")

    def _guard_screen(self, elements: list[Element], where: str) -> None:
        if CAPTCHA.matches(elements):
            raise NeedsHuman(f"a CAPTCHA on {where}", self._shot("tiktok-captcha"))

    def _shot(self, name: str) -> str | None:
        if not self.shots_dir:
            return None
        path = self.shots_dir / f"{name}-{int(time.time())}.png"
        try:
            self.screen.screenshot(path)
            return str(path)
        except Exception:  # noqa: BLE001
            return None

    def _clean_launch(self, package: str) -> None:
        from ..post.permissions import grant_all

        grant_all(self.phone, package, self.user)
        for stale in ("com.android.settings", "com.android.vending", "com.google.android.gm", package):
            try:
                self.phone.force_stop(stale, self.user)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.0)
        self.phone.start_app(package, self.user)

    def _dismiss_play_sheet(self, package: str = "", elements: list[Element] | None = None) -> bool:
        dismissed = False
        fore = ""
        for i in range(3):
            els = elements if (i == 0 and elements is not None) else self.screen.elements()
            try:
                fore, _ = self.phone.fore_app()
            except Exception:  # noqa: BLE001
                fore = ""
            if _says_play_sheet(els) or fore == PLAY_PACKAGE:
                dismissed = True
                btn = _dismiss_control(els)
                if btn is not None:
                    self.screen.tap(btn)
                else:
                    self.screen.press_back()
                time.sleep(1.5)
                continue
            return dismissed
        if fore == PLAY_PACKAGE:
            try:
                self.phone.force_stop(PLAY_PACKAGE, self.user)
            except Exception:  # noqa: BLE001
                pass
            if package:
                self.phone.start_app(package, self.user)
                time.sleep(2.0)
        return True

    def _wait_until(
        self,
        pred: Callable[[list[Element]], object],
        *,
        timeout_s: float,
        step: str,
        package: str,
        secrets: tuple[str, ...],
        job_id: str,
        before_submit: bool = False,
        on_poll: Callable[[list[Element]], object] | None = None,
        dismiss_google_onetap: bool = True,
    ) -> list[Element]:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self._dismiss_play_sheet(package)
            els = self.screen.elements()
            if dismiss_google_onetap and self._dismiss_google_onetap(els, package):
                continue
            self._dismiss_keyboard_terms(els)
            self._stop_if_blocked(els, step=step, secrets=secrets, job_id=job_id)
            if pred(els):
                return els
            if on_poll is not None:
                on_poll(els)
            time.sleep(1.2)
        raise stop_with_dump(
            f"TikTok timed out waiting for {step} ({timeout_s:.0f}s)",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="tiktok",
            step=step,
            screen=self.screen,
            user=self.user,
            secrets=secrets,
            job_id=job_id,
            before_submit=before_submit,
        )

    def _require_field_contains(self, value: str) -> None:
        focused = (self.screen.focused_text() or "").strip().lower()
        page = " ".join(e.text or "" for e in self.screen.elements()).lower()
        if value.lower() not in (focused + " " + page):
            raise RuntimeError(f"TikTok field stayed empty after typing {value[:3]}***; aborting submit")

    def _guard_not_phone_tab(self, *, secrets: tuple[str, ...], job_id: str) -> None:
        if _is_phone_tab_active(self.screen.elements()):
            raise stop_with_dump(
                "TikTok reverted to the Phone tab while typing email; aborting before submit",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="email_tab_reverted_to_phone",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
                before_submit=True,
            )

    def _stop_if_blocked(
        self,
        elements: list[Element],
        *,
        step: str,
        secrets: tuple[str, ...],
        job_id: str,
        allow_phone_wall: bool = False,
    ) -> None:
        if CAPTCHA.matches(elements):
            raise stop_with_dump(
                f"TikTok shows a CAPTCHA on {step}",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step=f"{step}_captcha",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
            )
        text = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(elements)).lower()
        on_phone_email_tabs = find_exact(elements, "Email") is not None and (
            find(elements, "Phone number") is not None or find_exact(elements, "Phone") is not None
        )
        phone_wall_words = (
            "your phone number",
            "link your phone number",
            "add your phone number",
            "enter your phone number",
            "phone number verification",
            "verify your phone number",
        )
        extra = (
            "already registered",
            "already in use",
            "phone number verification",
            "verify your phone number",
            "link your phone number",
            "add your phone number",
            "enter your phone number",
            "selfie",
            "video selfie",
        )
        for word in STOP_WORDS + extra:
            if word in text:
                if word == "enter your phone number" and on_phone_email_tabs:
                    continue
                if allow_phone_wall and word in phone_wall_words:
                    continue
                if word == "sms":
                    if on_phone_email_tabs or "use email" in text:
                        continue
                    if not any(p in text for p in ("send code via sms", "via sms", "sms code", "sms verification")):
                        continue
                raise stop_with_dump(
                    f"TikTok says: {word}",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step=f"{step}_stop",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )

    def _handle_signup_phone_wall(
        self,
        elements: list[Element],
        *,
        country: str,
        prefix: str,
        phone_secret: Secret,
        email: str,
        package: str,
        dry_run: bool,
        secrets: tuple[str, ...],
        job_id: str,
        t0: float,
    ) -> AccountResult | None:
        """Fill fallback country code and phone number on TikTok's phone-number wall."""
        has_prefix = any((e.text or "").strip() == prefix for e in non_system_elements(elements))
        if not has_prefix:
            picker_btn = (
                next((e for e in non_system_elements(elements) if e.enabled and e.clickable and e.resource_id.endswith(":id/r_l")), None)
                or find(elements, "+1")
                or find(elements, "US")
                or find(elements, "Down")
            )
            if picker_btn is None:
                raise stop_with_dump(
                    "TikTok phone wall missing country code selector",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_phone_country_btn_missing",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )
            self.screen.tap(picker_btn)
            picker_deadline = time.monotonic() + 10.0
            picker_els: list[Element] = []
            while time.monotonic() < picker_deadline:
                picker_els = self.screen.elements()
                if (
                    find(picker_els, country) is not None
                    or find(picker_els, prefix) is not None
                    or find(picker_els, "Search") is not None
                ):
                    break
                time.sleep(1.0)
            else:
                raise stop_with_dump(
                    "TikTok country picker did not open within 10s",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_phone_picker_timeout",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )
            if find(picker_els, country) is None and find(picker_els, prefix) is None:
                search_el = find(picker_els, "Search")
                if search_el is not None:
                    self.screen.tap(search_el)
                    time.sleep(0.4)
                    self.screen.type_text(country, min_ms=50, max_ms=130, index=0)
                    time.sleep(1.0)
            c_els = self.screen.elements()
            country_item = find(c_els, country) or find(c_els, prefix)
            if country_item is None:
                raise stop_with_dump(
                    f"TikTok country picker could not find {country} ({prefix})",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_phone_country_missing",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )
            self.screen.tap(country_item)
            back_deadline = time.monotonic() + 8.0
            while time.monotonic() < back_deadline:
                r_els = self.screen.elements()
                if find(r_els, "Enter phone number") is not None or find(r_els, "Phone number") is not None:
                    break
                time.sleep(0.8)
            else:
                raise stop_with_dump(
                    f"TikTok did not return to phone wall after picking {country}",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_phone_return_timeout",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )

        els = self.screen.elements()
        num_field = find(els, "Enter phone number") or find(els, "Phone number")
        if num_field is not None:
            self.screen.tap(num_field)
            time.sleep(0.5)
            self._dismiss_keyboard_terms(self.screen.elements())
        try:
            self.screen.type_secret(phone_secret, index=0)
        except TypeError:
            self.screen.type_secret(phone_secret)
        self._dismiss_keyboard_terms(self.screen.elements())
        if hasattr(self.screen, "hide_keyboard"):
            self.screen.hide_keyboard()

        if dry_run:
            cur = self.screen.elements()
            btn = self._find_action_btn(cur, ("Continue", "Send code", "Next"), include_disabled=True)
            if btn is None:
                raise stop_with_dump(
                    "TikTok phone wall missing Continue button during dry-run",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_phone_missing_continue",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                    take_shot=False,
                )
            self.phone.force_stop(package, self.user)
            return AccountResult(
                ok=True,
                action="signup",
                app="tiktok",
                user=self.user,
                email=email,
                logged_in=False,
                dry_run=True,
                stopped_on=f"tiktok_signup_phone_wall:{btn.text or btn.desc or 'Continue'}",
                elapsed_s=time.monotonic() - t0,
            )

        self._tap_any(("Continue", "Send code", "Next"))
        code_deadline = time.monotonic() + 15.0
        while time.monotonic() < code_deadline:
            time.sleep(1.2)
            c_els = self.screen.elements()
            if CAPTCHA.matches(c_els):
                raise stop_with_dump(
                    "TikTok shows a CAPTCHA after phone submission",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="tiktok",
                    step="signup_phone_captcha",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )
            if CODE_FORM.matches(c_els):
                break
        else:
            raise stop_with_dump(
                "TikTok did not advance to SMS code screen after phone submission",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="signup_phone_code_timeout",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
            )

        raw = (self.code_provider() or "").strip() if self.code_provider else ""
        digits = re.sub(r"\D", "", raw)
        if len(digits) != 6:
            raise NeedsCode("tiktok")
        code_els = self.screen.elements()
        code_box = next(
            (
                e
                for e in non_system_elements(code_els)
                if e.enabled and e.clickable and 650 <= e.bounds[1] <= 900 and (e.bounds[2] - e.bounds[0]) >= 500
            ),
            None,
        )
        if code_box is not None:
            self.screen.tap(code_box)
            time.sleep(0.5)
            self._dismiss_keyboard_terms(self.screen.elements())
        self.screen.type_text(digits, min_ms=120, max_ms=300)
        time.sleep(2.5)
        return None

    def _handle_verify_password_choice(
        self,
        secret: Secret | None,
        *,
        profile_id: str,
        platform: str,
        dry_run: bool,
        secrets: tuple[str, ...],
        job_id: str,
    ) -> str | None:
        pw_btn = find_exact(self.screen.elements(), "Password")
        if pw_btn is not None:
            self.screen.tap(pw_btn)
        deadline = time.monotonic() + 20.0
        els: list[Element] = []
        while time.monotonic() < deadline:
            time.sleep(1.2)
            els = self.screen.elements()
            self._stop_if_blocked(els, step="verify_password", secrets=secrets, job_id=job_id)
            txt = " ".join((e.text or "") + " " + (e.desc or "") for e in els).lower().replace("\u2019", "'")
            if "verify it's really you" not in txt and ("enter password" in txt or "password" in txt):
                break
        else:
            raise stop_with_dump(
                "TikTok Verify identity password form did not appear",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="tiktok",
                step="verify_password_timeout",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
            )

        field = find(els, "Enter password") or next(
            (e for e in els if e.enabled and e.matches("Password") and e.bounds[1] >= 300),
            None,
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.5)
        self._dismiss_keyboard_terms(self.screen.elements())
        pw = secret if secret is not None else self.chameleon.platform_password(profile_id, platform)  # type: ignore[union-attr]
        try:
            try:
                self.screen.type_secret(pw, index=0)
            except TypeError:
                self.screen.type_secret(pw)
        finally:
            del pw
        self._dismiss_keyboard_terms(self.screen.elements())
        if hasattr(self.screen, "hide_keyboard"):
            self.screen.hide_keyboard()
        time.sleep(0.5)
        if dry_run:
            cur = self.screen.elements()
            nxt = find(cur, "Next") or find(cur, "Continue") or find(cur, "Log in") or find(cur, "Confirm")
            return f"tiktok_verify_password:{(nxt.text or nxt.desc or 'Next') if nxt else 'Next'}"
        self._tap_any(("Next", "Continue", "Log in", "Verify", "Confirm"))
        time.sleep(3.5)
        return None

    def _enter_code_for_account(self, email: str, existing_codes: set[str], package: str = TIKTOK) -> None:
        cp = self.code_provider if self.code_provider else None
        raw_override = ""
        if cp is not None:
            raw_override = (cp() or "").strip()
        digits = raw_override if re.fullmatch(r"\d{6}", raw_override) else ""
        if len(digits) != 6:
            digits = code_reader_for_email(email).poll_fresh_code(
                self.phone,
                user=self.user,
                email=email,
                app="tiktok",
                existing=existing_codes,
                dry_run=False,
                wait_s=75.0,
                emit=self.emit,
                screen=self.screen,
                return_package=package,
            )
        if len(digits) != 6:
            raise NeedsCode("tiktok")
        els = self.screen.elements()
        if not CODE_FORM.matches(els):
            raise RuntimeError("TikTok verification code screen was lost while reading verification code")
        code_box = next(
            (
                e
                for e in non_system_elements(els)
                if e.enabled
                and e.clickable
                and 650 <= e.bounds[1] <= 900
                and (e.bounds[2] - e.bounds[0]) >= 500
                and not e.says("Resend code")
            ),
            None,
        )
        if code_box is not None:
            self.screen.tap(code_box)
            time.sleep(0.5)
            self._dismiss_keyboard_terms(self.screen.elements())
        self.screen.type_text(digits, min_ms=120, max_ms=300)
        time.sleep(2.5)

    def _after_password_account(
        self,
        secret: Secret | None,
        email: str,
        existing_codes: set[str],
        *,
        profile_id: str,
        package: str = TIKTOK,
        secrets: tuple[str, ...],
        job_id: str,
    ) -> None:
        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            time.sleep(1.5)
            self._dismiss_play_sheet()
            els = self.screen.elements()
            self._stop_if_blocked(els, step="after_password", secrets=secrets, job_id=job_id)
            if self._is_verify_password_choice(els):
                self._handle_verify_password_choice(
                    secret,
                    profile_id=profile_id,
                    platform="tiktok",
                    dry_run=False,
                    secrets=secrets,
                    job_id=job_id,
                )
                continue
            if CODE_FORM.matches(els):
                self._enter_code_for_account(email, existing_codes, package=package)
                continue
            for label in ("Not now", "Skip", "Don't allow", "Later", "Agree and continue"):
                btn = find_exact(els, label)
                if btn is not None:
                    self.screen.tap(btn)
                    break
            if PROFILE.matches(els) or find(els, "For You") is not None:
                return
        raise stop_with_dump(
            "TikTok did not reach profile or feed within 90s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="tiktok",
            step="after_password_timeout",
            screen=self.screen,
            user=self.user,
            secrets=secrets,
            job_id=job_id,
        )

    def _save_clean_fixture(self, dest: Path, secrets: tuple[str, ...] = ()) -> None:
        try:
            xml = getattr(self.screen, "last_xml", "") or self.screen.dump_xml()
            if xml.strip():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(sanitize_hierarchy_xml(xml, secrets), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

"""Signing a brand's Google account in, in a space, for YouTube (PLAN section 5.6).

The plan's order: Settings -> Passwords & accounts -> Add account -> Google -> email -> password ->
possible checks -> "I agree" -> the services screen (Backup off, Location off) -> done. Then
YouTube's avatar is checked to be the brand's channel.

Honest note: the signatures follow the plan's description of Google's screens. Google's checks are
the strictest of the three platforms and the plan itself says a code's destination is unknown until
it appears; anything the robot cannot finish alone (a code to a place it cannot read, a "couldn't
sign you in") stops with NeedsHuman, exactly as the plan orders (section 5.4).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..adb import Phone, _is_fatal_adb_guard
from ..errors import NeedsCode, NeedsHuman, RobotError
from ..log import Secret
from ..secrets import Chameleon
from ..ui import Element, Screen, ScreenTimeout, Signature, find, find_exact, wait_for
from .common import AccountResult, stop_with_dump, sync_gmail_inbox
from .devloop import is_devloop_email

log = logging.getLogger("robotapp")

YOUTUBE = "com.google.android.youtube"
GMAIL = "com.google.android.gm"
GMS = "com.google.android.gms"

SETTINGS_ACCOUNTS = Signature("accounts in settings", any_of=("Passwords & accounts", "Accounts", "Add account"))
GOOGLE_PICK = Signature("pick an account type", any_of=("Google", "Other", "Email"))
EMAIL_FORM = Signature("google email", any_of=("Sign in", "Email or phone", "your Google Account"))
PASSWORD_FORM = Signature("google password", any_of=("Enter your password", "password", "Welcome"))
CODE_FORM = Signature("google code", any_of=("Verify it", "2-Step Verification", "code", "Get a code"))
TERMS = Signature("google terms", any_of=("I agree", "Google Terms of Service", "Accept"))
SERVICES = Signature("google services", any_of=("Backup to Google Drive", "Google services", "Web & App Activity"))
DONE = Signature(
    "google done",
    any_of=("Account added", "signed in", "Done", "Set up", "Account sync", "Remove account"),
)

CAPTCHA = Signature("captcha", any_of=("Confirm you're human", "Slide to verify", "Verify you are human",
                                       "puzzle", "Rotate the image", "drag the slider"))

APPROVAL_WAIT_S = 300.0  # how long the account's owner gets to tap Yes on their phone
ADVANCE_WAIT_S = 30.0  # how long Google may load after Next

# Only what the robot can finish alone; anything else asks for the user (section 5.6).
STOP_WORDS = (
    "couldn't sign you in",
    "couldn't find your google account",
    "enter a password",
    "wrong password",
    "too many attempts",
    "try again later",
    "this device isn't recognized",
    "couldn't create a profile",
    "verify it's you",
    "your account has been disabled",
    "tap yes on your",
    "use your phone",
    "selfie",
    "video selfie",
    "government id",
)


@dataclass
class LoginResult:
    channel: str | None
    logged_in: bool
    reason: str | None = None


class GoogleLogin:
    def __init__(
        self,
        phone: Phone,
        screen: Screen,
        chameleon: Chameleon,
        emit=None,
        shots_dir: Path | None = None,
        code_provider: Callable[[], str] | None = None,
    ) -> None:
        self.phone = phone
        self.screen = screen
        self.chameleon = chameleon
        self.emit = emit or (lambda event: None)
        self.shots_dir = shots_dir
        self.code_provider = code_provider or (lambda: "")
        self.channel: str | None = None

    def login(self, email: str, email_account_id: str, user: int) -> LoginResult:
        """Add the brand's Google account to a space, for YouTube. Never types the Gmail password
        anywhere but Google's own password field."""
        if is_devloop_email(email):
            raise RobotError(f"Google login requires a Google/Gmail account, not @devloop.store ({email})")
        if not self._account_present(user, email):
            self.phone.force_stop(GMS, user)
            self.phone.force_stop("com.android.settings", user)
            time.sleep(1.0)
            self._open_accounts(user)
            self._add_google_account(email)
            self._password(email_account_id)
            self._after_password()
        channel = self._check_channel(user)
        return LoginResult(channel=channel, logged_in=channel is not None)

    def add_account(
        self,
        email: str,
        secret: Secret | None,
        user: int,
        *,
        email_account_id: str = "",
        dry_run: bool = False,
        incidents_dir: Path | None = None,
        job_id: str = "",
    ) -> AccountResult:
        """Add `email` to Android's AccountManager in `user`, and prime Gmail notifications."""
        if is_devloop_email(email):
            raise RobotError(f"Google account add requires a Google/Gmail account, not @devloop.store ({email})")
        t0 = time.monotonic()
        if self._account_present(user, email):
            if not dry_run:
                ensure_gmail_ready(self.phone, self.screen, user, email, emit=self.emit)
            return AccountResult(
                ok=True,
                action="google-add",
                app="google",
                user=user,
                email=email,
                logged_in=True,
                dry_run=dry_run,
                stopped_on="already_present",
                elapsed_s=time.monotonic() - t0,
            )

        for pkg in (GMS, "com.android.settings", "com.android.vending"):
            try:
                self.phone.force_stop(pkg, user)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.0)

        self._open_google_account_picker(user, incidents_dir=incidents_dir, job_id=job_id)
        self._enter_google_email(email, user=user, incidents_dir=incidents_dir, job_id=job_id)
        elements = self.screen.elements()
        if CAPTCHA.matches(elements):
            raise stop_with_dump(
                "Google shows a CAPTCHA before the password",
                incidents_dir=incidents_dir,
                shots_dir=self.shots_dir,
                app="google",
                step="captcha",
                screen=self.screen,
                user=user,
                job_id=job_id,
                take_shot=False,
            )

        field = (
            next((e for e in elements if e.resource_id == "password"), None)
            or find(elements, "Enter your password")
            or find(elements, "password")
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.6)
            self._dismiss_keyboard_terms(self.screen.elements())

        pw = secret if secret is not None else self.chameleon.email_password(email_account_id)
        try:
            self.screen.type_secret(pw, index=0)
        finally:
            del pw
        time.sleep(0.8)
        self._dismiss_keyboard_terms(self.screen.elements())

        if dry_run:
            cur = self.screen.elements()
            nxt = find_exact(cur, "Next") or find(cur, "Next") or find_exact(cur, "Continue")
            if nxt is None and hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
                time.sleep(0.5)
                cur = self.screen.elements()
                nxt = find_exact(cur, "Next") or find(cur, "Next") or find_exact(cur, "Continue")
            if nxt is None:
                raise stop_with_dump(
                    "Google password form loaded without Next button during dry-run",
                    incidents_dir=incidents_dir,
                    shots_dir=self.shots_dir,
                    app="google",
                    step="password_missing_next",
                    screen=self.screen,
                    user=user,
                    job_id=job_id,
                    take_shot=False,
                )
            for pkg in (GMS, "com.android.settings"):
                try:
                    self.phone.force_stop(pkg, user)
                except Exception:  # noqa: BLE001
                    pass
            return AccountResult(
                ok=True,
                action="google-add",
                app="google",
                user=user,
                email=email,
                logged_in=False,
                dry_run=True,
                stopped_on="google_password_form:Next",
                elapsed_s=time.monotonic() - t0,
            )

        self._advance("google password")
        self._after_password()
        if not self._account_present(user, email):
            raise stop_with_dump(
                f"Google sign-in finished UI steps but {email} is absent from AccountManager",
                incidents_dir=incidents_dir,
                shots_dir=self.shots_dir,
                app="google",
                step="account_missing_after_signin",
                screen=self.screen,
                user=user,
                job_id=job_id,
            )
        ensure_gmail_ready(self.phone, self.screen, user, email, emit=self.emit)
        return AccountResult(
            ok=True,
            action="google-add",
            app="google",
            user=user,
            email=email,
            logged_in=True,
            dry_run=False,
            stopped_on="google_account_added",
            elapsed_s=time.monotonic() - t0,
        )

    def _open_google_account_picker(
        self,
        user: int,
        *,
        incidents_dir: Path | None = None,
        job_id: str = "",
    ) -> None:
        """Open Users & Accounts -> Add account and wait for 'Add An Account' picker."""
        self.phone.shell(f"am start --user {user} -a android.settings.SYNC_SETTINGS", timeout=30)
        try:
            elements = wait_for(self.screen, SETTINGS_ACCOUNTS, 30)
        except ScreenTimeout:
            self.phone.shell(f"am start --user {user} -a android.settings.SETTINGS", timeout=30)
            elements = wait_for(self.screen, SETTINGS_ACCOUNTS, 30)
        add = find_exact(elements, "Add account") or find(elements, "Add account")
        if add is None:
            self.screen.swipe_up()
            time.sleep(1.0)
            add = find_exact(self.screen.elements(), "Add account") or find(self.screen.elements(), "Add account")
        if add is None:
            raise stop_with_dump(
                "'Add account' is not in Settings",
                incidents_dir=incidents_dir,
                shots_dir=self.shots_dir,
                app="google",
                step="settings_missing_add",
                screen=self.screen,
                user=user,
                job_id=job_id,
            )
        self.screen.tap(add)
        last_tap = time.monotonic()
        retried = False
        deadline = time.monotonic() + 18.0
        while time.monotonic() < deadline:
            time.sleep(1.2)
            els = self.screen.elements()
            if find(els, "Add An Account") is not None or (
                find(els, "Add account") is None and find_exact(els, "Google") is not None
            ):
                return
            if not retried and time.monotonic() - last_tap >= 4.0:
                add_again = find_exact(els, "Add account") or find(els, "Add account")
                if add_again is not None:
                    self.screen.tap(add_again)
                    retried = True
                    last_tap = time.monotonic()
        raise stop_with_dump(
            "Android Settings stayed on Users & Accounts instead of opening 'Add An Account' picker",
            incidents_dir=incidents_dir,
            shots_dir=self.shots_dir,
            app="google",
            step="account_picker_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
        )

    def _enter_google_email(
        self,
        email: str,
        *,
        user: int = 0,
        incidents_dir: Path | None = None,
        job_id: str = "",
    ) -> None:
        """Select 'Google' on 'Add An Account' and submit the email form."""
        els = self.screen.elements()
        google = find_exact(els, "Google") or find(els, "Google")
        if google is None:
            raise stop_with_dump(
                "'Google' is not listed on the 'Add An Account' picker",
                incidents_dir=incidents_dir,
                shots_dir=self.shots_dir,
                app="google",
                step="picker_missing_google",
                screen=self.screen,
                job_id=job_id,
            )
        self.screen.tap(google)
        last_tap = time.monotonic()
        retried = False
        reopened = 0
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if EMAIL_FORM.matches(els) and (
                next((e for e in els if e.resource_id == "identifierId"), None) is not None
                or find_exact(els, "Email or phone") is not None
                or find(els, "Email or phone") is not None
            ):
                break
            text = " ".join((e.text or "") + " " + (e.desc or "") for e in els).lower()
            if "something went wrong" in text or "please go back and try again" in text:
                raise stop_with_dump(
                    "Google says: something went wrong",
                    incidents_dir=incidents_dir,
                    shots_dir=self.shots_dir,
                    app="google",
                    step="google_error",
                    screen=self.screen,
                    job_id=job_id,
                )
            if not retried and time.monotonic() - last_tap >= 5.0 and find(els, "Add An Account") is not None:
                g_again = find_exact(els, "Google") or find(els, "Google")
                if g_again is not None:
                    self.screen.tap(g_again)
                    retried = True
                    last_tap = time.monotonic()
            # Google Play services can die right after the force-stop in add_account (2026-12-24); Android then
            # closes the sign-in window and Settings is back. Nothing was sent to Google yet, so open it again.
            if (
                reopened < 2 and time.monotonic() - last_tap >= 5.0
                and find(els, "Add An Account") is None and find_exact(els, "Add account") is not None
            ):
                reopened += 1
                self._open_google_account_picker(user, incidents_dir=incidents_dir, job_id=job_id)
                picker = self.screen.elements()
                g_again = find_exact(picker, "Google") or find(picker, "Google")
                if g_again is not None:
                    self.screen.tap(g_again)
                last_tap = time.monotonic()
                deadline = last_tap + 60.0
            time.sleep(1.5)
        else:
            raise stop_with_dump(
                "Timed out waiting for Google email entry form",
                incidents_dir=incidents_dir,
                shots_dir=self.shots_dir,
                app="google",
                step="email_form_timeout",
                screen=self.screen,
                job_id=job_id,
            )

        field = (
            next((e for e in els if e.resource_id == "identifierId"), None)
            or find_exact(els, "Email or phone")
            or find(els, "Email or phone")
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.6)
            self._dismiss_keyboard_terms(self.screen.elements())
        self.screen.type_text(email, min_ms=60, max_ms=160)
        self._dismiss_keyboard_terms(self.screen.elements())
        self._require_typed(email)
        self._advance("google email")
        wait_for(self.screen, PASSWORD_FORM, 45)

    def _account_present(self, user: int, email: str) -> bool:
        """True when `email` is already signed into Android's AccountManager for `user`."""
        try:
            out = self.phone.shell("dumpsys account", timeout=20)
        except Exception:  # noqa: BLE001
            return False
        in_user = False
        needle = f"account {{name={email.lower()}, type=com.google}}"
        for raw in out.splitlines():
            stripped = raw.strip()
            if stripped.startswith("User UserInfo{"):
                in_user = stripped.startswith(f"User UserInfo{{{user}:")
                continue
            if in_user and needle in stripped.lower():
                return True
        return False

    # -- the settings walk -----------------------------------------------------------------------
    def _open_accounts(self, user: int) -> None:
        """Settings -> Passwords & accounts, over the settings activity (no launcher icon)."""
        self.phone.shell(f"am start --user {user} -a android.settings.SYNC_SETTINGS", timeout=30)
        try:
            elements = wait_for(self.screen, SETTINGS_ACCOUNTS, 30)
        except ScreenTimeout:
            # Some builds call the page just "Accounts" under a different settings action.
            self.phone.shell(f"am start --user {user} -a android.settings.SETTINGS", timeout=30)
            elements = wait_for(self.screen, SETTINGS_ACCOUNTS, 30)
        add = find_exact(elements, "Add account") or find(elements, "Add account")
        if add is None:
            # The list may need a scroll to reach "Add account".
            self.screen.swipe_up()
            time.sleep(1.0)
            add = find_exact(self.screen.elements(), "Add account") or find(self.screen.elements(), "Add account")
        if add is None:
            raise RuntimeError("'Add account' is not in Settings")
        self.screen.tap(add)
        wait_for(self.screen, GOOGLE_PICK, 30)

    def _add_google_account(self, email: str) -> None:
        elements = self.screen.elements()
        google = find_exact(elements, "Google") or find(elements, "Google")
        if google is None:
            raise RuntimeError("'Google' is not in the account-type list")
        self.screen.tap(google)
        # A "checking info" spinner can sit between the pick and the email form; fail fast on Google's error page.
        deadline = time.monotonic() + 60
        els: list[Element] = []
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if EMAIL_FORM.matches(els):
                break
            text = " ".join((e.text or "") + " " + (e.desc or "") for e in els).lower()
            if "something went wrong" in text or "please go back and try again" in text:
                raise NeedsHuman("Google says: something went wrong", self._shot("google-error"))
            time.sleep(1.5)
        else:
            texts = ", ".join(sorted({(e.text or e.desc).strip() for e in els if (e.text or e.desc).strip()}))[:240]
            raise ScreenTimeout(f"waited 60s for '{EMAIL_FORM.name}'; on screen: {texts or '(nothing readable)'}")
        field = (
            find_exact(els, "Email or phone")
            or find(els, "Email or phone")
            or next((e for e in els if e.resource_id == "identifierId"), None)
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.6)
            self._dismiss_keyboard_terms(self.screen.elements())
        self.screen.type_text(email, min_ms=60, max_ms=160)
        self._dismiss_keyboard_terms(self.screen.elements())
        self._require_typed(email)
        self._advance("google email")
        wait_for(self.screen, PASSWORD_FORM, 45)

    def _password(self, email_account_id: str) -> None:
        """The Gmail password, fetched at the moment it is typed and dropped right after.

        Google's page has ONE field, so the secret goes into editable 0. The old call used the
        default index 1 (Instagram has two fields): nothing was typed and Google answered "Enter a
        password" (measured on the phone, 2026-11-20). The field is then checked not to be empty
        before anything is submitted.
        """
        elements = self.screen.elements()
        if CAPTCHA.matches(elements):
            raise NeedsHuman("Google shows a CAPTCHA before the password",
                             self._shot("google-captcha"))
        field = find(elements, "password") or find(elements, "Enter your password")
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.6)
            self._dismiss_keyboard_terms(self.screen.elements())
        password = self.chameleon.email_password(email_account_id)
        try:
            self.screen.type_secret(password, index=0)
        finally:
            del password
        time.sleep(0.8)
        self._dismiss_keyboard_terms(self.screen.elements())
        if not (self.screen.focused_text() or "").strip():
            raise NeedsHuman("Google's password field stayed empty after typing",
                             self._shot("google-password-empty"))
        self._advance("google password")

    # -- everything Google may ask after the password ----------------------------------------------
    def _after_password(self) -> None:
        """The plan's honest part: a code's destination is unknown until it appears.

        The robot finishes alone only a code to the brand's own Gmail (read by the caller). Any
        other destination is shown to the user with the masked address Google displays, and a
        'couldn't sign you in' stops for at least 24 h (the plan's rule), never in a loop.
        """
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            time.sleep(1.5)
            elements = self.screen.elements()
            text = " ".join(e.text + " " + e.desc for e in elements).lower()
            if CAPTCHA.matches(elements):
                raise NeedsHuman("Google shows a CAPTCHA", self._shot("google-captcha"))
            if "already exists" in text:
                return
            if self._owner_approval(elements) is not None:
                self._wait_owner_approval()
                deadline = time.monotonic() + 180
                continue
            dismiss = (
                find_exact(elements, "Not now")
                or find_exact(elements, "Skip")
                or find_exact(elements, "No thanks")
            )
            for word in STOP_WORDS:
                if word in text:
                    if word in ("selfie", "video selfie") and dismiss is not None and "verify it's you" not in text:
                        continue
                    raise NeedsHuman(f"Google says: {word}", self._shot("google-stop"))
            if TERMS.matches(elements):
                button = find_exact(elements, "I agree") or find(elements, "I agree")
                if button is not None:
                    self.screen.tap(button)
                    continue
            if SERVICES.matches(elements):
                self._services_off(elements)
                continue
            if DONE.matches(elements):
                return
            if CODE_FORM.matches(elements):
                self._code_or_ask(elements, text)
                continue
            for label in ("Skip", "Not now", "Later", "No thanks", "More options", "Cancel"):
                button = find_exact(elements, label)
                if button is not None:
                    self.screen.tap(button)
                    break
        raise NeedsHuman("Google did not finish the sign-in in 180 s", self._shot("google-timeout"))

    @staticmethod
    def _owner_approval(elements: list[Element]) -> str | None:
        """What the owner must do on Google's "Check your <phone>" page, or None on any other page."""
        text = " ".join(e.text or e.desc or "" for e in elements)
        if not re.search(r"\btap yes\b", text, re.I) or not re.search(r"\bcheck your\b", text, re.I):
            return None
        phone = next((m.group(1).strip() for e in elements if (m := re.match(r"Check your (.+)$", e.text or ""))), "phone")
        number = re.search(r"\btap (\d{1,3})\b", text, re.I)
        return f"tap Yes on the {phone}" + (f", then tap {number.group(1)}" if number else "")

    def _wait_owner_approval(self) -> None:
        """Google asks the account's owner to approve on their own phone (2026-12-24). Only they can do it, so show
        what to tap and wait; the robot never presses "I don't have my phone" or "Resend it"."""
        shown = None
        deadline = time.monotonic() + APPROVAL_WAIT_S
        while time.monotonic() < deadline:
            todo = self._owner_approval(self.screen.elements())
            if todo is None:
                return
            if todo != shown:
                shown = todo
                self.emit({"t": "ask", "name": "google_approval", "todo": todo, "wait_s": int(APPROVAL_WAIT_S)})
            time.sleep(3.0)
        raise NeedsHuman(f"approval: Google waited for the owner to {shown}, nobody did", self._shot("google-approval"))

    def _code_or_ask(self, elements: list[Element], text: str) -> None:
        """A code screen: only the brand's own Gmail is automatic; anything else asks the user."""
        # The masked destination Google shows, e.g. "a code to j•••@gmail.com" or "•• 12".
        masked = next((e.text.strip() for e in elements if "@" in e.text and "\u2022" in e.text), None)
        wants_email = masked is not None and "@" in masked
        if wants_email:
            code = self.code_provider()
            digits = re.sub(r"\D", "", code)
            if len(digits) != 6:
                raise NeedsCode("google")
            self.screen.type_text(digits, min_ms=120, max_ms=300)
            self._tap_any(("Next", "Continue", "Verify"))
            return
        # Any other destination (a phone number, "tap Yes on your phone"): ask, with what Google shows.
        why = f"Google wants a code sent somewhere else{f': {masked}' if masked else ''}"
        raise NeedsHuman(why, self._shot("google-code"))

    def _services_off(self, elements: list[Element]) -> None:
        """The Google services screen: Backup off, Location off; then Accept/Save."""
        for label in ("Backup to Google Drive", "Backup", "Back up to Google Drive"):
            toggle = find_exact(elements, label) or find(elements, label)
            if toggle is not None and self._is_on(elements, label):
                self.screen.tap(toggle)
                time.sleep(1.0)
                break
        for label in ("Accept", "Save", "I agree", "More", "More options"):
            button = find_exact(elements, label)
            if button is not None:
                self.screen.tap(button)
                return

    @staticmethod
    def _is_on(elements: list[Element], label: str) -> bool:
        """A switch is on when a sibling says ON; a text-only guess is not good enough."""
        for element in elements:
            if element.text.strip().upper() == "ON" and abs(element.center[1] - find(elements, label).center[1]) < 120:
                return True
        return False

    # -- YouTube ---------------------------------------------------------------------------------
    def _check_channel(self, user: int) -> str | None:
        """YouTube's avatar or You tab -> the account sheet: the signed-in account's name, or None.

        A None here means the sign-in did not take (or the account sheet could not be read); the
        caller reports it as a failed login, never as a success.
        """
        self.phone.force_stop(YOUTUBE, user)
        time.sleep(1.0)
        self.phone.start_app(YOUTUBE, user)
        time.sleep(8.0)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            dismissed = False
            for label in ("Don't allow", "Not now", "No thanks", "Skip", "Got it"):
                btn = find_exact(elements, label)
                if btn is not None:
                    self.screen.tap(btn)
                    time.sleep(1.0)
                    dismissed = True
                    break
            if dismissed:
                continue
            avatar = next((e for e in elements if "Account" in (e.desc or "")), None)
            if avatar is None:
                height = self.screen.size()[1] if hasattr(self.screen, "size") else 2400
                avatar = next(
                    (e for e in elements if e.enabled and e.says("You") and e.bounds[1] >= height * 0.80),
                    None,
                )
            if avatar is not None:
                self.screen.tap(avatar)
                time.sleep(2.5)
                sheet = self.screen.elements()
                name = self._account_name(sheet)
                if not name:
                    accounts_btn = find_exact(sheet, "Accounts") or find_exact(sheet, "Switch account")
                    if accounts_btn is not None:
                        self.screen.tap(accounts_btn)
                        time.sleep(2.0)
                        name = self._account_name(self.screen.elements())
                if name:
                    self.screen.press_back()      # close the account sheet, back to the feed
                    time.sleep(1.0)
                    return name
                self.screen.press_back()
                time.sleep(1.0)
            time.sleep(1.5)
        return None

    @staticmethod
    def _account_name(elements: list[Element]) -> str | None:
        """The account sheet: the signed-in account's email, its name part, or @handle. A Gmail address is
        the strongest marker of the signed-in account (names can be anything)."""
        for element in elements:
            for raw in (element.text, element.desc):
                text = (raw or "").strip()
                if "@" in text and "." in text.split("@")[-1]:
                    return text.split("@")[0].strip()
        for element in elements:
            for raw in (element.text, element.desc):
                text = (raw or "").strip()
                if text.startswith("@") and " " not in text and len(text) > 1:
                    return text
        return None

    # -- helpers ---------------------------------------------------------------------------------
    def _dismiss_keyboard_terms(self, elements: list[Element]) -> bool:
        """Dismiss the Emoji Keyboard privacy modal that hijacks focus in fresh spaces."""
        text = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower()
        if "emoji keyboard" not in text and "using this keyboard" not in text:
            return False
        btn = find_exact(elements, "Agree And Continue") or find(elements, "Agree And Continue") or find_exact(elements, "Close")
        if btn is not None:
            self.screen.tap(btn)
            time.sleep(1.5)
            return True
        return False

    def _advance(self, where: str, tries: int = 5) -> None:
        """Press Next/Continue and make sure the screen actually moved on.

        Clicking a button by its coordinates can land on the keyboard that sits over it (measured
        2026-11-20: the tap "worked" and the page never changed). So every try is verified: if the
        screen still shows the same form, the keyboard is closed and the button is pressed again.
        """
        for attempt in range(tries):
            elements = self.screen.elements()
            if self._dismiss_keyboard_terms(elements):
                continue
            button = None
            for label in ("Next", "Continue", "Sign in"):
                button = find_exact(elements, label) or find(elements, label)
                if button is not None:
                    break
            if button is None and hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
                time.sleep(0.5)
                elements = self.screen.elements()
                for label in ("Next", "Continue", "Sign in"):
                    button = find_exact(elements, label) or find(elements, label)
                    if button is not None:
                        break
            if button is not None:
                self.screen.tap(button)
                if self._moved_on():
                    return
                # still on the same form: the keyboard most likely ate the tap
                if attempt < tries - 1 and self._ime_shown() is not False:
                    self.screen.press_back()
                    time.sleep(1.5)
            else:
                if attempt < tries - 1 and self._keyboard_open(elements):
                    self.screen.press_back()
                time.sleep(1.5)
        shot = None if "password" in where else self._shot("google-stuck")
        seen = " | ".join(dict.fromkeys(t for e in self.screen.elements() if (t := (e.text or e.desc or "").strip())))
        raise ScreenTimeout(f"Google did not move past {where}; on screen: {seen[:300] or '(nothing readable)'}"
                            + (f" (shot: {shot})" if shot else ""))

    def _ime_shown(self) -> bool | None:
        """Is the keyboard up? None when there is no phone to ask or the answer is not readable."""
        if self.phone is None:
            return None
        try:
            out = (self.phone.shell("dumpsys input_method | grep -m1 mInputShown", timeout=10) or "").lower()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            return None
        return True if "minputshown=true" in out else False if "minputshown=false" in out else None

    def _moved_on(self) -> bool:
        """After the tap on Next: True when Google shows its next page.

        Through a proxy Google needs many seconds. Back then cancels the page that is loading (2026-12-24: the
        e-mail step never ended), and a second Next sends a password twice. So wait up to ADVANCE_WAIT_S, and stop
        early only when the keyboard is still up, which means that it ate the tap.
        """
        t0 = time.monotonic()
        while True:
            time.sleep(2.5)
            after = self.screen.elements()
            if self._dismiss_keyboard_terms(after):
                after = self.screen.elements()
            text = " ".join(e.text + " " + e.desc for e in after).lower()
            if (
                any(sig.matches(after) for sig in (PASSWORD_FORM, CODE_FORM, TERMS, SERVICES, DONE, CAPTCHA))
                or "already exists" in text
                or any(word in text for word in STOP_WORDS)
            ):
                return True
            waited = time.monotonic() - t0
            shown = self._ime_shown()
            if shown is None or (shown and waited >= 6.0) or waited >= ADVANCE_WAIT_S:
                return False

    def _require_typed(self, value: str) -> None:
        """Never submit an empty form: the field (or the page) must show what was typed.

        The IME is not enabled in a fresh space, so a typed email can vanish silently - the same
        mistake the first Instagram login made (2026-11-19).
        """
        typed = (self.screen.focused_text() or "").strip()
        page = " ".join(e.text for e in self.screen.elements())
        if value.lower() not in (typed.lower() + " " + page.lower()):
            raise RuntimeError(f"the Google account field is empty after typing {value[:3]}***; not submitting")

    def _tap_any(self, labels: tuple[str, ...], timeout_s: float = 20.0) -> None:
        """Tap the first of `labels` that shows up, waiting for it.

        A single look is not enough: Google's "Next" appears a beat after the email lands, and the
        keyboard can sit over it (measured 2026-11-20 - the first run typed the email and then failed
        with "none of ('Next', 'Continue') is on screen" while Next was there a second later). When the
        button is under the keyboard, the keyboard is closed once and the screen re-read.
        """
        deadline = time.monotonic() + timeout_s
        closed_keyboard = False
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            for label in labels:
                button = find_exact(elements, label) or find(elements, label)
                if button is None:
                    continue
                # Only when the keyboard is actually up AND covers the button: Google's own Next
                # sits low on its screen, so a plain height test dismissed the sign-in sheet.
                if not closed_keyboard and self._keyboard_open(elements) and button.bounds[1] > self.screen.size()[1] * 0.62:
                    self.screen.press_back()
                    closed_keyboard = True
                    time.sleep(1.5)
                    break
                self.screen.tap(button)
                return
            else:
                time.sleep(1.5)
        raise RuntimeError(f"none of {labels} appeared on screen in {timeout_s:.0f}s")

    @staticmethod
    def _keyboard_open(elements: list[Element]) -> bool:
        """The IME's own toolbar is on screen (the keyboard's ids or its shortcut row)."""
        for element in elements:
            rid = (element.resource_id or "").lower()
            if "input_method" in rid or "inputmethod" in rid:
                return True
        text = " ".join(e.text for e in elements)
        return "Clipboard" in text and "Voice" in text

    def _shot(self, name: str) -> str | None:
        if not self.shots_dir:
            return None
        path = self.shots_dir / f"{name}-{int(time.time())}.png"
        try:
            self.screen.screenshot(path)
            return str(path)
        except Exception:  # noqa: BLE001
            return None


def ensure_gmail_ready(phone: Phone, screen: Screen, user: int, email: str = "", emit=None) -> None:
    """Ensure Gmail is enabled, allowed to notify in background, and synced on `email` in `user`."""
    if is_devloop_email(email):
        raise RobotError(f"Gmail cannot be used with @devloop.store alias ({email})")
    cmds = (
        f"pm enable --user {user} {GMAIL}",
        f"pm grant --user {user} {GMAIL} android.permission.POST_NOTIFICATIONS",
        f"cmd appops set --user {user} {GMAIL} RUN_ANY_IN_BACKGROUND allow",
    )
    for cmd in cmds:
        try:
            phone.shell(cmd, timeout=15)
        except Exception:  # noqa: BLE001 - best-effort OS configuration
            pass

    try:
        sync_gmail_inbox(phone, screen, user, email=email, pull_refresh=bool(email))
    except Exception:  # noqa: BLE001
        return
    if emit:
        emit({"t": "info", "name": "gmail_ready", "user": user, "email": email})

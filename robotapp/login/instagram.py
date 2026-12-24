"""Signing an Instagram account in on the phone (PLAN section 5.3).

The password is fetched from Chameleon at the moment it is typed, typed at human speed through
uiautomator2, and dropped right after. What the robot does alone: the login form, the password, a
6-digit code from the account's email, and the "Not now" offers. What it refuses to guess: a
CAPTCHA, an SMS code, "add your phone", a selfie check, a wrong password (section 5.4).

Honest note: like the post flow, these signatures follow the plan's description; no Instagram
account exists on the robot phone yet, so they have not been checked against the real app.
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
from ..secrets import Chameleon
from ..ui import Element, Screen, ScreenTimeout, Signature, find, find_exact, wait_for
from .common import (
    AccountResult,
    DevloopCodeReader,
    GmailCodeReader,
    code_reader_for_email,
    derive_signup_identity,
    is_devloop_email,
    non_system_elements,
    sanitize_hierarchy_xml,
    stop_with_dump,
)

log = logging.getLogger("robotapp")

INSTAGRAM = "com.instagram.android"

HOME = Signature("instagram home", any_of=("For you", "Home Feed", "Your story", "reels tray container"))
LOGIN = Signature("instagram login", any_of=("Log in", "Log in with Facebook", "Sign up"))
# Never a launcher word: "Search" is on the phone's home screen, which made the flow race ahead of a
# slow first launch (the real login run, 2026-11-19 10:37 WIB).
ONBOARD = Signature(
    "instagram login or feed",
    any_of=("Instagram from Meta", "Username, email or mobile number", "Mobile number or email",
            "Forgot password?", "Log in with Facebook", "Create new account", "For you"),
)
FORM = Signature(
    "instagram login form",
    any_of=("Username, email or mobile number", "Mobile number or email", "Username", "Email"),
)
PASSWORD_FORM = Signature("instagram password form", any_of=("Password", "Log in"))
CODE_FORM = Signature("instagram code form", any_of=("Enter code", "Verification code", "code", "Security code"))
UNUSUAL = Signature("instagram unusual login", any_of=("Unusual login attempt", "unusual", "Verify"))
# The plan's section 5.4 list: a device approval and an SMS code both stop and ask the user.
CONFIRM_DEVICE = Signature(
    "instagram confirm it's you",
    any_of=("Choose a way to confirm it", "Approve the login from another device",
            "Notification on another device", "Text message, We'll send a code"),
)
CAPTCHA = Signature(
    "captcha",
    any_of=("Confirm you're human", "Slide to verify", "Verify you are human",
            "puzzle", "Rotate the image", "drag the slider",
            "Enter the characters", "real human behind this"),
)
PROFILE = Signature("instagram profile", any_of=("Edit profile", "Followers", "Following", "Posts"))

# Only the email code is taken automatically; anything else asks for the user (section 5.4).
STOP_WORDS = (
    "incorrect password",
    "couldn't find your account",
    "too many attempts",
    "try again later",
    "unexpected error",
    "sorry, there was a problem",
    "suspicious",
    "disabled",
    "your phone number",
    "add your phone",
    "selfie",
    "video selfie",
    "upload a photo of yourself",
)


@dataclass
class LoginResult:
    handle: str | None
    logged_in: bool
    reason: str | None = None


class InstagramLogin:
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

    def login(self, profile_id: str, username: str, package: str) -> LoginResult:
        from ..post.permissions import grant_all

        if is_devloop_email(username):
            DevloopCodeReader.snapshot_existing(self.phone, app="instagram", email=username)

        grant_all(self.phone, package, self.user)
        self.phone.force_stop(package, self.user)
        time.sleep(1.0)
        self.phone.start_app(package, self.user)
        # Instagram is heavy: a first launch after a force-stop can take well over ten seconds, and the
        # launcher underneath would otherwise answer first. Wait for the app to be in front, then for its
        # own words.
        for attempt in range(3):
            time.sleep(8.0)
            if self._in_front(package):
                break
            self.phone.start_app(package, self.user)
        # The launcher answers its own words, and a fresh install shows a terms sheet (and the phone's
        # keyboard its own dialog) over the login form: clear those while waiting, not after.
        deadline = time.monotonic() + 150
        elements: list[Element] = []
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            if ONBOARD.matches(elements):
                break
            if not self._in_front(package):
                # Another app's window is on top: the keyboard's terms dialog, most often. Back closes it.
                self.screen.press_back()
                time.sleep(1.5)
                continue
            self._handle_terms()
            time.sleep(1.5)
        else:
            raise ScreenTimeout("Instagram did not show its login screen in 150 s")
        use_other = next(
            (e for e in elements if e.enabled and e.clickable and e.says("Use another profile")),
            find_exact(elements, "Use another profile") or find(elements, "Use another profile"),
        )
        if use_other is not None and not FORM.matches(elements):
            self.screen.tap(use_other)
            time.sleep(3.0)
            self._dismiss_gms_and_terms(package, timeout_s=15.0)
            elements = self.screen.elements()
        if LOGIN.matches(elements) and not FORM.matches(elements):
            button = find_exact(elements, "Log in") or find(elements, "Log in")
            if button is not None:
                self.screen.tap(button)
                time.sleep(2.0)
                elements = self.screen.elements()
        self._handle_terms()
        elements = self.screen.elements()
        if not (find(elements, "Password") is not None and not FORM.matches(elements)):
            wait_for(self.screen, FORM, 30)
            self._guard(elements)

            self._type_into(username, "Username, email or mobile number")
            self._require_typed(username)
            if find(self.screen.elements(), "Password") is None:
                self._tap_any(("Log in", "Next", "Continue"))
                wait_for(self.screen, PASSWORD_FORM, 30)
        self._guard(self.screen.elements())

        # The secret exists only inside this block.
        password = self.chameleon.platform_password(profile_id, "instagram")
        try:
            self._type_secret(password)
        finally:
            del password
        self._tap_any(("Log in", "Next", "Continue"))

        self._after_password()
        handle = self._read_handle()
        return LoginResult(handle=handle, logged_in=True)

    def logout_account(
        self,
        package: str = INSTAGRAM,
        *,
        email: str = "",
        dry_run: bool = False,
        job_id: str = "",
    ) -> AccountResult:
        """Log out of Instagram via Profile -> Options -> Settings and activity -> Log out."""
        t0 = time.monotonic()
        self._clean_launch(package)
        elements = self._wait_launch(package, timeout_s=60.0, step="logout_launch", job_id=job_id)

        if self._is_logged_out(elements):
            return AccountResult(
                ok=True,
                action="logout",
                app="instagram",
                user=self.user,
                email=email,
                logged_in=False,
                dry_run=dry_run,
                stopped_on="already_logged_out",
                elapsed_s=time.monotonic() - t0,
            )

        height = self.screen.size()[1]
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if find_exact(els, "Options") is not None or find(els, "Options") is not None:
                break
            prof = (
                next((e for e in non_system_elements(els) if e.resource_id == "com.instagram.android:id/profile_tab"), None)
                or next((e for e in non_system_elements(els) if e.enabled and e.says("Profile") and e.bounds[1] >= height * 0.85), None)
            )
            if prof is not None:
                self.screen.tap(prof)
                time.sleep(2.0)
                continue
            if self._dismiss_onboarding_once(els):
                continue
            time.sleep(1.2)
        else:
            raise stop_with_dump(
                "Instagram Profile screen with Options button did not open",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="logout_profile_timeout",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        opt = find_exact(self.screen.elements(), "Options") or find(self.screen.elements(), "Options")
        if opt is None:
            raise stop_with_dump(
                "Instagram Options menu button missing on Profile",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="logout_options_missing",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )
        self.screen.tap(opt)

        wait_set = time.monotonic() + 15.0
        while time.monotonic() < wait_set:
            time.sleep(1.2)
            els = self.screen.elements()
            if find(els, "Settings and activity") is not None or find(els, "Your account") is not None:
                break
        else:
            raise stop_with_dump(
                "Instagram Settings and activity did not open",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="logout_settings_timeout",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        logout_btn: Element | None = None
        for _ in range(10):
            cur = self.screen.elements()
            logout_btn = find_exact(cur, "Log out")
            if logout_btn is not None:
                break
            self.screen.swipe_up()
            time.sleep(1.0)
        if logout_btn is None:
            raise stop_with_dump(
                "Instagram Settings and activity did not show 'Log out'",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="logout_button_missing",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        self.screen.tap(logout_btn)
        time.sleep(2.0)

        for _ in range(5):
            cur = self.screen.elements()
            txt = " ".join((e.text or "").lower() for e in non_system_elements(cur))
            not_now = find_exact(cur, "Not now")
            confirm = (
                next((e for e in cur if e.resource_id == "com.instagram.android:id/primary_button" and e.says("Log out")), None)
                or (find_exact(cur, "Log out") if "log out of" in txt else None)
            )
            if not_now is not None and ("save" in txt or confirm is None):
                self.screen.tap(not_now)
                time.sleep(1.8)
                continue
            if confirm is not None:
                if dry_run:
                    return AccountResult(
                        ok=True,
                        action="logout",
                        app="instagram",
                        user=self.user,
                        email=email,
                        logged_in=True,
                        dry_run=True,
                        stopped_on="instagram_logout_dialog:Log out",
                        elapsed_s=time.monotonic() - t0,
                    )
                self.screen.tap(confirm)
                break
            time.sleep(1.0)
        else:
            raise stop_with_dump(
                "Instagram logout confirmation dialog did not appear",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="logout_confirm_missing",
                screen=self.screen,
                user=self.user,
                job_id=job_id,
            )

        # Wait up to 40s for network spinner + Cancel overlay to clear; never force-stop mid-spinner.
        spinner_deadline = time.monotonic() + 40.0
        while time.monotonic() < spinner_deadline:
            time.sleep(1.5)
            els = self.screen.elements()
            if not self._in_front(package):
                self.screen.press_back()
                continue
            not_now = find_exact(els, "Not now")
            if not_now is not None and "save" in " ".join((e.text or "").lower() for e in els):
                self.screen.tap(not_now)
                continue
            if self._is_logged_out(els):
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="instagram",
                    user=self.user,
                    email=email,
                    logged_in=False,
                    dry_run=False,
                    stopped_on="instagram_logged_out",
                    elapsed_s=time.monotonic() - t0,
                )
        raise stop_with_dump(
            "Instagram logout spinner did not finish within 40s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="instagram",
            step="logout_spinner_timeout",
            screen=self.screen,
            user=self.user,
            job_id=job_id,
        )

    def login_account(
        self,
        email: str,
        secret: Secret | None,
        package: str = INSTAGRAM,
        *,
        profile_id: str = "",
        dry_run: bool = False,
        switch: bool = False,
        expected_handle: str = "",
        job_id: str = "",
    ) -> AccountResult:
        """Log in to Instagram with `email` and `secret`. Supports `--dry-run` and `--switch`."""
        t0 = time.monotonic()
        act_name = "switch" if switch else "login"
        sec_strings = (secret.reveal(),) if secret is not None else ()
        existing_codes = code_reader_for_email(email).snapshot_existing(self.phone, app="instagram", email=email)

        self._clean_launch(package)
        elements = self._wait_launch(package, timeout_s=60.0, step="login_launch", secrets=sec_strings, job_id=job_id)

        if HOME.matches(elements) and not self._is_logged_out(elements):
            cur_handle = self._read_handle()
            if expected_handle and cur_handle and cur_handle.lstrip("@").lower() == expected_handle.lstrip("@").lower():
                return AccountResult(
                    ok=True,
                    action=act_name,
                    app="instagram",
                    user=self.user,
                    email=email,
                    logged_in=True,
                    dry_run=dry_run,
                    handle=cur_handle,
                    stopped_on="already_logged_in",
                    elapsed_s=time.monotonic() - t0,
                )
            if not switch:
                raise RobotError("Instagram already has a logged-in session in this space; run logout first (or pass --switch)")
            if dry_run:
                lo = self.logout_account(package, email=email, dry_run=True, job_id=job_id)
                return AccountResult(
                    ok=lo.ok,
                    action="switch",
                    app="instagram",
                    user=self.user,
                    email=email,
                    logged_in=True,
                    dry_run=True,
                    handle=cur_handle,
                    stopped_on=f"switch_logout->{lo.stopped_on}",
                    elapsed_s=time.monotonic() - t0,
                )
            self.logout_account(package, email=email, dry_run=False, job_id=job_id)
            elements = self._wait_launch(package, timeout_s=45.0, step="switch_relaunch", secrets=sec_strings, job_id=job_id)

        use_other = next(
            (e for e in elements if e.enabled and e.clickable and e.says("Use another profile")),
            find_exact(elements, "Use another profile") or find(elements, "Use another profile"),
        )
        if use_other is not None and not FORM.matches(elements):
            self.screen.tap(use_other)
            time.sleep(2.5)
            self._dismiss_gms_and_terms(package, timeout_s=20.0)
            elements = self.screen.elements()

        if LOGIN.matches(elements) and not FORM.matches(elements) and not ONBOARD.matches(elements):
            li = find_exact(elements, "Log in") or find(elements, "Log in")
            if li is not None:
                self.screen.tap(li)
                time.sleep(2.0)
                self._dismiss_gms_and_terms(package, timeout_s=15.0)
                elements = self.screen.elements()

        # Wait for full login form (with Username + Password)
        form_deadline = time.monotonic() + 25.0
        while time.monotonic() < form_deadline:
            self._dismiss_gms_and_terms(package, timeout_s=6.0)
            elements = self.screen.elements()
            self._stop_if_blocked(elements, step="login_form", secrets=sec_strings, job_id=job_id)
            if FORM.matches(elements) and find(elements, "Password") is not None:
                break
            uap = find_exact(elements, "Use another profile")
            if uap is not None:
                self.screen.tap(uap)
                time.sleep(2.0)
                continue
            time.sleep(1.2)
        else:
            raise stop_with_dump(
                "Instagram login form did not appear",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="login_form_timeout",
                screen=self.screen,
                user=self.user,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
            )

        try:
            self._type_username_clean(email)
            self._require_typed(email)

            pw_field = find(self.screen.elements(), "Password")
            if pw_field is not None:
                self.screen.tap(pw_field)
                time.sleep(0.5)
                self._handle_terms()

            pw = secret if secret is not None else self.chameleon.platform_password(profile_id, "instagram")  # type: ignore[union-attr]
            try:
                self.screen.type_secret(pw)
            finally:
                del pw
            self._handle_terms()
            if hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
                time.sleep(0.4)
        except Exception as exc:
            if not isinstance(exc, (NeedsHuman, NeedsCode)):
                try:
                    exc.before_submit = True  # type: ignore[attr-defined]
                except Exception:  # noqa: BLE001
                    pass
            raise

        if dry_run:
            cur = self.screen.elements()
            btn = find_exact(cur, "Log in") or find(cur, "Log in")
            if btn is None:
                raise stop_with_dump(
                    "Instagram login form missing Log in button during dry-run",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="instagram",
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
                app="instagram",
                user=self.user,
                email=email,
                logged_in=False,
                dry_run=True,
                stopped_on="instagram_login_form:Log in",
                elapsed_s=time.monotonic() - t0,
            )

        self._tap_next_clean(("Log in", "Next", "Continue"))
        self._after_password_account(email, existing_codes, package=package, sec_strings=sec_strings, job_id=job_id)
        handle = self._read_handle()
        return AccountResult(
            ok=handle is not None,
            action=act_name,
            app="instagram",
            user=self.user,
            email=email,
            logged_in=handle is not None,
            dry_run=False,
            handle=handle,
            stopped_on="instagram_profile" if handle else "instagram_feed",
            elapsed_s=time.monotonic() - t0,
        )

    def signup_account(
        self,
        email: str,
        secret: Secret | None,
        package: str = INSTAGRAM,
        *,
        profile_id: str = "",
        dry_run: bool = False,
        username: str = "",
        display_name: str = "",
        birth_year: int = 2001,
        birth_month: int = 5,
        birth_day: int = 14,
        capture_dir: Path | None = None,
        job_id: str = "",
    ) -> AccountResult:
        """Sign up a new Instagram account with email (never phone). Supports `--dry-run`."""
        t0 = time.monotonic()
        identity = derive_signup_identity(
            email,
            username=username,
            display_name=display_name,
            birth_year=birth_year,
            birth_month=birth_month,
            birth_day=birth_day,
        )
        sec_strings = (secret.reveal(),) if secret is not None else ()
        existing_codes = code_reader_for_email(email).snapshot_existing(self.phone, app="instagram", email=email)

        self._clean_launch(package)
        elements = self._wait_launch(package, timeout_s=60.0, step="signup_launch", secrets=sec_strings, job_id=job_id)
        if HOME.matches(elements) and not self._is_logged_out(elements):
            raise RobotError("Instagram already has a logged-in session in this space; run logout first")

        # Tap "Create new account" (possibly after dismissing GMS or Use another profile)
        for _ in range(6):
            self._dismiss_gms_and_terms(package, timeout_s=8.0)
            els = self.screen.elements()
            if find(els, "What's your mobile number") is not None or find(els, "What's your email") is not None:
                break
            create_btn = find_exact(els, "Create new account") or find(els, "Create new account")
            if create_btn is not None:
                self.screen.tap(create_btn)
                time.sleep(2.5)
                continue
            time.sleep(1.5)
        else:
            raise stop_with_dump(
                "Instagram 'Create new account' did not open phone/email signup step",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="signup_entry_timeout",
                screen=self.screen,
                user=self.user,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
            )

        # Phone -> Sign up with email -> Enter email -> Next
        email_wait = time.monotonic() + 20.0
        while time.monotonic() < email_wait:
            self._dismiss_gms_and_terms(package, timeout_s=5.0)
            els = self.screen.elements()
            self._stop_if_blocked(els, step="signup_phone_or_email", secrets=sec_strings, job_id=job_id)
            if find(els, "What's your email") is not None:
                break
            sw = find_exact(els, "Sign up with email") or find(els, "Sign up with email")
            if sw is not None:
                self.screen.tap(sw)
                time.sleep(2.0)
                continue
            time.sleep(1.2)
        else:
            raise stop_with_dump(
                "Instagram did not switch to 'What's your email?' screen",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step="signup_email_switch_timeout",
                screen=self.screen,
                user=self.user,
                secrets=sec_strings,
                job_id=job_id,
                before_submit=True,
            )

        self._type_into(email, "Email")
        self._require_typed(email)
        self._tap_next_clean(("Next", "Continue"))

        # Wizard loop after email submission
        code_entered = False
        pw_entered = False
        name_entered = False
        cand_idx = 0
        tried_usernames: set[str] = set()
        last_progress = time.monotonic()
        email_next_at = last_progress
        email_next_again = 0

        wizard_deadline = time.monotonic() + 240.0
        while time.monotonic() < wizard_deadline:
            time.sleep(1.5)
            self._dismiss_gms_and_terms(package, timeout_s=4.0)
            els = self.screen.elements()
            self._stop_if_blocked(els, step="signup_wizard", secrets=sec_strings, job_id=job_id)
            txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(els)).lower().replace("\u2019", "'")

            if HOME.matches(els) or PROFILE.matches(els):
                handle = self._read_handle()
                return AccountResult(
                    ok=handle is not None,
                    action="signup",
                    app="instagram",
                    user=self.user,
                    email=email,
                    logged_in=handle is not None,
                    dry_run=False,
                    handle=handle,
                    stopped_on="instagram_profile" if handle else "instagram_feed",
                    elapsed_s=time.monotonic() - t0,
                )

            # The first Next can miss the button (2026-12-24: the filled page stayed, no error, no spinner).
            if (
                "what's your email" in txt and email.lower() in txt and email_next_again < 2
                and time.monotonic() - email_next_at >= 9.0
                and any(e.enabled for e in els if e.says("Next"))
            ):
                self._tap_next_clean(("Next",))
                email_next_again += 1
                email_next_at = time.monotonic()
                continue

            if "agree to instagram's terms" in txt or ("terms" in txt and find_exact(els, "I agree") is not None):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "instagram_signup_terms.xml", sec_strings)
                if dry_run:
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action="signup",
                        app="instagram",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="instagram_signup_terms:I agree",
                        elapsed_s=time.monotonic() - t0,
                    )
                agree = find_exact(els, "I agree") or find(els, "I agree")
                if agree is not None:
                    self.screen.tap(agree)
                    last_progress = time.monotonic()
                    wizard_deadline = min(t0 + 360.0, max(wizard_deadline, time.monotonic() + 120.0))
                    continue

            if "save your login info" in txt or "save login info" in txt:
                btn = find_exact(els, "Not now") or find_exact(els, "Skip") or find(els, "Not now")
                if btn is not None:
                    self.screen.tap(btn)
                    last_progress = time.monotonic()
                    continue

            if "confirmation code" in txt or "enter the confirmation code" in txt or CODE_FORM.matches(els):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "instagram_signup_code_form.xml", sec_strings)
                if dry_run:
                    code_reader_for_email(email).poll_fresh_code(
                        self.phone,
                        user=self.user,
                        email=email,
                        app="instagram",
                        existing=existing_codes,
                        dry_run=True,
                        wait_s=3.0,
                        emit=self.emit,
                        code_provider=self.code_provider,
                        screen=self.screen,
                        return_package=package,
                    )
                    self.phone.force_stop(package, self.user)
                    return AccountResult(
                        ok=True,
                        action="signup",
                        app="instagram",
                        user=self.user,
                        email=email,
                        logged_in=False,
                        dry_run=True,
                        stopped_on="instagram_signup_code_form",
                        elapsed_s=time.monotonic() - t0,
                    )
                if not code_entered:
                    code = code_reader_for_email(email).poll_fresh_code(
                        self.phone,
                        user=self.user,
                        email=email,
                        app="instagram",
                        existing=existing_codes,
                        dry_run=False,
                        wait_s=75.0,
                        emit=self.emit,
                        code_provider=self.code_provider,
                        screen=self.screen,
                        return_package=package,
                    )
                    raw_code = (code or "").strip()
                    digits = raw_code if re.fullmatch(r"\d{6}", raw_code) else ""
                    if len(digits) != 6:
                        raise NeedsCode("instagram")
                    field = find(els, "Confirmation code") or find(els, "code")
                    if field is not None:
                        self.screen.tap(field)
                        time.sleep(0.5)
                        self._dismiss_terms_once()
                    self.screen.type_text(digits, min_ms=120, max_ms=300, index=0)
                    code_entered = True
                self._tap_next_clean(("Next", "Confirm", "Continue"))
                last_progress = time.monotonic()
                wizard_deadline = min(t0 + 360.0, max(wizard_deadline, time.monotonic() + 180.0))
                continue

            if "create a password" in txt or ("password" in txt and "forgot password" not in txt and "username" not in txt):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "instagram_signup_password.xml", sec_strings)
                if not pw_entered:
                    pw = secret if secret is not None else self.chameleon.platform_password(profile_id, "instagram")  # type: ignore[union-attr]
                    try:
                        field = find(els, "Password")
                        if field is not None:
                            self.screen.tap(field)
                            time.sleep(0.5)
                            self._dismiss_terms_once()
                        self.screen.type_secret(pw, index=0)
                    finally:
                        del pw
                    self._dismiss_terms_once()
                    pw_entered = True
                self._tap_next_clean(("Next", "Continue"))
                last_progress = time.monotonic()
                continue

            if "what's your birthday" in txt or "birthday" in txt:
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "instagram_signup_birthday.xml", sec_strings)
                if self._set_instagram_birthday(int(identity["birth_year"])):
                    self._tap_next_clean(("Next", "Continue"))
                last_progress = time.monotonic()
                continue

            if "what's your name" in txt or "full name" in txt:
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "instagram_signup_name.xml", sec_strings)
                if not name_entered:
                    self._type_into(str(identity["display_name"]), "Full name")
                    name_entered = True
                self._tap_next_clean(("Next", "Continue"))
                last_progress = time.monotonic()
                continue

            if "create a username" in txt or ("username" in txt and "what's your" not in txt and "email" not in txt):
                if capture_dir is not None:
                    self._save_clean_fixture(capture_dir / "instagram_signup_username.xml", sec_strings)
                nxt = find_exact(els, "Next")
                prefilled_ok = (
                    nxt is not None
                    and nxt.enabled
                    and "not available" not in txt
                    and "isn't available" not in txt
                    and len(tried_usernames) == 0
                )
                if not prefilled_ok:
                    candidates = identity["username_candidates"]
                    val = str(candidates[min(cand_idx, len(candidates) - 1)])
                    if val not in tried_usernames:
                        tried_usernames.add(val)
                        cand_idx += 1
                        self._type_into_clean(val, "Username")
                self._tap_next_clean(("Next", "Continue"))
                last_progress = time.monotonic()
                continue

            dismissed = False
            for label in ("Not now", "Skip", "Don't allow", "Next", "Later"):
                if label == "Next":
                    continue
                btn = find_exact(els, label)
                if btn is not None:
                    self.screen.tap(btn)
                    dismissed = True
                    last_progress = time.monotonic()
                    break
            if dismissed:
                continue

            if time.monotonic() - last_progress > 35.0:
                raise stop_with_dump(
                    "Instagram signup stalled or spinner hung for >35s",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="instagram",
                    step="signup_stuck_spinner",
                    screen=self.screen,
                    user=self.user,
                    secrets=sec_strings,
                    job_id=job_id,
                )

        raise stop_with_dump(
            "Instagram signup did not complete within 150s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="instagram",
            step="signup_timeout",
            screen=self.screen,
            user=self.user,
            secrets=sec_strings,
            job_id=job_id,
        )

    # -- the screens after the password -------------------------------------------------------------
    def _after_password(self) -> None:
        """The code screen, the unusual-login offer, the save-login offer, and the stop words."""
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            time.sleep(1.5)
            elements = self.screen.elements()
            text = " ".join(e.text + " " + e.desc for e in elements).lower()
            if CAPTCHA.matches(elements):
                raise NeedsHuman("Instagram shows a CAPTCHA", self._shot("instagram-captcha"))
            if CONFIRM_DEVICE.matches(elements):
                # The plan's "tap Yes on your other device" / "phone code": only the user can do it.
                raise NeedsHuman(
                    "Instagram asks how to confirm it's you: approve the login on your other phone, "
                    "or take the SMS code (it offers a text message to a number ending 71)",
                    self._shot("instagram-confirm"),
                )
            for word in STOP_WORDS:
                if word in text:
                    raise NeedsHuman(f"Instagram says: {word}", self._shot("instagram-stop"))
            if UNUSUAL.matches(elements):
                # Only the email code is taken automatically; anything else asks for the user.
                button = (find_exact(elements, "Send code") or find(elements, "email")
                          or find(elements, "Send code via email"))
                if button is None:
                    raise NeedsHuman("an unusual login check with no email choice",
                                     self._shot("instagram-unusual"))
                self.screen.tap(button)
                time.sleep(1.5)
                continue
            if CODE_FORM.matches(elements):
                self._enter_code()
                continue
            save_login = (
                find(elements, "Save your login info") is not None
                or find(elements, "Save login info") is not None
            )
            if save_login:
                save_btn = find_exact(elements, "Save")
                if save_btn is not None:
                    self.screen.tap(save_btn)
                    continue
            for label in ("Not now", "Skip", "Later", "Cancel", "Don't allow", "Allow", "Save"):
                button = find_exact(elements, label)
                if button is not None:
                    self.screen.tap(button)
                    break
            if HOME.matches(elements) or PROFILE.matches(elements):
                return
        raise NeedsHuman("Instagram did not reach its feed in 120 s", self._shot("instagram-timeout"))

    def _enter_code(self) -> None:
        code = self.code_provider()
        digits = re.sub(r"\D", "", code)
        if len(digits) != 6:
            raise NeedsCode("instagram")
        field = find(self.screen.elements(), "code") or find(self.screen.elements(), "Code")
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.5)
        self.screen.type_text(digits, min_ms=120, max_ms=300)
        confirm = find_exact(self.screen.elements(), "Confirm") or find_exact(self.screen.elements(), "Verify")
        if confirm is not None:
            self.screen.tap(confirm)

    def _read_handle(self) -> str | None:
        try:
            height = self.screen.size()[1]
            for element in self.screen.elements():
                if element.enabled and element.says("Profile") and element.bounds[1] >= height * 0.85:
                    self.screen.tap(element)
                    break
            elements = wait_for(self.screen, PROFILE, 20)
        except ScreenTimeout:
            return None
        for element in elements:
            if element.resource_id == "com.instagram.android:id/action_bar_title" and (element.text or "").strip():
                val = element.text.strip()
                return val if val.startswith("@") else f"@{val}"
        for element in elements:
            if element.text.startswith("@"):
                return element.text.strip()
        skip = {"profile", "instagram", "posts", "followers", "following", "edit"}
        for element in elements:
            text = (element.text or "").strip()
            if (
                80 <= element.bounds[1] < 320
                and not text.isdigit()
                and text.lower() not in skip
                and re.fullmatch(r"[A-Za-z0-9._]{3,30}", text)
            ):
                return f"@{text}"
        return None

    # -- helpers -----------------------------------------------------------------------------------
    def _handle_terms(self) -> None:
        """Terms sheets and other apps' dialogs: answer them so the login form is reachable.

        Two are real on this phone (2026-11-19): Instagram's own terms ("Agree And Continue") and the
        Facemoji keyboard's privacy dialog, which reappears every time a field takes focus until it is
        answered. Both are answered by their own button; a back press does not dismiss the keyboard's.
        """
        for _ in range(4):
            elements = self.screen.elements()
            agree = (find_exact(elements, "Agree And Continue")
                     or find(elements, "Agree And Continue")
                     or find_exact(elements, "I agree") or find_exact(elements, "Accept"))
            if agree is not None:
                self.screen.tap(agree)
                time.sleep(2.0)
                continue
            close = find_exact(elements, "Close")
            if close is not None:      # the keyboard's dialog's X, when it offers one
                self.screen.tap(close)
                time.sleep(1.5)
                continue
            if FORM.matches(elements):
                return
            time.sleep(1.0)

    def _require_typed(self, value: str) -> None:
        """The field must hold what was typed before anything is submitted.

        A real run (2026-11-19) tapped Log in on an empty field, because the IME is not enabled in a
        fresh space; a login attempt with an empty form is noise the account does not need.
        """
        typed = (self.screen.focused_text() or "").strip()
        page = " ".join(e.text for e in self.screen.elements())
        if value.lower() not in (typed.lower() + " " + page.lower()):
            raise RuntimeError(f"the login field is empty after typing {value[:3]}***; not submitting")

    def _in_front(self, package: str) -> bool:
        """The app actually resumed must be Instagram's: the launcher answers its own words."""
        try:
            fore, _ = self.phone.fore_app()
        except Exception:  # noqa: BLE001
            return True
        if not fore:
            return True
        return fore == package

    def _type_into(self, value: str, label: str) -> None:
        els = self.screen.elements()
        field = (
            find(els, label)
            or find(els, "Mobile number or email")
            or find(els, "email")
            or find(els, "Username")
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.6)
            self._handle_terms()
        self.screen.type_text(value, min_ms=60, max_ms=160)
        self._handle_terms()

    def _type_secret(self, secret) -> None:
        field = find(self.screen.elements(), "Password")
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.5)
            self._handle_terms()
        self.screen.type_secret(secret)

    def _tap_any(self, labels: tuple[str, ...]) -> None:
        for _ in range(2):
            self._handle_terms()
            if hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
                time.sleep(0.4)
            elements = self.screen.elements()
            for label in labels:
                button = find_exact(elements, label) or find(elements, label)
                if button is not None:
                    self.screen.tap(button)
                    return
        raise RuntimeError(f"none of {labels} is on screen")

    def _guard(self, elements: list[Element]) -> None:
        if CAPTCHA.matches(elements):
            raise NeedsHuman("a CAPTCHA on the login form", self._shot("instagram-captcha"))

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
        for stale in ("com.android.settings", "com.android.vending", "com.google.android.gms", package):
            try:
                self.phone.force_stop(stale, self.user)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.0)
        self.phone.start_app(package, self.user)

    @staticmethod
    def _is_logged_out(elements: list[Element]) -> bool:
        has_tab = any(e.resource_id == "com.instagram.android:id/profile_tab" for e in elements)
        if has_tab:
            return False
        if find_exact(elements, "Use another profile") is not None or find_exact(elements, "Create new account") is not None:
            return True
        return FORM.matches(elements) and find(elements, "Password") is not None

    def _dismiss_terms_once(self) -> bool:
        """Dismiss Emoji Keyboard / initial Agree And Continue sheets without ever tapping signup's 'I agree'."""
        els = self.screen.elements()
        txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(els)).lower()
        if "emoji keyboard" in txt or "using this keyboard" in txt or "privacy policy" in txt:
            btn = find_exact(els, "Agree And Continue") or find(els, "Agree And Continue") or find_exact(els, "Close")
            if btn is not None:
                self.screen.tap(btn)
                time.sleep(1.2)
                return True
        if "agree to instagram's terms" not in txt:
            agree = find_exact(els, "Agree And Continue") or find(els, "Agree And Continue") or find_exact(els, "Accept")
            if agree is not None:
                self.screen.tap(agree)
                time.sleep(1.2)
                return True
        return False

    def _dismiss_gms_and_terms(self, package: str, *, timeout_s: float = 10.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            els = self.screen.elements()
            has_gms = any(e.resource_id.startswith("com.google.android.gms:id/") for e in els)
            if not self._in_front(package) or has_gms:
                cancel_btn = (
                    next((e for e in els if e.enabled and e.resource_id == "com.google.android.gms:id/cancel"), None)
                    or find(els, "None of the above")
                    or find_exact(els, "Cancel")
                    or find_exact(els, "Not now")
                )
                if cancel_btn is not None:
                    self.screen.tap(cancel_btn)
                else:
                    self.screen.press_back()
                time.sleep(1.5)
                continue
            if self._dismiss_terms_once():
                continue
            return

    def _dismiss_onboarding_once(self, els: list[Element]) -> bool:
        """Skip post-signup onboarding screens (Add a profile picture, Discover people) when reaching feed/logout."""
        if self._is_logged_out(els) or HOME.matches(els) or PROFILE.matches(els) or ONBOARD.matches(els):
            return False
        txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(els)).lower().replace("\u2019", "'")
        if any(k in txt for k in ("confirmation code", "create a password", "what's your birthday", "create a username", "what's your name", "agree to instagram's terms")):
            return False
        for label in ("Skip", "Not now", "Don't allow", "Later", "Done"):
            btn = find_exact(els, label)
            if btn is not None:
                self.screen.tap(btn)
                time.sleep(1.8)
                return True
        if any(k in txt for k in ("discover people", "suggested for you", "welcome to instagram", "add a profile picture")):
            nxt = find_exact(els, "Next")
            if nxt is not None:
                self.screen.tap(nxt)
                time.sleep(1.8)
                return True
        return False

    def _wait_launch(
        self,
        package: str,
        *,
        timeout_s: float,
        step: str,
        secrets: tuple[str, ...] = (),
        job_id: str = "",
    ) -> list[Element]:
        deadline = time.monotonic() + timeout_s
        relaunches = 0
        while time.monotonic() < deadline:
            if not self._in_front(package):
                self._dismiss_gms_and_terms(package, timeout_s=4.0)
                if not self._in_front(package) and relaunches < 3:
                    try:
                        raw_fore = self.phone.fore_app()
                        fore = (raw_fore[0] if isinstance(raw_fore, tuple) else str(raw_fore or "")).lower()
                    except Exception:  # noqa: BLE001
                        fore = ""
                    if fore and not any(k in fore for k in ("gms", "vending", "permissioncontroller", "hoffnung")):
                        relaunches += 1
                        log.warning("instagram login: foreground is %r; relaunching %s (try %d)", fore, package, relaunches)
                        try:
                            self.phone.start_app(package, self.user)
                        except Exception:  # noqa: BLE001
                            pass
                        time.sleep(2.0)
                continue
            self._dismiss_terms_once()
            els = self.screen.elements()
            self._stop_if_blocked(els, step=step, secrets=secrets, job_id=job_id)
            if self._dismiss_onboarding_once(els):
                continue
            if ONBOARD.matches(els) or HOME.matches(els) or PROFILE.matches(els) or self._is_logged_out(els):
                return els
            time.sleep(1.2)
        raise stop_with_dump(
            f"Instagram did not launch to login/home within {timeout_s:.0f}s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="instagram",
            step=step,
            screen=self.screen,
            user=self.user,
            secrets=secrets,
            job_id=job_id,
            before_submit=True,
        )

    def _type_username_clean(self, value: str, label: str = "Username, email or mobile number") -> None:
        """Clear any pre-filled username on the login form (e.g. cached profile) before typing `value`."""
        els = self.screen.elements()
        field = (
            next(
                (
                    e
                    for e in non_system_elements(els)
                    if e.enabled
                    and e.clickable
                    and 960 <= e.bounds[1] <= 1160
                    and 80 <= e.bounds[0] <= 160
                    and e.bounds[2] <= 960
                    and not e.says("Next")
                    and not e.says("Continue")
                    and not e.says("Log in")
                ),
                None,
            )
            or find(els, label)
            or find(els, "Mobile number or email")
            or find(els, "Username")
            or find(els, "email")
        )
        if field is not None:
            self.screen.tap(field)
            time.sleep(0.5)
            self._dismiss_terms_once()
        try:
            self.screen.clear_field()
        except Exception:  # noqa: BLE001
            pass
        self.screen.type_text(value, min_ms=60, max_ms=160)
        self._dismiss_terms_once()

    def _type_into_clean(self, value: str, label: str) -> None:
        self._type_into(value, label)
        # If clearing is supported and prefilled text remained adjacent, ensure exact field replacement.
        typed = (self.screen.focused_text() or "").strip()
        if typed and typed.lower() != value.lower():
            try:
                self.screen.clear_field()
                self.screen.type_text(value, min_ms=60, max_ms=160)
            except Exception:  # noqa: BLE001
                pass

    def _stop_if_blocked(
        self,
        elements: list[Element],
        *,
        step: str,
        secrets: tuple[str, ...] = (),
        job_id: str = "",
    ) -> None:
        if CAPTCHA.matches(elements):
            raise stop_with_dump(
                f"Instagram shows a CAPTCHA on {step}",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step=f"{step}_captcha",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
            )
        if CONFIRM_DEVICE.matches(elements):
            raise stop_with_dump(
                "Instagram asks to confirm it's you on another device or via SMS",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step=f"{step}_confirm_device",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
            )
        txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(elements)).lower().replace("\u2019", "'")
        if "what's your mobile number" in txt and "sign up with email" not in txt:
            raise stop_with_dump(
                "Instagram insists on a mobile number without 'Sign up with email'",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="instagram",
                step=f"{step}_phone_required",
                screen=self.screen,
                user=self.user,
                secrets=secrets,
                job_id=job_id,
            )
        extra = (
            "something went wrong",
            "check your email",
            "enter your phone number",
            "link your phone number",
            "add your phone number",
            "confirmation code via sms",
            "sms",
        )
        for word in STOP_WORDS + extra:
            if word in txt:
                if word == "check your email":
                    continue
                if word in ("your phone number", "sms") and "sign up with email" in txt:
                    continue
                raise stop_with_dump(
                    f"Instagram says: {word}",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="instagram",
                    step=f"{step}_stop",
                    screen=self.screen,
                    user=self.user,
                    secrets=secrets,
                    job_id=job_id,
                )

    def _after_password_account(
        self,
        email: str,
        existing_codes: set[str],
        *,
        package: str = INSTAGRAM,
        sec_strings: tuple[str, ...] = (),
        job_id: str = "",
    ) -> None:
        deadline = time.monotonic() + 120.0
        last_progress = time.monotonic()
        entered_code = False
        while time.monotonic() < deadline:
            time.sleep(1.5)
            els = self.screen.elements()
            self._stop_if_blocked(els, step="after_password", secrets=sec_strings, job_id=job_id)
            txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(els)).lower()

            if HOME.matches(els) or PROFILE.matches(els):
                return

            if UNUSUAL.matches(els):
                email_btn = find(els, "Send code via email") or find(els, "email") or find_exact(els, "Send code")
                if email_btn is None:
                    raise stop_with_dump(
                        "Instagram unusual login check without email option",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="instagram",
                        step="unusual_no_email",
                        screen=self.screen,
                        user=self.user,
                        secrets=sec_strings,
                        job_id=job_id,
                    )
                self.screen.tap(email_btn)
                last_progress = time.monotonic()
                continue

            if CODE_FORM.matches(els):
                if not entered_code:
                    code = code_reader_for_email(email).poll_fresh_code(
                        self.phone,
                        user=self.user,
                        email=email,
                        app="instagram",
                        existing=existing_codes,
                        dry_run=False,
                        wait_s=75.0,
                        emit=self.emit,
                        code_provider=self.code_provider,
                        screen=self.screen,
                        return_package=package,
                    )
                    raw_code = (code or "").strip()
                    digits = raw_code if re.fullmatch(r"\d{6}", raw_code) else ""
                    if len(digits) != 6:
                        raise NeedsCode("instagram")
                    field = find(els, "code") or find(els, "Code")
                    if field is not None:
                        self.screen.tap(field)
                        time.sleep(0.5)
                        self._dismiss_terms_once()
                    self.screen.type_text(digits, min_ms=120, max_ms=300, index=0)
                    confirm = find_exact(self.screen.elements(), "Confirm") or find_exact(self.screen.elements(), "Verify") or find_exact(self.screen.elements(), "Next")
                    if confirm is not None:
                        self.screen.tap(confirm)
                    entered_code = True
                    last_progress = time.monotonic()
                    continue

            if "save your login info" in txt or "save login info" in txt:
                nn = find_exact(els, "Not now") or find_exact(els, "Skip") or find(els, "Not now")
                if nn is not None:
                    self.screen.tap(nn)
                    last_progress = time.monotonic()
                    continue

            tapped = False
            for label in ("Not now", "Skip", "Later", "Cancel", "Don't allow", "Allow"):
                btn = find_exact(els, label)
                if btn is not None:
                    self.screen.tap(btn)
                    tapped = True
                    last_progress = time.monotonic()
                    break
            if tapped:
                continue

            if time.monotonic() - last_progress > 35.0:
                raise stop_with_dump(
                    "Instagram login stalled / spinning for >35s after submitting password",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="instagram",
                    step="after_password_stuck",
                    screen=self.screen,
                    user=self.user,
                    secrets=sec_strings,
                    job_id=job_id,
                )

        raise stop_with_dump(
            "Instagram did not finish login within 120s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="instagram",
            step="after_password_timeout",
            screen=self.screen,
            user=self.user,
            secrets=sec_strings,
            job_id=job_id,
        )

    def _set_instagram_birthday(self, birth_year: int) -> bool:
        """Set an adult birthday (`birth_year <= 2004`) on Instagram's date dialog or inline pickers.

        False when Instagram already shows the next page: behind a slow proxy the page of the last Next arrives
        while this looks for the wheels (2026-12-24), and a Next here would send an empty name.
        """
        target = min(int(birth_year), 2004)
        year_re = re.compile(r"\b(19\d\d|20[0-3]\d)\b")
        els = self.screen.elements()
        # If no picker wheel or Set dialog is open yet, tap the Birthday field to open DatePickerDialog.
        if find_exact(els, "Set") is None and not any("picker" in (e.desc or "").lower() for e in els):
            b_field = find(els, "Birthday") or next(
                (e for e in non_system_elements(els) if e.enabled and e.clickable and 550 <= e.bounds[1] <= 1000),
                None,
            )
            if b_field is not None:
                self.screen.tap(b_field)
                time.sleep(1.2)
                els = self.screen.elements()

        # Find current year on screen / wheel and drag year column down until year <= target.
        for _ in range(35):
            els = self.screen.elements()
            txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(els))
            age_m = re.search(r"\b(\d+)\s+years?\s+old\b", txt.lower())
            if age_m and int(age_m.group(1)) >= 18 and find_exact(els, "Set") is None:
                return True
            if "what's your name" in (low := txt.lower().replace("\u2019", "'")) or "create a username" in low:
                return False
            years = [int(m.group(1)) for m in year_re.finditer(txt) if 1940 <= int(m.group(1)) <= 2026]
            if years and min(years) <= target:
                set_btn = find_exact(els, "Set")
                if set_btn is not None:
                    self.screen.tap(set_btn)
                    time.sleep(1.0)
                return True

            wheel = (
                next((e for e in non_system_elements(els) if e.enabled and "year" in (e.desc or "").lower()), None)
                or next(
                    (
                        e
                        for e in non_system_elements(els)
                        if e.enabled and e.bounds[0] >= 600 and 700 <= e.bounds[1] <= 1800 and (e.bounds[3] - e.bounds[1]) >= 180
                    ),
                    None,
                )
            )
            if wheel is not None:
                x1, y1, x2, y2 = wheel.bounds
                cx = x1 + (x2 - x1) // 2
                self.screen.drag(cx, y1 + (y2 - y1) // 4, cx, y1 + 3 * (y2 - y1) // 4, steps=18)
                time.sleep(0.8)
            else:
                w, h = self.screen.size()
                self.screen.drag(int(w * 0.72), int(h * 0.42), int(w * 0.72), int(h * 0.65), steps=18)
                time.sleep(0.8)

        raise stop_with_dump(
            "Instagram birthday picker failed to dial an adult year",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="instagram",
            step="birthday_dial_failed",
            screen=self.screen,
            user=self.user,
        )

    def _tap_next_clean(self, labels: tuple[str, ...]) -> None:
        for _ in range(3):
            self._dismiss_terms_once()
            if hasattr(self.screen, "hide_keyboard"):
                self.screen.hide_keyboard()
                time.sleep(0.4)
            elements = self.screen.elements()
            for label in labels:
                button = find_exact(elements, label) or find(elements, label)
                if button is not None:
                    self.screen.tap(button)
                    return
            time.sleep(0.8)
        raise RuntimeError(f"none of {labels} is on screen")

    def _save_clean_fixture(self, dest: Path, secrets: tuple[str, ...] = ()) -> None:
        try:
            xml = getattr(self.screen, "last_xml", "") or self.screen.dump_xml()
            if xml.strip():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(sanitize_hierarchy_xml(xml, secrets), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


_LOGIN_ANY = Signature("instagram login or feed", any_of=("Log in", "Log in with Facebook", "Sign up", "Search", "For you"))

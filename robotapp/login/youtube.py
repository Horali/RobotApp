"""YouTube account login, Incognito logout, and channel creation on Android."""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Callable

from ..adb import Phone
from ..errors import RobotError
from ..log import Secret
from ..secrets import Chameleon
from ..ui import Element, Screen, find, find_exact
from .common import (
    AccountResult,
    account_in_space,
    derive_signup_identity,
    non_system_elements,
    sanitize_hierarchy_xml,
    stop_with_dump,
)
from .devloop import is_devloop_email
from .google import GoogleLogin

log = logging.getLogger("robotapp")

YOUTUBE = "com.google.android.youtube"


class YouTubeAccount:
    """Drives YouTube login (Google space + account switch), Incognito logout, and channel signup."""

    def __init__(
        self,
        phone: Phone,
        screen: Screen,
        chameleon: Chameleon | None = None,
        emit: Callable[[dict[str, object]], None] | None = None,
        shots_dir: Path | None = None,
        incidents_dir: Path | None = None,
        code_provider: Callable[[], str] | None = None,
    ) -> None:
        self.phone = phone
        self.screen = screen
        self.chameleon = chameleon
        self.emit = emit or (lambda event: None)
        self.shots_dir = shots_dir
        self.incidents_dir = incidents_dir
        self.code_provider = code_provider or (lambda: "")

    def login_account(
        self,
        email: str,
        secret: Secret | None,
        user: int,
        *,
        email_account_id: str = "",
        dry_run: bool = False,
        switch: bool = False,
        job_id: str = "",
    ) -> AccountResult:
        if is_devloop_email(email):
            raise RobotError(f"YouTube {'switch' if switch else 'login'} requires a Google/Gmail account, not @devloop.store ({email})")
        t0 = time.monotonic()
        act_name = "switch" if switch else "login"
        if not account_in_space(self.phone, user, email):
            google_res = self._google().add_account(
                email,
                secret,
                user,
                email_account_id=email_account_id,
                dry_run=dry_run,
                incidents_dir=self.incidents_dir,
                job_id=job_id,
            )
            if dry_run:
                return AccountResult(
                    ok=google_res.ok,
                    action=act_name,
                    app="youtube",
                    user=user,
                    email=email,
                    logged_in=False,
                    dry_run=True,
                    stopped_on=google_res.stopped_on,
                    elapsed_s=time.monotonic() - t0,
                    reason=google_res.reason,
                )

        self._launch_clean(user)
        elements = self._wait_home_or_incognito(user, job_id=job_id)

        if self._is_incognito(elements):
            self._open_you_tab(user, job_id=job_id)
            incog_els = self._wait_turn_off_incognito(user, job_id=job_id)
            turn_off = find_exact(incog_els, "Turn off Incognito") or find(incog_els, "Turn off Incognito")
            if turn_off is None:
                raise stop_with_dump(
                    "YouTube Incognito You tab missing 'Turn off Incognito'",
                    incidents_dir=self.incidents_dir,
                    shots_dir=self.shots_dir,
                    app="youtube",
                    step="incognito_missing_turn_off",
                    screen=self.screen,
                    user=user,
                    job_id=job_id,
                )
            if dry_run:
                return AccountResult(
                    ok=True,
                    action=act_name,
                    app="youtube",
                    user=user,
                    email=email,
                    logged_in=False,
                    dry_run=True,
                    stopped_on="youtube_incognito_you:Turn off Incognito",
                    elapsed_s=time.monotonic() - t0,
                )
            self.screen.tap(turn_off)
            clear_deadline = time.monotonic() + 12.0
            while time.monotonic() < clear_deadline:
                time.sleep(1.2)
                if not self._is_incognito(self.screen.elements()):
                    break
            self._wait_home_or_incognito(user, job_id=job_id)

        sheet = self._open_accounts_sheet(user, job_id=job_id)
        active_email = self._active_sheet_email(sheet)
        if active_email == email.lower():
            handle = self._sheet_handle(sheet)
            self._close_sheet()
            if not handle:
                handle = self._read_you_handle(user, close_sheet=False)
            return AccountResult(
                ok=True,
                action=act_name,
                app="youtube",
                user=user,
                email=email,
                logged_in=True,
                dry_run=dry_run,
                handle=handle,
                stopped_on="already_logged_in",
                elapsed_s=time.monotonic() - t0,
            )

        target = self._find_email_in_sheet(email, user, job_id=job_id)
        if target is None:
            # Refresh once after fresh google-add so YouTube picks up AccountManager change.
            self._launch_clean(user)
            self._wait_home_or_incognito(user, job_id=job_id)
            self._open_accounts_sheet(user, job_id=job_id)
            target = self._find_email_in_sheet(email, user, job_id=job_id)
        if target is None:
            raise stop_with_dump(
                f"Target Google account {email} not listed in YouTube Accounts sheet",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="youtube",
                step="account_not_in_sheet",
                screen=self.screen,
                user=user,
                job_id=job_id,
            )
        if dry_run:
            self._close_sheet()
            return AccountResult(
                ok=True,
                action=act_name,
                app="youtube",
                user=user,
                email=email,
                logged_in=False,
                dry_run=True,
                stopped_on="youtube_accounts_sheet:select_account",
                elapsed_s=time.monotonic() - t0,
            )

        self.screen.tap(target)
        # The switch takes many seconds behind a proxy; Back on the list cancels it (2026-12-24).
        switched_by = time.monotonic() + 25.0
        time.sleep(3.5)
        while time.monotonic() < switched_by:
            els = self.screen.elements()
            if find(els, "Manage accounts") is None or self._active_sheet_email(els) == email.lower():
                break
            time.sleep(1.5)
        self._dismiss_popups(self.screen.elements())

        verify_sheet = self._open_accounts_sheet(user, job_id=job_id)
        if self._active_sheet_email(verify_sheet) != email.lower():
            raise stop_with_dump(
                f"YouTube failed to switch active account to {email}",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="youtube",
                step="switch_verify_failed",
                screen=self.screen,
                user=user,
                job_id=job_id,
            )
        handle = self._sheet_handle(verify_sheet)
        self._close_sheet()
        if not handle:
            handle = self._read_you_handle(user, close_sheet=False)
        return AccountResult(
            ok=True,
            action=act_name,
            app="youtube",
            user=user,
            email=email,
            logged_in=True,
            dry_run=False,
            handle=handle,
            stopped_on="youtube_you_tab",
            elapsed_s=time.monotonic() - t0,
        )

    def logout_account(
        self,
        user: int,
        *,
        email: str = "",
        dry_run: bool = False,
        job_id: str = "",
    ) -> AccountResult:
        t0 = time.monotonic()
        self._launch_clean(user)
        elements = self._wait_home_or_incognito(user, job_id=job_id)
        if self._is_incognito(elements):
            return AccountResult(
                ok=True,
                action="logout",
                app="youtube",
                user=user,
                email=email,
                logged_in=False,
                dry_run=dry_run,
                stopped_on="already_incognito",
                elapsed_s=time.monotonic() - t0,
            )

        sheet = self._open_accounts_sheet(user, job_id=job_id)
        turn_on = find_exact(sheet, "Turn on Incognito") or find(sheet, "Turn on Incognito")
        if turn_on is None:
            self.screen.swipe_up()
            time.sleep(1.0)
            sheet = self.screen.elements()
            turn_on = find_exact(sheet, "Turn on Incognito") or find(sheet, "Turn on Incognito")
        if turn_on is None:
            raise stop_with_dump(
                "YouTube Accounts sheet missing 'Turn on Incognito'",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="youtube",
                step="logout_missing_incognito",
                screen=self.screen,
                user=user,
                job_id=job_id,
            )
        if dry_run:
            self._close_sheet()
            return AccountResult(
                ok=True,
                action="logout",
                app="youtube",
                user=user,
                email=email,
                logged_in=True,
                dry_run=True,
                stopped_on="youtube_accounts_sheet:Turn on Incognito",
                elapsed_s=time.monotonic() - t0,
            )

        self.screen.tap(turn_on)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            time.sleep(1.5)
            cur = self.screen.elements()
            self._dismiss_popups(cur)
            if self._is_incognito(cur):
                return AccountResult(
                    ok=True,
                    action="logout",
                    app="youtube",
                    user=user,
                    email=email,
                    logged_in=False,
                    dry_run=False,
                    stopped_on="youtube_incognito_home",
                    elapsed_s=time.monotonic() - t0,
                )
        raise stop_with_dump(
            "YouTube did not enter Incognito mode within 15s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="logout_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
        )

    def signup_account(
        self,
        email: str,
        secret: Secret | None,
        user: int,
        *,
        email_account_id: str = "",
        dry_run: bool = False,
        username: str = "",
        display_name: str = "",
        capture_dir: Path | None = None,
        job_id: str = "",
    ) -> AccountResult:
        if is_devloop_email(email):
            raise RobotError(f"YouTube signup requires a Google/Gmail account, not @devloop.store ({email})")
        t0 = time.monotonic()
        if not account_in_space(self.phone, user, email):
            if dry_run:
                google_res = self._google().add_account(
                    email,
                    secret,
                    user,
                    email_account_id=email_account_id,
                    dry_run=True,
                    incidents_dir=self.incidents_dir,
                    job_id=job_id,
                )
                return AccountResult(
                    ok=google_res.ok,
                    action="signup",
                    app="youtube",
                    user=user,
                    email=email,
                    logged_in=False,
                    dry_run=True,
                    stopped_on=google_res.stopped_on,
                    elapsed_s=time.monotonic() - t0,
                    reason=google_res.reason,
                )
            self._google().add_account(
                email,
                secret,
                user,
                email_account_id=email_account_id,
                dry_run=False,
                incidents_dir=self.incidents_dir,
                job_id=job_id,
            )

        login_res = self.login_account(
            email,
            secret,
            user,
            email_account_id=email_account_id,
            dry_run=False,
            job_id=job_id,
        )

        # Look for "Create a channel" on You tab first, then inside Accounts sheet.
        you_els = self._open_you_tab(user, job_id=job_id)
        create_link = find_exact(you_els, "Create a channel") or find(you_els, "Create a channel")
        if create_link is None:
            sheet_els = self._open_accounts_sheet(user, job_id=job_id)
            create_link = find_exact(sheet_els, "Create a channel") or find(sheet_els, "Create a channel")
            if create_link is None:
                if find(sheet_els, "How you'll appear") is None and find_exact(sheet_els, "Create channel") is None:
                    handle = self._sheet_handle(sheet_els) or login_res.handle
                    self._close_sheet()
                    if handle:
                        return AccountResult(
                            ok=True,
                            action="signup",
                            app="youtube",
                            user=user,
                            email=email,
                            logged_in=True,
                            dry_run=dry_run,
                            handle=handle,
                            stopped_on="youtube_channel_ready",
                            elapsed_s=time.monotonic() - t0,
                        )
                    raise stop_with_dump(
                        "YouTube has neither an existing @handle nor 'Create a channel'",
                        incidents_dir=self.incidents_dir,
                        shots_dir=self.shots_dir,
                        app="youtube",
                        step="signup_missing_create",
                        screen=self.screen,
                        user=user,
                        job_id=job_id,
                    )

        if create_link is not None:
            self.screen.tap(create_link)
            time.sleep(2.5)

        modal_els = self._wait_create_channel_modal(user, job_id=job_id)
        if capture_dir is not None:
            self._save_clean_fixture(capture_dir / "youtube_create_channel.xml")

        if username or display_name:
            identity = derive_signup_identity(email, username=username, display_name=display_name)
            self._maybe_fill_channel_fields(modal_els, identity)
            modal_els = self.screen.elements()

        create_btn = find_exact(modal_els, "Create channel") or find(modal_els, "Create channel")
        if create_btn is None:
            raise stop_with_dump(
                "YouTube channel creation modal missing 'Create channel' button",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="youtube",
                step="signup_missing_final_button",
                screen=self.screen,
                user=user,
                job_id=job_id,
            )
        if dry_run:
            return AccountResult(
                ok=True,
                action="signup",
                app="youtube",
                user=user,
                email=email,
                logged_in=False,
                dry_run=True,
                stopped_on="youtube_create_channel:Create channel",
                elapsed_s=time.monotonic() - t0,
            )

        self.screen.tap(create_btn)
        handle = self._wait_channel_created(user, job_id=job_id)
        return AccountResult(
            ok=True,
            action="signup",
            app="youtube",
            user=user,
            email=email,
            logged_in=True,
            dry_run=False,
            handle=handle,
            stopped_on="youtube_channel_created",
            elapsed_s=time.monotonic() - t0,
        )

    # -- helpers -----------------------------------------------------------------------------------
    def _google(self) -> GoogleLogin:
        return GoogleLogin(
            self.phone,
            self.screen,
            self.chameleon,  # type: ignore[arg-type]
            emit=self.emit,
            shots_dir=self.shots_dir,
            code_provider=self.code_provider,
        )

    def _launch_clean(self, user: int) -> None:
        for pkg in ("com.android.settings", "com.android.vending", YOUTUBE):
            try:
                self.phone.force_stop(pkg, user)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.0)
        self.phone.start_app(YOUTUBE, user)

    def _dismiss_popups(self, elements: list[Element]) -> bool:
        for label in ("Don't allow", "DON'T ALLOW", "Not now", "No thanks", "Skip", "Got it", "Dismiss"):
            btn = find_exact(elements, label)
            if btn is not None and btn.enabled:
                self.screen.tap(btn)
                time.sleep(1.0)
                return True
        txt = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(elements)).lower()
        if find(elements, "Manage accounts") is None and any(
            k in txt for k in ("try it now", "new users only", "cancel anytime", "youtube premium", "get premium")
        ):
            close_btn = find_exact(elements, "Close") or find(elements, "Close")
            if close_btn is not None and close_btn.enabled:
                self.screen.tap(close_btn)
                time.sleep(1.2)
                return True
        return False

    @staticmethod
    def _is_incognito(elements: list[Element]) -> bool:
        return (
            find(elements, "You're incognito") is not None
            or find(elements, "You’re incognito") is not None
            or find_exact(elements, "Turn off Incognito") is not None
        )

    def _wait_home_or_incognito(self, user: int, *, job_id: str = "") -> list[Element]:
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            if self._dismiss_popups(elements):
                continue
            if self._is_incognito(elements):
                return elements
            height = self.screen.size()[1]
            you_tab = next(
                (e for e in non_system_elements(elements) if e.enabled and e.says("You") and e.bounds[1] >= height * 0.80),
                None,
            )
            if you_tab is not None or find(elements, "Accounts") is not None:
                return elements
            time.sleep(1.2)
        raise stop_with_dump(
            "YouTube did not reach Home or Incognito within 45s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="launch_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
            before_submit=True,
        )

    def _open_you_tab(self, user: int, *, job_id: str = "") -> list[Element]:
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            elements = self.screen.elements()
            if self._dismiss_popups(elements):
                continue
            if find(elements, "Manage accounts") is not None or find(elements, "Add account") is not None:
                self._close_sheet()
                continue
            if find_exact(elements, "Switch or manage account") is not None:
                self.screen.press_back()        # YouTube's Settings page, left open by the accounts list
                time.sleep(1.2)
                continue
            if find(elements, "Accounts") is not None and find(elements, "Settings") is not None:
                return elements
            if find_exact(elements, "Turn off Incognito") is not None and find(elements, "Accounts") is not None:
                return elements
            height = self.screen.size()[1]
            you_tab = next(
                (e for e in non_system_elements(elements) if e.enabled and e.says("You") and e.bounds[1] >= height * 0.80),
                None,
            )
            if you_tab is not None:
                self.screen.tap(you_tab)
                loaded_by = time.monotonic() + 25.0      # a slow proxy shows an empty page first (2026-12-24)
                while True:
                    time.sleep(2.0)
                    elements = self.screen.elements()
                    if (
                        any(find_exact(elements, t) is not None for t in ("Accounts", "Switch account", "Turn off Incognito"))
                        or time.monotonic() >= loaded_by
                    ):
                        return elements
            time.sleep(1.2)
        raise stop_with_dump(
            "YouTube bottom 'You' tab not found",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="you_tab_missing",
            screen=self.screen,
            user=user,
            job_id=job_id,
            before_submit=True,
        )

    def _wait_turn_off_incognito(self, user: int, *, job_id: str = "") -> list[Element]:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if find_exact(els, "Turn off Incognito") is not None or find(els, "Turn off Incognito") is not None:
                return els
            time.sleep(1.2)
        raise stop_with_dump(
            "YouTube Incognito 'Turn off Incognito' button not found",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="incognito_you_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
        )

    def _open_accounts_sheet(self, user: int, *, job_id: str = "") -> list[Element]:
        you_els = self._open_you_tab(user, job_id=job_id)
        if find_exact(you_els, "Accounts") is not None and find(you_els, "Manage accounts") is not None:
            return you_els
        acct_btn = (
            next((e for e in non_system_elements(you_els) if e.enabled and (e.desc or "").strip() == "Accounts"), None)
            or find_exact(you_els, "Accounts")
            or find_exact(you_els, "Switch account")
        )
        if acct_btn is None:
            raise stop_with_dump(
                "YouTube 'Accounts' button not found on You tab",
                incidents_dir=self.incidents_dir,
                shots_dir=self.shots_dir,
                app="youtube",
                step="accounts_button_missing",
                screen=self.screen,
                user=user,
                job_id=job_id,
                before_submit=True,
            )
        self.screen.tap(acct_btn)
        last_tap = time.monotonic()
        time.sleep(2.0)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if self._dismiss_popups(els):
                continue
            if (
                find(els, "Turn on Incognito") is not None
                or find(els, "Manage accounts") is not None
                or find(els, "Add account") is not None
            ):
                return els
            if time.monotonic() - last_tap >= 3.5:
                re_btn = (
                    next((e for e in non_system_elements(els) if e.enabled and (e.desc or "").strip() == "Accounts"), None)
                    or find_exact(els, "Accounts")
                    or find_exact(els, "Switch account")
                )
                if re_btn is not None:
                    self.screen.tap(re_btn)
                    last_tap = time.monotonic()
            time.sleep(1.2)
        sheet = self._open_accounts_from_settings(user, job_id=job_id)
        if sheet is not None:
            return sheet
        raise stop_with_dump(
            "YouTube Accounts sheet did not open",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="accounts_sheet_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
            before_submit=True,
        )

    def _open_accounts_from_settings(self, user: int, *, job_id: str = "") -> list[Element] | None:
        """Settings -> "Switch or manage account": the full accounts list, with e-mails.

        Newer YouTube opens a small menu from "Accounts" (2026-12-24). It is not in the UI dump and shows only
        names, so it cannot prove which Google account is which.
        """
        self.screen.press_back()
        time.sleep(1.2)
        you_els = self._open_you_tab(user, job_id=job_id)
        for label in ("Settings", "Switch or manage account"):
            deadline = time.monotonic() + 15.0
            button = None
            while button is None and time.monotonic() < deadline:
                button = find_exact(you_els, label)
                if button is None:
                    time.sleep(1.2)
                    you_els = self.screen.elements()
            if button is None:
                return None
            self.screen.tap(button)
            time.sleep(2.5)
            you_els = self.screen.elements()
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if find(you_els, "Manage accounts") is not None and self._active_sheet_email(you_els):
                return you_els
            time.sleep(1.2)
            you_els = self.screen.elements()
        return None

    @staticmethod
    def _active_sheet_email(elements: list[Element]) -> str:
        for e in elements:
            if e.resource_id == "com.google.android.youtube:id/email" and "@" in (e.text or ""):
                return e.text.strip().lower()
        for e in elements:
            txt = (e.text or "").strip()
            if "@" in txt and "." in txt.split("@")[-1] and " " not in txt:
                return txt.lower()
        return ""

    @staticmethod
    def _sheet_handle(elements: list[Element]) -> str | None:
        """Read the ACTIVE account's handle from YouTube's Accounts sheet (never inactive rows below)."""
        app_els = non_system_elements(elements)

        # 1. Explicit "Selected account:" container or selection_checkmark/highlight row (real YouTube Accounts sheet)
        selected_rows = [
            e for e in app_els
            if (e.desc or "").strip().lower().startswith("selected account:")
        ]
        if selected_rows:
            sel = selected_rows[0]
            y1, y2 = sel.bounds[1], sel.bounds[3]
            in_row = [
                e for e in app_els
                if e.bounds != (0, 0, 0, 0) and e.bounds[1] >= y1 and e.bounds[3] <= y2
            ]
            for e in in_row:
                if e.resource_id == "com.google.android.youtube:id/channel_handle":
                    txt = (e.text or "").strip()
                    if txt.startswith("@") and " " not in txt and len(txt) > 1:
                        return txt
            for e in in_row:
                txt = (e.text or "").strip()
                if txt.startswith("@") and " " not in txt and len(txt) > 1:
                    return txt
            m = re.search(r"(?<![A-Za-z0-9._%+-])(@[A-Za-z0-9._-]{2,40})", sel.desc or "")
            if m:
                return m.group(1)
            return None

        checkmarks = [
            e for e in app_els
            if e.resource_id in (
                "com.google.android.youtube:id/selection_checkmark",
                "com.google.android.youtube:id/selection_highlight",
            )
            and e.bounds != (0, 0, 0, 0)
        ]
        if checkmarks:
            ck = checkmarks[0]
            y1, y2 = ck.bounds[1] - 40, ck.bounds[3] + 40
            in_row = [
                e for e in app_els
                if e.bounds != (0, 0, 0, 0) and e.bounds[1] < y2 and e.bounds[3] > y1
            ]
            for e in in_row:
                if e.resource_id == "com.google.android.youtube:id/channel_handle":
                    txt = (e.text or "").strip()
                    if txt.startswith("@") and " " not in txt and len(txt) > 1:
                        return txt
            for e in in_row:
                txt = (e.text or "").strip()
                if txt.startswith("@") and " " not in txt and len(txt) > 1:
                    return txt
            return None

        # 2. If account_list is present, restrict strictly to the active header ABOVE account_list
        #    (never read handles from inactive accounts inside account_list!).
        acc_list = next(
            (e for e in app_els if e.resource_id == "com.google.android.youtube:id/account_list" and e.bounds != (0, 0, 0, 0)),
            None,
        )
        if acc_list is not None:
            pool = [e for e in app_els if e.bounds == (0, 0, 0, 0) or e.bounds[3] <= acc_list.bounds[1]]
        else:
            # No account_list container: if 2+ emails exist, only allow elements above the 2nd email.
            email_nodes = sorted(
                (e for e in app_els if e.resource_id == "com.google.android.youtube:id/email" and e.bounds != (0, 0, 0, 0)),
                key=lambda e: e.bounds[1],
            )
            cutoff_y = email_nodes[1].bounds[1] if len(email_nodes) >= 2 else None
            pool = [
                e for e in app_els
                if cutoff_y is None or e.bounds == (0, 0, 0, 0) or e.bounds[3] <= cutoff_y
            ]

        for e in pool:
            if e.resource_id == "com.google.android.youtube:id/channel_handle":
                txt = (e.text or "").strip()
                if txt.startswith("@") and " " not in txt and len(txt) > 1:
                    return txt
        for e in pool:
            txt = (e.text or "").strip()
            if txt.startswith("@") and " " not in txt and len(txt) > 1:
                return txt
        return None

    def _scroll_accounts_list(self, elements: list[Element]) -> int:
        """Scroll inside YouTube's `account_list` container; returns the list's bottom Y bound."""
        acc_list = next(
            (e for e in non_system_elements(elements) if e.resource_id == "com.google.android.youtube:id/account_list"),
            None,
        )
        if acc_list is not None:
            x1, y1, x2, y2 = acc_list.bounds
            cx = (x1 + x2) // 2
            y_start = min(y2 - 35, 1210)
            y_end = max(y1 + 45, 710)
            if y_start > y_end + 40:
                self.screen.drag(cx, y_start, cx, y_end, steps=18)
                return y2
            return y2
        self.screen.swipe_up()
        return 1252

    def _find_email_in_sheet(self, email: str, user: int, *, job_id: str = "") -> Element | None:
        needle = email.lower()
        excluded_rids = (
            "com.google.android.youtube:id/edit_channel",
            "com.google.android.youtube:id/footer_text",
            "com.google.android.youtube:id/manage_account_footer",
        )
        from .common import extract_email_tokens

        def _matches_exact_email(elem: Element) -> bool:
            if not elem.enabled:
                return False
            combined = f"{elem.text or ''} {elem.desc or ''}"
            tokens = set(extract_email_tokens(combined))
            return tokens == {needle}

        for scroll_try in range(4):
            els = self.screen.elements()
            acc_list = next(
                (e for e in non_system_elements(els) if e.resource_id == "com.google.android.youtube:id/account_list"),
                None,
            )
            list_y2 = acc_list.bounds[3] if acc_list is not None else 1252
            matches = [e for e in non_system_elements(els) if _matches_exact_email(e)]
            # Skip active header email on first view only when it belongs to the currently selected account
            filtered = [
                e for e in matches
                if not (
                    e.resource_id == "com.google.android.youtube:id/email"
                    and e.bounds[1] < 790
                    and scroll_try == 0
                    and self._active_sheet_email(els) == needle
                )
            ]
            if filtered:
                first = filtered[0]
                if first.clickable:
                    return first
                if first.bounds[3] >= list_y2 - 110:
                    self._scroll_accounts_list(els)
                    time.sleep(1.0)
                    els = self.screen.elements()
                    acc_list = next(
                        (e for e in non_system_elements(els) if e.resource_id == "com.google.android.youtube:id/account_list"),
                        None,
                    )
                    list_y2 = acc_list.bounds[3] if acc_list is not None else 1252
                    re_matches = [e for e in non_system_elements(els) if _matches_exact_email(e)]
                    if re_matches:
                        first = re_matches[-1]
                        if first.clickable:
                            return first
                row = next(
                    (
                        e for e in non_system_elements(els)
                        if e.enabled
                        and e.clickable
                        and (first.bounds[3] - 25) <= e.bounds[1] <= (first.bounds[3] + 180)
                        and e.bounds[3] <= list_y2 + 20
                        and e.resource_id not in excluded_rids
                    ),
                    None,
                )
                return row if row is not None else first
            if scroll_try < 3:
                self._scroll_accounts_list(els)
                time.sleep(1.0)
        return None

    def _close_sheet(self) -> None:
        try:
            self.screen.press_back()
            time.sleep(0.8)
        except Exception:  # noqa: BLE001
            pass

    def _read_you_handle(self, user: int, *, close_sheet: bool) -> str | None:
        if close_sheet:
            self._close_sheet()
        els = self._open_you_tab(user)
        for e in non_system_elements(els):
            txt = (e.text or "").strip()
            if txt.startswith("@") and " " not in txt and len(txt) > 1:
                return txt
        for e in non_system_elements(els):
            if e.desc and e.clickable and e.bounds[1] < 500 and e.desc not in ("Accounts", "Notifications", "Search", "Settings", "View channel", "Get Premium"):
                return e.desc.strip()
        return None

    def _wait_create_channel_modal(self, user: int, *, job_id: str = "") -> list[Element]:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            els = self.screen.elements()
            if find_exact(els, "Create channel") is not None or find(els, "How you'll appear") is not None:
                return els
            time.sleep(1.2)
        raise stop_with_dump(
            "YouTube channel creation form did not appear",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="create_channel_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
        )

    def _maybe_fill_channel_fields(self, elements: list[Element], identity: dict) -> None:
        name_el = find(elements, "Name")
        if name_el is not None and not (name_el.text or "").strip():
            self.screen.tap(name_el)
            time.sleep(0.5)
            self.screen.type_text(str(identity["display_name"]), min_ms=50, max_ms=130, index=0)
        handle_el = find(self.screen.elements(), "Handle")
        if handle_el is not None and not (handle_el.text or "").strip():
            self.screen.tap(handle_el)
            time.sleep(0.5)
            self.screen.type_text(str(identity["username"]), min_ms=50, max_ms=130, index=0)
        if hasattr(self.screen, "hide_keyboard"):
            self.screen.hide_keyboard()

    def _wait_channel_created(self, user: int, *, job_id: str = "") -> str | None:
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            time.sleep(1.5)
            els = self.screen.elements()
            self._dismiss_popups(els)
            if find_exact(els, "Create channel") is None and find(els, "How you'll appear") is None:
                for e in non_system_elements(els):
                    txt = (e.text or "").strip()
                    if txt.startswith("@") and " " not in txt and len(txt) > 1:
                        return txt
                if find(els, "View channel") is not None or find(els, "Subscriptions") is not None:
                    return self._read_you_handle(user, close_sheet=False)
        raise stop_with_dump(
            "YouTube channel creation did not finish in 25s",
            incidents_dir=self.incidents_dir,
            shots_dir=self.shots_dir,
            app="youtube",
            step="channel_create_timeout",
            screen=self.screen,
            user=user,
            job_id=job_id,
        )

    def _save_clean_fixture(self, dest: Path) -> None:
        try:
            xml = getattr(self.screen, "last_xml", "") or self.screen.dump_xml()
            if xml.strip():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(sanitize_hierarchy_xml(xml), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

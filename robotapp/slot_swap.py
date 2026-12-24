"""Phone slot account-swap runner and standalone read-only account guard check.

Implements ``ClipMaker/docs/brand-setup-contract.md`` Step 2:
- Polls ``GET /v1/phone/swap-jobs?state=queued`` (or runs an explicit swap job).
- Enforces hard safety gates: blocked during ``05:30-10:00 WIB`` (never bypassed by build mode),
  shared ``PhoneLock`` (wait, never break), thermal start ``< 43.0 C`` / hard stop ``>= 45.0 C``,
  battery ``>= 25%`` start / ``>= 20%`` run, Infinix only, never GTA 6, User 0 no proxy/VPN,
  never clears app data or uninstalls apps, never solves CAPTCHAs, never posts.
- Signs up a new account ONLY in a job with ``mode == "signup"``, only for an app whose handle is empty, only in
  a proxied space (never User 0), and never twice: the journal remembers every account it made.
- Processes enabled apps in order: ``youtube``, ``tiktok``, ``instagram``.
- Checks on-screen handle first; skips logout/login (0 daily tries) when already on the brand account.
- Gmail route: adds Gmail to the Android space first (via ``GoogleLogin.add_account``), then switches
  YouTube, TikTok ("Continue with Google" picking the exact Gmail), and Instagram (email + code).
- Devloop route: switches TikTok and Instagram with ``@devloop.store`` aliases, and YouTube with Gmail.
- Verifies the resulting on-screen handle after login; fails closed to ``needs_you / wrong_account``
  on any mismatch or unreadable handle.
"""

from __future__ import annotations

import json
import logging
import os
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from . import login_policy, takeover, timezone
from .incidents import WIB
from .adb import AdbLinkLostError
from .account_guard import (
    AccountGuardResult,
    _check_active_android_user,
    read_app_handle_readonly,
    resolve_expected_account,
)
from .bridge_events import BridgeClient, BridgeError
from .config import Settings
from .errors import NeedsCode, NeedsHuman, NonRecoverableStop, RobotError
from .fake import FakePhone
from .journal import ABORTED_BEFORE_SUBMIT, Journal, write_status
from .log import Secret
from .login.common import (
    AccountResult,
    account_in_space,
    check_account_allowed,
    is_devloop_email,
    resolve_gmail_secret,
    resolve_secret,
    resolve_tiktok_auth_method,
)
from .login.google import GoogleLogin
from .login.instagram import INSTAGRAM, InstagramLogin
from .login.tiktok import TikTokLogin
from .login.youtube import YOUTUBE, YouTubeAccount
from .post.tiktok import tiktok_package
from .secrets import Chameleon, ChameleonError, NotSaved
from .spaces import restore_screen_timeout, restore_stock_ime, wake_screen_stealth
from .vpn import ensure_standby_active, vpn_state, whitelist_doze
from .warmup import brand_files
from .warmup.seed_steer import norm_handle_strict
from .window import LockHeld, OutsideWindow, PhoneLock, describe_swap, swap_window_allowed

log = logging.getLogger("robotapp")

SWAP_APP_ORDER: tuple[str, ...] = ("youtube", "tiktok", "instagram")
SWAP_MAX_START_TEMP_C = 43.0
SWAP_HARD_STOP_TEMP_C = 45.0
SWAP_MIN_START_BATTERY = 25
SWAP_MIN_RUN_BATTERY = 20
SWAP_MAX_DAILY_TRIES = 3
ACCOUNTS_LOAD_WAIT_S = 40.0
SIGNED_UP = "signed_up"  # bridge detail: "save this handle in the brand file"
SIGNUP_CREATED = "signup_created"  # journal event: the account exists, never sign up again

_CAPTCHA_TOKENS = (
    "captcha",
    "puzzle",
    "slider",
    "verify you are human",
    "confirm you're human",
    "verify to continue",
    "drag the slider",
    "rotate the image",
    "real human behind",
)
_SIGNUP_TOKENS = (
    "google_login_no_account",
    "no tiktok account",
    "couldn't find your account",
    "couldn't find your google account",
    "not signed up",
    "needs_signup",
    "create nickname",
    "birthday",
    "no account found",
    "account doesn't exist",
)
_WRONG_ACCOUNT_TOKENS = (
    "wrong_account",
    "wrong account",
    "mismatch",
    "expected @",
    "signed into @",
)
_PHONE_WALL_TOKENS = (
    "phone_number",
    "phone number",
    "mobile number",
    "add your phone",
    "link your phone",
    "verify your phone",
    "via sms",
    "sms code",
    "sms verification",
    "text message",
)
_PASSWORD_TOKENS = (
    "password_missing",
    "incorrect password",
    "wrong password",
    "no password saved",
    "not saved in chameleon",
    "chameleon_token",
    "enter a password",
)
_DAILY_LIMIT_TOKENS = (
    "daily_login_limit",
    "daily_limit",
    "too many attempts",
    "maximum number of attempts",
    "try again later",
)


@dataclass
class SwapAppOutcome:
    app: str
    ok: bool
    state: str  # ready | needs_you | failed | skipped
    detail: str = ""
    handle: str | None = None
    already_ready: bool = False
    dry_run: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "ok": self.ok,
            "state": self.state,
            "detail": self.detail,
            "handle": self.handle,
            "already_ready": self.already_ready,
            "dry_run": self.dry_run,
        }


@dataclass
class SwapJobOutcome:
    job_id: str
    brand_id: str
    user: int
    state: str  # queued (deferred) | ready | needs_you | failed
    app: str | None = None
    detail: str = ""
    handle: str | None = None
    apps: dict[str, SwapAppOutcome] = field(default_factory=dict)
    deferred: bool = False
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return self.state == "ready" or (self.dry_run and self.state != "failed")

    def as_event(self) -> dict[str, Any]:
        return {
            "t": "swap_job",
            "job_id": self.job_id,
            "brand_id": self.brand_id,
            "user": self.user,
            "state": self.state,
            "app": self.app,
            "detail": self.detail,
            "handle": self.handle,
            "deferred": self.deferred,
            "dry_run": self.dry_run,
            "apps": {k: v.as_dict() for k, v in self.apps.items()},
        }


def _check_thermal_and_battery(phone: Any, *, phase: str = "start") -> tuple[bool, str, float | None, int | None]:
    """Enforce thermal (<43 C start, <45 C run) and battery (>=25% start, >=20% run) gates."""
    try:
        bat = phone.battery()
    except (OutsideWindow, LockHeld, AdbLinkLostError):
        raise
    except NonRecoverableStop as exc:
        if exc.scope == "phone":
            raise
        if isinstance(phone, FakePhone):
            return True, "", None, None
        return False, f"could not read phone battery ({type(exc).__name__})", None, None
    except Exception as exc:  # noqa: BLE001
        if isinstance(phone, FakePhone):
            return True, "", None, None
        return False, f"could not read phone battery ({type(exc).__name__})", None, None
    temp_c = float(bat.temperature_c)
    level = int(bat.level)
    max_temp = SWAP_MAX_START_TEMP_C if phase == "start" else SWAP_HARD_STOP_TEMP_C
    min_level = SWAP_MIN_START_BATTERY if phase == "start" else SWAP_MIN_RUN_BATTERY
    if temp_c >= max_temp:
        return False, f"phone battery too hot ({temp_c:.1f} C >= {max_temp:.1f} C)", temp_c, level
    if level < min_level:
        return False, f"phone battery too low ({level}% < {min_level}%)", temp_c, level
    return True, "", temp_c, level


def classify_swap_exception(exc: Exception, *, app: str = "") -> tuple[str, str]:
    """Map an exception raised during account swap to ``(state, detail)`` matching the bridge contract.

    When ``state == 'needs_you'``, ``detail`` ALWAYS starts with one of the 6 contract codes:
    ``needs_signup``, ``wrong_account``, ``captcha``, ``phone_number``, ``password_missing``,
    ``daily_login_limit``.
    """
    raw_msg = str(getattr(exc, "why", "") or str(exc) or type(exc).__name__).strip()
    kind_hint = str(getattr(exc, "kind", "") or "").strip().lower()
    low = f"{kind_hint} {raw_msg}".lower().replace("\u2019", "'")
    short_msg = raw_msg[:260]

    if isinstance(exc, NotSaved):
        return "needs_you", f"password_missing: {short_msg}"
    if any(tok in low for tok in _CAPTCHA_TOKENS):
        return "needs_you", f"captcha: {short_msg}"
    if any(tok in low for tok in _SIGNUP_TOKENS):
        return "needs_you", f"needs_signup: {short_msg}"
    if any(tok in low for tok in _WRONG_ACCOUNT_TOKENS):
        return "needs_you", f"wrong_account: {short_msg}"
    if any(tok in low for tok in _PHONE_WALL_TOKENS):
        return "needs_you", f"phone_number: {short_msg}"
    if any(tok in low for tok in _DAILY_LIMIT_TOKENS):
        return "needs_you", f"daily_login_limit: {short_msg}"
    if any(tok in low for tok in _PASSWORD_TOKENS):
        return "needs_you", f"password_missing: {short_msg}"
    if isinstance(exc, NeedsCode):
        return "failed", f"email_code_missing: {short_msg}"
    return "failed", f"{type(exc).__name__}: {short_msg}" if app else short_msg


def _resolve_app_credentials(
    brand_doc: dict[str, Any],
    app: str,
    chameleon: Chameleon | None,
) -> tuple[str, str, str, str]:
    """Return ``(email, email_account_id, profile_id, method)`` for ``(brand_doc, app)``.

    ``method`` is ``"google"`` (YouTube or TikTok Continue with Google) or ``"email"`` (Instagram or
    TikTok email/devloop). Never reads or returns passwords.
    """
    clean_app = brand_files.normalize_platform(app)
    raw_signin = brand_doc.get("signin")
    signin = dict(raw_signin) if isinstance(raw_signin, dict) else None
    email = (brand_files.signin_email_for(brand_doc, clean_app) or "").strip()
    dev = brand_doc.get("device") or {}
    pids = dev.get("chameleon_profile_ids") or {}
    profile_id = str(pids.get(clean_app) or "").strip()
    email_account_id = ""

    if clean_app == "youtube":
        method = "google"
    elif clean_app == "instagram":
        method = "email"
    else:
        if signin is not None:
            method = "google" if signin["route"] == "gmail" else "email"
        else:
            plat_cfg = (brand_doc.get("platforms") or {}).get("tiktok") or {}
            et = str(plat_cfg.get("email_type") or "").strip().lower()
            method = "google" if et == "google_signin" else "email"

    if chameleon is not None:
        if email:
            try:
                resolved_email, acct_id, resolved_pid = chameleon.resolve_account_from_chameleon(
                    email=email,
                    profile_id="",
                    platform=clean_app,
                )
                email = email or resolved_email
                email_account_id = acct_id or email_account_id
                if not profile_id and resolved_pid:
                    profile_id = resolved_pid
            except ChameleonError as exc:
                log.debug("swap: chameleon email lookup skipped for %s/%s: %s", brand_doc["brand_id"], clean_app, exc)
        if (not email or not email_account_id) and profile_id:
            try:
                resolved_email, acct_id, resolved_pid = chameleon.resolve_account_from_chameleon(
                    email=email,
                    profile_id=profile_id,
                    platform=clean_app,
                )
                email = email or resolved_email
                email_account_id = email_account_id or acct_id
                profile_id = profile_id or resolved_pid
            except ChameleonError as exc:
                log.debug("swap: chameleon profile lookup skipped for %s/%s: %s", brand_doc["brand_id"], clean_app, exc)

    if clean_app == "tiktok" and signin is None and email:
        plat_cfg = (brand_doc.get("platforms") or {}).get("tiktok") or {}
        et = str(plat_cfg.get("email_type") or "").strip().lower()
        if not et:
            method = resolve_tiktok_auth_method("auto", email=email, profile_id=profile_id)

    check_account_allowed(profile_id=profile_id, email=email)
    return email, email_account_id, profile_id, method


def _fetch_gmail_password(
    chameleon: Chameleon | None,
    *,
    email: str,
    email_account_id: str,
    password_env: str = "",
) -> Secret:
    """Fetch Gmail password from Chameleon (or explicit env var if provided), else raise NotSaved."""
    if chameleon is not None and not email_account_id and email:
        try:
            item = chameleon.email_account_by_address(email)
            if isinstance(item, dict):
                email_account_id = str(item.get("id") or "")
        except ChameleonError:
            pass
    if chameleon is not None and email_account_id:
        return chameleon.email_password(email_account_id)
    if password_env:
        sec = resolve_gmail_secret(chameleon, account_id=email_account_id, password_env=password_env)
        if sec is not None:
            return sec
    raise NotSaved(f"Gmail password not saved in Chameleon for {email or 'account'}")


def _fetch_platform_password(
    chameleon: Chameleon | None,
    *,
    app: str,
    email: str,
    profile_id: str,
    email_account_id: str,
    method: str,
    password_env: str = "",
) -> Secret | None:
    """Fetch password for ``app`` from Chameleon only. Returns None for TikTok Google sign-in."""
    if app == "tiktok" and method == "google":
        return None
    if app == "youtube":
        return _fetch_gmail_password(
            chameleon,
            email=email,
            email_account_id=email_account_id,
            password_env=password_env,
        )
    # Instagram or TikTok email/devloop login: check platform-password first, then email-account password.
    if chameleon is not None and profile_id:
        try:
            return chameleon.platform_password(profile_id, app)
        except NotSaved:
            pass
    if chameleon is not None and not email_account_id and email:
        try:
            item = chameleon.email_account_by_address(email)
            if isinstance(item, dict):
                email_account_id = str(item.get("id") or "")
        except ChameleonError:
            pass
    if chameleon is not None and email_account_id:
        return chameleon.email_password(email_account_id)
    if password_env:
        try:
            return resolve_secret(
                None,
                profile_id="",
                platform=app,
                account_id="",
                password_env=password_env,
            )
        except RobotError:
            pass
    raise NotSaved(f"no {app} password saved in Chameleon for {email or profile_id or 'brand'}")


def _safe_bridge_update(
    bridge: BridgeClient | None,
    job_id: str,
    *,
    state: str,
    app: str | None = None,
    detail: str = "",
    handle: str | None = None,
    report_to_bridge: bool = True,
) -> None:
    if bridge is None or not report_to_bridge or not job_id or not bridge.configured:
        return
    try:
        bridge.update_swap_job(job_id, state=state, app=app or "", detail=detail, handle=handle)
    except BridgeError as exc:
        log.warning("swap: could not report job %s state=%s to bridge: %s", job_id, state, exc)


def _prior_signup(journal: Journal, *, brand_id: str, app: str, email: str) -> tuple[bool, str]:
    """``(made, handle)`` of an account the robot already made for this brand or email; handle may be ""."""
    rows = journal.db.execute(
        """
        SELECT jobs.payload, journal.detail FROM journal JOIN jobs ON jobs.id = journal.job_id
        WHERE journal.event = ? AND journal.platform = ? ORDER BY journal.id DESC
        """,
        (SIGNUP_CREATED, app),
    ).fetchall()
    made = False
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
            detail = json.loads(row["detail"] or "{}")
        except ValueError:
            continue
        same_email = bool(email) and str(payload.get("email") or "").lower() == email.lower()
        if payload.get("brand_id") != brand_id and not same_email:
            continue
        made = True
        handle = norm_handle_strict(str(detail.get("handle") or ""))
        if handle:
            return True, handle
    return made, ""


def _handle_owner(handle: str, app: str, *, not_brand: str, brands_dir: Path | str | None) -> str:
    """Name of ANOTHER brand that already uses ``handle`` on ``app``, or ""."""
    for doc in brand_files.load_brands(brands_dir).values():
        if doc["brand_id"] == not_brand:
            continue
        for device in ("phone", "laptop"):
            if norm_handle_strict(brand_files.expected_handle_for(doc, app, device=device)) == handle:
                return str(doc["name"])
    return ""


def _save_new_handle(
    bridge: BridgeClient | None, job_id: str, *, app: str, handle: str, report_to_bridge: bool,
) -> str:
    """Report a new account's handle so ClipMaker writes it in the brand file. Returns a reason when it did not."""
    if bridge is None or not report_to_bridge or not bridge.configured:
        return ""
    try:
        bridge.update_swap_job(job_id, state="running", app=app, detail=SIGNED_UP, handle=handle)
    except BridgeError as exc:
        return str(exc)[:160]
    return ""


def _emit_swap_event(
    bridge: BridgeClient | None,
    emit: Callable[[dict[str, Any]], None],
    *,
    brand_id: str,
    user: int,
    app: str | None,
    state: str,
    detail: str = "",
    handle: str | None = None,
    job_id: str = "",
) -> None:
    clean_handle = str(handle).strip().lstrip("@") if handle else None
    emit({
        "t": "swap",
        "job_id": job_id,
        "brand_id": brand_id,
        "user": int(user),
        "app": app,
        "state": state,
        "detail": detail,
        "handle": clean_handle,
    })
    if (
        bridge is not None
        and (brand_id or "").strip()
        and not isinstance(user, bool)
        and int(user) in brand_files.PHONE_SPACE_USERS
    ):
        bridge.record_event(
            brand_id=brand_id,
            user=int(user),
            app=app,
            kind="swap",
            data={
                "job_id": job_id,
                "state": state,
                "detail": detail,
                "handle": clean_handle,
            },
            force_try=True,
        )


def _emit_guard_bridge_event(
    bridge: BridgeClient | None,
    emit: Callable[[dict[str, Any]], None],
    *,
    brand_id: str,
    user: int,
    app: str,
    ok: bool,
    expected_handle: str,
    actual_handle: str | None,
    reason: str,
    detail: str,
    source: str = "brand_file",
) -> None:
    kind = "guard_ok" if ok else "guard_fail"
    clean_exp = str(expected_handle or "").strip().lstrip("@")
    clean_act = str(actual_handle).strip().lstrip("@") if actual_handle else None
    emit({
        "t": kind,
        "brand_id": brand_id,
        "platform": app,
        "app": app,
        "user": int(user),
        "expected_handle": clean_exp,
        "actual_handle": clean_act,
        "reason": reason,
        "detail": detail,
        "source": source,
    })
    if (
        bridge is not None
        and (brand_id or "").strip()
        and not isinstance(user, bool)
        and int(user) in brand_files.PHONE_SPACE_USERS
    ):
        bridge.record_event(
            brand_id=brand_id,
            user=int(user),
            app=app,
            kind=kind,
            data={
                "expected": clean_exp,
                "actual": clean_act,
                "handle": clean_act or clean_exp,
                "expected_handle": clean_exp,
                "actual_handle": clean_act,
                "reason": reason,
                "detail": detail,
                "source": source,
            },
            force_try=True,
        )


def _account_shows_up(
    phone: Any, user: int, email: str, *, sleep: Callable[[float], None] = time.sleep, wait_s: float = 40.0,
) -> bool:
    """Android lists a space's accounts some seconds after the first start since a reboot (2026-12-24): an empty list
    then looked like "not signed in" and led to a needless Google sign-in."""
    for _ in range(int(wait_s // 5)):
        if account_in_space(phone, user, email):
            return True
        sleep(5.0)
    return account_in_space(phone, user, email)


def _owner_extra_tries(data_dir: Path, user: int, today: date | None = None) -> int:
    """More app tries for one space on one WIB day, only on the owner's order: data/extra_tries.json
    ``{"date": "2026-12-24", "user": 12, "extra": 1}``. The Google sign-in cap never moves."""
    try:
        doc = json.loads((data_dir / "extra_tries.json").read_text(encoding="utf-8"))
        if doc["date"] == (today or datetime.now(WIB).date()).isoformat() and int(doc["user"]) == user:
            return max(0, min(2, int(doc["extra"])))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 0


def _enabled_apps_for_brand(brand_doc: dict[str, Any], requested_apps: tuple[str, ...] | None = None) -> list[str]:
    plats = brand_doc.get("platforms") or {}
    enabled = [app for app in SWAP_APP_ORDER if isinstance(plats.get(app), dict) and plats[app].get("enabled")]
    if requested_apps:
        wanted = {brand_files.normalize_platform(a) for a in requested_apps if a}
        return [app for app in enabled if app in wanted]
    return enabled


def _prepare_space_for_brand(
    phone: Any,
    screen: Any,
    chameleon: Chameleon | None,
    settings: Settings,
    brand_doc: dict[str, Any],
    user: int,
    emit: Callable[[dict[str, Any]], None],
) -> tuple[bool, str, str | None]:
    """Enter Android ``user`` with exact network/timezone rules (User 0 = no VPN; 10/11/12 = VPN + US TZ)."""
    from .cli import _ensure_vpn_up, _wake_screen, ensure_vpn, enter_space

    is_fake = isinstance(phone, FakePhone)
    proxy_id = str(brand_doc.get("proxy_id") or "").strip()
    if user == 0:
        if proxy_id:
            return False, f"User 0 brand {brand_doc['brand_id']} cannot have proxy_id={proxy_id!r}", None
        if not is_fake and vpn_state(phone, 0).get("up"):
            return False, "owner user 0 has an active VPN; refusing User 0 slot operation", None
    else:
        for pkg in ("com.ss.android.ugc.trill", "com.google.android.youtube"):
            try:
                phone.force_stop(pkg, 0)
            except (OutsideWindow, LockHeld, AdbLinkLostError):
                raise
            except NonRecoverableStop as exc:
                if exc.scope == "phone":
                    raise
            except Exception:  # noqa: BLE001
                pass
        loc_tz = str((brand_doc.get("locale") or {}).get("timezone") or "").strip()
        target_tz = loc_tz if (loc_tz and loc_tz != timezone.JAKARTA) else timezone.NEW_YORK
        timezone.to_us(phone, target_tz)

    _wake_screen(phone)
    enter_space(phone, user)
    prev_timeout: str | None = None
    if not is_fake:
        try:
            prev_timeout = wake_screen_stealth(phone, user_id=user, extend_timeout_ms=300000)
        except (OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except NonRecoverableStop as exc:
            if exc.scope == "phone":
                raise
            _wake_screen(phone)
        except Exception:  # noqa: BLE001
            _wake_screen(phone)
        try:
            restore_stock_ime(phone, user)
        except (OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except NonRecoverableStop as exc:
            if exc.scope == "phone":
                raise
        except Exception:  # noqa: BLE001
            pass

    if user != 0 and not is_fake:
        ensure_standby_active(phone, user)
        whitelist_doze(phone)
        if proxy_id and chameleon is not None:
            ok_vpn = ensure_vpn(
                phone,
                screen,
                chameleon,
                settings,
                user,
                proxy_id,
                emit,
                wait_s=25.0,
                require_lockdown=True,
                strict_proxy=True,
            )
            if not ok_vpn:
                return False, f"space {user} VPN is not up with lockdown; refusing slot operation", prev_timeout
        else:
            _ensure_vpn_up(phone, screen, user, emit)
            st = vpn_state(phone, user)
            if not (st.get("up") and st.get("lockdown")):
                return False, f"space {user} VPN must be up with lockdown enabled (got {st})", prev_timeout
    return True, "", prev_timeout


def _logout_then_signup(flow: Any, email: str, secret: Secret | None, pkg: str, *, dry_run: bool, job_id: str, **kw: Any) -> AccountResult:
    """Sign out the account that is in the app now, then make the new one (the flows refuse a live session)."""
    out = flow.logout_account(pkg, email=email, dry_run=dry_run, job_id=job_id)
    if dry_run and out.stopped_on != "already_logged_out":
        return out  # a dry run keeps the old session, so the sign-up form cannot open
    return flow.signup_account(email, secret, pkg, dry_run=dry_run, job_id=job_id, **kw)


def run_swap_job(
    job: dict[str, Any],
    *,
    phone: Any,
    screen: Any,
    settings: Settings,
    journal: Journal,
    chameleon: Chameleon | None = None,
    bridge: BridgeClient | None = None,
    emit: Callable[[dict[str, Any]], None] = lambda _ev: None,
    brands_dir: Path | str | None = None,
    requested_apps: tuple[str, ...] | None = None,
    dry_run: bool = False,
    report_to_bridge: bool = True,
    code_provider: Callable[[], str] | None = None,
    password_env: str = "",
    sleep: Callable[[float], None] = time.sleep,
    # Testable dependency seams for fake-screen tests:
    read_handle_fn: Callable[..., tuple[str | None, str | None]] | None = None,
    google_cls: type[GoogleLogin] = GoogleLogin,
    youtube_cls: type[YouTubeAccount] = YouTubeAccount,
    tiktok_cls: type[TikTokLogin] = TikTokLogin,
    instagram_cls: type[InstagramLogin] = InstagramLogin,
) -> SwapJobOutcome:
    """Execute one phone slot swap job safely across YouTube, TikTok, and Instagram."""
    from .cli import _cleanup_space

    reader = read_handle_fn or read_app_handle_readonly

    job_id = str(job.get("job_id") or f"swap-local-{uuid.uuid4().hex[:8]}").strip()
    raw_brand = str(job.get("brand_id") or "").strip().lower()
    raw_user = job.get("user")
    if isinstance(raw_user, bool):
        user = -1
    else:
        try:
            user = int(raw_user)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            user = -1

    effective_report = bool(report_to_bridge) and not bool(dry_run)
    event_bridge = bridge if effective_report else None

    # 1. Hard window gate (never bypassed by build mode).
    if not swap_window_allowed():
        raise OutsideWindow(f"slot swap is blocked during 05:30-10:00 WIB ({describe_swap()})")

    # 2. Validate brand & slot assignment (fail closed).
    if not raw_brand or brand_files.is_off_limits_ref(raw_brand):
        detail = f"refusing off-limits or empty brand {raw_brand!r}"
        _safe_bridge_update(bridge, job_id, state="failed", detail=detail, report_to_bridge=effective_report)
        return SwapJobOutcome(job_id=job_id, brand_id=raw_brand, user=user, state="failed", detail=detail, dry_run=dry_run)

    if user not in brand_files.PHONE_SPACE_USERS:
        detail = f"invalid phone slot user {raw_user!r}; expected one of {brand_files.PHONE_SPACE_USERS}"
        _safe_bridge_update(bridge, job_id, state="failed", detail=detail, report_to_bridge=effective_report)
        return SwapJobOutcome(job_id=job_id, brand_id=raw_brand, user=user, state="failed", detail=detail, dry_run=dry_run)

    brand_doc = brand_files.find_brand(raw_brand, brands_dir=brands_dir)
    if brand_doc is None:
        detail = f"brand file not found for {raw_brand!r}"
        _safe_bridge_update(bridge, job_id, state="failed", detail=detail, report_to_bridge=effective_report)
        return SwapJobOutcome(job_id=job_id, brand_id=raw_brand, user=user, state="failed", detail=detail, dry_run=dry_run)

    brand_id = str(brand_doc["brand_id"])
    assigned_user = (brand_doc.get("device") or {}).get("phone_space_user")
    if isinstance(assigned_user, bool) or assigned_user is None or int(assigned_user) != user:
        detail = f"brand {brand_id} is assigned to space {assigned_user!r}, not slot user {user}"
        _safe_bridge_update(bridge, job_id, state="failed", detail=detail, report_to_bridge=effective_report)
        return SwapJobOutcome(job_id=job_id, brand_id=brand_id, user=user, state="failed", detail=detail, dry_run=dry_run)

    if user == 0 and str(brand_doc.get("proxy_id") or "").strip():
        detail = f"brand {brand_id} in User 0 must not have a proxy_id"
        _safe_bridge_update(bridge, job_id, state="failed", detail=detail, report_to_bridge=effective_report)
        return SwapJobOutcome(job_id=job_id, brand_id=brand_id, user=user, state="failed", detail=detail, dry_run=dry_run)

    all_enabled_apps = _enabled_apps_for_brand(brand_doc, requested_apps=None)
    target_apps = _enabled_apps_for_brand(brand_doc, requested_apps=requested_apps)
    if not target_apps:
        detail = f"brand {brand_id} has no enabled phone platforms"
        _safe_bridge_update(bridge, job_id, state="failed", detail=detail, report_to_bridge=effective_report)
        return SwapJobOutcome(job_id=job_id, brand_id=brand_id, user=user, state="failed", detail=detail, dry_run=dry_run)
    is_partial_subset = set(target_apps) < set(all_enabled_apps)

    signup_mode = str(job.get("mode") or "swap").strip().lower() == "signup"
    if signup_mode:
        why = ""
        if user == 0:
            why = "sign-up is not allowed in User 0"
        elif not str(brand_doc.get("proxy_id") or "").strip():
            why = f"brand {brand_id} has no proxy; sign-up would use the last brand's network"
        elif chameleon is None:
            why = "Chameleon is not reachable; the robot cannot check the brand's proxy"
        if why:
            _safe_bridge_update(bridge, job_id, state="failed", detail=why, report_to_bridge=effective_report)
            return SwapJobOutcome(job_id=job_id, brand_id=brand_id, user=user, state="failed", detail=why, dry_run=dry_run)

    # 3. Thermal & battery start check: if too hot or low battery, defer WITHOUT failing the queued job!
    ok_bat, bat_why, temp_c, level = _check_thermal_and_battery(phone, phase="start")
    if not ok_bat:
        emit({
            "t": "info",
            "name": "swap_deferred_thermal",
            "job_id": job_id,
            "brand_id": brand_id,
            "user": user,
            "temp_c": temp_c,
            "battery_pct": level,
            "reason": bat_why,
        })
        return SwapJobOutcome(
            job_id=job_id,
            brand_id=brand_id,
            user=user,
            state="queued",
            detail=bat_why,
            deferred=True,
            dry_run=dry_run,
        )

    _safe_bridge_update(bridge, job_id, state="running", detail="starting", report_to_bridge=effective_report)
    marked_running = True

    incidents_dir = settings.data_dir / "incidents"
    device_id = login_policy.phone_device_id(phone)
    app_outcomes: dict[str, SwapAppOutcome] = {}
    packages_touched: list[str] = []
    ensured_gmails: set[str] = set()
    failed_gmails: dict[str, tuple[str, str]] = {}
    prev_timeout: str | None = None
    space_entered = False

    def hold_stuck(exc: Exception, app: str, secret: Secret | None) -> bool:
        """Finish a stuck step in place (robotapp/takeover.py). Never for a CAPTCHA, a limit or a dry run."""
        if dry_run or not signup_mode or isinstance(exc, (OutsideWindow, LockHeld, AdbLinkLostError)):
            return False
        if isinstance(exc, NonRecoverableStop) and exc.scope == "phone":
            return False
        why = classify_swap_exception(exc, app=app)[1]
        if why.startswith(("captcha", "daily_login_limit", "phone_number")):
            return False
        return takeover.hold(
            phone, screen, data_dir=settings.data_dir, app=app, user=user, why=why, secret=secret, emit=emit, sleep=sleep,
            may_run=lambda: swap_window_allowed() and _check_thermal_and_battery(phone, phase="run")[0],
        )

    try:
        ok_space, space_why, prev_timeout = _prepare_space_for_brand(
            phone, screen, chameleon, settings, brand_doc, user, emit,
        )
        space_entered = True
        if not ok_space:
            _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=None, state="failed", detail=space_why, job_id=job_id)
            _safe_bridge_update(bridge, job_id, state="failed", detail=space_why, report_to_bridge=effective_report)
            return SwapJobOutcome(job_id=job_id, brand_id=brand_id, user=user, state="failed", detail=space_why, dry_run=dry_run)

        user_ok, user_why = _check_active_android_user(phone, user)
        if not user_ok:
            _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=None, state="failed", detail=user_why, job_id=job_id)
            _safe_bridge_update(bridge, job_id, state="failed", detail=user_why, report_to_bridge=effective_report)
            return SwapJobOutcome(job_id=job_id, brand_id=brand_id, user=user, state="failed", detail=user_why, dry_run=dry_run)

        for app in target_apps:
            if not swap_window_allowed():
                raise OutsideWindow(f"slot swap hit 05:30-10:00 WIB block before {app} ({describe_swap()})")
            ok_run_bat, run_bat_why, _, _ = _check_thermal_and_battery(phone, phase="run")
            if not ok_run_bat:
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="failed", detail=run_bat_why, job_id=job_id)
                _safe_bridge_update(bridge, job_id, state="failed", app=app, detail=run_bat_why, report_to_bridge=effective_report)
                return SwapJobOutcome(
                    job_id=job_id,
                    brand_id=brand_id,
                    user=user,
                    state="failed",
                    app=app,
                    detail=run_bat_why,
                    apps=app_outcomes,
                    dry_run=dry_run,
                )

            _safe_bridge_update(bridge, job_id, state="running", app=app, detail="checking", report_to_bridge=effective_report)
            pkg = tiktok_package(user) if app == "tiktok" else (INSTAGRAM if app == "instagram" else YOUTUBE)
            # An app that stopped half-way can come back to the front later (2026-12-24: TikTok's "Add birthday"
            # covered Instagram's sign-up), so close the apps of the steps before this one.
            for earlier in packages_touched:
                if earlier != pkg:
                    try:
                        phone.force_stop(earlier, user)
                    except (OutsideWindow, LockHeld, AdbLinkLostError):
                        raise
                    except NonRecoverableStop as exc:
                        if exc.scope == "phone":
                            raise
                    except Exception:  # noqa: BLE001
                        pass
            if pkg not in packages_touched:
                packages_touched.append(pkg)

            expected_handle = norm_handle_strict(
                brand_files.brand_expected_handle(brand_id, app, brands_dir=brands_dir)
            )
            signing_up = False  # make a new account in this pass
            new_account = False  # the handle is not in the brand file yet: report it to ClipMaker
            no_handle_detail = f"needs_signup: brand {brand_id} has empty handle for {app}"
            if not expected_handle and signup_mode:
                made, made_handle = _prior_signup(
                    journal, brand_id=brand_id, app=app, email=(brand_files.signin_email_for(brand_doc, app) or "").strip(),
                )
                new_account = True
                if made_handle:
                    expected_handle = made_handle
                elif made:
                    no_handle_detail = f"needs_signup: the {app} account exists, but its handle is unknown; type it in the brand settings"
                else:
                    signing_up = True
            if not expected_handle and not signing_up:
                detail = no_handle_detail
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, job_id=job_id)
                continue

            # Step A: Read on-screen handle first; skip logout/login when already on the brand's account.
            # A sign-up has no handle to compare with; its flow signs out the old account in step F.
            try:
                current_handle, _ = (None, None) if signing_up else reader(
                    phone,
                    screen,
                    platform=app,
                    user=user,
                    expected_handle=expected_handle,
                    package=pkg,
                    emit=emit,
                    shots_dir=settings.shots_dir,
                    sleep=sleep,
                )
            except (OutsideWindow, LockHeld, AdbLinkLostError):
                raise
            except NonRecoverableStop as exc:
                if exc.scope == "phone":
                    raise
                st, det = classify_swap_exception(exc, app=app)
                if st == "needs_you" and det.startswith("captcha"):
                    login_policy.record_captcha_stop(journal, f"{job_id}-{app}-guard", platform=app, user=user, why=det)
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue
            except NeedsHuman as exc:
                st, det = classify_swap_exception(exc, app=app)
                if st == "needs_you" and det.startswith("captcha"):
                    login_policy.record_captcha_stop(journal, f"{job_id}-{app}-guard", platform=app, user=user, why=det)
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue
            if not signing_up and norm_handle_strict(current_handle or "") == expected_handle:
                verified = current_handle if str(current_handle).startswith("@") else f"@{expected_handle}"
                if new_account:
                    unsaved = _save_new_handle(bridge, job_id, app=app, handle=verified, report_to_bridge=effective_report)
                    if unsaved:
                        detail = f"needs_signup: {verified} is signed in, but ClipMaker did not save the handle ({unsaved})"
                        app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, handle=verified, dry_run=dry_run)
                        _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, handle=verified, job_id=job_id)
                        continue
                app_outcomes[app] = SwapAppOutcome(
                    app=app,
                    ok=True,
                    state="ready",
                    detail="already_ready",
                    handle=verified,
                    already_ready=True,
                    dry_run=dry_run,
                )
                _emit_guard_bridge_event(
                    event_bridge,
                    emit,
                    brand_id=brand_id,
                    user=user,
                    app=app,
                    ok=True,
                    expected_handle=expected_handle,
                    actual_handle=verified,
                    reason="ok",
                    detail=f"already logged into {verified} in user {user}",
                )
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="ready", detail="already_ready", handle=verified, job_id=job_id)
                _safe_bridge_update(bridge, job_id, state="running", app=app, detail="already_ready", handle=verified, report_to_bridge=effective_report)
                continue

            # Step B: Resolve route/email/profile from brand file + Chameleon.
            try:
                email, email_acct_id, profile_id, method = _resolve_app_credentials(brand_doc, app, chameleon)
            except RobotError as exc:
                st, det = classify_swap_exception(exc, app=app)
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue

            if not email:
                detail = f"password_missing: no sign-in email found for {brand_id}/{app}"
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, job_id=job_id)
                continue

            if (app == "youtube" or (app == "tiktok" and method == "google")) and is_devloop_email(email):
                detail = f"password_missing: {app} Google sign-in requires @gmail.com, got {email}"
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, job_id=job_id)
                continue

            # Step C: Pre-login safety checks (open CAPTCHA stop + 3/day cap).
            if not dry_run:
                open_captcha = login_policy.has_open_captcha_stop(journal, platform=app, user=user, profile_id=profile_id)
                if open_captcha:
                    detail = f"captcha: prior CAPTCHA stop on {app} ({open_captcha})"
                    app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, dry_run=dry_run)
                    _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, job_id=job_id)
                    continue

                tries = journal.account_tries_today(app, user)
                if tries >= SWAP_MAX_DAILY_TRIES + _owner_extra_tries(settings.data_dir, user):
                    detail = f"daily_login_limit: {tries} {app} login attempts already used today in user {user}"
                    app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, dry_run=dry_run)
                    _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, job_id=job_id)
                    continue

            # Step D: Gmail route prerequisite — ensure Gmail is signed into the Android space first!
            em_low = email.lower()
            needs_gmail_in_space = em_low.endswith("@gmail.com")
            if needs_gmail_in_space and em_low in failed_gmails:
                st, det = failed_gmails[em_low]
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue
            if needs_gmail_in_space and em_low not in ensured_gmails:
                if _account_shows_up(phone, user, email, sleep=sleep, wait_s=0.0 if dry_run else ACCOUNTS_LOAD_WAIT_S):
                    ensured_gmails.add(em_low)
                else:
                    gmail_profile_key = email_acct_id or em_low
                    if not dry_run:
                        open_g_captcha = (
                            login_policy.has_open_captcha_stop(journal, platform="google", user=user, profile_id=gmail_profile_key)
                            or login_policy.has_open_captcha_stop(journal, platform="google", user=user, profile_id="")
                        )
                        if open_g_captcha:
                            det = f"captcha: prior CAPTCHA stop on google ({open_g_captcha})"
                            failed_gmails[em_low] = ("needs_you", det)
                            app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=det, dry_run=dry_run)
                            _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=det, job_id=job_id)
                            continue
                        g_tries = journal.account_tries_today("google", user)
                        if g_tries >= SWAP_MAX_DAILY_TRIES:
                            det = f"daily_login_limit: {g_tries} google login attempts already used today in user {user}"
                            failed_gmails[em_low] = ("needs_you", det)
                            app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=det, dry_run=dry_run)
                            _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=det, job_id=job_id)
                            continue
                    try:
                        g_secret = _fetch_gmail_password(
                            chameleon,
                            email=email,
                            email_account_id=email_acct_id,
                            password_env=password_env,
                        )
                    except (NotSaved, ChameleonError, RobotError) as exc:
                        st, det = classify_swap_exception(exc, app="google")
                        failed_gmails[em_low] = (st, det)
                        app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                        _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                        continue
                    gmail_job_id = f"{job_id}-gmail-{uuid.uuid4().hex[:6]}"
                    journal.start_job(
                        gmail_job_id,
                        "account_login",
                        brand=brand_doc["name"],
                        payload={
                            "platform": "google",
                            "user": user,
                            "email": email,
                            "brand_id": brand_id,
                            "profile": gmail_profile_key,
                            "swap_job_id": job_id,
                            "method": "google_add",
                            "dry_run": dry_run,
                            "device_id": device_id,
                        },
                    )
                    try:
                        emit({"t": "info", "name": "swap_ensure_gmail", "job_id": job_id, "user": user, "app": app, "email": email})
                        _safe_bridge_update(bridge, job_id, state="running", app=app, detail="adding_gmail", report_to_bridge=effective_report)

                        def emit_google(ev: dict[str, Any], app: str = app) -> None:
                            emit(ev)
                            if ev.get("name") == "google_approval":     # show it on the slot card while Google waits
                                _safe_bridge_update(bridge, job_id, state="running", app=app,
                                                    detail=f"Owner of {email}: {ev['todo']}", report_to_bridge=effective_report)

                        g_flow = google_cls(
                            phone,
                            screen,
                            chameleon,  # type: ignore[arg-type]
                            emit=emit_google,
                            shots_dir=settings.shots_dir,
                            code_provider=code_provider,
                        )
                        try:
                            g_flow.add_account(
                                email,
                                g_secret,
                                user,
                                email_account_id=email_acct_id,
                                dry_run=dry_run,
                                incidents_dir=incidents_dir,
                                job_id=gmail_job_id,
                            )
                        except Exception as exc:  # noqa: BLE001
                            if not (hold_stuck(exc, "google", g_secret) and account_in_space(phone, user, email)):
                                raise
                        if dry_run:
                            journal.mark(gmail_job_id, ABORTED_BEFORE_SUBMIT, platform="google", detail={"dry_run": True})
                        journal.set_state(gmail_job_id, "done")
                        ensured_gmails.add(em_low)
                    except (OutsideWindow, LockHeld, AdbLinkLostError):
                        journal.set_state(gmail_job_id, "failed")
                        raise
                    except NonRecoverableStop as exc:
                        if exc.scope == "phone":
                            journal.set_state(gmail_job_id, "failed")
                            raise
                        st, det = classify_swap_exception(exc, app="google")
                        if st == "needs_you" and det.startswith("captcha"):
                            login_policy.record_captcha_stop(
                                journal, gmail_job_id, platform="google", user=user, profile_id=gmail_profile_key, why=det,
                            )
                        journal.set_state(gmail_job_id, "needs_human" if st == "needs_you" else "failed")
                        failed_gmails[em_low] = (st, det)
                        app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                        _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                        continue
                    except (NeedsHuman, NeedsCode, RobotError, ChameleonError, Exception) as exc:  # noqa: BLE001
                        st, det = classify_swap_exception(exc, app="google")
                        if st == "needs_you" and det.startswith("captcha"):
                            login_policy.record_captcha_stop(
                                journal, gmail_job_id, platform="google", user=user, profile_id=gmail_profile_key, why=det,
                            )
                        journal.set_state(gmail_job_id, "needs_human" if st == "needs_you" else "failed")
                        failed_gmails[em_low] = (st, det)
                        app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                        _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                        continue
                    finally:
                        del g_secret

            # Step E: Fetch platform password (only when required; never for TikTok Google sign-in or already-in-space YouTube).
            app_secret: Secret | None = None
            need_app_secret = not (app == "tiktok" and method == "google") and not (
                app == "youtube" and account_in_space(phone, user, email)
            )
            if need_app_secret:
                try:
                    app_secret = _fetch_platform_password(
                        chameleon,
                        app=app,
                        email=email,
                        profile_id=profile_id,
                        email_account_id=email_acct_id,
                        method=method,
                        password_env=password_env,
                    )
                except (NotSaved, ChameleonError, RobotError) as exc:
                    st, det = classify_swap_exception(exc, app=app)
                    app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                    _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                    continue

            # Step F: Execute existing switch=True login flow, or the sign-up flow (never clears app data).
            sub_job_id = f"{job_id}-{app}-{uuid.uuid4().hex[:6]}"
            journal.start_job(
                sub_job_id,
                "account_signup" if signing_up else "account_login",
                brand=brand_doc["name"],
                payload={
                    "platform": app,
                    "user": user,
                    "email": email,
                    "brand_id": brand_id,
                    "profile": profile_id,
                    "swap_job_id": job_id,
                    "method": method,
                    "dry_run": dry_run,
                    "device_id": device_id,
                },
            )
            _safe_bridge_update(bridge, job_id, state="running", app=app, detail="signing_up" if signing_up else "switching", report_to_bridge=effective_report)
            res: AccountResult | None = None
            flow_exc: Exception | None = None
            signup_kw: dict[str, Any] = {}
            if signing_up:
                signup_kw = {"username": brand_doc["name"], "display_name": brand_doc["name"]}
                if app != "youtube":  # an adult birth date, different for every account
                    signup_kw.update(
                        birth_year=random.randint(1995, 2004), birth_month=random.randint(1, 12), birth_day=random.randint(1, 28),
                    )
            try:
                if app == "youtube":
                    yt = youtube_cls(
                        phone,
                        screen,
                        chameleon,
                        emit=emit,
                        shots_dir=settings.shots_dir,
                        incidents_dir=incidents_dir,
                        code_provider=code_provider,
                    )
                    if signing_up:
                        res = yt.signup_account(
                            email, app_secret, user, email_account_id=email_acct_id, dry_run=dry_run, job_id=sub_job_id, **signup_kw,
                        )
                    else:
                        res = yt.login_account(
                            email,
                            app_secret,
                            user,
                            email_account_id=email_acct_id,
                            dry_run=dry_run,
                            switch=True,
                            job_id=sub_job_id,
                        )
                elif app == "tiktok":
                    tt = tiktok_cls(
                        phone,
                        screen,
                        chameleon,
                        emit=emit,
                        shots_dir=settings.shots_dir,
                        code_provider=code_provider,
                        user=user,
                        incidents_dir=incidents_dir,
                    )
                    if signing_up:
                        res = _logout_then_signup(
                            tt, email, app_secret, pkg, profile_id=profile_id, dry_run=dry_run, method=method, job_id=sub_job_id, **signup_kw,
                        )
                    else:
                        res = tt.login_account(
                            email,
                            app_secret,
                            pkg,
                            profile_id=profile_id,
                            dry_run=dry_run,
                            switch=True,
                            expected_handle=expected_handle,
                            method=method,
                            job_id=sub_job_id,
                        )
                else:
                    ig = instagram_cls(
                        phone,
                        screen,
                        chameleon,
                        emit=emit,
                        shots_dir=settings.shots_dir,
                        code_provider=code_provider,
                        user=user,
                        incidents_dir=incidents_dir,
                    )
                    if signing_up:
                        res = _logout_then_signup(
                            ig, email, app_secret, pkg, profile_id=profile_id, dry_run=dry_run, job_id=sub_job_id, **signup_kw,
                        )
                    else:
                        res = ig.login_account(
                            email,
                            app_secret,
                            pkg,
                            profile_id=profile_id,
                            dry_run=dry_run,
                            switch=True,
                            expected_handle=expected_handle,
                            job_id=sub_job_id,
                        )
            except (OutsideWindow, LockHeld, AdbLinkLostError):
                journal.set_state(sub_job_id, "failed")
                raise
            except NonRecoverableStop as exc:
                if exc.scope == "phone":
                    journal.set_state(sub_job_id, "failed")
                    raise
                flow_exc = exc
            except (NeedsHuman, NeedsCode, RobotError, ChameleonError, Exception) as exc:  # noqa: BLE001
                flow_exc = exc
            if flow_exc is not None and signing_up and hold_stuck(flow_exc, app, app_secret):
                flow_exc = None      # finished in place; step G reads and checks the new handle as usual
                res = AccountResult(
                    ok=True, action="signup", app=app, user=user, email=email, logged_in=True, dry_run=False,
                    stopped_on=f"{app}_takeover",
                )
            app_secret = None
            if flow_exc is not None:
                exc = flow_exc
                st, det = classify_swap_exception(exc, app=app)
                if st == "needs_you" and det.startswith("captcha"):
                    login_policy.record_captcha_stop(
                        journal,
                        sub_job_id,
                        platform=app,
                        user=user,
                        profile_id=profile_id,
                        why=det,
                    )
                journal.set_state(sub_job_id, "needs_human" if st == "needs_you" else "failed")
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det, dry_run=dry_run)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue

            if dry_run:
                journal.mark(sub_job_id, ABORTED_BEFORE_SUBMIT, platform=app, detail={"dry_run": True})
                journal.set_state(sub_job_id, "done" if (res and res.ok) else "failed")
                st = "ready" if (res and res.ok) else "failed"
                det = str(res.stopped_on if res else "dry_run_failed")
                app_outcomes[app] = SwapAppOutcome(app=app, ok=bool(res and res.ok), state=st, detail=det, handle=res.handle if res else None, dry_run=True)
                emit(res.as_event(sub_job_id) if res else {"t": "swap", "app": app, "dry_run": True, "ok": False})
                continue

            # A sign-up that reached the feed made the account, even when the handle could not be read.
            created = signing_up and res is not None and (
                res.logged_in or str(res.stopped_on).endswith(("_feed", "_missing_handle"))
            )
            if created:
                journal.mark(sub_job_id, SIGNUP_CREATED, platform=app, detail={"handle": res.handle or ""})

            if not created and (res is None or not res.ok or not res.logged_in):
                det = str((res.reason if res else "") or (res.stopped_on if res else "") or f"{app} login did not complete")
                journal.set_state(sub_job_id, "failed")
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="failed", detail=det, handle=res.handle if res else None)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="failed", detail=det, handle=res.handle if res else None, job_id=job_id)
                continue

            # Step G: Post-login fail-closed handle verification (ALWAYS re-read via read-only reader!).
            try:
                actual_handle, _ = reader(
                    phone,
                    screen,
                    platform=app,
                    user=user,
                    expected_handle=expected_handle,
                    package=pkg,
                    emit=emit,
                    shots_dir=settings.shots_dir,
                    sleep=sleep,
                )
            except (OutsideWindow, LockHeld, AdbLinkLostError):
                journal.set_state(sub_job_id, "failed")
                raise
            except NonRecoverableStop as exc:
                if exc.scope == "phone":
                    journal.set_state(sub_job_id, "failed")
                    raise
                st, det = classify_swap_exception(exc, app=app)
                if st == "needs_you" and det.startswith("captcha"):
                    login_policy.record_captcha_stop(journal, sub_job_id, platform=app, user=user, profile_id=profile_id, why=det)
                journal.set_state(sub_job_id, "needs_human" if st == "needs_you" else "failed")
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue
            except NeedsHuman as exc:
                st, det = classify_swap_exception(exc, app=app)
                if st == "needs_you" and det.startswith("captcha"):
                    login_policy.record_captcha_stop(journal, sub_job_id, platform=app, user=user, profile_id=profile_id, why=det)
                journal.set_state(sub_job_id, "needs_human" if st == "needs_you" else "failed")
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state=st, detail=det)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state=st, detail=det, job_id=job_id)
                continue

            norm_actual = norm_handle_strict(actual_handle or "")
            if signing_up:
                told = norm_handle_strict(res.handle or "")
                norm_actual = norm_actual or told
                owner = _handle_owner(norm_actual, app, not_brand=brand_id, brands_dir=brands_dir) if norm_actual else ""
                detail = ""
                if not norm_actual:
                    detail = f"needs_signup: the {app} account exists, but its handle is unknown; type it in the brand settings"
                elif told and told != norm_actual:
                    detail = f"wrong_account: sign-up made @{told} on {app}, but the app shows @{norm_actual}"
                elif owner:
                    detail = f"wrong_account: @{norm_actual} on {app} already belongs to {owner}"
                if detail:
                    journal.set_state(sub_job_id, "needs_human")
                    app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail)
                    _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, job_id=job_id)
                    continue
                if not told:
                    journal.mark(sub_job_id, SIGNUP_CREATED, platform=app, detail={"handle": norm_actual})
                expected_handle, actual_handle = norm_actual, f"@{norm_actual}"
            if not norm_actual or norm_actual != expected_handle:
                actual_disp = f"@{norm_actual}" if norm_actual else "unreadable"
                detail = f"wrong_account: expected @{expected_handle} on {app} in user {user}, got {actual_disp}"
                journal.set_state(sub_job_id, "needs_human")
                app_outcomes[app] = SwapAppOutcome(
                    app=app,
                    ok=False,
                    state="needs_you",
                    detail=detail,
                    handle=f"@{norm_actual}" if norm_actual else None,
                )
                _emit_guard_bridge_event(
                    event_bridge,
                    emit,
                    brand_id=brand_id,
                    user=user,
                    app=app,
                    ok=False,
                    expected_handle=expected_handle,
                    actual_handle=f"@{norm_actual}" if norm_actual else None,
                    reason="wrong_account",
                    detail=detail,
                )
                _emit_swap_event(
                    event_bridge,
                    emit,
                    brand_id=brand_id,
                    user=user,
                    app=app,
                    state="needs_you",
                    detail=detail,
                    handle=f"@{norm_actual}" if norm_actual else None,
                    job_id=job_id,
                )
                continue

            verified = actual_handle if str(actual_handle).startswith("@") else f"@{norm_actual}"
            login_policy.record_device_binding(
                journal,
                platform=app,
                device_id=device_id,
                user=user,
                profile_id=profile_id,
                email=email,
            )
            journal.set_state(sub_job_id, "done")
            done_detail = SIGNED_UP if new_account else "switched"
            unsaved = (
                _save_new_handle(bridge, job_id, app=app, handle=verified, report_to_bridge=effective_report) if new_account else ""
            )
            if unsaved:
                detail = f"needs_signup: {verified} is signed in, but ClipMaker did not save the handle ({unsaved})"
                app_outcomes[app] = SwapAppOutcome(app=app, ok=False, state="needs_you", detail=detail, handle=verified)
                _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="needs_you", detail=detail, handle=verified, job_id=job_id)
                continue
            app_outcomes[app] = SwapAppOutcome(
                app=app,
                ok=True,
                state="ready",
                detail=done_detail,
                handle=verified,
            )
            _emit_guard_bridge_event(
                event_bridge,
                emit,
                brand_id=brand_id,
                user=user,
                app=app,
                ok=True,
                expected_handle=expected_handle,
                actual_handle=verified,
                reason="ok",
                detail=f"verified {app} switched to {verified} in user {user}",
            )
            _emit_swap_event(event_bridge, emit, brand_id=brand_id, user=user, app=app, state="ready", detail=done_detail, handle=verified, job_id=job_id)
            if not new_account:
                _safe_bridge_update(bridge, job_id, state="running", app=app, detail="switched", handle=verified, report_to_bridge=effective_report)

        # Compute terminal job state: NEVER report `ready` unless EVERY enabled app succeeded!
        needs_you_list = [o for o in app_outcomes.values() if o.state == "needs_you"]
        failed_list = [o for o in app_outcomes.values() if o.state == "failed"]
        if needs_you_list:
            first_ny = needs_you_list[0]
            outcome = SwapJobOutcome(
                job_id=job_id,
                brand_id=brand_id,
                user=user,
                state="needs_you",
                app=first_ny.app,
                detail=first_ny.detail,
                handle=first_ny.handle,
                apps=app_outcomes,
                dry_run=dry_run,
            )
            _safe_bridge_update(
                bridge,
                job_id,
                state="needs_you",
                app=first_ny.app,
                detail=first_ny.detail,
                handle=first_ny.handle,
                report_to_bridge=effective_report,
            )
            return outcome
        if failed_list:
            first_fail = failed_list[0]
            outcome = SwapJobOutcome(
                job_id=job_id,
                brand_id=brand_id,
                user=user,
                state="failed",
                app=first_fail.app,
                detail=first_fail.detail,
                handle=first_fail.handle,
                apps=app_outcomes,
                dry_run=dry_run,
            )
            _safe_bridge_update(
                bridge,
                job_id,
                state="failed",
                app=first_fail.app,
                detail=first_fail.detail,
                handle=first_fail.handle,
                report_to_bridge=effective_report,
            )
            return outcome

        last_app = target_apps[-1]
        last_handle = app_outcomes[last_app].handle if last_app in app_outcomes else None
        if is_partial_subset and not dry_run:
            partial_detail = f"partial_ready:{','.join(target_apps)}"
            outcome = SwapJobOutcome(
                job_id=job_id,
                brand_id=brand_id,
                user=user,
                state="running",
                app=last_app,
                detail=partial_detail,
                handle=last_handle,
                apps=app_outcomes,
                dry_run=False,
            )
            _safe_bridge_update(
                bridge,
                job_id,
                state="running",
                app=last_app,
                detail=partial_detail,
                handle=last_handle,
                report_to_bridge=effective_report,
            )
            return outcome

        outcome = SwapJobOutcome(
            job_id=job_id,
            brand_id=brand_id,
            user=user,
            state="ready",
            app=None,
            detail="all_apps_ready" if not dry_run else "dry_run_ok",
            handle=last_handle,
            apps=app_outcomes,
            dry_run=dry_run,
        )
        _safe_bridge_update(
            bridge,
            job_id,
            state="ready",
            app=None,
            detail="all_apps_ready",
            handle=last_handle,
            report_to_bridge=effective_report,
        )
        return outcome
    except OutsideWindow:
        if marked_running:
            _safe_bridge_update(
                bridge,
                job_id,
                state="queued",
                detail="deferred_outside_window",
                report_to_bridge=effective_report,
            )
        raise
    except AdbLinkLostError:
        if marked_running:
            _safe_bridge_update(
                bridge,
                job_id,
                state="queued",
                detail="deferred_adb_link_lost",
                report_to_bridge=effective_report,
            )
        raise
    finally:
        if space_entered:
            if prev_timeout is not None and not isinstance(phone, FakePhone):
                try:
                    restore_screen_timeout(phone, user, prev_timeout)
                except (OutsideWindow, LockHeld, AdbLinkLostError):
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.warning("swap: could not restore screen timeout for user %d: %s", user, exc)
            _cleanup_space(
                phone,
                screen=screen,
                restore_tz=(user != 0),
                stop_packages=tuple(packages_touched) if user != 0 else (),
                user=user,
                allow_relink_past_limit=True,
            )


def run_queued_swap_jobs(
    *,
    settings: Settings,
    bridge: BridgeClient,
    phone_factory: Callable[[], tuple[Any, Any]],
    chameleon: Chameleon | None = None,
    emit: Callable[[dict[str, Any]], None] = lambda _ev: None,
    brands_dir: Path | str | None = None,
    requested_apps: tuple[str, ...] | None = None,
    job_id_filter: str = "",
    dry_run: bool = False,
    lock_wait_s: float = 60.0,
    code_provider: Callable[[], str] | None = None,
    password_env: str = "",
    sleep: Callable[[float], None] = time.sleep,
    **swap_kwargs: Any,
) -> list[SwapJobOutcome]:
    """Flush outbox, poll ``GET /v1/phone/swap-jobs?state=queued``, take PhoneLock only if work exists."""
    sent, remaining = bridge.flush_outbox()
    if sent or remaining:
        emit({"t": "info", "name": "bridge_outbox_flushed", "sent": sent, "remaining": remaining})

    jobs = bridge.list_swap_jobs(state="queued")
    if job_id_filter:
        jobs = [j for j in jobs if str(j.get("job_id") or "") == job_id_filter]
    if not jobs:
        emit({"t": "info", "name": "swap_jobs_empty", "queued": 0})
        return []

    if not swap_window_allowed():
        raise OutsideWindow(f"slot swap is blocked during 05:30-10:00 WIB ({describe_swap()})")

    lock = PhoneLock(fallback=settings.data_dir / "phone.lock")
    lock.acquire(wait_s=lock_wait_s)
    outcomes: list[SwapJobOutcome] = []
    journal: Journal | None = None
    try:
        try:
            write_status(settings.data_dir / "status.json", {"job": "swap-jobs", "state": "running", "pid": os.getpid()})
        except OSError as exc:
            log.warning("swap: could not write running status.json: %s", exc)
        journal = Journal(settings.db_path)
        for job in jobs:
            phone, screen = phone_factory()
            outcome = run_swap_job(
                job,
                phone=phone,
                screen=screen,
                settings=settings,
                journal=journal,
                chameleon=chameleon,
                bridge=bridge,
                emit=emit,
                brands_dir=brands_dir,
                requested_apps=requested_apps,
                dry_run=dry_run,
                code_provider=code_provider,
                password_env=password_env,
                sleep=sleep,
                **swap_kwargs,
            )
            emit(outcome.as_event())
            outcomes.append(outcome)
            if outcome.deferred:
                break
    finally:
        if journal is not None:
            try:
                journal.close()
            except Exception as exc:  # noqa: BLE001
                log.warning("swap: could not close journal: %s", exc)
        try:
            lock.release()
        except Exception as exc:  # noqa: BLE001
            log.warning("swap: could not release phone lock: %s", exc)
        try:
            write_status(settings.data_dir / "status.json", {"job": "swap-jobs", "state": "idle"})
        except Exception as exc:  # noqa: BLE001
            log.warning("swap: could not write idle status.json: %s", exc)
    return outcomes


def run_guard_check(
    *,
    brand_ref: str,
    user: int | None,
    apps: tuple[str, ...],
    phone: Any,
    screen: Any,
    settings: Settings,
    chameleon: Chameleon | None = None,
    bridge: BridgeClient | None = None,
    emit: Callable[[dict[str, Any]], None] = lambda _ev: None,
    brands_dir: Path | str | None = None,
    sleep: Callable[[float], None] = time.sleep,
    read_handle_fn: Callable[..., tuple[str | None, str | None]] | None = None,
) -> list[AccountGuardResult]:
    """Standalone read-only account guard check for one brand across 1-3 apps in its space."""
    from .cli import _cleanup_space

    reader = read_handle_fn or read_app_handle_readonly

    if not swap_window_allowed():
        raise OutsideWindow(f"guard check is blocked during 05:30-10:00 WIB ({describe_swap()})")

    if isinstance(user, bool):
        raise RobotError(f"invalid phone slot user {user!r} (bool not allowed)")
    doc = brand_files.find_brand(brand_ref, brands_dir=brands_dir)
    if doc is None:
        raise RobotError(f"brand file not found for {brand_ref!r}")
    brand_id = str(doc["brand_id"])
    assigned = (doc.get("device") or {}).get("phone_space_user")
    if isinstance(assigned, bool):
        assigned = None
    target_user = int(user) if user is not None else (int(assigned) if assigned is not None else -1)
    bridge_for_guard = bridge if target_user in brand_files.PHONE_SPACE_USERS else None

    target_apps = _enabled_apps_for_brand(doc, requested_apps=apps if apps else None)
    if not target_apps:
        raise RobotError(f"no enabled platforms matched {apps!r} for brand {brand_id}")

    ok_bat, bat_why, _, _ = _check_thermal_and_battery(phone, phase="start")
    if not ok_bat:
        raise NonRecoverableStop(bat_why, scope="phone", kind="thermal")

    results: list[AccountGuardResult] = []
    packages_touched: list[str] = []
    prev_timeout: str | None = None
    space_entered = False

    # Fail closed on slot mismatch before opening any app.
    pre_failures: list[AccountGuardResult] = []
    for app in target_apps:
        exp = resolve_expected_account(
            brand_id=brand_id,
            platform=app,
            user=target_user,
            brands_dir=brands_dir,
            check_slot_user=True,
        )
        if not exp.ok:
            res = AccountGuardResult(
                ok=False,
                brand_id=exp.brand_id or brand_id,
                platform=app,
                user=target_user,
                expected_handle=exp.expected_handle,
                actual_handle=None,
                source=exp.source,
                reason=exp.reason,
                detail=exp.detail,
            )
            _emit_guard_bridge_event(
                bridge_for_guard,
                emit,
                brand_id=res.brand_id,
                user=res.user,
                app=app,
                ok=False,
                expected_handle=res.expected_handle,
                actual_handle=None,
                reason=res.reason,
                detail=res.detail,
                source=res.source,
            )
            pre_failures.append(res)
    if len(pre_failures) == len(target_apps):
        return pre_failures

    try:
        ok_space, space_why, prev_timeout = _prepare_space_for_brand(
            phone, screen, chameleon, settings, doc, target_user, emit,
        )
        space_entered = True
        if not ok_space:
            raise RobotError(space_why)

        user_ok, user_why = _check_active_android_user(phone, target_user)
        if not user_ok:
            raise NonRecoverableStop(user_why, scope="brand", kind="wrong_account")

        for app in target_apps:
            exp = resolve_expected_account(
                brand_id=brand_id,
                platform=app,
                user=target_user,
                brands_dir=brands_dir,
                check_slot_user=True,
            )
            if not exp.ok:
                res = AccountGuardResult(
                    ok=False,
                    brand_id=exp.brand_id or brand_id,
                    platform=app,
                    user=target_user,
                    expected_handle=exp.expected_handle,
                    actual_handle=None,
                    source=exp.source,
                    reason=exp.reason,
                    detail=exp.detail,
                )
                results.append(res)
                continue

            pkg = tiktok_package(target_user) if app == "tiktok" else (INSTAGRAM if app == "instagram" else YOUTUBE)
            if pkg not in packages_touched:
                packages_touched.append(pkg)

            actual, channel = reader(
                phone,
                screen,
                platform=app,
                user=target_user,
                expected_handle=exp.expected_handle,
                package=pkg,
                emit=emit,
                shots_dir=settings.shots_dir,
                sleep=sleep,
            )
            norm_actual = norm_handle_strict(actual or "")
            if not norm_actual:
                res = AccountGuardResult(
                    ok=False,
                    brand_id=brand_id,
                    platform=app,
                    user=target_user,
                    expected_handle=exp.expected_handle,
                    actual_handle=None,
                    channel_name=channel,
                    source=exp.source,
                    reason="unreadable_handle",
                    detail=f"{app} signed-in handle is unreadable in user {target_user}; expected @{exp.expected_handle}",
                )
            elif norm_actual != exp.expected_handle:
                res = AccountGuardResult(
                    ok=False,
                    brand_id=brand_id,
                    platform=app,
                    user=target_user,
                    expected_handle=exp.expected_handle,
                    actual_handle=f"@{norm_actual}",
                    channel_name=channel,
                    source=exp.source,
                    reason="wrong_account",
                    detail=f"wrong {app} account in user {target_user}: expected @{exp.expected_handle}, got @{norm_actual}",
                )
            else:
                verified = actual if str(actual).startswith("@") else f"@{norm_actual}"
                res = AccountGuardResult(
                    ok=True,
                    brand_id=brand_id,
                    platform=app,
                    user=target_user,
                    expected_handle=exp.expected_handle,
                    actual_handle=verified,
                    channel_name=channel,
                    source=exp.source,
                    reason="ok",
                    detail=f"verified {app} account {verified} in user {target_user}",
                )
            _emit_guard_bridge_event(
                bridge,
                emit,
                brand_id=res.brand_id,
                user=res.user,
                app=app,
                ok=res.ok,
                expected_handle=res.expected_handle,
                actual_handle=res.actual_handle,
                reason=res.reason,
                detail=res.detail,
                source=res.source,
            )
            results.append(res)
        return results
    finally:
        if space_entered:
            if prev_timeout is not None and not isinstance(phone, FakePhone):
                try:
                    restore_screen_timeout(phone, target_user, prev_timeout)
                except (OutsideWindow, LockHeld, AdbLinkLostError):
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.warning("guard-check: could not restore screen timeout for user %d: %s", target_user, exc)
            _cleanup_space(
                phone,
                screen=screen,
                restore_tz=(target_user != 0),
                stop_packages=tuple(packages_touched) if target_user != 0 else (),
                user=target_user,
                allow_relink_past_limit=True,
            )

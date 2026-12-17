"""Shared helpers for Android account login, signup, logout, and Google Space setup."""

from __future__ import annotations

import os
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable

from .. import incidents
from ..config import REPO_ROOT, load_dotenv
from ..errors import NeedsHuman, RobotError
from ..log import Secret
from ..secrets import Chameleon
from ..ui import Element, Screen, find, find_exact, is_system_nav, is_system_ui
from .devloop import DEVLOOP_DOMAIN, DevloopCodeReader, code_reader_for_email, is_devloop_email

_PASSWORD_SCRUB_RE = re.compile(r"\b\d{6}\b")
_OTP_SIX_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_OTP_SPLIT_RE = re.compile(r"(?<!\d)(\d{3})\s(\d{3})(?!\d)")
_GOOGLE_ACCOUNT_RE = re.compile(
    r"account\s*\{\s*name\s*=\s*([^,}]+?)\s*,\s*type\s*=\s*com\.google\s*\}",
    re.IGNORECASE,
)
_ACCOUNTS_SECTION_STOP_PREFIXES = (
    "accountid,",
    "active sessions:",
    "registeredservicescache:",
    "token cache:",
    "account visibility:",
    "previous accounts:",
)
_GOOGLE_METHOD_ALIASES = frozenset({"google", "google-signin", "google_signin"})
_EMAIL_METHOD_ALIASES = frozenset({"email", "gmail", "devloop", "password", "code"})
_RECORD_GOOGLE_VALUES = frozenset({"google-signin", "google_signin"})
_YEAR_MIN = 1920
_GMAIL_PKG = "com.google.android.gm"

BLOCKED_PROFILE_IDS = frozenset({
    "a71775cde9e44208b00c71b2be00fdce",
    "c106b70d-b162-45bb-a1e7-66a4bf2ebf95",
    "dca591f5-0173-4d6e-80b5-8c616fc380f5",
    "a6ceb338-d517-46f6-8879-ac48f8dfccf9",
})
BLOCKED_EMAILS = frozenset({
    "kokoronapi@gmail.com",
    "horamarachii@gmail.com",
})


def check_account_allowed(*, profile_id: str = "", email: str = "") -> None:
    """Reject protected GTA 6 Clips profile IDs and email addresses."""
    pid = profile_id.strip()
    if pid and pid.lower() in BLOCKED_PROFILE_IDS:
        raise RobotError(f"refusing protected GTA 6 Clips profile {pid}")
    addr = email.strip().lower()
    if addr and addr in BLOCKED_EMAILS:
        raise RobotError(f"refusing protected GTA 6 Clips email {addr}")


@dataclass
class AccountResult:
    ok: bool
    action: str
    app: str
    user: int
    email: str
    logged_in: bool
    dry_run: bool
    stopped_on: str
    handle: str | None = None
    elapsed_s: float = 0.0
    reason: str | None = None

    def as_event(self, job_id: str) -> dict[str, object]:
        return {
            "t": "account",
            "job": job_id,
            "ok": self.ok,
            "action": self.action,
            "app": self.app,
            "user": self.user,
            "email": self.email,
            "logged_in": self.logged_in,
            "dry_run": self.dry_run,
            "stopped_on": self.stopped_on,
            "handle": self.handle,
            "elapsed_s": round(self.elapsed_s, 1),
            "reason": self.reason,
        }


def resolve_secret(
    chameleon: Chameleon | None,
    *,
    profile_id: str = "",
    platform: str,
    account_id: str = "",
    password_env: str = "ROBOT_TEST_PASSWORD",
    env_file: Path | None = None,
) -> Secret:
    """Fetch password from Chameleon when `--profile-id` or Gmail id is set, else `password_env` / `.env`."""
    check_account_allowed(profile_id=profile_id)
    if profile_id:
        if chameleon is None:
            raise RobotError("Chameleon client is required when --profile-id is used")
        if platform in ("google", "youtube"):
            if not account_id:
                raise RobotError(f"no Gmail account assigned to profile {profile_id} in Chameleon")
            return chameleon.email_password(account_id)
        return chameleon.platform_password(profile_id, platform)

    if chameleon is not None and platform in ("google", "youtube") and account_id:
        try:
            return chameleon.email_password(account_id)
        except Exception:  # noqa: BLE001 - fall back to env password if Gmail secret is missing
            pass

    dotenv = load_dotenv(env_file or (REPO_ROOT / ".env"))
    value = os.environ.get(password_env) or dotenv.get(password_env) or ""
    if not value:
        raise RobotError(f"{password_env} is not set in environment or .env, and no --profile-id was given")
    return Secret(str(value))


def resolve_gmail_secret(
    chameleon: Chameleon | None,
    *,
    account_id: str = "",
    password_env: str = "ROBOT_TEST_PASSWORD",
    env_file: Path | None = None,
) -> Secret | None:
    """Fetch a Gmail password from Chameleon (by `account_id`) or `.env`, returning None if unavailable."""
    if chameleon is not None and account_id:
        try:
            return chameleon.email_password(account_id)
        except Exception:  # noqa: BLE001
            pass
    dotenv = load_dotenv(env_file or (REPO_ROOT / ".env"))
    value = os.environ.get(password_env) or dotenv.get(password_env) or ""
    return Secret(str(value)) if value else None


def resolve_fallback_phone(*, env_file: Path | None = None) -> tuple[str, str, Secret]:
    """Read `(country, prefix, Secret(digits))` for an optional phone-wall fallback from `.env` / env."""
    dotenv = load_dotenv(env_file or (REPO_ROOT / ".env"))
    country = (os.environ.get("ROBOT_FALLBACK_PHONE_COUNTRY") or dotenv.get("ROBOT_FALLBACK_PHONE_COUNTRY") or "Indonesia").strip()
    raw_prefix = (os.environ.get("ROBOT_FALLBACK_PHONE_PREFIX") or dotenv.get("ROBOT_FALLBACK_PHONE_PREFIX") or "+62").strip()
    prefix = raw_prefix if raw_prefix.startswith("+") else f"+{raw_prefix}"
    raw_number = os.environ.get("ROBOT_FALLBACK_PHONE_NUMBER") or dotenv.get("ROBOT_FALLBACK_PHONE_NUMBER") or ""
    number = re.sub(r"\D", "", raw_number)
    if not number:
        raise RobotError("ROBOT_FALLBACK_PHONE_NUMBER is not set in environment or .env")
    return country, prefix, Secret(number)


def derive_signup_identity(
    email: str,
    *,
    username: str = "",
    display_name: str = "",
    birth_year: int = 2001,
    birth_month: int = 5,
    birth_day: int = 14,
    today: date | None = None,
) -> dict[str, Any]:
    """Build deterministic adult identity and candidate handles for Android signup."""
    now_day = today or date.today()
    try:
        born = date(int(birth_year), int(birth_month), int(birth_day))
    except (TypeError, ValueError) as exc:
        raise RobotError(f"invalid birth date ({birth_year}-{birth_month}-{birth_day}): {exc}") from exc
    age = now_day.year - born.year - ((now_day.month, now_day.day) < (born.month, born.day))
    if born.year < _YEAR_MIN or age < 18:
        raise RobotError(f"account holder must be 18+ (got age {age})")

    local = email.split("@", 1)[0].lower()
    alpha_words = [w for w in re.split(r"[^a-z]+", local) if w]
    default_name = " ".join(w.capitalize() for w in alpha_words)[:24] or "Creator Clips"
    chosen_name = (display_name or default_name).strip()[:30]

    def _clean_user(raw: str) -> str:
        s = re.sub(r"[^a-z0-9._]", "", raw.lower()).strip(".")
        if len(s) < 3:
            s = f"{s or 'user'}clips"
        return s[:24].rstrip(".")

    if username.strip():
        base = _clean_user(username)
        candidates = [base, _clean_user(f"{base[:18]}_tv"), _clean_user(f"{base[:18]}clips")]
    else:
        base = _clean_user(local)
        candidates = [base, _clean_user(f"{base[:18]}clips"), _clean_user(f"{base[:18]}_tv")]
    deduped = list(dict.fromkeys(candidates))
    return {
        "display_name": chosen_name,
        "username": deduped[0],
        "username_candidates": deduped,
        "birth_year": born.year,
        "birth_month": born.month,
        "birth_day": born.day,
    }


def sanitize_hierarchy_xml(xml: str, secrets: Iterable[str] = (), *, scrub_codes: bool = True) -> str:
    """Strip password inputs, literal secrets, and 6-digit verification codes from hierarchy XML."""
    if not xml or not xml.strip():
        return xml or ""
    secret_list = [s for s in secrets if s]
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        cleaned = xml
        for s in secret_list:
            cleaned = cleaned.replace(s, "")
        return cleaned

    low_xml = xml.lower()
    is_code_screen = scrub_codes and any(
        k in low_xml for k in ("code input entry field", "confirmation code", "verification code")
    )
    for node in root.iter("node"):
        txt = node.get("text", "")
        if node.get("password") == "true" and txt:
            hint = node.get("hint", "")
            if txt != hint:
                node.set("text", "")
        for s in secret_list:
            if s in node.get("text", ""):
                node.set("text", node.get("text", "").replace(s, ""))
            if s in node.get("content-desc", ""):
                node.set("content-desc", node.get("content-desc", "").replace(s, ""))
        if scrub_codes:
            if _PASSWORD_SCRUB_RE.search(node.get("text", "")):
                node.set("text", _PASSWORD_SCRUB_RE.sub("000000", node.get("text", "")))
            if _PASSWORD_SCRUB_RE.search(node.get("content-desc", "")):
                node.set("content-desc", _PASSWORD_SCRUB_RE.sub("000000", node.get("content-desc", "")))
            if is_code_screen:
                if re.fullmatch(r"\d", (node.get("text", "") or "").strip()):
                    node.set("text", "0")
                if re.fullmatch(r"\d", (node.get("content-desc", "") or "").strip()):
                    node.set("content-desc", "0")

    out = ET.tostring(root, encoding="unicode")
    for s in secret_list:
        out = out.replace(s, "")
    return "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n" + out


def save_account_dump(
    incidents_dir: Path | None,
    *,
    app: str,
    step: str,
    screen: Screen | Any = None,
    user: int | None = None,
    reason: str = "",
    secrets: Iterable[str] = (),
    job_id: str = "",
) -> Path | None:
    """Save a sanitized XML hierarchy dump for diagnostics when an account step stops."""
    if incidents_dir is None or screen is None:
        return None
    xml = getattr(screen, "last_xml", "") or ""
    if not xml and hasattr(screen, "dump_xml"):
        try:
            xml = screen.dump_xml()
        except Exception:  # noqa: BLE001
            xml = ""
    if not xml and hasattr(screen, "elements"):
        try:
            screen.elements()
            xml = getattr(screen, "last_xml", "") or screen.dump_xml()
        except Exception:  # noqa: BLE001
            xml = ""
    clean = sanitize_hierarchy_xml(xml, secrets)
    return incidents.save_incident(
        Path(incidents_dir),
        platform=app,
        step=step,
        phase="account",
        job_id=job_id,
        user=user,
        reason=reason,
        screen=None,
        phone=None,
        xml=clean,
    )


def stop_with_dump(
    why: str,
    *,
    incidents_dir: Path | None,
    shots_dir: Path | None,
    app: str,
    step: str,
    screen: Any,
    user: int | None = None,
    secrets: Iterable[str] = (),
    job_id: str = "",
    take_shot: bool = True,
    before_submit: bool = False,
) -> NeedsHuman:
    """Save sanitized dump (and optional screenshot on non-password screens), then return NeedsHuman."""
    bundle = save_account_dump(
        incidents_dir,
        app=app,
        step=step,
        screen=screen,
        user=user,
        reason=why,
        secrets=secrets,
        job_id=job_id,
    )
    shot_path: str | None = None
    if take_shot and shots_dir is not None and screen is not None:
        candidate = Path(shots_dir) / f"{app}-{step}-{int(time.time())}.png"
        try:
            screen.screenshot(candidate)
            shot_path = str(candidate)
        except Exception:  # noqa: BLE001
            shot_path = None
    detail = f"{why} (dump: {bundle})" if bundle else why
    err = NeedsHuman(detail, screenshot=shot_path)
    err.before_submit = before_submit  # type: ignore[attr-defined]
    return err


def _read_google_accounts_in_space(phone: Any, user: int) -> tuple[list[str], bool]:
    """Read signed-in ``com.google`` account emails for ``user`` from ``dumpsys account``."""
    try:
        out = phone.shell("dumpsys account", timeout=20)
    except Exception:  # noqa: BLE001
        return [], False
    if out is None:
        return [], False
    in_user = False
    in_accounts_block = False
    accounts: list[str] = []
    seen: set[str] = set()
    user_prefix = f"User UserInfo{{{user}:"
    for raw in str(out).splitlines():
        stripped = raw.strip()
        if stripped.startswith("User UserInfo{"):
            in_user = stripped.startswith(user_prefix)
            in_accounts_block = in_user
            continue
        if not in_user or not in_accounts_block:
            continue
        low = stripped.lower()
        if any(low.startswith(prefix) for prefix in _ACCOUNTS_SECTION_STOP_PREFIXES):
            in_accounts_block = False
            continue
        m = _GOOGLE_ACCOUNT_RE.search(stripped)
        if m:
            addr = m.group(1).strip().lower()
            if addr and addr not in seen:
                seen.add(addr)
                accounts.append(addr)
    return accounts, True


def google_accounts_in_space(phone: Any, user: int) -> list[str]:
    """Return deduplicated lowercase Google emails signed into Android AccountManager for ``user``."""
    accounts, _ = _read_google_accounts_in_space(phone, user)
    return accounts


def account_in_space(phone: Any, user: int, email: str) -> bool:
    """True when `email` is signed into Android's AccountManager for `user`."""
    addr = (email or "").strip().lower()
    if not addr:
        return False
    return addr in google_accounts_in_space(phone, user)


def require_google_account_in_space(phone: Any, user: int, email: str) -> list[str]:
    """Verify ``email`` is signed into Android ``user`` (read-only) before TikTok Google sign-in.

    Returns the list of Google accounts present in ``user`` when verified; otherwise raises
    ``RobotError`` for invalid/disallowed addresses or ``NeedsHuman(before_submit=True)`` with
    instructions to add the Gmail by hand in ``Settings > Accounts of user N``.
    """
    addr = (email or "").strip()
    check_account_allowed(email=addr)
    if not addr or "@" not in addr:
        raise RobotError("TikTok Google sign-in requires a target Google email address")
    if is_devloop_email(addr):
        raise RobotError("TikTok Google sign-in requires a Google/Gmail account, not @devloop.store")

    present, dump_ok = _read_google_accounts_in_space(phone, user)
    if not dump_ok:
        err = NeedsHuman(
            f"Could not read Android accounts for user {user} (dumpsys account failed); "
            f"add the Gmail by hand in Settings > Accounts of user {user}"
        )
        err.before_submit = True  # type: ignore[attr-defined]
        raise err
    if addr.lower() not in present:
        found = ", ".join(present) if present else "none"
        err = NeedsHuman(
            f"Google account {addr} is missing in user {user} (found: {found}); "
            f"add the Gmail by hand in Settings > Accounts of user {user}"
        )
        err.before_submit = True  # type: ignore[attr-defined]
        raise err
    return present


def normalize_auth_method(raw: str | None) -> str:
    """Normalize an explicit or optional auth method flag to ``auto``, ``email``, or ``google``."""
    val = (raw or "").strip().lower()
    if not val or val == "auto":
        return "auto"
    if val in _GOOGLE_METHOD_ALIASES:
        return "google"
    if val in _EMAIL_METHOD_ALIASES:
        return "email"
    raise RobotError(f"unsupported auth method {raw!r}; expected auto, email, or google")


def resolve_tiktok_auth_method(
    method: str = "auto",
    *,
    email: str = "",
    account_record: dict[str, Any] | None = None,
    chameleon_email_item: dict[str, Any] | None = None,
    profile_id: str = "",
) -> str:
    """Resolve TikTok auth method to ``google`` or ``email`` from CLI flag or account records.

    Explicit ``--method google`` / ``--method email`` always wins. Under ``auto``, only explicit
    ``google-signin`` metadata in the Registry/brand account record or Chameleon email record
    enables Google sign-in; plain Gmail and ``@devloop.store`` stay on ``email``.
    """
    del email
    explicit = normalize_auth_method(method)
    if explicit in ("google", "email"):
        return explicit

    if isinstance(account_record, dict):
        for key in ("email_type", "auth_method", "login_method", "method", "signin_method"):
            val = str(account_record.get(key) or "").strip().lower()
            if not val:
                continue
            if val in _GOOGLE_METHOD_ALIASES:
                return "google"
            if val in _EMAIL_METHOD_ALIASES:
                return "email"

    if isinstance(chameleon_email_item, dict):
        assignments = [a for a in (chameleon_email_item.get("assignments") or []) if isinstance(a, dict)]
        for assignment in assignments:
            if str(assignment.get("platform") or "").strip().lower() != "tiktok":
                continue
            if profile_id and str(assignment.get("brand_profile_id") or "").strip() not in ("", profile_id):
                continue
            for key in ("email_type", "auth_method", "login_method", "method", "signin_method"):
                val = str(assignment.get(key) or "").strip().lower()
                if val in _GOOGLE_METHOD_ALIASES:
                    return "google"
                if val in _EMAIL_METHOD_ALIASES:
                    return "email"
        for key in ("email_type", "auth_method", "login_method", "method", "signin_method", "provider"):
            val = str(chameleon_email_item.get(key) or "").strip().lower()
            if val in _RECORD_GOOGLE_VALUES:
                return "google"
    return "email"


def _extract_codes_from_text(text: str) -> list[str]:
    found: list[str] = []
    for m in _OTP_SIX_RE.finditer(text or ""):
        found.append(m.group(1))
    for m in _OTP_SPLIT_RE.finditer(text or ""):
        joined = f"{m.group(1)}{m.group(2)}"
        if joined not in found:
            found.append(joined)
    return found


def _top_resumed_component(phone: Any) -> str:
    try:
        out = phone.shell("dumpsys activity activities | grep -m1 topResumedActivity", timeout=15)
    except Exception:  # noqa: BLE001
        return ""
    m = re.search(r"u\d+\s+([\w.$]+/[\w.$]+)", out or "")
    return m.group(1) if m else ""


_EMAIL_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9._%+-])"
)


def extract_email_tokens(text: str) -> list[str]:
    """Return lowercased full email tokens found in ``text`` (never partial substrings)."""
    return [m.group(1).strip().lower() for m in _EMAIL_TOKEN_RE.finditer(text or "")]


def text_has_exact_email(text: str, email: str) -> bool:
    """True when ``email`` appears as an exact standalone email token in ``text``."""
    target = (email or "").strip().lower()
    return bool(target) and target in extract_email_tokens(text)


def _find_exact_email_row(elements: list[Element], email: str) -> Element | None:
    """Return the picker row matching ``email`` as its sole exact email token, never a substring match."""
    target = (email or "").strip().lower()
    if not target:
        return None
    exact: list[Element] = []
    token_only: list[Element] = []
    for elem in non_system_elements(elements):
        if not elem.enabled:
            continue
        combined = f"{elem.text or ''} {elem.desc or ''}"
        tokens = set(extract_email_tokens(combined))
        if tokens != {target}:
            continue
        if (elem.text or "").strip().lower() == target or (elem.desc or "").strip().lower() == target:
            exact.append(elem)
        else:
            token_only.append(elem)
    for pool in (exact, token_only):
        if not pool:
            continue
        clickable = next((e for e in pool if e.clickable), None)
        return clickable if clickable is not None else pool[0]
    return None


def sync_gmail_inbox(
    phone: Any,
    screen: Any,
    user: int,
    email: str = "",
    *,
    pull_refresh: bool = True,
    sleep: Callable[[float], None] | None = None,
) -> list[Element]:
    """Open Gmail in `user`, exit open threads, switch to `email`, and pull-to-refresh Inbox."""
    addr = (email or "").strip().lower()
    if addr and (addr in BLOCKED_EMAILS or is_devloop_email(addr)):
        raise RobotError(f"refusing to open Gmail inbox for {addr}")
    sleep_fn = time.sleep if sleep is None else sleep
    phone.start_app(_GMAIL_PKG, user)
    elements: list[Element] = []
    deadline = time.monotonic() + 18.0
    while time.monotonic() < deadline:
        sleep_fn(1.5)
        elements = screen.elements()
        tapped = False
        for label in ("Got it", "Take me to Gmail", "Allow", "ALLOW", "Done", "OK"):
            btn = find_exact(elements, label)
            if btn is not None and btn.enabled:
                screen.tap(btn)
                tapped = True
                break
        if tapped:
            continue
        nav_up = find_exact(elements, "Navigate up")
        if nav_up is not None and find(elements, "Search in mail") is None and find(elements, "Search in emails") is None and find_exact(elements, "Select all") is None:
            screen.tap(nav_up)
            continue
        has_avatar = any(e.resource_id == "com.google.android.gm:id/selected_account_disc_gmail" for e in elements)
        if has_avatar:
            break
        txt = " ".join((e.text or "") + " " + (e.desc or "") for e in elements).lower()
        if any(k in txt for k in ("primary", "inbox", "search in mail", "compose")) or (
            email and text_has_exact_email(txt, email) and "take me to gmail" not in txt
        ):
            break

    elements = screen.elements()
    avatar = next(
        (e for e in non_system_elements(elements) if e.enabled and e.resource_id == "com.google.android.gm:id/selected_account_disc_gmail"),
        None,
    ) or next(
        (
            e
            for e in non_system_elements(elements)
            if e.enabled
            and e.bounds[0] >= 800
            and e.bounds[1] <= 300
            and ("signed in as" in (e.desc or "").lower() or "account and settings" in (e.desc or "").lower())
        ),
        None,
    )
    if avatar is not None and email and not text_has_exact_email(avatar.desc or "", email):
        screen.tap(avatar)
        pick_deadline = time.monotonic() + 6.0
        while time.monotonic() < pick_deadline:
            sleep_fn(1.5)
            p_els = screen.elements()
            row = _find_exact_email_row(p_els, email)
            if row is not None and row.enabled:
                screen.tap(row)
                sleep_fn(3.0)
                break
        for _ in range(3):
            cur = screen.elements()
            dismiss_btn = find_exact(cur, "No thanks") or find_exact(cur, "Dismiss") or find_exact(cur, "Got it")
            if dismiss_btn is not None and dismiss_btn.enabled:
                screen.tap(dismiss_btn)
                sleep_fn(1.0)
            else:
                break

    if pull_refresh:
        cur = screen.elements()
        if (
            any(e.resource_id == "com.google.android.gm:id/selected_account_disc_gmail" for e in cur)
            or find(cur, "Search in mail") is not None
            or find_exact(cur, "Select all") is not None
        ):
            screen.drag(540, 520, 540, 1450, steps=18)
            sleep_fn(3.5)
    return screen.elements()


def _resume_app_from_gmail(
    phone: Any,
    screen: Any,
    return_package: str,
    saved_component: str,
    user: int,
    *,
    sleep: Callable[[float], None] | None = None,
) -> None:
    if not return_package or screen is None:
        return
    sleep_fn = time.sleep if sleep is None else sleep
    for _ in range(3):
        try:
            fore, _ = phone.fore_app()
        except Exception:  # noqa: BLE001
            fore = ""
        if fore == return_package:
            return
        if fore and fore != _GMAIL_PKG:
            break
        screen.press_back()
        sleep_fn(1.5)
    try:
        fore, _ = phone.fore_app()
    except Exception:  # noqa: BLE001
        fore = ""
    if fore != return_package:
        if saved_component and saved_component.startswith(f"{return_package}/"):
            try:
                phone.shell(f"am start --user {user} -f 0x10000000 -n '{saved_component}'", timeout=20)
                sleep_fn(2.0)
                return
            except Exception:  # noqa: BLE001
                pass
        try:
            phone.start_app(return_package, user)
            sleep_fn(2.0)
        except Exception:  # noqa: BLE001
            pass


class GmailCodeReader:
    """Reads fresh 6-digit verification codes from Android Gmail notifications and Inbox UI."""

    _CONSUMED_CODES: set[str] = set()
    _KEYWORDS: dict[str, tuple[str, ...]] = {
        "tiktok": ("tiktok", "verify", "verification", "code", "security", "confirm", "login"),
        "instagram": ("instagram", "verify", "verification", "code", "security", "confirm", "login"),
        "google": ("google", "verify", "verification", "code", "security", "confirm", "login"),
    }

    @classmethod
    def extract_all_gmail_codes(cls, dump: str, app: str | None = None) -> list[str]:
        keywords = cls._KEYWORDS.get((app or "").lower(), cls._KEYWORDS["google"])
        codes: list[str] = []
        in_gmail = False
        block: list[str] = []
        fields = ("android.title", "android.text", "android.bigText", "android.textLines", "android.subText", "tickerText")

        def _flush() -> None:
            relevant = [ln for ln in block if any(k in ln for k in fields)]
            joined = " ".join(relevant)
            low = joined.lower()
            if any(w in low for w in keywords):
                for code in _extract_codes_from_text(joined):
                    if code not in codes:
                        codes.append(code)

        for raw in (dump or "").splitlines():
            if "NotificationRecord(" in raw:
                if in_gmail and block:
                    _flush()
                in_gmail = f"pkg={_GMAIL_PKG}" in raw
                block = [raw] if in_gmail else []
            elif in_gmail:
                block.append(raw)
        if in_gmail and block:
            _flush()
        return codes

    @classmethod
    def snapshot_existing(cls, phone: Any, app: str | None = None, *, email: str = "") -> set[str]:
        if is_devloop_email(email):
            return DevloopCodeReader.snapshot_existing(phone, app=app, email=email)
        try:
            dump = phone.shell("dumpsys notification --noredact", timeout=20)
        except Exception:  # noqa: BLE001
            return set()
        return set(cls.extract_all_gmail_codes(dump, app=app))

    @classmethod
    def _first_fresh(cls, candidates: Iterable[str], existing: set[str], *, consume: bool = True) -> str:
        for code in candidates:
            if code and code not in existing and code not in cls._CONSUMED_CODES:
                if consume:
                    cls._CONSUMED_CODES.add(code)
                return code
        return ""

    @classmethod
    def _read_code_from_gmail_ui(
        cls,
        phone: Any,
        screen: Any,
        *,
        user: int,
        email: str,
        app: str,
        existing: set[str],
        sleep: Callable[[float], None],
    ) -> str:
        inbox_els = sync_gmail_inbox(phone, screen, user, email, pull_refresh=True, sleep=sleep)
        app_needle = app.strip().lower()
        try:
            dump = phone.shell("dumpsys notification --noredact", timeout=20)
            notif_code = cls._first_fresh(cls.extract_all_gmail_codes(dump, app=app), existing)
            if notif_code:
                return notif_code
        except Exception:  # noqa: BLE001
            pass

        matching_rows = [
            e
            for e in non_system_elements(inbox_els)
            if e.enabled
            and e.clickable
            and e.bounds[1] >= 250
            and app_needle in ((e.text or "") + " " + (e.desc or "")).lower()
            and "search" not in ((e.text or "") + " " + (e.desc or "")).lower()
            and not (e.text or "").lower().startswith("copy code")
        ]
        if not matching_rows:
            matching_rows = [
                e
                for e in non_system_elements(inbox_els)
                if e.enabled
                and e.clickable
                and e.bounds[1] >= 250
                and app_needle in ((e.text or "") + " " + (e.desc or "")).lower()
                and "search" not in ((e.text or "") + " " + (e.desc or "")).lower()
            ]
        for row in matching_rows[:2]:
            row_text = (row.text or "") + " " + (row.desc or "")
            preview_code = cls._first_fresh(_extract_codes_from_text(row_text), existing)
            screen.tap(row)
            sleep(2.5)
            body_els = screen.elements()
            body_text = " ".join((e.text or "") + " " + (e.desc or "") for e in non_system_elements(body_els))
            code = preview_code or cls._first_fresh(_extract_codes_from_text(body_text), existing)
            if code:
                del_btn = find_exact(body_els, "Delete") or find_exact(body_els, "Archive")
                if del_btn is not None and del_btn.enabled:
                    screen.tap(del_btn)
                    sleep(1.5)
                else:
                    nav = find_exact(body_els, "Navigate up")
                    if nav is not None:
                        screen.tap(nav)
                        sleep(1.5)
                return code
            nav = find_exact(body_els, "Navigate up")
            if nav is not None:
                screen.tap(nav)
                sleep(1.5)
        return ""

    @classmethod
    def poll_fresh_code(
        cls,
        phone: Any,
        *,
        user: int,
        email: str,
        app: str,
        existing: set[str],
        dry_run: bool = False,
        wait_s: float = 45.0,
        emit: Callable[[dict[str, object]], None] | None = None,
        code_provider: Callable[[], str] | None = None,
        sleep: Callable[[float], None] | None = None,
        screen: Any = None,
        return_package: str = "",
    ) -> str:
        if is_devloop_email(email):
            return DevloopCodeReader.poll_fresh_code(
                phone,
                user=user,
                email=email,
                app=app,
                existing=existing,
                dry_run=dry_run,
                wait_s=wait_s,
                emit=emit,
                code_provider=code_provider,
                sleep=sleep,
                screen=screen,
                return_package=return_package,
            )
        sleep_fn = time.sleep if sleep is None else sleep
        if code_provider is not None:
            raw = (code_provider() or "").strip()
            digits = raw if re.fullmatch(r"\d{6}", raw) else ""
            if len(digits) == 6:
                if not dry_run:
                    cls._CONSUMED_CODES.add(digits)
                return digits
            if dry_run:
                return ""

        if dry_run and not account_in_space(phone, user, email):
            return ""

        use_ui = (not dry_run) and (screen is not None) and bool(return_package) and account_in_space(phone, user, email)
        saved_component = _top_resumed_component(phone) if use_ui else ""
        notif_window = min(15.0, wait_s) if use_ui else wait_s

        if emit:
            emit({"t": "info", "name": "code", "note": f"polling Gmail notifications for fresh {app} code ({wait_s:.0f}s)"})
        total_deadline = time.monotonic() + wait_s
        notif_deadline = min(total_deadline, time.monotonic() + notif_window)
        while time.monotonic() < notif_deadline:
            try:
                dump = phone.shell("dumpsys notification --noredact", timeout=20)
                code = cls._first_fresh(cls.extract_all_gmail_codes(dump, app=app), existing, consume=not dry_run)
                if code:
                    if emit:
                        emit({"t": "info", "name": "code", "source": "gmail_notification"})
                    return code
            except Exception:  # noqa: BLE001
                pass
            sleep_fn(3.0)

        if use_ui:
            opened_gmail = False
            try:
                for _ in range(3):
                    if time.monotonic() >= total_deadline:
                        break
                    opened_gmail = True
                    code = cls._read_code_from_gmail_ui(
                        phone,
                        screen,
                        user=user,
                        email=email,
                        app=app,
                        existing=existing,
                        sleep=sleep_fn,
                    )
                    if code:
                        if emit:
                            emit({"t": "info", "name": "code", "source": "gmail_ui"})
                        return code
                    sleep_fn(3.0)
            finally:
                if opened_gmail:
                    _resume_app_from_gmail(phone, screen, return_package, saved_component, user, sleep=sleep_fn)
        return ""


def non_system_elements(elements: list[Element]) -> list[Element]:
    return [e for e in elements if not is_system_ui(e)]

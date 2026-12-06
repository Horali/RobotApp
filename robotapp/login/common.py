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
from ..ui import Element, Screen, is_system_nav

_PASSWORD_SCRUB_RE = re.compile(r"\b\d{6}\b")
_YEAR_MIN = 1920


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
    """Fetch password from Chameleon when `--profile-id` is set, else from `password_env` / `.env`."""
    if profile_id:
        if chameleon is None:
            raise RobotError("Chameleon client is required when --profile-id is used")
        if platform in ("google", "youtube"):
            if not account_id:
                raise RobotError(f"no Gmail account assigned to profile {profile_id} in Chameleon")
            return chameleon.email_password(account_id)
        return chameleon.platform_password(profile_id, platform)

    dotenv = load_dotenv(env_file or (REPO_ROOT / ".env"))
    value = os.environ.get(password_env) or dotenv.get(password_env) or ""
    if not value:
        raise RobotError(f"{password_env} is not set in environment or .env, and no --profile-id was given")
    return Secret(str(value))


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


def account_in_space(phone: Any, user: int, email: str) -> bool:
    """True when `email` is signed into Android's AccountManager for `user`."""
    try:
        out = phone.shell("dumpsys account", timeout=20)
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


class GmailCodeReader:
    """Reads fresh 6-digit verification codes from Android Gmail notifications without reusing stale ones."""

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

        def _flush() -> None:
            relevant = [
                ln for ln in block
                if any(k in ln for k in ("android.title", "android.text", "android.bigText", "tickerText"))
            ]
            joined = " ".join(relevant)
            low = joined.lower()
            if any(w in low for w in keywords):
                for m in re.finditer(r"\b(\d{6})\b", joined):
                    codes.append(m.group(1))

        for raw in (dump or "").splitlines():
            if "NotificationRecord(" in raw:
                if in_gmail and block:
                    _flush()
                in_gmail = "pkg=com.google.android.gm" in raw
                block = [raw] if in_gmail else []
            elif in_gmail:
                block.append(raw)
        if in_gmail and block:
            _flush()
        return codes

    @classmethod
    def snapshot_existing(cls, phone: Any, app: str | None = None) -> set[str]:
        try:
            dump = phone.shell("dumpsys notification --noredact", timeout=20)
        except Exception:  # noqa: BLE001
            return set()
        return set(cls.extract_all_gmail_codes(dump, app=app))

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
        sleep: Callable[[float], None] = time.sleep,
    ) -> str:
        if code_provider is not None:
            raw = (code_provider() or "").strip()
            digits = re.sub(r"\D", "", raw)
            if len(digits) == 6:
                return digits
            if dry_run:
                return ""
            return digits

        if dry_run and not account_in_space(phone, user, email):
            return ""

        if emit:
            emit({"t": "info", "name": "code", "note": f"polling Gmail notifications for fresh {app} code ({wait_s:.0f}s)"})
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            try:
                dump = phone.shell("dumpsys notification --noredact", timeout=20)
                for code in cls.extract_all_gmail_codes(dump, app=app):
                    if code not in existing:
                        if emit:
                            emit({"t": "info", "name": "code", "source": "gmail_notification"})
                        return code
            except Exception:  # noqa: BLE001
                pass
            sleep(3.0)
        return ""


def non_system_elements(elements: list[Element]) -> list[Element]:
    return [e for e in elements if not e.resource_id.startswith("com.android.systemui:") and not is_system_nav(e)]

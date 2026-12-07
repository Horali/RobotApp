"""Login detection-safety policy (D14, 2026-12-07).

Enforces the four account-trust rules for phone logins without touching `robotapp/login/*`:
  1. One login per account: refuse redundant logins once an account is already bound/logged in.
  2. Max 2 tries a day per (platform, user / profile_id) across live login jobs.
  3. Stop on a CAPTCHA: after a CAPTCHA stop on an account, refuse further automatic retries.
  4. Never move an account between devices (or Android spaces): refuse if the account is already
     bound to a different device fingerprint or Android user.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from .errors import NonRecoverableStop
from .journal import ABORTED_BEFORE_SUBMIT, Journal
from .window import WIB

MAX_LOGIN_TRIES_PER_DAY = 2
CAPTCHA_STOP_EVENT = "login_captcha_stop"

_BINDINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS account_devices (
  account_key TEXT NOT NULL,
  platform    TEXT NOT NULL,
  device_id   TEXT NOT NULL,
  user_id     INTEGER NOT NULL,
  profile_id  TEXT,
  email       TEXT,
  bound_at    TEXT NOT NULL,
  PRIMARY KEY (account_key, platform)
);
"""


def _ensure_table(journal: Journal) -> None:
    journal.db.executescript(_BINDINGS_SCHEMA)


def _account_key(profile_id: str = "", email: str = "") -> str:
    pid = (profile_id or "").strip()
    if pid:
        return f"profile:{pid}"
    mail = (email or "").strip().lower()
    if mail:
        return f"email:{mail}"
    return ""


def phone_device_id(phone: Any) -> str:
    """Stable hardware identifier for `phone` (ro.serialno, falling back to phone.serial)."""
    if phone is None:
        return ""
    for prop in ("ro.serialno", "ro.boot.serialno"):
        try:
            val = (phone.prop(prop) or "").strip()
            if val and val.lower() not in ("unknown", "none"):
                return val
        except Exception:  # noqa: BLE001
            pass
    return str(getattr(phone, "serial", "") or "").strip()


def record_device_binding(
    journal: Journal,
    *,
    platform: str,
    device_id: str,
    user: int,
    profile_id: str = "",
    email: str = "",
    now: datetime | None = None,
) -> None:
    """Bind an account to its device + Android space once logged in (never moved afterward)."""
    _ensure_table(journal)
    key = _account_key(profile_id, email)
    if not key or not device_id:
        return
    at = (now or datetime.now(WIB)).isoformat(timespec="seconds")
    journal.db.execute(
        """
        INSERT OR IGNORE INTO account_devices
          (account_key, platform, device_id, user_id, profile_id, email, bound_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (key, platform.strip().lower(), device_id.strip(), int(user), (profile_id or "").strip(), (email or "").strip().lower(), at),
    )


def get_device_binding(
    journal: Journal,
    *,
    platform: str,
    profile_id: str = "",
    email: str = "",
) -> dict[str, Any] | None:
    """Return the recorded (device_id, user_id) binding for this account, or None."""
    _ensure_table(journal)
    plat = platform.strip().lower()
    keys = [k for k in (_account_key(profile_id, ""), _account_key("", email)) if k]
    for key in keys:
        row = journal.db.execute(
            "SELECT * FROM account_devices WHERE account_key = ? AND platform = ?",
            (key, plat),
        ).fetchone()
        if row is not None:
            return dict(row)
    # Fallback: check historical completed login jobs in `jobs` when `account_devices` wasn't seeded yet.
    rows = journal.db.execute(
        "SELECT payload FROM jobs WHERE kind IN ('login', 'account_login') AND state = 'done' ORDER BY created_at ASC"
    ).fetchall()
    pid = (profile_id or "").strip()
    mail = (email or "").strip().lower()
    for r in rows:
        try:
            payload = json.loads(r["payload"] or "{}")
        except ValueError:
            continue
        row_plat = str(payload.get("platform") or payload.get("app") or "").strip().lower()
        if row_plat != plat:
            continue
        matched = (pid and str(payload.get("profile") or "").strip() == pid) or (
            mail and str(payload.get("email") or "").strip().lower() == mail
        )
        if matched and payload.get("device_id") and payload.get("user") is not None:
            return {
                "device_id": str(payload["device_id"]),
                "user_id": int(payload["user"]),
                "profile_id": pid,
                "email": mail,
            }
    return None


def record_captcha_stop(
    journal: Journal,
    job_id: str,
    *,
    platform: str,
    user: int,
    profile_id: str = "",
    why: str = "",
) -> None:
    """Record a CAPTCHA login stop so automatic retries halt until a human resolves it."""
    journal.mark(
        job_id,
        CAPTCHA_STOP_EVENT,
        upload_id=profile_id or f"u{user}",
        platform=platform.strip().lower(),
        detail={"profile": (profile_id or "").strip(), "user": int(user), "why": str(why or "")[:200]},
    )


def has_open_captcha_stop(
    journal: Journal,
    *,
    platform: str,
    user: int,
    profile_id: str = "",
) -> str | None:
    """Return the CAPTCHA stop reason if the latest login on this account stopped on CAPTCHA without a later success."""
    plat = platform.strip().lower()
    pid = (profile_id or "").strip()
    stop_rows = journal.db.execute(
        "SELECT id, job_id, at, detail FROM journal WHERE event = ? AND platform = ? ORDER BY id DESC",
        (CAPTCHA_STOP_EVENT, plat),
    ).fetchall()
    last_stop: tuple[str, str] | None = None
    for row in stop_rows:
        try:
            det = json.loads(row["detail"] or "{}")
        except ValueError:
            det = {}
        same_profile = bool(pid and str(det.get("profile") or "") == pid)
        same_user = det.get("user") == int(user)
        if same_profile or (not pid and same_user):
            last_stop = (str(row["at"] or ""), str(det.get("why") or "CAPTCHA challenge on earlier login"))
            break
    if last_stop is None:
        return None
    stop_at, stop_why = last_stop
    # Cleared if a later login job finished with state='done' for the same account.
    done_rows = journal.db.execute(
        "SELECT updated_at, payload FROM jobs WHERE kind IN ('login', 'account_login') AND state = 'done' AND updated_at > ?",
        (stop_at,),
    ).fetchall()
    for r in done_rows:
        try:
            payload = json.loads(r["payload"] or "{}")
        except ValueError:
            continue
        row_plat = str(payload.get("platform") or payload.get("app") or "").strip().lower()
        if row_plat != plat:
            continue
        if (pid and str(payload.get("profile") or "") == pid) or (not pid and payload.get("user") == int(user)):
            return None
    return stop_why


def login_tries_today(
    journal: Journal,
    *,
    platform: str,
    user: int,
    profile_id: str = "",
    day: date | None = None,
) -> int:
    """Count live login tries today for `(platform, user)` or `(platform, profile_id)` (D14 cap: 2/day)."""
    target_day = day or datetime.now(WIB).date()
    prefix = f"{target_day.isoformat()}%"
    rows = journal.db.execute(
        """
        SELECT id, payload FROM jobs
        WHERE kind IN ('login', 'account_login', 'account_signup')
          AND created_at LIKE ?
          AND NOT EXISTS (
              SELECT 1 FROM journal
              WHERE journal.job_id = jobs.id AND journal.event = ?
          )
        """,
        (prefix, ABORTED_BEFORE_SUBMIT),
    ).fetchall()
    wanted = platform.strip().lower()
    pid = (profile_id or "").strip()
    count = 0
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except ValueError:
            continue
        if bool(payload.get("dry_run", False)):
            continue
        row_plat = str(payload.get("platform") or payload.get("app") or "").strip().lower()
        if row_plat != wanted:
            continue
        same_user = payload.get("user") == int(user)
        same_profile = bool(pid and str(payload.get("profile") or "").strip() == pid)
        if same_user or same_profile:
            count += 1
    return count


def check_login_allowed(
    journal: Journal,
    *,
    platform: str,
    user: int,
    profile_id: str = "",
    email: str = "",
    device_id: str = "",
    allow_relogin: bool = False,
    day: date | None = None,
) -> None:
    """Raise `NeedsHuman` when a login violates D14 (device move, CAPTCHA stop, already logged in, or >2 tries/day)."""
    plat = platform.strip().lower()

    # 1. Never move an account between devices (or between Android user spaces).
    binding = get_device_binding(journal, platform=plat, profile_id=profile_id, email=email)
    if binding is not None:
        bound_dev = str(binding.get("device_id") or "").strip()
        bound_user = int(binding.get("user_id"))
        if device_id and bound_dev and device_id.strip() != bound_dev:
            raise NonRecoverableStop(
                f"refusing to move {plat} account to a different device "
                f"(bound to {bound_dev} space {bound_user}, current device {device_id}; D14)",
                kind="device_change",
                scope="brand",
            )
        if bound_user != int(user):
            raise NonRecoverableStop(
                f"refusing to move {plat} account between Android spaces "
                f"(bound to space {bound_user}, requested space {user}; D14)",
                kind="device_change",
                scope="brand",
            )
        if not allow_relogin:
            raise NonRecoverableStop(
                f"{plat} account is already logged in on space {bound_user} "
                "(one login per account; pass --force only if the session was lost)",
                kind="already_logged_in",
                scope="brand",
            )

    # 2. Stop on a CAPTCHA until a human resolves it.
    captcha_why = has_open_captcha_stop(journal, platform=plat, user=user, profile_id=profile_id)
    if captcha_why is not None:
        raise NonRecoverableStop(
            f"{plat} login stopped after earlier CAPTCHA ({captcha_why}); manual human check required (D14)",
            kind="captcha",
            scope="brand",
        )

    # 3. Max 2 tries a day per account/space.
    tries = login_tries_today(journal, platform=plat, user=user, profile_id=profile_id, day=day)
    if tries >= MAX_LOGIN_TRIES_PER_DAY:
        raise NonRecoverableStop(
            f"{plat} space {user} already used {tries}/{MAX_LOGIN_TRIES_PER_DAY} login tries today (D14)",
            kind="login_cap",
            scope="brand",
        )

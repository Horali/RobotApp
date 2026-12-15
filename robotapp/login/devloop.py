"""Verification code reader for ``@devloop.store`` aliases via the Devloop worker API."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from ..config import REPO_ROOT, load_dotenv

DEVLOOP_DOMAIN = "@devloop.store"
_CODE_DIGITS_RE = re.compile(r"\D+")


def is_devloop_email(email: str) -> bool:
    """True when ``email`` is a ``@devloop.store`` address."""
    return str(email or "").strip().lower().endswith(DEVLOOP_DOMAIN)


class DevloopCodeReader:
    """Reads verification codes for ``@devloop.store`` aliases from ``GET /code``."""

    _CONSUMED_CODES: set[tuple[str, str]] = set()
    _SNAPSHOT_SINCE: dict[tuple[str, str], int] = {}

    @classmethod
    def snapshot_existing(
        cls,
        phone: Any = None,
        app: str | None = None,
        *,
        email: str = "",
        now: float | None = None,
    ) -> set[str]:
        """Record the start timestamp for ``email`` without touching Android or Gmail."""
        del phone
        alias = str(email or "").strip().lower()
        app_key = str(app or "").strip().lower()
        ts = int(now if now is not None else time.time())
        cls._SNAPSHOT_SINCE[(alias, app_key)] = ts
        if alias:
            cls._SNAPSHOT_SINCE[("", app_key)] = ts
        return set()

    @classmethod
    def _resolve_config(
        cls,
        *,
        base_url: str = "",
        token: str = "",
        env_file: Path | None = None,
    ) -> tuple[str, str]:
        dotenv = load_dotenv(env_file or (REPO_ROOT / ".env"))
        url = (base_url or os.environ.get("DEVLOOP_API_URL") or dotenv.get("DEVLOOP_API_URL") or "").strip().rstrip("/")
        tok = (token or os.environ.get("DEVLOOP_API_TOKEN") or dotenv.get("DEVLOOP_API_TOKEN") or "").strip()
        return url, tok

    @classmethod
    def _fetch_once(
        cls,
        *,
        base_url: str,
        token: str,
        alias: str,
        since: int,
        app: str,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, Any]]:
        query = f"to={quote(alias)}&since={max(0, int(since))}"
        if app.strip():
            query += f"&sender={quote(app.strip().lower())}"
        req = urllib.request.Request(
            f"{base_url}/code?{query}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return int(getattr(resp, "status", 200)), json.loads(raw or "{}")
        except urllib.error.HTTPError as exc:
            return int(exc.code), {}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return 0, {}

    @classmethod
    def poll_fresh_code(
        cls,
        phone: Any = None,
        *,
        user: int = 0,
        email: str,
        app: str,
        existing: set[str] = frozenset(),
        dry_run: bool = False,
        wait_s: float = 45.0,
        emit: Callable[[dict[str, object]], None] | None = None,
        code_provider: Callable[[], str] | None = None,
        sleep: Callable[[float], None] | None = None,
        screen: Any = None,
        return_package: str = "",
        base_url: str = "",
        token: str = "",
        since: int | None = None,
        poll_interval_s: float = 2.0,
        env_file: Path | None = None,
    ) -> str:
        """Poll the Devloop endpoint for a fresh verification code for ``email``."""
        del phone, user, screen, return_package
        sleep_fn = time.sleep if sleep is None else sleep
        alias = str(email or "").strip().lower()
        app_key = str(app or "").strip().lower()

        if code_provider is not None:
            raw = (code_provider() or "").strip()
            digits = _CODE_DIGITS_RE.sub("", raw)
            if len(digits) == 6:
                cls._CONSUMED_CODES.add((alias, digits))
                return digits

        url, tok = cls._resolve_config(base_url=base_url, token=token, env_file=env_file)
        if not url or not tok:
            if emit:
                emit({"t": "info", "name": "code", "source": "devloop", "note": "Devloop API not configured"})
            return ""

        if since is not None:
            effective_since = max(0, int(since))
        elif (alias, app_key) in cls._SNAPSHOT_SINCE:
            effective_since = max(0, cls._SNAPSHOT_SINCE[(alias, app_key)] - 2)
        elif ("", app_key) in cls._SNAPSHOT_SINCE:
            effective_since = max(0, cls._SNAPSHOT_SINCE[("", app_key)] - 2)
        else:
            effective_since = max(0, int(time.time()) - 600)

        effective_wait = min(float(wait_s), 3.0) if dry_run else float(wait_s)
        if emit:
            emit({
                "t": "info",
                "name": "code",
                "source": "devloop",
                "note": f"polling Devloop endpoint for fresh {app} code ({effective_wait:.0f}s)",
            })

        deadline = time.monotonic() + max(0.0, effective_wait)
        first_attempt = True
        while first_attempt or time.monotonic() < deadline:
            first_attempt = False
            status, payload = cls._fetch_once(
                base_url=url,
                token=tok,
                alias=alias,
                since=effective_since,
                app=app_key,
            )
            if status == 401:
                if emit:
                    emit({
                        "t": "error",
                        "name": "code",
                        "source": "devloop",
                        "reason": "Devloop API returned 401 (check DEVLOOP_API_TOKEN)",
                    })
                return ""
            if status == 200:
                digits = _CODE_DIGITS_RE.sub("", str(payload.get("code") or ""))
                code_ok = len(digits) == 6 if app_key in ("tiktok", "instagram") else (4 <= len(digits) <= 8)
                if code_ok and digits not in existing and (alias, digits) not in cls._CONSUMED_CODES:
                    if not dry_run:
                        cls._CONSUMED_CODES.add((alias, digits))
                    if emit:
                        emit({"t": "info", "name": "code", "source": "devloop", "dry_run": dry_run})
                    return digits
            if time.monotonic() >= deadline:
                break
            sleep_fn(poll_interval_s)
        return ""


def code_reader_for_email(email: str):
    """Return ``DevloopCodeReader`` for ``@devloop.store`` aliases, else ``GmailCodeReader``."""
    if is_devloop_email(email):
        return DevloopCodeReader
    from .common import GmailCodeReader

    return GmailCodeReader

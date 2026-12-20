"""Verification code reader for ``@devloop.store`` aliases via the Devloop worker API."""

from __future__ import annotations

import email.utils
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlparse

from ..config import REPO_ROOT, load_dotenv
from ..log import register_secret

DEVLOOP_DOMAIN = "@devloop.store"
_DEVLOOP_EMAIL_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,63}@devloop\.store")
_EXACT_SIX_DIGITS_RE = re.compile(r"\d{6}")
_EXACT_FLEX_DIGITS_RE = re.compile(r"\d{4,8}")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all HTTP redirects so ``Authorization: Bearer`` is never forwarded."""

    def _refuse(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect refused ({code})", headers, fp)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return self._refuse(req, fp, code, msg, headers)

    http_error_301 = _refuse
    http_error_302 = _refuse
    http_error_303 = _refuse
    http_error_307 = _refuse
    http_error_308 = _refuse


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def is_devloop_email(email: str) -> bool:
    """True when ``email`` is a valid ``@devloop.store`` address."""
    return bool(_DEVLOOP_EMAIL_RE.fullmatch(str(email or "").strip().lower()))


def _validate_devloop_url(raw_url: str) -> str:
    raw = str(raw_url or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 0x20 for ch in raw):
        raise ValueError("DEVLOOP_API_URL is empty or contains invalid characters")
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if not parsed.netloc:
        raise ValueError("DEVLOOP_API_URL must include a host")
    if parsed.username or parsed.password:
        raise ValueError("DEVLOOP_API_URL must not contain embedded credentials")
    if parsed.query or parsed.fragment or parsed.params:
        raise ValueError("DEVLOOP_API_URL must not include query, fragment, or params")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"DEVLOOP_API_URL has an invalid port: {exc}") from exc
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("DEVLOOP_API_URL must include a valid hostname")
    if scheme == "https":
        return raw.rstrip("/")
    if scheme == "http" and host in _LOOPBACK_HOSTS:
        return raw.rstrip("/")
    raise ValueError(f"DEVLOOP_API_URL must use https (or loopback http for tests), got {scheme or 'none'}://{host}")


def _extract_strict_code(raw: Any, *, app: str = "") -> str:
    if raw is None or isinstance(raw, bool):
        return ""
    if not isinstance(raw, (str, int)):
        return ""
    s = str(raw).strip()
    pattern = _EXACT_SIX_DIGITS_RE if app in ("", "tiktok", "instagram") else _EXACT_FLEX_DIGITS_RE
    return s if pattern.fullmatch(s) else ""


def _parse_int_time(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            return None
        return int(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s)
        except ValueError:
            return None
    return None


def _sender_matches(value: Any, expected: str) -> bool:
    exp = expected.strip().lower()
    if not exp:
        return True
    if not isinstance(value, str):
        return False
    val = value.strip().lower()
    if not val:
        return False
    if val == exp:
        return True
    if "@" in val:
        angle = re.search(r"<([^>\s]+@[^>\s]+)>", val)
        addr = angle.group(1) if angle else val
        _, _, domain = addr.rpartition("@")
        return bool(domain) and exp in domain
    return False


def _parse_http_date(headers: Any) -> int | None:
    if headers is None:
        return None
    date_hdr = headers.get("Date") if hasattr(headers, "get") else None
    if not date_hdr:
        return None
    try:
        return int(email.utils.parsedate_to_datetime(str(date_hdr)).timestamp())
    except (TypeError, ValueError, OverflowError):
        return None


def _validate_devloop_payload(
    payload: Any,
    *,
    alias: str,
    app_key: str,
    min_time: int,
) -> str:
    if not isinstance(payload, dict):
        return ""
    if "to" in payload and payload["to"] is not None:
        if not isinstance(payload["to"], str) or payload["to"].strip().lower() != alias:
            return ""
    if "alias" in payload and payload["alias"] is not None:
        if not isinstance(payload["alias"], str) or payload["alias"].strip().lower() != alias:
            return ""
    if app_key:
        if "app" in payload and payload["app"] is not None:
            if not isinstance(payload["app"], str) or payload["app"].strip().lower() != app_key:
                return ""
        if "sender" in payload and payload["sender"] is not None:
            if not _sender_matches(payload["sender"], app_key):
                return ""
    if "time" in payload:
        ts = _parse_int_time(payload["time"])
        if ts is None or ts < min_time:
            return ""
    return _extract_strict_code(payload.get("code"), app=app_key)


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
        if not alias:
            return set()
        ts = int(now if now is not None else time.time())
        cls._SNAPSHOT_SINCE[(alias, app_key)] = ts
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
        if tok:
            register_secret(tok)
        return url, tok

    @classmethod
    def _fetch_once_with_meta(
        cls,
        *,
        base_url: str,
        token: str,
        alias: str,
        since: int,
        app: str,
        timeout_s: float = 10.0,
    ) -> tuple[int, dict[str, Any], int | None]:
        try:
            validated_url = _validate_devloop_url(base_url)
        except ValueError:
            return 0, {}, None
        query = f"to={quote(alias)}&since={max(0, int(since))}"
        if app.strip():
            query += f"&sender={quote(app.strip().lower())}"
        req = urllib.request.Request(
            f"{validated_url}/code?{query}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8", "replace")
                status = int(getattr(resp, "status", 200))
                server_date = _parse_http_date(getattr(resp, "headers", None))
                parsed = json.loads(raw or "{}")
                if not isinstance(parsed, dict):
                    return status, {}, server_date
                return status, parsed, server_date
        except urllib.error.HTTPError as exc:
            return int(exc.code), {}, _parse_http_date(exc.headers)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return 0, {}, None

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
        status, payload, _ = cls._fetch_once_with_meta(
            base_url=base_url,
            token=token,
            alias=alias,
            since=since,
            app=app,
            timeout_s=timeout_s,
        )
        return status, payload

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
            digits = _extract_strict_code(raw, app="")
            if len(digits) == 6:
                if not dry_run:
                    cls._CONSUMED_CODES.add((alias, digits))
                return digits

        url, tok = cls._resolve_config(base_url=base_url, token=token, env_file=env_file)
        if not url or not tok:
            if emit:
                emit({"t": "info", "name": "code", "source": "devloop", "note": "Devloop API not configured"})
            return ""
        try:
            url = _validate_devloop_url(url)
        except ValueError as exc:
            if emit:
                emit({"t": "error", "name": "code", "source": "devloop", "reason": str(exc)})
            return ""

        explicit_since = since is not None
        if explicit_since:
            base_ts = max(0, int(since))  # type: ignore[arg-type]
            effective_since = base_ts
        elif (alias, app_key) in cls._SNAPSHOT_SINCE:
            base_ts = cls._SNAPSHOT_SINCE[(alias, app_key)]
            effective_since = max(0, base_ts - 2)
        else:
            base_ts = int(time.time())
            effective_since = max(0, base_ts - 2)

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
            status, payload, server_date = cls._fetch_once_with_meta(
                base_url=url,
                token=tok,
                alias=alias,
                since=effective_since,
                app=app_key,
            )
            if not explicit_since and server_date is not None:
                skew = server_date - int(time.time())
                if abs(skew) >= 3:
                    effective_since = max(0, base_ts + skew - 2)
            if status == 401:
                if emit:
                    emit({
                        "t": "error",
                        "name": "code",
                        "source": "devloop",
                        "reason": "Devloop API returned 401 (check DEVLOOP_API_TOKEN)",
                    })
                return ""
            if status in _REDIRECT_STATUSES:
                if emit:
                    emit({
                        "t": "error",
                        "name": "code",
                        "source": "devloop",
                        "reason": f"Devloop API returned redirect HTTP {status} (refused)",
                    })
                return ""
            if status == 200:
                digits = _validate_devloop_payload(
                    payload,
                    alias=alias,
                    app_key=app_key,
                    min_time=effective_since,
                )
                if digits and digits not in existing and (alias, digits) not in cls._CONSUMED_CODES:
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

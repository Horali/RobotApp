"""ClipMaker bridge HTTP client and durable JSONL outbox for phone events and swap jobs.

Follows ``ClipMaker/docs/brand-setup-contract.md``:
- ``GET /v1/phone/slots``
- ``GET /v1/phone/swap-jobs?state=queued``
- ``POST /v1/phone/swap-jobs/{job_id}`` with ``{state, app, detail, handle}``
- ``POST /v1/phone/events`` with ``{brand_id, user, app, kind, ts, data}``

The robot must never fail when the bridge is down or unset: every phone event falls back to
``data/bridge_outbox.jsonl`` and flushes in FIFO order when the bridge returns. Secrets and
tokens are never written to logs, outbox lines, or exception messages.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .log import Secret
from .window import WIB

log = logging.getLogger("robotapp")

EVENT_KINDS: frozenset[str] = frozenset({
    "session_start",
    "session_end",
    "watch",
    "like",
    "follow",
    "subscribe",
    "skip_offniche",
    "guard_ok",
    "guard_fail",
    "swap",
})
SWAP_STATES: frozenset[str] = frozenset({"queued", "running", "ready", "needs_you", "failed"})
NEEDS_YOU_DETAILS: frozenset[str] = frozenset({
    "needs_signup",
    "wrong_account",
    "captcha",
    "phone_number",
    "password_missing",
    "daily_login_limit",
})
DEFAULT_OUTBOX_NAME = "bridge_outbox.jsonl"
MAX_OUTBOX_LINES = 10000
_SECRET_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "cookie",
    "api_key",
    "apikey",
    "auth_header",
    "private_key",
)


class BridgeError(RuntimeError):
    """Raised when a bridge control-plane request fails (never raised by event delivery)."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return str(value)[:200]
    if isinstance(value, Secret):
        return "***"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if any(tok in ks.lower() for tok in _SECRET_KEY_TOKENS):
                continue
            cleaned[ks] = _sanitize_value(v, depth=depth + 1)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        return [_sanitize_value(item, depth=depth + 1) for item in value]
    return str(value)


def make_phone_event(
    *,
    brand_id: str,
    user: int,
    app: str | None,
    kind: str,
    data: dict[str, Any] | None = None,
    ts: str | None = None,
) -> dict[str, Any]:
    """Build a schema-conformant ``POST /v1/phone/events`` payload."""
    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in EVENT_KINDS:
        raise ValueError(f"unsupported phone event kind {kind!r}; expected one of {sorted(EVENT_KINDS)}")
    clean_app = str(app or "").strip().lower() or None
    clean_data = _sanitize_value(dict(data or {}))
    return {
        "brand_id": str(brand_id or "").strip(),
        "user": int(user),
        "app": clean_app,
        "kind": clean_kind,
        "ts": str(ts or datetime.now(WIB).isoformat(timespec="seconds")),
        "data": clean_data if isinstance(clean_data, dict) else {},
    }


class BridgeClient:
    """HTTP client for ClipMaker bridge phone endpoints with durable JSONL outbox fallback."""

    def __init__(
        self,
        base_url: str = "",
        token: str = "",
        *,
        outbox_path: Path | None = None,
        timeout: float = 5.0,
        down_cooldown_s: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self._token = (token or "").strip()
        self.outbox_path = Path(outbox_path) if outbox_path is not None else None
        self.timeout = float(timeout)
        self.down_cooldown_s = max(0.0, float(down_cooldown_s))
        self._clock = clock
        self._sleep = sleep
        self._opener = opener or urllib.request.urlopen
        self._down_until = 0.0

    def __repr__(self) -> str:
        tok = "set" if self._token else "missing"
        return f"BridgeClient(base_url={self.base_url!r}, token={tok}, outbox_path={self.outbox_path!r})"

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        if not self.base_url:
            raise BridgeError("CLIPMAKER_BRIDGE_URL is not configured")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with self._opener(req, timeout=self.timeout if timeout is None else float(timeout)) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                err_raw = exc.read().decode("utf-8", "replace")
                parsed = json.loads(err_raw)
                if isinstance(parsed, dict):
                    detail = str(parsed.get("error") or parsed.get("detail") or "")
            except Exception:  # noqa: BLE001
                pass
            raise BridgeError(
                f"bridge {method} {path} returned HTTP {exc.code}{f': {detail}' if detail else ''}",
                status_code=int(exc.code),
            ) from None
        except urllib.error.URLError as exc:
            raise BridgeError(f"bridge unreachable at {self.base_url} ({exc.reason})") from None
        except (TimeoutError, OSError, ValueError) as exc:
            raise BridgeError(f"bridge {method} {path} failed ({type(exc).__name__}: {exc})") from None

    # -- slot & swap-job control plane -------------------------------------------------------------
    def get_slots(self) -> list[dict[str, Any]]:
        body = self._request("GET", "/v1/phone/slots")
        if isinstance(body, list):
            return [dict(item) for item in body if isinstance(item, dict)]
        if isinstance(body, dict):
            raw = body.get("slots")
            if isinstance(raw, list):
                return [dict(item) for item in raw if isinstance(item, dict)]
        return []

    def list_swap_jobs(self, *, state: str = "queued") -> list[dict[str, Any]]:
        query = f"?state={urllib.parse.quote(state)}" if state else ""
        body = self._request("GET", f"/v1/phone/swap-jobs{query}")
        if isinstance(body, list):
            items = body
        elif isinstance(body, dict):
            items = body.get("jobs") if isinstance(body.get("jobs"), list) else (
                body.get("items") if isinstance(body.get("items"), list) else []
            )
        else:
            items = []
        return [dict(item) for item in items if isinstance(item, dict)]

    def update_swap_job(
        self,
        job_id: str,
        *,
        state: str,
        app: str = "",
        detail: str = "",
        handle: str | None = None,
        retries: int = 2,
    ) -> dict[str, Any]:
        clean_id = str(job_id or "").strip()
        if not clean_id:
            raise ValueError("job_id must be non-empty")
        clean_state = str(state or "").strip().lower()
        if clean_state not in SWAP_STATES:
            raise ValueError(f"invalid swap job state {state!r}; expected one of {sorted(SWAP_STATES)}")
        clean_app = str(app or "").strip().lower() or None
        clean_detail = str(detail or "").strip()[:500] or None
        clean_handle = str(handle or "").strip().lstrip("@")[:120] or None
        payload: dict[str, Any] = {
            "state": clean_state,
            "app": clean_app,
            "detail": clean_detail,
            "handle": clean_handle,
        }
        path = f"/v1/phone/swap-jobs/{urllib.parse.quote(clean_id, safe='')}"
        last_exc: BridgeError | None = None
        for attempt in range(max(0, int(retries)) + 1):
            try:
                res = self._request("POST", path, payload)
                self._down_until = 0.0
                return dict(res) if isinstance(res, dict) else {}
            except BridgeError as exc:
                last_exc = exc
                if exc.status_code is not None and 400 <= exc.status_code < 500:
                    raise
                if attempt < int(retries):
                    self._sleep(0.3 * (attempt + 1))
        assert last_exc is not None
        raise last_exc

    # -- durable phone event delivery & outbox -----------------------------------------------------
    def _has_outbox_items(self) -> bool:
        try:
            return self.outbox_path is not None and self.outbox_path.is_file() and self.outbox_path.stat().st_size > 0
        except OSError:
            return False

    def append_outbox(self, event: dict[str, Any]) -> bool:
        if self.outbox_path is None:
            return False
        try:
            self.outbox_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
            with self.outbox_path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
            self._trim_outbox_if_oversized()
            return True
        except OSError as exc:
            log.warning("bridge outbox append failed (%s): %s", self.outbox_path, exc)
            return False

    def _trim_outbox_if_oversized(self) -> None:
        if self.outbox_path is None or not self.outbox_path.is_file():
            return
        try:
            if self.outbox_path.stat().st_size < 4 * 1024 * 1024:
                return
            lines = [ln for ln in self.outbox_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(lines) <= MAX_OUTBOX_LINES:
                return
            self._rewrite_outbox_lines(lines[-MAX_OUTBOX_LINES:])
        except OSError:
            pass

    def _rewrite_outbox_lines(self, lines: list[str]) -> None:
        if self.outbox_path is None:
            return
        if not lines:
            try:
                self.outbox_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        self.outbox_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.outbox_path.with_name(f".{self.outbox_path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            os.replace(tmp, self.outbox_path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def outbox_count(self) -> int:
        if not self._has_outbox_items() or self.outbox_path is None:
            return 0
        try:
            return sum(1 for ln in self.outbox_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        except OSError:
            return 0

    def flush_outbox(self, *, max_items: int | None = None) -> tuple[int, int]:
        """Deliver queued events from ``bridge_outbox.jsonl`` in FIFO order. Returns ``(sent, remaining)``."""
        if not self._has_outbox_items() or self.outbox_path is None:
            return 0, 0
        try:
            raw_lines = [ln for ln in self.outbox_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError as exc:
            log.warning("bridge outbox read failed (%s): %s", self.outbox_path, exc)
            return 0, 0
        if not raw_lines:
            self._rewrite_outbox_lines([])
            return 0, 0
        if not self.base_url:
            return 0, len(raw_lines)

        sent = 0
        remaining: list[str] = []
        stopped = False
        for idx, raw in enumerate(raw_lines):
            if stopped or (max_items is not None and sent >= max_items):
                remaining.extend(raw_lines[idx:])
                break
            try:
                event = json.loads(raw)
                if not isinstance(event, dict):
                    log.warning("bridge outbox skipping non-object line")
                    continue
            except ValueError:
                log.warning("bridge outbox skipping corrupt JSON line")
                continue
            try:
                self._request("POST", "/v1/phone/events", event)
                sent += 1
            except BridgeError as exc:
                log.debug("bridge outbox flush paused (%s); keeping %d event(s)", exc, len(raw_lines) - idx)
                self._down_until = self._clock() + self.down_cooldown_s
                remaining.extend(raw_lines[idx:])
                stopped = True
                break

        if not stopped and sent > 0:
            self._down_until = 0.0
        try:
            self._rewrite_outbox_lines(remaining)
        except OSError as exc:
            log.warning("bridge outbox rewrite failed (%s): %s", self.outbox_path, exc)
        return sent, len(remaining)

    def send_event(self, event: dict[str, Any], *, force_try: bool = False) -> bool:
        """POST one event to ``/v1/phone/events``; on failure or unconfigured URL, queue to outbox and never raise."""
        if not self.base_url:
            self.append_outbox(event)
            return False

        now = self._clock()
        if not force_try and now < self._down_until:
            self.append_outbox(event)
            return False

        if self._has_outbox_items():
            _, remaining = self.flush_outbox()
            if remaining > 0:
                self.append_outbox(event)
                return False

        try:
            self._request("POST", "/v1/phone/events", event)
            self._down_until = 0.0
            return True
        except BridgeError as exc:
            log.debug("bridge event delivery failed (%s); queueing to outbox", exc)
            self._down_until = self._clock() + self.down_cooldown_s
            self.append_outbox(event)
            return False

    def record_event(
        self,
        *,
        brand_id: str,
        user: int,
        app: str | None,
        kind: str,
        data: dict[str, Any] | None = None,
        ts: str | None = None,
        force_try: bool = False,
    ) -> bool:
        """Build and send (or outbox-queue) a validated contract event. Never raises on bridge failure."""
        event = make_phone_event(brand_id=brand_id, user=user, app=app, kind=kind, data=data, ts=ts)
        return self.send_event(event, force_try=force_try)


class WarmupBridgeSink:
    """Translates warmup runner stdout events into contract ``/v1/phone/events`` payloads."""

    def __init__(
        self,
        client: BridgeClient,
        *,
        brand_id: str,
        user: int,
        app: str,
        job_id: str = "",
        profile_id: str = "",
        day_index: int = 1,
        target_watch_s: int | None = None,
        session_id: str = "",
    ) -> None:
        self.client = client
        self.brand_id = str(brand_id or "").strip()
        self.user = int(user)
        self.app = str(app or "").strip().lower()
        self.job_id = str(job_id or "").strip()
        self.profile_id = str(profile_id or "").strip()
        self.day_index = int(day_index)
        self.target_watch_s = int(target_watch_s) if target_watch_s is not None else None
        self.session_id = str(session_id or self.job_id or f"phone_{uuid.uuid4().hex[:10]}").strip()
        self._started = False
        self._ended = False

    def _emit_kind(self, kind: str, data: dict[str, Any], *, force_try: bool = False) -> bool:
        payload = {
            "session_id": self.session_id,
            "job_id": self.job_id,
            "profile_id": self.profile_id,
            "day_index": self.day_index,
            **data,
        }
        return self.client.record_event(
            brand_id=self.brand_id,
            user=self.user,
            app=self.app,
            kind=kind,
            data=payload,
            force_try=force_try,
        )

    def session_start(self, *, expected_handle: str = "") -> bool:
        if self._started:
            return True
        self._started = True
        clean_expected = str(expected_handle or "").strip().lstrip("@")
        data: dict[str, Any] = {
            "expected": clean_expected,
            "expected_handle": clean_expected,
        }
        if self.target_watch_s is not None:
            data["target_watch_s"] = self.target_watch_s
        return self._emit_kind("session_start", data, force_try=True)

    def session_end(
        self,
        *,
        outcome: str,
        watch_s: int = 0,
        videos_seen: int = 0,
        likes: int = 0,
        saves: int = 0,
        follows: int = 0,
        subscribes: int = 0,
        comments: int = 0,
        off_niche_videos: int = 0,
        handle: str | None = None,
        reason: str | None = None,
        reason_code: str | None = None,
        temp_c: float | None = None,
    ) -> bool:
        if self._ended:
            return True
        self._ended = True
        clean_outcome = str(outcome or "done").strip().lower()
        data: dict[str, Any] = {
            "outcome": clean_outcome,
            "watch_s": int(watch_s),
            "videos_seen": int(videos_seen),
            "likes": int(likes),
            "saves": int(saves),
            "follows": int(follows),
            "subscribes": int(subscribes),
            "comments": int(comments),
            "off_niche_videos": int(off_niche_videos),
            "handle": str(handle).strip().lstrip("@") if handle else None,
            "reason": reason,
            "reason_code": reason_code,
        }
        if temp_c is not None:
            data["temp_c"] = float(temp_c)
        if clean_outcome in ("failed", "error", "guard_fail", "needs_human") and reason:
            data["error"] = str(reason)[:160]
        return self._emit_kind("session_end", data, force_try=True)

    def on_runner_event(self, event: dict[str, Any]) -> None:
        """Consume an event emitted by ``WarmupSessionDriver`` and forward matching kinds to the bridge."""
        if not isinstance(event, dict):
            return
        et = str(event.get("t") or "").strip().lower()
        if et == "watch_item":
            item_kind = str(event.get("kind") or "").strip().lower()
            mode = str(event.get("mode") or "").strip().lower()
            bridge_kind = "skip_offniche" if (item_kind == "off" and mode == "quick_skip") else "watch"
            niche_flag: bool | None = (
                False if (bridge_kind == "skip_offniche" or item_kind == "off") else (True if item_kind == "niche" else None)
            )
            ws = event.get("watched_s") if event.get("watched_s") is not None else event.get("watch_s", 0)
            self._emit_kind(
                bridge_kind,
                {
                    "watch_s": ws,
                    "est_len_s": event.get("est_len_s"),
                    "pct": event.get("pct"),
                    "niche": niche_flag,
                    "item_kind": item_kind,
                    "mode": mode,
                    "long_form": bool(event.get("long_form", False)),
                },
            )
            return
        if et == "engagement":
            if event.get("backfill"):
                return
            act = str(event.get("action_type") or "").strip().lower()
            if act in ("like", "follow", "subscribe"):
                author = str(event.get("author_handle") or "").strip()
                self._emit_kind(
                    act,
                    {
                        "target": author or str(event.get("target_id") or ""),
                        "author_handle": author,
                        "target_id": str(event.get("target_id") or ""),
                        "target_kind": str(event.get("target_kind") or ""),
                        "url": str(event.get("url") or ""),
                        "niche": True,
                        "niche_name": str(event.get("niche") or ""),
                    },
                )
            return
        if et in ("guard_ok", "guard_fail"):
            exp = str(event.get("expected_handle") or event.get("expected") or "").strip().lstrip("@")
            act = event.get("actual_handle") if event.get("actual_handle") is not None else event.get("actual")
            clean_act = str(act).strip().lstrip("@") if act else None
            self._emit_kind(
                et,
                {
                    "expected": exp,
                    "actual": clean_act,
                    "handle": clean_act or exp,
                    "expected_handle": exp,
                    "actual_handle": clean_act,
                    "reason": str(event.get("reason") or ""),
                    "detail": str(event.get("detail") or event.get("reason") or ""),
                    "source": str(event.get("source") or ""),
                },
                force_try=True,
            )
            return
        if et == "warmup_done":
            self.session_end(
                outcome=str(event.get("outcome") or "done"),
                watch_s=int(event.get("watch_s") or 0),
                videos_seen=int(event.get("videos_seen") or 0),
                likes=int(event.get("likes") or 0),
                saves=int(event.get("saves") or 0),
                follows=int(event.get("follows") or 0),
                subscribes=int(event.get("subscribes") or 0),
                comments=int(event.get("comments") or 0),
                off_niche_videos=int(event.get("off_niche_videos") or 0),
                handle=event.get("handle"),
                reason=event.get("reason"),
                reason_code=event.get("reason_code"),
                temp_c=event.get("battery_temp_c"),
            )

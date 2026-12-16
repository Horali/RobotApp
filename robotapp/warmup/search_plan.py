"""Search-plan bridge client, durable outbox, and local daily query memory.

Follows ``ClipMaker/docs/search-plan-contract.md``:
- ``GET /v1/brands/{id}/search-plan?app=<app>&day=YYYY-MM-DD``
- ``POST /v1/brands/{id}/search-plan/used`` with ``{app, id, ts}``
- ``POST /v1/brands/{id}/discoveries`` with ``{app, kind, text, where, query_id, ts}``

When the bridge is down or unset, the robot falls back to the brand file /
``spec.search_queries`` and writes ``used`` / ``discoveries`` payloads to
``data/bridge_outbox.jsonl`` (preserving any non-search-plan lines already in
the shared outbox). Side searches never repeat on the same WIB day.
"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from ..config import REPO_ROOT
from ..log import Secret
from ..window import WIB
from .creators import _brand_entry
from .plan import OFF_LIMITS_BRANDS, norm_handle
from .search_budget import normalize_app

log = logging.getLogger("robotapp")

VALID_QUERY_KINDS = frozenset({"core", "side", "creator", "hashtag"})
VALID_DISCOVERY_KINDS = frozenset({"creator", "topic", "hashtag"})
VALID_DISCOVERY_WHERES = frozenset({"title", "suggested_accounts", "others_searched", "channel", "caption"})
DISCOVERY_MAX_LEN: dict[str, int] = {"creator": 80, "topic": 100, "hashtag": 48}
QUERY_MEMORY_RETENTION_DAYS = 7
MAX_OUTBOX_LINES = 10000
_BRAND_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{1,63}")
_URL_SCHEME_RE = re.compile(r"(?:https?://|ftp://|www\.|javascript:|data:)", re.IGNORECASE)
_URL_DOMAIN_PATH_RE = re.compile(
    r"(?:^|\s)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:com|net|org|io|gg|tv|co|me|ly|be|app|xyz|info|biz|ru|cn)/",
    re.IGNORECASE,
)
_OFF_LIMITS_NAME_RE = re.compile(r"\b(?:gta[\s_-]*(?:6|vi)|grand[\s_-]+theft[\s_-]+auto[\s_-]*(?:6|vi))\b", re.IGNORECASE)
_OFF_LIMITS_COMPACT = frozenset({"gta6", "gtavi", "grandtheftauto6", "grandtheftautovi"})
_OUTBOX_LOCKS_GUARD = threading.Lock()
_OUTBOX_THREAD_LOCKS: dict[str, threading.Lock] = {}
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


def _coerce_plan_id(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    s = str(raw).strip()
    if not s or not s.isascii() or not s.isdigit():
        return None
    val = int(s)
    return val if val > 0 else None


def clean_discovery_text(kind: str, raw: str | None) -> str:
    """Align discovery text with ClipMaker clean_entry_text(): strip Cc, reject URLs, cap by kind."""
    clean_kind = (kind or "").strip().lower()
    if clean_kind not in VALID_DISCOVERY_KINDS:
        return ""
    chars: list[str] = []
    for ch in raw or "":
        if ch in ("\r", "\n", "\t"):
            chars.append(" ")
            continue
        if unicodedata.category(ch) == "Cc":
            continue
        chars.append(ch)
    cleaned = " ".join("".join(chars).split()).strip()
    if not cleaned:
        return ""
    if _URL_SCHEME_RE.search(cleaned) or _URL_DOMAIN_PATH_RE.search(cleaned):
        return ""
    max_len = DISCOVERY_MAX_LEN[clean_kind]
    cleaned = cleaned[:max_len].strip()
    if not cleaned or (clean_kind == "hashtag" and cleaned == "#"):
        return ""
    return cleaned


def _quarantine_corrupt_file(path: Path, *, label: str) -> bool:
    """Rename a corrupt JSON state file to ``<name>.corrupt.<ts>`` before starting fresh."""
    ts = int(time.time())
    dest = path.with_name(f"{path.name}.corrupt.{ts}")
    if dest.exists():
        dest = path.with_name(f"{path.name}.corrupt.{ts}.{uuid.uuid4().hex[:6]}")
    try:
        os.replace(path, dest)
        log.warning("%s: quarantined corrupt file %s -> %s", label, path, dest.name)
        return True
    except OSError as exc:
        log.warning("%s: failed to quarantine corrupt file %s: %s", label, path, exc)
        return False


def _get_outbox_thread_lock(lock_path: Path) -> threading.Lock:
    key = str(lock_path.resolve())
    with _OUTBOX_LOCKS_GUARD:
        lock = _OUTBOX_THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _OUTBOX_THREAD_LOCKS[key] = lock
        return lock


@contextmanager
def _outbox_lock(outbox_path: Path, *, timeout_s: float = 10.0) -> Iterator[None]:
    """Acquire per-path thread lock and cross-process advisory file lock on ``<outbox>.lock``."""
    lock_path = outbox_path.with_name(f"{outbox_path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tlock = _get_outbox_thread_lock(lock_path)
    tlock.acquire()
    fh = None
    locked = False
    try:
        fh = lock_path.open("a+b")
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        if os.name == "nt":
            while True:
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            locked = True
        yield
    finally:
        if fh is not None:
            if locked:
                try:
                    if os.name == "nt":
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                fh.close()
            except OSError:
                pass
        tlock.release()


def norm_query_text(text: str) -> str:
    """Normalize a query or creator text for case-insensitive deduplication."""
    return " ".join((text or "").strip().casefold().split())


def _brand_key(brand_id: str, brand_name: str = "") -> str:
    raw = (brand_id or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{32}", raw):
        return raw[:8]
    return raw or norm_query_text(brand_name)


def _is_off_limits_brand(brand_id: str) -> bool:
    raw = (brand_id or "").strip().lower()
    if not raw:
        return False
    if raw in OFF_LIMITS_BRANDS or any(raw == b[:8] for b in OFF_LIMITS_BRANDS):
        return True
    compact = re.sub(r"[^a-z0-9]+", "", raw)
    if compact in _OFF_LIMITS_COMPACT:
        return True
    return bool(_OFF_LIMITS_NAME_RE.search(raw))


def _as_wib(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(WIB)
    if now.tzinfo is None:
        return now.replace(tzinfo=WIB)
    return now.astimezone(WIB)


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return str(value)[:200]
    if isinstance(value, Secret):
        return "***"
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if any(tok in ks.lower() for tok in _SECRET_KEY_TOKENS):
                continue
            out[ks] = _sanitize_value(v, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [_sanitize_value(item, depth=depth + 1) for item in value]
    return str(value)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


@dataclass(frozen=True)
class PlanQuery:
    """One search query entry from the bridge search plan or local fallback."""

    id: str
    text: str
    kind: str = "side"  # core | side | creator | hashtag

    @property
    def is_core(self) -> bool:
        return self.kind == "core"

    @property
    def norm(self) -> str:
        return norm_query_text(self.text)


@dataclass(frozen=True)
class PlanCreator:
    """One vetted creator entry from the bridge search plan."""

    id: str
    text: str

    @property
    def norm(self) -> str:
        return norm_handle(self.text) or norm_query_text(self.text)


@dataclass(frozen=True)
class SearchPlan:
    """Today's ordered search plan for one brand and app."""

    queries: tuple[PlanQuery, ...] = ()
    creators: tuple[PlanCreator, ...] = ()
    source: str = "spec"  # bridge | brand_file | spec


class QueryMemory:
    """Persistent local query memory enforcing no repeated side search on the same WIB day."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._mem: dict[str, Any] = {"version": 1, "entries": []}
        self._last_load_failed = False

    def _load_state(self) -> tuple[dict[str, Any], bool]:
        if self.path is None:
            return self._mem, True
        if not self.path.exists():
            return {"version": 1, "entries": []}, True
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning("query_memory: read failed (%s): %s", self.path, exc)
            return {"version": 1, "entries": []}, False
        except UnicodeDecodeError:
            quarantined = _quarantine_corrupt_file(self.path, label="query_memory")
            return {"version": 1, "entries": []}, quarantined
        try:
            parsed = json.loads(raw)
        except ValueError:
            quarantined = _quarantine_corrupt_file(self.path, label="query_memory")
            return {"version": 1, "entries": []}, quarantined
        if not isinstance(parsed, dict) or not isinstance(parsed.get("entries"), list):
            quarantined = _quarantine_corrupt_file(self.path, label="query_memory")
            return {"version": 1, "entries": []}, quarantined
        return {
            "version": int(parsed.get("version") or 1),
            "entries": [dict(e) for e in parsed["entries"] if isinstance(e, dict)],
        }, True

    def _load(self) -> dict[str, Any]:
        store, ok_to_save = self._load_state()
        self._last_load_failed = not ok_to_save
        return store

    def _save(self, store: dict[str, Any]) -> None:
        if self.path is None:
            self._mem = store
            return
        if self._last_load_failed:
            log.warning("query_memory: refusing to overwrite %s after load OSError", self.path)
            return
        try:
            _atomic_write_json(self.path, store)
        except OSError as exc:
            log.warning("query_memory: save failed (%s): %s", self.path, exc)

    def _prune(self, entries: list[dict[str, Any]], now_wib: datetime) -> list[dict[str, Any]]:
        cutoff_day = (now_wib - timedelta(days=QUERY_MEMORY_RETENTION_DAYS)).strftime("%Y-%m-%d")
        return [e for e in entries if str(e.get("day") or "") >= cutoff_day]

    def entries_for_day(self, brand: str, app: str, day: str) -> list[dict[str, Any]]:
        bkey = _brand_key(brand)
        norm_app = normalize_app(app)
        store = self._load()
        return [
            e for e in store.get("entries", [])
            if str(e.get("brand") or "") == bkey
            and str(e.get("app") or "") == norm_app
            and str(e.get("day") or "") == day
        ]

    def used_side_today(self, brand: str, app: str, day: str) -> tuple[set[str], set[str]]:
        """Return ``(used_norm_texts, used_plan_ids)`` for non-core queries used on ``day``."""
        texts: set[str] = set()
        ids: set[str] = set()
        for entry in self.entries_for_day(brand, app, day):
            if str(entry.get("kind") or "side") == "core":
                continue
            nt = norm_query_text(str(entry.get("text") or entry.get("norm") or ""))
            if nt:
                texts.add(nt)
            pid = str(entry.get("plan_id") or "").strip()
            if pid:
                ids.add(pid)
        return texts, ids

    def is_side_used_today(
        self,
        brand: str,
        app: str,
        text: str,
        *,
        plan_id: str = "",
        day: str,
    ) -> bool:
        used_texts, used_ids = self.used_side_today(brand, app, day)
        nt = norm_query_text(text)
        pid = (plan_id or "").strip()
        return (bool(nt) and nt in used_texts) or (bool(pid) and pid in used_ids)

    def core_usage_today(self, brand: str, app: str, day: str) -> dict[str, tuple[int, str]]:
        """Return ``norm_text -> (use_count, latest_ts)`` for core queries used on ``day``."""
        counts: dict[str, int] = {}
        latest: dict[str, str] = {}
        for entry in self.entries_for_day(brand, app, day):
            if str(entry.get("kind") or "") != "core":
                continue
            nt = norm_query_text(str(entry.get("text") or entry.get("norm") or ""))
            if not nt:
                continue
            counts[nt] = counts.get(nt, 0) + 1
            ts = str(entry.get("ts") or "")
            if ts >= latest.get(nt, ""):
                latest[nt] = ts
        return {k: (counts[k], latest.get(k, "")) for k in counts}

    def day_counts(self, brand: str, app: str, day: str) -> tuple[int, int]:
        """Return ``(core_count, side_count)`` recorded for ``day`` (excluding ``creator`` entries)."""
        core = side = 0
        for entry in self.entries_for_day(brand, app, day):
            kind = str(entry.get("kind") or "")
            if kind == "core":
                core += 1
            elif kind in ("side", "hashtag"):
                side += 1
        return core, side

    def record_used(
        self,
        brand: str,
        app: str,
        text: str,
        *,
        kind: str = "side",
        plan_id: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        clean = " ".join((text or "").strip().split())
        if not clean or _is_off_limits_brand(brand):
            return None
        now_wib = _as_wib(now)
        norm_app = normalize_app(app)
        norm_kind = kind if kind in VALID_QUERY_KINDS else "side"
        rec = {
            "brand": _brand_key(brand),
            "app": norm_app,
            "day": now_wib.strftime("%Y-%m-%d"),
            "text": clean,
            "norm": norm_query_text(clean),
            "kind": norm_kind,
            "plan_id": str(plan_id or "").strip(),
            "ts": now_wib.isoformat(timespec="seconds"),
        }
        store, ok_to_save = self._load_state()
        self._last_load_failed = not ok_to_save
        if not ok_to_save:
            log.warning("query_memory: skipping save to %s because prior load failed", self.path)
            return None
        entries = self._prune(store.get("entries", []), now_wib)
        entries.append(rec)
        store["entries"] = entries[-2000:]
        self._save(store)
        return rec


class SearchPlanBridgeClient:
    """Fail-soft HTTP client for ClipMaker search-plan & discovery APIs with shared JSONL outbox."""

    def __init__(
        self,
        base_url: str = "",
        token: str = "",
        *,
        outbox_path: Path | None = None,
        timeout: float = 4.0,
        down_cooldown_s: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self._token = (token or "").strip()
        self.outbox_path = Path(outbox_path) if outbox_path is not None else None
        self.timeout = float(timeout)
        self.down_cooldown_s = max(0.0, float(down_cooldown_s))
        self._clock = clock
        self._opener = opener or urllib.request.urlopen
        self._down_until = 0.0

    def __repr__(self) -> str:
        tok = "set" if self._token else "missing"
        return f"SearchPlanBridgeClient(base_url={self.base_url!r}, token={tok}, outbox_path={self.outbox_path!r})"

    @staticmethod
    def _is_search_plan_outbox_record(obj: Any) -> bool:
        if not isinstance(obj, dict):
            return False
        ep = str(obj.get("endpoint") or "")
        return ep.startswith("/v1/brands/") and (
            ep.endswith("/search-plan/used") or ep.endswith("/discoveries")
        ) and isinstance(obj.get("body"), dict)

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        if not self.base_url:
            raise OSError("bridge_url is not configured")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                raw = resp.read().decode("utf-8", "replace")
                parsed = json.loads(raw) if raw.strip() else {}
                return status, parsed
        except urllib.error.HTTPError as exc:
            return int(exc.code), None

    def _append_outbox(self, endpoint: str, body: dict[str, Any], ts: str) -> bool:
        if self.outbox_path is None:
            return False
        clean_body = _sanitize_value(body)
        record = {
            "endpoint": endpoint,
            "method": "POST",
            "body": clean_body if isinstance(clean_body, dict) else {},
            "ts": ts,
        }
        try:
            self.outbox_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            with _outbox_lock(self.outbox_path):
                with self.outbox_path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(line)
                self._trim_outbox_if_oversized_locked()
            return True
        except OSError as exc:
            log.warning("search_plan: outbox append failed (%s): %s", self.outbox_path, exc)
            return False

    def _trim_outbox_if_oversized_locked(self) -> None:
        if self.outbox_path is None or not self.outbox_path.is_file():
            return
        try:
            if self.outbox_path.stat().st_size < 4 * 1024 * 1024:
                return
            lines = [
                ln
                for ln in self.outbox_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip()
            ]
            if len(lines) <= MAX_OUTBOX_LINES:
                return
            self._rewrite_outbox(lines[-MAX_OUTBOX_LINES:])
        except (OSError, UnicodeDecodeError):
            pass

    def _trim_outbox_if_oversized(self) -> None:
        if self.outbox_path is None or not self.outbox_path.is_file():
            return
        try:
            with _outbox_lock(self.outbox_path):
                self._trim_outbox_if_oversized_locked()
        except (OSError, UnicodeDecodeError):
            pass

    def _rewrite_outbox(self, lines: list[str]) -> None:
        if self.outbox_path is None:
            return
        if not lines:
            try:
                self.outbox_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        self.outbox_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.outbox_path.with_name(f".{self.outbox_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            os.replace(tmp, self.outbox_path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def _count_search_plan_lines(self, lines: list[str]) -> int:
        mine = 0
        for ln in lines:
            try:
                if self._is_search_plan_outbox_record(json.loads(ln)):
                    mine += 1
            except ValueError:
                pass
        return mine

    def flush_outbox(self, *, max_items: int | None = None) -> tuple[int, int]:
        """Deliver queued search-plan/discovery lines in FIFO order while preserving other outbox lines."""
        if self.outbox_path is None or not self.outbox_path.is_file():
            return 0, 0
        try:
            with _outbox_lock(self.outbox_path):
                if not self.outbox_path.is_file():
                    return 0, 0
                raw_lines = [
                    ln
                    for ln in self.outbox_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    if ln.strip()
                ]
        except (OSError, UnicodeDecodeError):
            return 0, 0
        if not raw_lines or not self.base_url:
            return 0, self._count_search_plan_lines(raw_lines)

        sent = 0
        remaining_mine = 0
        removed_indices: set[int] = set()
        stopped = False
        for idx, raw in enumerate(raw_lines):
            try:
                parsed = json.loads(raw)
            except ValueError:
                continue
            if not self._is_search_plan_outbox_record(parsed):
                continue
            if stopped or (max_items is not None and sent >= max_items):
                remaining_mine += 1
                continue
            endpoint = str(parsed["endpoint"])
            body = dict(parsed["body"])
            try:
                status, _ = self._request("POST", endpoint, body)
                if 200 <= status < 300:
                    sent += 1
                    removed_indices.add(idx)
                elif status in (400, 403, 422):
                    log.warning("search_plan: dropping rejected outbox line (%d) for %s", status, endpoint)
                    removed_indices.add(idx)
                else:
                    # Keep 404/429/5xx queued (404 can occur before search-plan API lands).
                    self._down_until = self._clock() + self.down_cooldown_s
                    remaining_mine += 1
                    stopped = True
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                self._down_until = self._clock() + self.down_cooldown_s
                remaining_mine += 1
                stopped = True

        if not stopped and sent > 0:
            self._down_until = 0.0
        if removed_indices:
            try:
                with _outbox_lock(self.outbox_path):
                    current_lines = (
                        [
                            ln
                            for ln in self.outbox_path.read_text(encoding="utf-8", errors="replace").splitlines()
                            if ln.strip()
                        ]
                        if self.outbox_path.is_file()
                        else []
                    )
                    if current_lines[: len(raw_lines)] == raw_lines:
                        final_lines = [
                            ln for i, ln in enumerate(raw_lines) if i not in removed_indices
                        ] + current_lines[len(raw_lines) :]
                    else:
                        to_drop = Counter(raw_lines[i] for i in removed_indices)
                        final_lines = []
                        for ln in current_lines:
                            if to_drop.get(ln, 0) > 0:
                                to_drop[ln] -= 1
                            else:
                                final_lines.append(ln)
                    self._rewrite_outbox(final_lines)
                    remaining_mine = self._count_search_plan_lines(final_lines)
            except (OSError, UnicodeDecodeError) as exc:
                log.warning("search_plan: outbox rewrite failed (%s): %s", self.outbox_path, exc)
        return sent, remaining_mine

    def fetch_search_plan(self, brand_id: str, app: str, day: str) -> SearchPlan | None:
        """Fetch ``GET /v1/brands/{id}/search-plan?app=<app>&day=YYYY-MM-DD``. Returns None on error."""
        clean_id = (brand_id or "").strip()
        if not clean_id or not self.base_url or _is_off_limits_brand(clean_id):
            return None
        if self._clock() < self._down_until:
            return None
        norm_app = normalize_app(app)
        qs = urllib.parse.urlencode({"app": norm_app, "day": day})
        path = f"/v1/brands/{urllib.parse.quote(clean_id, safe='')}/search-plan?{qs}"
        try:
            status, payload = self._request("GET", path)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            log.debug("search_plan: fetch failed for %s/%s (%s)", clean_id, norm_app, exc)
            self._down_until = self._clock() + self.down_cooldown_s
            return None
        if not (200 <= status < 300) or not isinstance(payload, dict):
            if status >= 500 or status == 404:
                self._down_until = self._clock() + self.down_cooldown_s
            return None
        self._down_until = 0.0
        # Opportunistically flush queued used/discovery payloads while the bridge is up.
        if self.outbox_path is not None and self.outbox_path.is_file():
            self.flush_outbox(max_items=25)

        queries: list[PlanQuery] = []
        seen_non_core: set[str] = set()
        for item in payload.get("queries") or ():
            if not isinstance(item, dict):
                continue
            text = " ".join(str(item.get("text") or "").strip().split())
            if not text:
                continue
            raw_kind = str(item.get("kind") or "side").strip().lower()
            kind = raw_kind if raw_kind in VALID_QUERY_KINDS else "side"
            nt = norm_query_text(text)
            if kind != "core":
                if nt in seen_non_core:
                    continue
                seen_non_core.add(nt)
            raw_id = item.get("id")
            pid = "" if raw_id is None else str(raw_id).strip()
            queries.append(PlanQuery(id=pid, text=text, kind=kind))

        creators: list[PlanCreator] = []
        seen_c: set[str] = set()
        for item in payload.get("creators") or ():
            if not isinstance(item, dict):
                continue
            text = " ".join(str(item.get("text") or "").strip().split())
            if not text:
                continue
            nc = norm_handle(text) or norm_query_text(text)
            if not nc or nc in seen_c:
                continue
            seen_c.add(nc)
            raw_id = item.get("id")
            pid = "" if raw_id is None else str(raw_id).strip()
            creators.append(PlanCreator(id=pid, text=text))

        return SearchPlan(queries=tuple(queries), creators=tuple(creators), source="bridge")

    def _post_or_outbox(self, endpoint: str, body: dict[str, Any], ts: str) -> bool:
        clean_body = _sanitize_value(body)
        payload = clean_body if isinstance(clean_body, dict) else {}
        if not self.base_url or self._clock() < self._down_until:
            self._append_outbox(endpoint, payload, ts)
            return False
        try:
            status, _ = self._request("POST", endpoint, payload)
            if 200 <= status < 300:
                self._down_until = 0.0
                return True
            if status in (400, 403, 422):
                log.warning("search_plan: bridge rejected POST %s with %d", endpoint, status)
                return False
            self._down_until = self._clock() + self.down_cooldown_s
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            self._down_until = self._clock() + self.down_cooldown_s
        self._append_outbox(endpoint, payload, ts)
        return False

    def post_used(
        self,
        brand_id: str,
        app: str,
        plan_id: int | str | None,
        *,
        ts: str,
        text: str = "",
        kind: str = "",
    ) -> bool:
        """POST ``/v1/brands/{id}/search-plan/used`` with ``{app, id, ts}`` (optional ``text``, ``kind`` when ``id`` is null)."""
        clean_id = (brand_id or "").strip()
        coerced_pid = _coerce_plan_id(plan_id)
        clean_text = " ".join((text or "").strip().split())[:120]
        if not clean_id or (coerced_pid is None and not clean_text) or _is_off_limits_brand(clean_id):
            return False
        norm_app = normalize_app(app)
        endpoint = f"/v1/brands/{urllib.parse.quote(clean_id, safe='')}/search-plan/used"
        body: dict[str, Any] = {"app": norm_app, "id": coerced_pid, "ts": ts}
        if coerced_pid is None:
            body["text"] = clean_text
            if kind:
                body["kind"] = str(kind).strip()[:20]
        return self._post_or_outbox(endpoint, body, ts)

    def post_discovery(
        self,
        brand_id: str,
        *,
        app: str,
        kind: str,
        text: str,
        where: str,
        query_id: int | str | None = None,
        ts: str,
    ) -> bool:
        """POST ``/v1/brands/{id}/discoveries`` or queue to outbox when the bridge is down."""
        clean_id = (brand_id or "").strip()
        clean_kind = (kind or "").strip().lower()
        clean_where = (where or "").strip().lower()
        clean_text = clean_discovery_text(clean_kind, text)
        if (
            not clean_id
            or _is_off_limits_brand(clean_id)
            or clean_kind not in VALID_DISCOVERY_KINDS
            or clean_where not in VALID_DISCOVERY_WHERES
            or not clean_text
        ):
            return False
        norm_app = normalize_app(app)
        endpoint = f"/v1/brands/{urllib.parse.quote(clean_id, safe='')}/discoveries"
        payload = {
            "app": norm_app,
            "kind": clean_kind,
            "text": clean_text,
            "where": clean_where,
            "query_id": _coerce_plan_id(query_id),
            "ts": ts,
        }
        return self._post_or_outbox(endpoint, payload, ts)


def load_brand_file_queries(
    brand_id: str,
    brand_name: str = "",
    *,
    brand_files_dir: Path | None = None,
) -> tuple[str, list[str]]:
    """Read optional ``presets/brands/<brand_id>.json`` fallback queries (returns ``(anchor, queries)``)."""
    clean_id = (brand_id or "").strip()
    if (
        not clean_id
        or _is_off_limits_brand(clean_id)
        or _is_off_limits_brand(brand_name)
        or not _BRAND_ID_RE.fullmatch(clean_id.lower())
    ):
        return "", []
    base = brand_files_dir or (REPO_ROOT / "presets" / "brands")
    try:
        base_resolved = base.resolve()
    except OSError:
        return "", []
    direct = base / f"{clean_id}.json"
    candidates = [direct]
    if not direct.is_file() and base.is_dir():
        for p in sorted(base.glob("*.json")):
            if p.name == "schema.json":
                continue
            candidates.append(p)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(base_resolved):
                continue
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        file_bid = str(data.get("brand_id") or "").strip().lower()
        file_name = str(data.get("name") or "").strip().lower()
        aliases = {str(a).strip().lower() for a in (data.get("aliases") or ()) if str(a).strip()}
        if (
            _is_off_limits_brand(file_bid)
            or _is_off_limits_brand(file_name)
            or any(_is_off_limits_brand(a) for a in aliases)
        ):
            continue
        if path != direct:
            want_name = (brand_name or "").strip().lower()
            if file_bid != clean_id.lower() and (not want_name or (want_name != file_name and want_name not in aliases)):
                continue
        niche = data.get("niche") if isinstance(data.get("niche"), dict) else {}
        niche_anchors = niche.get("anchor_queries")
        first_niche_anchor = (
            next((str(a).strip() for a in niche_anchors if isinstance(a, str) and str(a).strip()), "")
            if isinstance(niche_anchors, list)
            else ""
        )
        top_anchors = data.get("anchor_queries")
        first_top_anchor = (
            next((str(a).strip() for a in top_anchors if isinstance(a, str) and str(a).strip()), "")
            if isinstance(top_anchors, list)
            else ""
        )
        anchor = str(
            data.get("anchor_query")
            or first_top_anchor
            or first_niche_anchor
            or niche.get("anchor_query")
            or niche.get("topic")
            or ""
        ).strip()
        raw_queries = data.get("search_queries") or niche.get("search_queries") or []
        queries = [" ".join(str(q).strip().split()) for q in raw_queries if isinstance(q, str) and str(q).strip()]
        if anchor or queries:
            return anchor, queries
    return "", []


def _core_topic_tokens(brand_id: str, brand_name: str, anchor_query: str) -> set[str]:
    tokens: set[str] = set()
    if anchor_query:
        tokens.add(norm_query_text(anchor_query))
    entry = _brand_entry(brand_id) or _brand_entry(brand_name)
    if entry is not None:
        main_name = norm_query_text(str((entry.get("main") or {}).get("name") or ""))
        if main_name:
            tokens.add(main_name)
        for nm in entry.get("names") or ():
            clean = norm_query_text(str(nm))
            if clean and len(clean.split()) <= 2:
                tokens.add(clean)
        for rel in entry.get("related") or ():
            rname = norm_query_text(str(rel.get("name") or ""))
            if rname and len(rname.split()) <= 1:
                tokens.add(rname)
    return {t for t in tokens if t}


def build_fallback_plan(
    *,
    brand_id: str,
    brand_name: str,
    anchor_query: str = "",
    search_queries: list[str] | tuple[str, ...] = (),
    brand_files_dir: Path | None = None,
    allow_brand_file_fallback: bool = True,
) -> SearchPlan:
    """Build a local fallback plan classifying core vs side queries when the bridge is down."""
    anchor = " ".join((anchor_query or "").strip().split())
    raw_list = [" ".join(str(q).strip().split()) for q in (search_queries or ()) if str(q).strip()]
    source = "spec"
    if allow_brand_file_fallback and not anchor and not raw_list:
        bf_anchor, bf_queries = load_brand_file_queries(brand_id, brand_name, brand_files_dir=brand_files_dir)
        anchor = bf_anchor
        raw_list = bf_queries
        if anchor or raw_list:
            source = "brand_file"
    elif allow_brand_file_fallback and not raw_list:
        _, bf_queries = load_brand_file_queries(brand_id, brand_name, brand_files_dir=brand_files_dir)
        if bf_queries:
            raw_list = bf_queries
            source = "brand_file"

    combined: list[str] = []
    seen: set[str] = set()
    for q in ([anchor] if anchor else []) + raw_list:
        nt = norm_query_text(q)
        if nt and nt not in seen:
            seen.add(nt)
            combined.append(q)

    if not combined:
        return SearchPlan(queries=(), creators=(), source=source)

    core_tokens = _core_topic_tokens(brand_id, brand_name, anchor)
    classified: list[PlanQuery] = []
    for idx, q in enumerate(combined):
        nt = norm_query_text(q)
        # First query (anchor if set) is always core; additional single/two-word main topic queries can also be core
        # while leaving at least one query as side when 2+ queries exist.
        is_core = idx == 0 or (nt in core_tokens and len(combined) > 2)
        classified.append(PlanQuery(id="", text=q, kind="core" if is_core else "side"))

    # Guarantee at least one side query if 2+ distinct queries were provided and all matched core_tokens.
    if len(classified) >= 2 and all(q.is_core for q in classified):
        last = classified[-1]
        classified[-1] = PlanQuery(id=last.id, text=last.text, kind="side")

    return SearchPlan(queries=tuple(classified), creators=(), source=source)


class SessionSearchPlan:
    """Per-session search planner: resolves bridge plan or fallback, enforces no-repeat side rule."""

    def __init__(
        self,
        *,
        brand_id: str,
        brand_name: str,
        app: str,
        plan: SearchPlan,
        memory: QueryMemory,
        client: SearchPlanBridgeClient | None = None,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(WIB),
    ) -> None:
        self.brand_id = (brand_id or "").strip()
        self.brand_name = (brand_name or "").strip()
        self.app = normalize_app(app)
        self.plan = plan
        self.memory = memory
        self.client = client
        self.wall_clock = wall_clock
        self._used_in_session: set[str] = set()
        self._recorded_in_memory: set[str] = set()
        self._query_lookup: dict[str, PlanQuery] = {}
        for q in plan.queries:
            if q.norm not in self._query_lookup or q.is_core:
                self._query_lookup[q.norm] = q
        self._creator_lookup: dict[str, PlanCreator] = {}
        for c in plan.creators:
            self._creator_lookup[c.norm] = c
            self._creator_lookup[norm_query_text(c.text)] = c
            compact = re.sub(r"[^a-z0-9]+", "", c.norm)
            if len(compact) >= 4:
                self._creator_lookup.setdefault(compact, c)
        self.active_query_id: str | None = None
        self.active_query_text: str = ""
        self.active_query_kind: str = ""

    @classmethod
    def load(
        cls,
        *,
        brand_id: str,
        brand_name: str,
        app: str,
        anchor_query: str = "",
        search_queries: list[str] | tuple[str, ...] = (),
        memory: QueryMemory | None = None,
        client: SearchPlanBridgeClient | None = None,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(WIB),
        brand_files_dir: Path | None = None,
        allow_brand_file_fallback: bool = True,
    ) -> "SessionSearchPlan":
        mem = memory if memory is not None else QueryMemory(None)
        day = _as_wib(wall_clock()).strftime("%Y-%m-%d")
        plan: SearchPlan | None = None
        if client is not None:
            plan = client.fetch_search_plan(brand_id, app, day)
            if plan is not None and not plan.queries and not plan.creators:
                plan = None
        if plan is None:
            plan = build_fallback_plan(
                brand_id=brand_id,
                brand_name=brand_name,
                anchor_query=anchor_query,
                search_queries=search_queries,
                brand_files_dir=brand_files_dir,
                allow_brand_file_fallback=allow_brand_file_fallback,
            )
        elif not plan.queries:
            fb = build_fallback_plan(
                brand_id=brand_id,
                brand_name=brand_name,
                anchor_query=anchor_query,
                search_queries=search_queries,
                brand_files_dir=brand_files_dir,
                allow_brand_file_fallback=allow_brand_file_fallback,
            )
            plan = SearchPlan(queries=fb.queries, creators=plan.creators, source=plan.source)
        return cls(
            brand_id=brand_id,
            brand_name=brand_name,
            app=app,
            plan=plan,
            memory=mem,
            client=client,
            wall_clock=wall_clock,
        )

    def refresh_fallback_queries(
        self,
        *,
        anchor_query: str = "",
        search_queries: list[str] | tuple[str, ...] = (),
        allow_brand_file_fallback: bool = False,
    ) -> None:
        """Rebuild local fallback queries when spec.search_queries is updated after init."""
        if self.plan.source == "bridge":
            return
        fb = build_fallback_plan(
            brand_id=self.brand_id,
            brand_name=self.brand_name,
            anchor_query=anchor_query,
            search_queries=search_queries,
            allow_brand_file_fallback=allow_brand_file_fallback,
        )
        self.plan = SearchPlan(queries=fb.queries, creators=self.plan.creators, source=fb.source)
        self._query_lookup = {}
        for q in self.plan.queries:
            if q.norm not in self._query_lookup or q.is_core:
                self._query_lookup[q.norm] = q

    def _today(self) -> str:
        return _as_wib(self.wall_clock()).strftime("%Y-%m-%d")

    def ordered_queries(self, *, limit: int | None = None, include_used_in_session: bool = False) -> list[PlanQuery]:
        """Return today's ordered queries: no side query repeated today, >=60% core prefix in BOTH bridge & fallback."""
        day = self._today()
        bref = self.brand_id or self.brand_name
        used_side_texts, used_side_ids = self.memory.used_side_today(bref, self.app, day)
        core_usage = self.memory.core_usage_today(bref, self.app, day)

        def _eligible(q: PlanQuery) -> bool:
            if not include_used_in_session and q.norm in self._used_in_session:
                return False
            if not q.is_core:
                if q.norm in used_side_texts or (q.id and q.id in used_side_ids):
                    return False
            return True

        # Deduplicate distinct cores for LRU rotation while preserving plan order on ties.
        all_cores: list[PlanQuery] = []
        seen_core_norms: set[str] = set()
        for q in self.plan.queries:
            if q.is_core and q.norm not in seen_core_norms:
                seen_core_norms.add(q.norm)
                all_cores.append(q)

        eligible_core_norms = {q.norm for q in all_cores if _eligible(q)}
        sides: list[PlanQuery] = []
        seen_side_norms: set[str] = set()
        for q in self.plan.queries:
            if not q.is_core and _eligible(q) and q.norm not in seen_side_norms:
                seen_side_norms.add(q.norm)
                sides.append(q)

        if not eligible_core_norms and not sides:
            return []

        # Track simulated usage counts so cycling all_cores rotates LRU across all core queries.
        sim_core_state: dict[str, list[Any]] = {}
        for idx, q in enumerate(all_cores):
            uses, last_ts = core_usage.get(q.norm, (0, ""))
            in_sess_penalty = 0 if q.norm in eligible_core_norms else 1
            sim_core_state[q.norm] = [uses, last_ts, in_sess_penalty, idx, 0]

        pick_seq = 0

        def _pick_next_core() -> PlanQuery | None:
            nonlocal pick_seq
            if not all_cores:
                return None
            best = min(
                all_cores,
                key=lambda q: (
                    sim_core_state[q.norm][0],  # least used today (plus simulated picks)
                    sim_core_state[q.norm][1],  # oldest timestamp
                    sim_core_state[q.norm][2],  # unused in current session first
                    sim_core_state[q.norm][4],  # least recently picked in this ordered_queries call
                    sim_core_state[q.norm][3],  # original plan order
                ),
            )
            pick_seq += 1
            sim_core_state[best.norm][0] += 1
            sim_core_state[best.norm][2] = 1
            sim_core_state[best.norm][4] = pick_seq
            return best

        c_count, s_count = self.memory.day_counts(bref, self.app, day)
        for norm_q in self._used_in_session:
            if norm_q in self._recorded_in_memory or norm_q in core_usage or norm_q in used_side_texts:
                continue
            pq_used = self._query_lookup.get(norm_q)
            if pq_used is not None and pq_used.is_core:
                c_count += 1
            elif pq_used is not None:
                s_count += 1
        out: list[PlanQuery] = []
        emitted_eligible_cores: set[str] = set()
        side_idx = 0
        # Enforce >= 60% daily core share on every prefix: 2 * c_count >= 3 * (s_count + 1)
        # before emitting any side query. Cycle all_cores LRU whenever more core share is required.
        max_steps = limit if limit is not None else max(len(self.plan.queries), len(all_cores) + 3 * len(sides) + 4)
        while len(out) < max_steps:
            if limit is None and side_idx >= len(sides) and len(emitted_eligible_cores) >= len(eligible_core_norms):
                break
            allow_side = side_idx < len(sides) and c_count >= 1 and 2 * c_count >= 3 * (s_count + 1)
            if allow_side:
                out.append(sides[side_idx])
                side_idx += 1
                s_count += 1
            elif all_cores:
                picked_core = _pick_next_core()
                if picked_core is None:
                    break
                out.append(picked_core)
                if picked_core.norm in eligible_core_norms:
                    emitted_eligible_cores.add(picked_core.norm)
                c_count += 1
            else:
                break
        return out[:limit] if limit is not None else out

    def next_query(self, *, for_re_search: bool = False, advance: bool = False) -> PlanQuery | None:
        distinct_cores = {q.norm for q in self.plan.queries if q.is_core}
        if (
            for_re_search
            and not self._used_in_session
            and self.plan.source != "bridge"
            and len(self.plan.queries) > 1
            and (not self.plan.queries[0].is_core or len(distinct_cores) > 1)
        ):
            self._used_in_session.add(self.plan.queries[0].norm)
        items = self.ordered_queries(limit=1)
        picked = items[0] if items else None
        if picked is None and for_re_search:
            # Never repeat a side query today; wrap to core queries when all session entries were used.
            cores = [q for q in self.ordered_queries(include_used_in_session=True) if q.is_core]
            picked = cores[0] if cores else None
        if picked is not None and advance:
            self._used_in_session.add(picked.norm)
        return picked

    def plan_query_for(self, query_text: str) -> PlanQuery:
        nt = norm_query_text(query_text)
        if nt in self._query_lookup:
            return self._query_lookup[nt]
        pc = self.plan_creator_for(query_text)
        if pc is not None:
            return PlanQuery(id=pc.id, text=pc.text, kind="creator")
        return PlanQuery(id="", text=query_text.strip(), kind="side")

    def plan_creator_for(self, handle_or_name: str) -> PlanCreator | None:
        nh = norm_handle(handle_or_name)
        if nh and nh in self._creator_lookup:
            return self._creator_lookup[nh]
        nq = norm_query_text(handle_or_name)
        if nq and nq in self._creator_lookup:
            return self._creator_lookup[nq]
        compact = re.sub(r"[^a-z0-9]+", "", nh or nq)
        if len(compact) >= 4:
            return self._creator_lookup.get(compact)
        return None

    def rank_seed_targets(self, targets: list[Any]) -> list[Any]:
        """Prioritize allowlisted SeedTargets present in today's vetted bridge creator list without loosening allowlists."""
        if not self.plan.creators or not targets:
            return targets
        day = self._today()
        bref = self.brand_id or self.brand_name
        used_texts, used_ids = self.memory.used_side_today(bref, self.app, day)
        preferred_order: dict[str, int] = {}
        for idx, creator in enumerate(self.plan.creators):
            if creator.id and creator.id in used_ids:
                continue
            if norm_query_text(creator.text) in used_texts:
                continue
            preferred_order.setdefault(creator.norm, idx)
            preferred_order.setdefault(norm_query_text(creator.text), idx)
        if not preferred_order:
            return targets

        def _rank(target: Any) -> tuple[int, int]:
            candidates = [norm_handle(getattr(target, "handle", "")), norm_query_text(getattr(target, "query", ""))]
            for alt in getattr(target, "alternate_handles", ()) or ():
                candidates.append(norm_handle(alt))
            best = min((preferred_order[c] for c in candidates if c in preferred_order), default=10**6)
            return (0 if best < 10**6 else 1, best)

        return sorted(targets, key=_rank)

    def set_active_source(self, entry_id: int | str | None, *, text: str = "", kind: str = "") -> None:
        """Set the active parent search/creator entry ID used for max-1-hop discovery attribution."""
        clean_id = "" if entry_id is None else str(entry_id).strip()
        self.active_query_id = clean_id or None
        if text:
            self.active_query_text = text.strip()
        if kind:
            self.active_query_kind = kind.strip()

    def clear_active_query(self) -> None:
        """Clear active search/creator source attribution upon leaving search/seed surfaces."""
        self.active_query_id = None
        self.active_query_text = ""
        self.active_query_kind = ""

    def note_query_started(self, query_text: str) -> PlanQuery:
        pq = self.plan_query_for(query_text)
        self._used_in_session.add(pq.norm)
        self.active_query_id = pq.id or None
        self.active_query_text = pq.text
        self.active_query_kind = pq.kind
        return pq

    def mark_query_used(
        self,
        query_text: str,
        *,
        ok: bool = True,
        kind: str | None = None,
        preserve_active_source: bool = False,
    ) -> PlanQuery:
        """Record a completed search in local query memory and notify bridge (or outbox)."""
        pq = self.plan_query_for(query_text)
        if (
            kind
            and kind in VALID_QUERY_KINDS
            and not pq.id
            and pq.norm not in self._query_lookup
        ):
            pq = PlanQuery(id=pq.id, text=pq.text, kind=kind)
        self._used_in_session.add(pq.norm)
        if pq.id:
            self.active_query_id = pq.id
            self.active_query_text = pq.text
            self.active_query_kind = pq.kind
        elif not (preserve_active_source and self.active_query_id is not None):
            self.active_query_id = None
            self.active_query_text = pq.text
            self.active_query_kind = pq.kind
        if not ok:
            return pq
        now_wib = _as_wib(self.wall_clock())
        bref = self.brand_id or self.brand_name
        self.memory.record_used(bref, self.app, pq.text, kind=pq.kind, plan_id=pq.id, now=now_wib)
        self._recorded_in_memory.add(pq.norm)
        if self.client is not None and self.brand_id and (pq.id or pq.text):
            self.client.post_used(
                self.brand_id,
                self.app,
                pq.id or None,
                ts=now_wib.isoformat(timespec="seconds"),
                text=pq.text,
                kind=pq.kind,
            )
        return pq

    def mark_creator_used(self, handle_or_name: str, *, ok: bool = True) -> PlanCreator | None:
        """Mark a vetted plan creator used after opening/watching their profile."""
        pc = self.plan_creator_for(handle_or_name)
        if pc is None or not ok:
            return pc
        if pc.id:
            self.set_active_source(pc.id, text=pc.text, kind="creator")
        now_wib = _as_wib(self.wall_clock())
        bref = self.brand_id or self.brand_name
        self.memory.record_used(bref, self.app, pc.text, kind="creator", plan_id=pc.id, now=now_wib)
        if self.client is not None and pc.id and self.brand_id:
            self.client.post_used(self.brand_id, self.app, pc.id, ts=now_wib.isoformat(timespec="seconds"))
        return pc

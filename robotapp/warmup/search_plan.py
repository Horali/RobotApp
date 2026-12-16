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

import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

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
QUERY_MEMORY_RETENTION_DAYS = 7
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


def _coerce_plan_id(raw: Any) -> int | str | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    return s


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
    return raw in OFF_LIMITS_BRANDS or any(raw == b[:8] for b in OFF_LIMITS_BRANDS)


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

    def _load(self) -> dict[str, Any]:
        if self.path is None:
            return self._mem
        if not self.path.is_file():
            return {"version": 1, "entries": []}
        try:
            parsed = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return {"version": 1, "entries": []}
        if not isinstance(parsed, dict) or not isinstance(parsed.get("entries"), list):
            return {"version": 1, "entries": []}
        return {"version": int(parsed.get("version") or 1), "entries": [dict(e) for e in parsed["entries"] if isinstance(e, dict)]}

    def _save(self, store: dict[str, Any]) -> None:
        if self.path is None:
            self._mem = store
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
        """Return ``(core_count, non_core_count)`` recorded for ``day``."""
        core = side = 0
        for entry in self.entries_for_day(brand, app, day):
            if str(entry.get("kind") or "") == "core":
                core += 1
            else:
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
        store = self._load()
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
            with self.outbox_path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
            self._trim_outbox_if_oversized()
            return True
        except OSError as exc:
            log.warning("search_plan: outbox append failed (%s): %s", self.outbox_path, exc)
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
            self._rewrite_outbox(lines[-MAX_OUTBOX_LINES:])
        except OSError:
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

    def flush_outbox(self, *, max_items: int | None = None) -> tuple[int, int]:
        """Deliver queued search-plan/discovery lines in FIFO order while preserving other outbox lines."""
        if self.outbox_path is None or not self.outbox_path.is_file():
            return 0, 0
        try:
            raw_lines = [ln for ln in self.outbox_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError:
            return 0, 0
        if not raw_lines or not self.base_url:
            mine = 0
            for ln in raw_lines:
                try:
                    if self._is_search_plan_outbox_record(json.loads(ln)):
                        mine += 1
                except ValueError:
                    pass
            return 0, mine

        sent = 0
        remaining_mine = 0
        kept_lines: list[str] = []
        stopped = False
        for idx, raw in enumerate(raw_lines):
            try:
                parsed = json.loads(raw)
            except ValueError:
                kept_lines.append(raw)
                continue
            if not self._is_search_plan_outbox_record(parsed):
                kept_lines.append(raw)
                continue
            if stopped or (max_items is not None and sent >= max_items):
                kept_lines.append(raw)
                remaining_mine += 1
                continue
            endpoint = str(parsed["endpoint"])
            body = dict(parsed["body"])
            try:
                status, _ = self._request("POST", endpoint, body)
                if 200 <= status < 300:
                    sent += 1
                elif status in (400, 422):
                    log.warning("search_plan: dropping rejected outbox line (%d) for %s", status, endpoint)
                else:
                    # Keep 404/429/5xx queued (404 can occur before search-plan API lands).
                    self._down_until = self._clock() + self.down_cooldown_s
                    kept_lines.append(raw)
                    remaining_mine += 1
                    stopped = True
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                self._down_until = self._clock() + self.down_cooldown_s
                kept_lines.append(raw)
                remaining_mine += 1
                stopped = True

        if not stopped and sent > 0:
            self._down_until = 0.0
        if sent > 0 or len(kept_lines) != len(raw_lines):
            try:
                self._rewrite_outbox(kept_lines)
            except OSError as exc:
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
        seen_q: set[str] = set()
        for item in payload.get("queries") or ():
            if not isinstance(item, dict):
                continue
            text = " ".join(str(item.get("text") or "").strip().split())
            if not text:
                continue
            nt = norm_query_text(text)
            if nt in seen_q:
                continue
            seen_q.add(nt)
            raw_kind = str(item.get("kind") or "side").strip().lower()
            kind = raw_kind if raw_kind in VALID_QUERY_KINDS else "side"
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
            if status in (400, 422):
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
        clean_text = " ".join((text or "").strip().split())[:120]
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
    if not clean_id or _is_off_limits_brand(clean_id):
        return "", []
    base = brand_files_dir or (REPO_ROOT / "presets" / "brands")
    candidates = [base / f"{clean_id}.json"]
    if not candidates[0].is_file() and base.is_dir():
        for p in sorted(base.glob("*.json")):
            if p.name == "schema.json":
                continue
            candidates.append(p)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        file_bid = str(data.get("brand_id") or "").strip().lower()
        file_name = str(data.get("name") or "").strip().lower()
        aliases = {str(a).strip().lower() for a in (data.get("aliases") or ()) if str(a).strip()}
        if path != base / f"{clean_id}.json":
            want_name = (brand_name or "").strip().lower()
            if file_bid != clean_id.lower() and (not want_name or (want_name != file_name and want_name not in aliases)):
                continue
        niche = data.get("niche") if isinstance(data.get("niche"), dict) else {}
        anchor = str(data.get("anchor_query") or niche.get("anchor_query") or niche.get("topic") or "").strip()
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
        self._query_lookup: dict[str, PlanQuery] = {q.norm: q for q in plan.queries}
        self._creator_lookup: dict[str, PlanCreator] = {}
        for c in plan.creators:
            self._creator_lookup[c.norm] = c
            self._creator_lookup[norm_query_text(c.text)] = c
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
        self._query_lookup = {q.norm: q for q in self.plan.queries}

    def _today(self) -> str:
        return _as_wib(self.wall_clock()).strftime("%Y-%m-%d")

    def ordered_queries(self, *, limit: int | None = None, include_used_in_session: bool = False) -> list[PlanQuery]:
        """Return today's ordered queries: no side query repeated today, >=60% core share in fallback."""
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

        if self.plan.source == "bridge":
            eligible = [q for q in self.plan.queries if _eligible(q)]
            # Preserve bridge order, rotating cores already used today behind unused cores so consecutive
            # sessions do not hammer the exact same top query when multiple cores exist.
            unused_cores = [q for q in eligible if q.is_core and core_usage.get(q.norm, (0, ""))[0] == 0]
            used_cores = sorted(
                [q for q in eligible if q.is_core and core_usage.get(q.norm, (0, ""))[0] > 0],
                key=lambda q: core_usage.get(q.norm, (0, "")),
            )
            core_iter = iter(unused_cores + used_cores)
            out: list[PlanQuery] = []
            for q in eligible:
                if q.is_core:
                    out.append(next(core_iter))
                else:
                    out.append(q)
            return out[:limit] if limit is not None else out

        # Local fallback: enforce >= 60% daily core share (2 * c >= 3 * (s + 1) before inserting a side query)
        # while rotating core queries LRU and excluding any side query already used today.
        cores = [q for q in self.plan.queries if q.is_core and _eligible(q)]
        sides = [q for q in self.plan.queries if not q.is_core and _eligible(q)]
        cores.sort(key=lambda q: core_usage.get(q.norm, (0, "")))

        c_count, s_count = self.memory.day_counts(bref, self.app, day)
        out = []
        core_idx = 0
        side_idx = 0
        max_len = limit if limit is not None else (len(cores) + len(sides))
        while len(out) < max_len and (core_idx < len(cores) or side_idx < len(sides)):
            allow_side = side_idx < len(sides) and (
                (c_count >= 1 and 2 * c_count >= 3 * (s_count + 1)) or core_idx >= len(cores)
            )
            if allow_side:
                out.append(sides[side_idx])
                side_idx += 1
                s_count += 1
            elif core_idx < len(cores):
                out.append(cores[core_idx])
                core_idx += 1
                c_count += 1
            else:
                break
        return out

    def next_query(self, *, for_re_search: bool = False, advance: bool = False) -> PlanQuery | None:
        if (
            for_re_search
            and not self._used_in_session
            and self.plan.source != "bridge"
            and len(self.plan.queries) > 1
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
        return PlanQuery(id="", text=query_text.strip(), kind="side")

    def plan_creator_for(self, handle_or_name: str) -> PlanCreator | None:
        nh = norm_handle(handle_or_name)
        if nh and nh in self._creator_lookup:
            return self._creator_lookup[nh]
        nq = norm_query_text(handle_or_name)
        return self._creator_lookup.get(nq)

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

    def note_query_started(self, query_text: str) -> PlanQuery:
        pq = self.plan_query_for(query_text)
        self._used_in_session.add(pq.norm)
        self.active_query_id = pq.id or None
        self.active_query_text = pq.text
        self.active_query_kind = pq.kind
        return pq

    def mark_query_used(self, query_text: str, *, ok: bool = True) -> PlanQuery:
        """Record a completed search in local query memory and notify bridge (or outbox)."""
        pq = self.plan_query_for(query_text)
        self._used_in_session.add(pq.norm)
        self.active_query_id = pq.id or None
        self.active_query_text = pq.text
        self.active_query_kind = pq.kind
        if not ok:
            return pq
        now_wib = _as_wib(self.wall_clock())
        bref = self.brand_id or self.brand_name
        self.memory.record_used(bref, self.app, pq.text, kind=pq.kind, plan_id=pq.id, now=now_wib)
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
        now_wib = _as_wib(self.wall_clock())
        bref = self.brand_id or self.brand_name
        self.memory.record_used(bref, self.app, pc.text, kind="creator", plan_id=pc.id, now=now_wib)
        if self.client is not None and pc.id and self.brand_id:
            self.client.post_used(self.brand_id, self.app, pc.id, ts=now_wib.isoformat(timespec="seconds"))
        return pc

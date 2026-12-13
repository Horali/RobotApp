"""Live search budget & spacing guard for vtubers warmup/BUILD MODE runs."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

MAX_LIVE_SEARCHES_PER_DAY = 6
MIN_SEARCH_GAP_S = 1200  # 20 minutes between live searches per app

_APP_ALIASES = {
    "ig": "instagram",
    "instagram": "instagram",
    "tt": "tiktok",
    "tiktok": "tiktok",
    "yt": "youtube",
    "youtube": "youtube",
}


def normalize_app(app: str) -> str:
    """Normalize app aliases (ig/tt/yt) to instagram/tiktok/youtube."""
    key = (app or "").strip().lower()
    if key not in _APP_ALIASES:
        raise ValueError(f"unsupported app: {app!r}")
    return _APP_ALIASES[key]


def default_ledger_path(data_dir: Path) -> Path:
    """Return the default persistent live search ledger path under data/sst-tmp."""
    return Path(data_dir) / "sst-tmp" / "live_search_ledger.json"


def _as_wib(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(WIB)
    if now.tzinfo is None:
        return now.replace(tzinfo=WIB)
    return now.astimezone(WIB)


def _load_entries(ledger_path: Path) -> list[dict[str, Any]]:
    if not ledger_path.exists():
        return []
    try:
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(raw, dict) and isinstance(raw.get("entries"), list):
        return [dict(e) for e in raw["entries"] if isinstance(e, dict)]
    if isinstance(raw, list):
        return [dict(e) for e in raw if isinstance(e, dict)]
    return []


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False)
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


def _parse_ts(val: Any) -> datetime | None:
    if not isinstance(val, str) or not val.strip():
        return None
    try:
        dt = datetime.fromisoformat(val.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=WIB)
    return dt.astimezone(WIB)


def can_live_search(
    app: str,
    *,
    ledger_path: Path,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Return (allowed, reason) enforcing daily cap (6/app/WIB day) and 20-min gap."""
    norm = normalize_app(app)
    now_wib = _as_wib(now)
    today = now_wib.strftime("%Y-%m-%d")
    entries = [e for e in _load_entries(ledger_path) if _APP_ALIASES.get(str(e.get("app", "")).lower()) == norm]

    today_count = 0
    latest_ts: datetime | None = None
    for entry in entries:
        ts = _parse_ts(entry.get("ts"))
        wib_date = str(entry.get("wib_date") or (ts.strftime("%Y-%m-%d") if ts else ""))
        if wib_date == today:
            today_count += 1
        if ts is not None and (latest_ts is None or ts > latest_ts):
            latest_ts = ts

    if today_count >= MAX_LIVE_SEARCHES_PER_DAY:
        return (False, f"daily cap {MAX_LIVE_SEARCHES_PER_DAY}/{MAX_LIVE_SEARCHES_PER_DAY} reached for {norm} on {today}")

    if latest_ts is not None:
        elapsed_s = (now_wib - latest_ts).total_seconds()
        if elapsed_s < MIN_SEARCH_GAP_S:
            wait_s = max(1, int(MIN_SEARCH_GAP_S - elapsed_s + 0.999))
            return (False, f"cooldown: wait {wait_s}s (20m min gap) for {norm}")

    return (True, f"ok ({today_count}/{MAX_LIVE_SEARCHES_PER_DAY} today)")


def record_live_search(
    app: str,
    query: str,
    *,
    mode: str,
    ok: bool,
    ledger_path: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append a completed or attempted live search entry to the persistent ledger."""
    norm = normalize_app(app)
    now_wib = _as_wib(now)
    entries = _load_entries(ledger_path)
    entry = {
        "ts": now_wib.isoformat(),
        "wib_date": now_wib.strftime("%Y-%m-%d"),
        "app": norm,
        "query": str(query),
        "mode": str(mode),
        "ok": bool(ok),
    }
    entries.append(entry)
    _atomic_write_json(ledger_path, {"entries": entries})
    return entry


def summary(ledger_path: Path, now: datetime | None = None) -> dict[str, Any]:
    """Summarize today's WIB search count and cooldown seconds left per app."""
    now_wib = _as_wib(now)
    today = now_wib.strftime("%Y-%m-%d")
    entries = _load_entries(ledger_path)
    out: dict[str, Any] = {}
    for norm in ("instagram", "tiktok", "youtube"):
        app_entries = [e for e in entries if _APP_ALIASES.get(str(e.get("app", "")).lower()) == norm]
        today_count = 0
        latest_ts: datetime | None = None
        for entry in app_entries:
            ts = _parse_ts(entry.get("ts"))
            wib_date = str(entry.get("wib_date") or (ts.strftime("%Y-%m-%d") if ts else ""))
            if wib_date == today:
                today_count += 1
            if ts is not None and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
        cooldown_s = 0
        if latest_ts is not None:
            gap = (now_wib - latest_ts).total_seconds()
            if gap < MIN_SEARCH_GAP_S:
                cooldown_s = max(1, int(MIN_SEARCH_GAP_S - gap + 0.999))
        allowed, reason = can_live_search(norm, ledger_path=ledger_path, now=now_wib)
        out[norm] = {
            "wib_date": today,
            "today_count": today_count,
            "cap": MAX_LIVE_SEARCHES_PER_DAY,
            "cooldown_s": cooldown_s,
            "allowed": allowed,
            "reason": reason,
        }
    return out

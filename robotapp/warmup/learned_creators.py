"""Reviewable auto-learned niche creator store (zero runtime AI cost).

A creator handle is tracked as a candidate only when a clip already matched the
brand's static rules (brand keywords, creators, compound handle patterns, or
multi-member co-occurrence). After ``min_clips`` (default 3) distinct matched
clips, the handle promotes to ``approved`` with a date, count, and source so a
human can review or add handles to ``rejected``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..window import WIB
from .plan import OFF_LIMITS_BRANDS, norm_handle

log = logging.getLogger("robotapp")

DEFAULT_LEARNED_CREATORS_PATH = Path(__file__).resolve().parents[2] / "data" / "learned_creators.json"
_PLATFORM_ALIASES = {
    "ig": "instagram",
    "instagram": "instagram",
    "tt": "tiktok",
    "tiktok": "tiktok",
    "yt": "youtube",
    "youtube": "youtube",
}
_MIN_HANDLE_LEN = 3
_MAX_SAMPLE_CAPTIONS = 5


def _norm_platform(platform: str) -> str:
    return _PLATFORM_ALIASES.get((platform or "").strip().lower(), (platform or "").strip().lower())


_OFF_LIMITS_NAMES = ("gta6", "gta 6", "grand theft auto")


def _is_off_limits_brand(brand_key: str) -> bool:
    key = (brand_key or "").strip().lower()
    if not key:
        return True
    if key in OFF_LIMITS_BRANDS or (len(key) == 8 and any(key == b[:8] for b in OFF_LIMITS_BRANDS)):
        return True
    return any(tok in key for tok in _OFF_LIMITS_NAMES)


def _brand_key(brand: str) -> str:
    raw = (brand or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{32}", raw):
        return raw[:8]
    return raw


def _empty_store() -> dict[str, Any]:
    return {"version": 1, "brands": {}}


def _read_store(path: Path) -> tuple[dict[str, Any], bool]:
    """Read store JSON. Returns ``(store, ok)``; ``ok=False`` means an existing file is unreadable/corrupt."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty_store(), True
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("learned_creators: cannot read %s (%s); refusing to overwrite", path, type(exc).__name__)
        return _empty_store(), False
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        log.warning("learned_creators: corrupt JSON in %s (%s); refusing to overwrite", path, type(exc).__name__)
        return _empty_store(), False
    if not isinstance(parsed, dict) or not isinstance(parsed.get("brands"), dict):
        log.warning("learned_creators: invalid store structure in %s; refusing to overwrite", path)
        return _empty_store(), False
    raw_ver = parsed.get("version")
    if raw_ver is not None:
        if isinstance(raw_ver, bool):
            log.warning("learned_creators: invalid store version in %s; refusing to overwrite", path)
            return _empty_store(), False
        try:
            version = int(raw_ver)
        except (TypeError, ValueError):
            log.warning("learned_creators: invalid store version in %s; refusing to overwrite", path)
            return _empty_store(), False
    else:
        version = 1
    return {"version": version, "brands": parsed["brands"]}, True


def _write_store(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _ensure_brand_bucket(store: dict[str, Any], key: str) -> dict[str, Any]:
    brands = store.setdefault("brands", {})
    bucket = brands.get(key)
    if not isinstance(bucket, dict):
        bucket = {}
        brands[key] = bucket
    for sub in ("approved", "candidates"):
        if not isinstance(bucket.get(sub), dict):
            bucket[sub] = {}
    if not isinstance(bucket.get("rejected"), list):
        bucket["rejected"] = []
    return bucket


def _rejected_set(bucket: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for raw in bucket.get("rejected") or ():
        h = norm_handle(str(raw))
        if h:
            out.add(h)
    return out


def load_learned_handles(
    brand: str,
    *,
    platform: str = "",
    path: Path | None = None,
) -> set[str]:
    """Return normalized approved creator handles for ``brand`` (excluding rejected handles)."""
    key = _brand_key(brand)
    if _is_off_limits_brand(key):
        return set()
    target = path or DEFAULT_LEARNED_CREATORS_PATH
    store, ok = _read_store(target)
    if not ok:
        return set()
    bucket = store.get("brands", {}).get(key)
    if not isinstance(bucket, dict):
        return set()
    rejected = _rejected_set(bucket)
    want_plat = _norm_platform(platform) if platform else ""
    out: set[str] = set()
    approved = bucket.get("approved")
    if not isinstance(approved, dict):
        return set()
    for row_key, meta in approved.items():
        if not isinstance(meta, dict):
            continue
        row_plat = _norm_platform(str(meta.get("platform") or row_key.split(":", 1)[0] or ""))
        if want_plat and row_plat != want_plat:
            continue
        handle = norm_handle(str(meta.get("handle") or row_key.split(":", 1)[-1] or ""))
        if len(handle) >= _MIN_HANDLE_LEN and handle not in rejected:
            out.add(handle)
    return out


def observe_matched_clip(
    brand: str,
    platform: str,
    handle: str,
    clip_id: str,
    *,
    caption: str = "",
    own_handles: set[str] | frozenset[str] = frozenset(),
    source: str = "niche_text_match",
    min_clips: int = 3,
    today: str | None = None,
    path: Path | None = None,
) -> bool:
    """Record one statically matched clip; promote ``handle`` to approved at ``min_clips`` distinct clips."""
    key = _brand_key(brand)
    norm_plat = _norm_platform(platform)
    clean_handle = norm_handle(handle)
    clean_id = (clip_id or "").strip()
    if (
        _is_off_limits_brand(key)
        or not norm_plat
        or len(clean_handle) < _MIN_HANDLE_LEN
        or not clean_id
        or clean_handle in {norm_handle(h) for h in own_handles if norm_handle(h)}
    ):
        return False

    target = path or DEFAULT_LEARNED_CREATORS_PATH
    date_str = today or datetime.now(WIB).strftime("%Y-%m-%d")
    need = max(1, int(min_clips))
    try:
        store, ok = _read_store(target)
        if not ok:
            return False
        bucket = _ensure_brand_bucket(store, key)
        if clean_handle in _rejected_set(bucket):
            return False

        entry_key = f"{norm_plat}:{clean_handle}"
        cand = bucket["candidates"].get(entry_key)
        if not isinstance(cand, dict):
            cand = {
                "handle": clean_handle,
                "platform": norm_plat,
                "clip_ids": [],
                "sample_captions": [],
                "first_seen": date_str,
                "last_seen": date_str,
                "source": source,
            }
        clip_ids = [str(x) for x in (cand.get("clip_ids") or []) if str(x)]
        if clean_id not in clip_ids:
            clip_ids.append(clean_id)
        cand["clip_ids"] = clip_ids
        cand["last_seen"] = date_str
        cand["source"] = source

        clean_cap = " ".join((caption or "").split())[:100]
        samples = [str(s) for s in (cand.get("sample_captions") or []) if str(s)]
        if clean_cap and clean_cap not in samples:
            samples.append(clean_cap)
        cand["sample_captions"] = samples[-_MAX_SAMPLE_CAPTIONS:]
        bucket["candidates"][entry_key] = cand

        promoted_now = False
        if len(clip_ids) >= need:
            existing = bucket["approved"].get(entry_key)
            if not isinstance(existing, dict):
                promoted_now = True
                bucket["approved"][entry_key] = {
                    "handle": clean_handle,
                    "platform": norm_plat,
                    "matched_count": len(clip_ids),
                    "promoted_at": date_str,
                    "last_seen": date_str,
                    "source": f"auto:{need}_matched_clips",
                    "review_status": "auto",
                    "sample_captions": cand["sample_captions"],
                }
            else:
                existing["matched_count"] = max(int(existing.get("matched_count") or 0), len(clip_ids))
                existing["last_seen"] = date_str
                existing["sample_captions"] = cand["sample_captions"]

        _write_store(target, store)
        return promoted_now
    except OSError:
        return False

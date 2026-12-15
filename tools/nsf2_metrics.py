"""Session-level metrics for Niche Seed Feed 2 (NSF2) offline and live scoring."""

from __future__ import annotations

from fractions import Fraction
import math
from typing import Any

_REQUIRED_BOOL_FLAGS = ("verified_playback", "full_watch", "eligible")


def _require_bool(ev: dict[str, Any], key: str, idx: int) -> bool:
    if key not in ev:
        raise ValueError(f"event[{idx}] missing required flag {key!r}")
    val = ev[key]
    if not isinstance(val, bool):
        raise ValueError(f"event[{idx}] flag {key!r} must be bool, got {type(val).__name__}")
    return val


def _require_is_niche(ev: dict[str, Any], idx: int) -> bool | None:
    if "is_niche" not in ev:
        raise ValueError(f"event[{idx}] missing required flag 'is_niche'")
    val = ev["is_niche"]
    if val is not None and not isinstance(val, bool):
        raise ValueError(f"event[{idx}] flag 'is_niche' must be bool or None, got {type(val).__name__}")
    return val


def _require_seconds(ev: dict[str, Any], idx: int) -> float:
    if "seconds" not in ev:
        raise ValueError(f"event[{idx}] missing required 'seconds'")
    val = ev["seconds"]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"event[{idx}] 'seconds' must be numeric, got {type(val).__name__}")
    fval = float(val)
    if not math.isfinite(fval) or fval < 0.0:
        raise ValueError(f"event[{idx}] 'seconds' must be finite and >= 0, got {val!r}")
    return fval


def _require_phase(ev: dict[str, Any], idx: int) -> str:
    if "phase" not in ev:
        raise ValueError(f"event[{idx}] missing required 'phase'")
    val = ev["phase"]
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"event[{idx}] 'phase' must be a non-empty str")
    return val.strip()


def _parse_video_id(ev: dict[str, Any], idx: int) -> str:
    val = ev.get("video_id")
    if val is None:
        return ""
    if not isinstance(val, str):
        raise ValueError(f"event[{idx}] 'video_id' must be str or None, got {type(val).__name__}")
    return val.strip()


def score(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Score one app session's chronological search and watch events.

    Fail-closed: rejects malformed flags, durations, or event shapes with ValueError.
    """
    if not isinstance(events, list):
        raise ValueError(f"events must be a list of dicts, got {type(events).__name__}")

    per_search_buckets: list[dict[str, Any]] = []
    parsed_watches: list[dict[str, Any]] = []
    ratio_seen_ids: set[str] = set()
    pre_search_seen_ids: set[str] = set()
    dwell_by_id: dict[str, dict[str, Any]] = {}
    unidentified_watch_s = 0.0
    duplicate_watches_ignored = 0
    missing_id_watches_ignored = 0
    ineligible_or_unverified_watches = 0

    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            raise ValueError(f"event[{idx}] must be a dict, got {type(ev).__name__}")
        kind = ev.get("kind")
        if kind == "search":
            phase = ev.get("phase")
            if phase is not None and (not isinstance(phase, str) or not phase.strip()):
                raise ValueError(f"event[{idx}] search 'phase' must be a non-empty str when provided")
            per_search_buckets.append({
                "search_index": len(per_search_buckets) + 1,
                "niche_watches": 0,
                "video_ids": [],
                "phase": phase.strip() if isinstance(phase, str) else None,
            })
            continue

        if kind != "watch":
            raise ValueError(f"event[{idx}] invalid kind {kind!r}; expected 'search' or 'watch'")

        verified_playback = _require_bool(ev, "verified_playback", idx)
        full_watch = _require_bool(ev, "full_watch", idx)
        eligible = _require_bool(ev, "eligible", idx)
        is_niche = _require_is_niche(ev, idx)
        seconds = _require_seconds(ev, idx)
        _require_phase(ev, idx)
        video_id = _parse_video_id(ev, idx)

        if not verified_playback or not eligible or seconds == 0.0:
            ineligible_or_unverified_watches += 1
            continue

        if not video_id:
            missing_id_watches_ignored += 1
            # Fail closed on niche credit when ID is missing, but keep verified eligible dwell in denominator.
            unidentified_watch_s += seconds
            continue

        parsed_watches.append({
            "video_id": video_id,
            "full_watch": full_watch,
            "is_niche": is_niche,
            "seconds": seconds,
            "bucket_index": len(per_search_buckets) - 1 if per_search_buckets else None,
        })

        existing = dwell_by_id.get(video_id)
        if existing is None:
            dwell_by_id[video_id] = {
                "seconds": seconds,
                "is_niche": is_niche,
                "niche_true": is_niche is True,
                "niche_nontrue": is_niche is not True,
            }
        else:
            existing["seconds"] = max(existing["seconds"], seconds)
            if is_niche is True:
                existing["niche_true"] = True
            else:
                existing["niche_nontrue"] = True
                existing["is_niche"] = is_niche

    for watch in parsed_watches:
        video_id = watch["video_id"]
        entry = dwell_by_id[video_id]
        # Conflicting true and false/unknown labels for the same ID get no niche credit anywhere.
        if not entry["niche_true"] or entry["niche_nontrue"] or not watch["full_watch"]:
            continue
        if watch["bucket_index"] is None:
            pre_search_seen_ids.add(video_id)
            continue
        if video_id in pre_search_seen_ids or video_id in ratio_seen_ids:
            duplicate_watches_ignored += 1
            continue
        ratio_seen_ids.add(video_id)
        bucket = per_search_buckets[watch["bucket_index"]]
        bucket["niche_watches"] += 1
        bucket["video_ids"].append(video_id)

    searches = len(per_search_buckets)
    niche_watches = len(ratio_seen_ids)
    niche_watches_per_search = round(niche_watches / searches, 4) if searches > 0 else 0.0

    niche_watch_s = sum(entry["seconds"] for entry in dwell_by_id.values() if entry["is_niche"] is True)
    all_watch_s = sum(entry["seconds"] for entry in dwell_by_id.values()) + unidentified_watch_s
    niche_watch_share = round(niche_watch_s / all_watch_s, 4) if all_watch_s > 0.0 else 0.0
    niche_watch_share_ge_90 = (
        all_watch_s > 0.0
        and Fraction(niche_watch_s) * 10 >= Fraction(all_watch_s) * 9
    )

    return {
        "searches": searches,
        "niche_watches": niche_watches,
        "niche_watches_per_search": niche_watches_per_search,
        "niche_watch_share": niche_watch_share,
        "niche_watch_share_ge_90": niche_watch_share_ge_90,
        "niche_watch_s": round(niche_watch_s, 3),
        "all_watch_s": round(all_watch_s, 3),
        "per_search_buckets": per_search_buckets,
        "pre_search_niche_watches": len(pre_search_seen_ids),
        "duplicate_watches_ignored": duplicate_watches_ignored,
        "missing_id_watches_ignored": missing_id_watches_ignored,
        "ineligible_or_unverified_watches": ineligible_or_unverified_watches,
    }

"""Shared S3 seed-and-steer primitives: strict handle matching, seed rotation, query hygiene, and search budget."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TypeVar

from ..config import Settings
from ..ui import Element
from .creators import seed_creators
from .search_budget import WIB, can_live_search, default_ledger_path, normalize_app, record_live_search

_T = TypeVar("_T")

MAX_SEED_PHASE_S = 330.0  # 5.5 min hard cap so seed phase stays <= 6.0 min
SEED_VIDEOS_TARGET = (3, 5)

_PHRASE_TAILS_RE = re.compile(
    r"(?:\s+(?:funny\s+moments|best\s+moments|moments|clips|highlights|expedia\s+stream|travel|stream|videos|karaoke|compilation|gameplay|debut))+$",
    re.IGNORECASE,
)


def strip_bidi(text: str) -> str:
    """Remove Unicode format/bidi control chars (e.g. LRM/LRI/PDI) from handles."""
    return "".join(ch for ch in (text or "") if unicodedata.category(ch) != "Cf").strip()


def norm_handle_strict(text: str) -> str:
    """Normalize a creator handle to bare lowercase ASCII-ish handle without @ or bidi marks."""
    return strip_bidi(text).lstrip("@").strip().lower()


def handles_equal(actual: str, expected: str) -> bool:
    """Strict non-empty equality after stripping @ and Unicode Cf bidi chars."""
    a = norm_handle_strict(actual)
    b = norm_handle_strict(expected)
    return bool(a and b and a == b)


@dataclass(frozen=True)
class SeedTarget:
    """A concrete creator search + profile verification target."""

    query: str
    handle: str
    role: str = "related"
    verified_live: bool = False


def creator_query_from_text(raw: str) -> str:
    """Strip generic multi-word phrase tails so creator-name search succeeds on IG/TT/YT."""
    cleaned = " ".join(strip_bidi(raw).lstrip("@").split())
    if not cleaned:
        return ""
    stripped = _PHRASE_TAILS_RE.sub("", cleaned).strip()
    return stripped or cleaned


def _today_ledger_queries(app: str, ledger_path: Path | None) -> set[str]:
    if ledger_path is None or not ledger_path.exists():
        return set()
    try:
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
        entries = raw.get("entries", []) if isinstance(raw, dict) else raw
    except (OSError, json.JSONDecodeError):
        return set()
    if not isinstance(entries, list):
        return set()
    norm_a = normalize_app(app)
    today = datetime.now(WIB).strftime("%Y-%m-%d")
    seen: set[str] = set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        if str(e.get("wib_date") or "") != today:
            continue
        try:
            e_app = normalize_app(str(e.get("app") or ""))
        except ValueError:
            continue
        if e_app == norm_a and e.get("query"):
            seen.add(norm_handle_strict(str(e["query"])))
    return seen


def pick_seed_targets(
    brand: str,
    app: str,
    *,
    spec_queries: list[str] | tuple[str, ...] = (),
    used_handles: set[str] | None = None,
    ledger_path: Path | None = None,
) -> list[SeedTarget]:
    """Return rotated SeedTargets for `brand` and `app`, skipping already-searched handles/queries."""
    norm_a = normalize_app(app)
    blocked = {norm_handle_strict(h) for h in (used_handles or set()) if norm_handle_strict(h)}
    blocked_ledger = _today_ledger_queries(norm_a, ledger_path)

    out: list[SeedTarget] = []
    seen_keys: set[tuple[str, str]] = set()

    for entry in seed_creators(brand, platform=norm_a):
        handle = norm_handle_strict(str(entry.get("handle") or ""))
        raw_name = str(entry.get("name") or "").strip()
        query = creator_query_from_text(raw_name) or handle
        if not query:
            continue
        if handle and handle in blocked:
            continue
        if handle and handle in blocked_ledger:
            continue
        if norm_handle_strict(query) in blocked_ledger and not handle:
            continue
        if not handle and raw_name.lower() in ("vtubers", "vtubers clips") and out:
            # Prefer real named/handled creators over generic agency-less keyword when handled seeds exist
            continue
        key = (norm_handle_strict(query), handle)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(
            SeedTarget(
                query=query,
                handle=handle,
                role=str(entry.get("role") or "related"),
                verified_live=bool(entry.get("verified_live", False)),
            )
        )

    # Filter out vague "vtubers" fallback if concrete creator targets already exist
    concrete = [t for t in out if t.handle]
    if concrete:
        out = concrete

    for raw_q in spec_queries:
        sanitized = creator_query_from_text(raw_q)
        if not sanitized:
            continue
        low = norm_handle_strict(sanitized)
        if low in ("vtuber", "vtubers") and concrete:
            continue
        if low in blocked or low in blocked_ledger:
            continue
        key = (low, "")
        if key not in seen_keys:
            seen_keys.add(key)
            out.append(SeedTarget(query=sanitized, handle="", role="spec", verified_live=False))
    return out


def _is_fake_phone(phone: object) -> bool:
    return getattr(phone, "serial", "") == "fake:5555"


def live_search_allowed(
    phone: object,
    app: str,
    *,
    ledger_path: Path | None = None,
) -> tuple[bool, str]:
    """Enforce max 6 live searches/app/WIB day and 20-min spacing for real phones; always allow offline/fake."""
    if _is_fake_phone(phone):
        return (True, "offline")
    resolved = ledger_path or default_ledger_path(Settings.load().data_dir)
    return can_live_search(app, ledger_path=resolved)


def note_live_search(
    phone: object,
    app: str,
    query: str,
    *,
    ok: bool,
    mode: str = "live_warmup",
    ledger_path: Path | None = None,
) -> None:
    """Record a completed real-phone search into persistent ledger (no-op for fake/offline phones)."""
    if _is_fake_phone(phone):
        return
    resolved = ledger_path or default_ledger_path(Settings.load().data_dir)
    record_live_search(app, query, mode=mode, ok=ok, ledger_path=resolved)


def deeplink_profile_url(app: str, handle: str) -> str:
    """Return canonical profile URL for fallback deep-linking when search fails repeatedly."""
    clean = norm_handle_strict(handle)
    norm_a = normalize_app(app)
    if norm_a == "tiktok":
        return f"https://www.tiktok.com/@{clean}"
    if norm_a == "youtube":
        return f"https://www.youtube.com/@{clean}"
    return f"https://www.instagram.com/{clean}/"


def open_profile_deeplink(
    phone: object,
    app: str,
    handle: str,
    user: int,
    *,
    allow_deeplink_fallback: bool = False,
) -> bool:
    """Explicit opt-in fallback ONLY (not a search signal); defaults False."""
    if not allow_deeplink_fallback or not norm_handle_strict(handle):
        return False
    url = deeplink_profile_url(app, handle)
    pkg_map = {
        "tiktok": "com.zhiliaoapp.musically",
        "youtube": "com.google.android.youtube",
        "instagram": "com.instagram.android",
    }
    pkg = pkg_map[normalize_app(app)]
    shell = getattr(phone, "shell", None)
    if not callable(shell):
        return False
    shell(f"am start --user {int(user)} -a android.intent.action.VIEW -d '{url}' {pkg}", timeout=15)
    return True


def find_with_ocr_fallback(
    screen: Any,
    finder: Callable[[list[Element]], _T | None],
    *,
    filter_fn: Callable[[list[Element]], list[Element]] | None = None,
) -> tuple[_T | None, list[Element], bool]:
    """Run `finder` on normal accessibility elements first, falling back to `force_ocr=True` on miss."""
    raw = screen.elements()
    els = filter_fn(raw) if filter_fn else list(raw)
    hit = finder(els)
    if hit is not None:
        return hit, els, False
    try:
        raw_ocr = screen.elements(force_ocr=True)
    except TypeError:
        return None, els, False
    ocr_els = filter_fn(raw_ocr) if filter_fn else list(raw_ocr)
    ocr_hit = finder(ocr_els)
    return ocr_hit, ocr_els, ocr_hit is not None


def find_profile_follow_button(els: list[Element], *, platform: str) -> tuple[Element | None, bool]:
    """Return `(button_el, already_followed)` for Follow/Subscribe on a verified creator profile."""
    if platform == "youtube":
        if any(e.enabled and e.says("Subscribed") for e in els):
            return None, True
        btn = next(
            (
                e
                for e in els
                if e.enabled and (e.says("Subscribe") or (e.desc or "").strip().lower().startswith("subscribe to "))
            ),
            None,
        )
        return btn, False

    if platform == "instagram":
        if any(e.enabled and (e.says("Following") or e.says("Requested")) for e in els):
            return None, True
        btn = next(
            (
                e
                for e in els
                if e.enabled
                and (e.resource_id.endswith(":id/profile_header_follow_button") or e.says("Follow") or e.says("Follow back"))
            ),
            None,
        )
        return btn, False

    # TikTok: ignore `:id/tf5` stat counter labels ("0 Following | Followers | Likes")
    non_stats = [e for e in els if not e.resource_id.endswith(":id/tf5")]
    if any(e.enabled and (e.says("Following") or e.says("Friends") or e.says("Requested")) for e in non_stats):
        return None, True
    btn = next(
        (
            e
            for e in non_stats
            if e.enabled
            and (e.resource_id.endswith(":id/fvz") or e.says("Follow") or e.says("Follow back"))
        ),
        None,
    )
    return btn, False



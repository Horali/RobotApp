"""Shared S3 seed-and-steer primitives: strict handle matching, seed rotation, query hygiene, and search budget."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from ..config import Settings
from ..ui import Element
from .creators import seed_creators
from .plan import is_own_account
from .search_budget import can_live_search, default_ledger_path, record_live_search

if TYPE_CHECKING:
    from .base import WarmupSessionDriver

_T = TypeVar("_T")

MAX_SEED_PHASE_S = 330.0  # 5.5 min hard cap so seed phase stays <= 6.0 min
# YouTube seed phase also watches 2 long-form videos at 3-5.5 min each (YT-WATCH-1, Recipe:370) plus 3 Shorts.
MAX_YT_SEED_PHASE_S = 900.0  # 15 min hard cap for the YouTube seed phase

_PHRASE_TAILS_RE = re.compile(
    r"(?:\s+(?:funny\s+moments|best\s+moments|moments|clips|highlights|expedia\s+stream|travel|stream|videos|karaoke|compilation|gameplay|debut))+$",
    re.IGNORECASE,
)


# U+FFFC is an inline image in the text (TikTok's verified badge after a handle, seen live 2026-12-14 as
# "@hololive_official\ufffc"): it is not a bidi mark, but it is never part of a handle either.
_NOT_HANDLE_CHARS = frozenset("\ufffc")


def strip_bidi(text: str) -> str:
    """Remove Unicode format/bidi control chars (e.g. LRM/LRI/PDI) and inline-image marks from handles."""
    return "".join(
        ch for ch in (text or "") if unicodedata.category(ch) != "Cf" and ch not in _NOT_HANDLE_CHARS
    ).strip()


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
    verified_title: str = ""
    alternate_handles: tuple[str, ...] = ()


def creator_query_from_text(raw: str) -> str:
    """Strip generic multi-word phrase tails so creator-name search succeeds on IG/TT/YT."""
    cleaned = " ".join(strip_bidi(raw).lstrip("@").split())
    if not cleaned:
        return ""
    stripped = _PHRASE_TAILS_RE.sub("", cleaned).strip()
    return stripped or cleaned


def pick_seed_targets(
    brand: str, app: str, *, used_handles: set[str] | None = None,
) -> list[SeedTarget]:
    """Choose configured creator names with handles that can be checked on the profile."""
    seen = {norm_handle_strict(handle) for handle in used_handles or ()}
    targets = []
    for entry in seed_creators(brand, platform=app):
        handles = []
        for raw in (entry.get("handle"), *entry.get("alternate_handles", ())):
            handle = norm_handle_strict(str(raw or ""))
            if not handle or handle in seen:
                continue
            seen.add(handle)
            handles.append(handle)
        if not handles:
            continue
        primary, *alternates = handles
        targets.append(SeedTarget(
            query=str(entry.get("name") or primary), handle=primary,
            verified_title=str(entry.get("verified_title") or ""), alternate_handles=tuple(alternates),
        ))
    return targets


def run_seed_phase(
    driver: WarmupSessionDriver,
    seed_video: Callable[..., bool | str],
    attempted_handles: set[str],
    *,
    max_phase_s: float = MAX_SEED_PHASE_S,
) -> bool:
    """Try a verified creator within the remaining watch and seed budgets."""
    spec = driver.spec
    start = driver.clock()
    remaining_watch = float(spec.targets.get("watch_time_s") or 0) - driver.watch_s
    deadline = start + min(max_phase_s, max(0.0, remaining_watch))
    own_handles = spec.own_handles | {spec.account_handle}
    excluded = attempted_handles | {norm_handle_strict(handle) for handle in own_handles}
    targets = pick_seed_targets(driver.brand_ref(), spec.platform, used_handles=excluded)
    for target in targets:
        if driver.clock() >= deadline:
            break
        if not target.handle or is_own_account(target.handle, spec.own_handles | {spec.account_handle}):
            continue
        allowed, _ = live_search_allowed(driver.phone, spec.platform, ledger_path=driver.search_ledger_path, now=driver.wall_clock())
        if not allowed:
            break
        result = seed_video(target, seed_deadline_t=deadline)
        chosen = result if isinstance(result, str) else target.handle
        attempted_handles.add(chosen)
        if result:
            driver.emit({
                "t": "seed_phase_done", "app": spec.platform, "ok": True,
                "seeded_handles": [chosen], "seed_phase_s": round(driver.clock() - start, 2),
            })
            return True
    driver.emit({
        "t": "seed_phase_done", "app": spec.platform, "ok": False,
        "seeded_handles": [], "seed_phase_s": round(driver.clock() - start, 2),
    })
    return False


def _is_fake_phone(phone: object) -> bool:
    return getattr(phone, "serial", "") == "fake:5555"


def live_search_allowed(
    phone: object,
    app: str,
    *,
    ledger_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Enforce max 6 live searches/app/WIB day and 20-min spacing for real phones; always allow offline/fake."""
    if _is_fake_phone(phone) and ledger_path is None:
        return (True, "offline")
    resolved = ledger_path or default_ledger_path(Settings().data_dir)
    try:
        return can_live_search(app, ledger_path=resolved, now=now)
    except (OSError, ValueError):
        return False, "search ledger unavailable"


def reserve_live_search(
    phone: object, app: str, query: str, *, ledger_path: Path | None = None, now: datetime | None = None,
) -> tuple[bool, str]:
    """Reserve an attempt before UI input. The CLI holds PhoneLock for the session."""
    allowed, reason = live_search_allowed(phone, app, ledger_path=ledger_path, now=now)
    if not allowed or (_is_fake_phone(phone) and ledger_path is None):
        return allowed, reason
    resolved = ledger_path or default_ledger_path(Settings().data_dir)
    try:
        record_live_search(app, query, mode="attempt", ok=False, ledger_path=resolved, now=now)
    except (OSError, ValueError):
        return False, "search ledger unavailable"
    return True, reason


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

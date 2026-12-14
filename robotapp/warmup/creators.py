"""Per-brand creator lists for niche detection and seed-and-steer search (warmup fix S2, 2026-12-13).

Built by hand (read only) from ClipMaker ``presets/streamers/*.json`` (login + display name) and the
``warmup.db`` ``personas`` table (niche keywords + search queries), because the live brands' personas
(jordan, kai, hoops_debate_guy, marcus_2) are in the database, not in ``presets/warmup/personas.json``.
RobotApp never reads ClipMaker files at run time.

Public API for S3 (search, seed and steer):
- ``is_niche(text, brand, extra_keywords=None) -> bool``
- ``niche_terms(brand, extra_keywords=None) -> set[str]``
- ``seed_creators(brand) -> list[dict]``: ``{"name", "handle", "role"}``; role = main | fan_page | related.
  Search the ``name``; ``handle`` may be empty when no handle was verified.

``fan_pages`` are empty on purpose: we have no verified clip/fan page handles, and an invented handle could
send the robot to a stranger's or a fake account. S3 fills them after a traced live search. Until then a
creator handle that contains the main handle (for example ``ishowspeedclips``) counts as a fan page.
"""

from __future__ import annotations

import re
from typing import Any

from .plan import GAMING_WORDS, OFF_LIMITS_BRANDS, niche_match, norm_handle

# brand_key (first 8 hex of the brand id) -> creator list.
BRANDS: dict[str, dict[str, Any]] = {
    "a271b3cb": {
        "names": ("speed expedia clips", "ishowspeed", "speed"),
        "main": {"name": "IShowSpeed", "handle": "ishowspeed"},
        "fan_pages": [],
        "related": [
            {"name": "Kai Cenat", "handle": "kaicenat"},
            {"name": "Adin Ross", "handle": "adinross"},
        ],
        "keywords": ("ishowspeed", "ishow speed", "speed", "expedia", "speed stream"),
        "gaming": True,
    },
    "42637bcb": {
        "names": ("timmy clips", "skiimasktimmy", "timmy"),
        "main": {"name": "SkiiMaskTimmy", "handle": "skiimasktimmy"},
        "fan_pages": [],
        "related": [{"name": "Jynxzi", "handle": "jynxzi"}],
        "keywords": ("skiimasktimmy", "skiimask timmy", "timmy", "extraction shooter", "pistol only"),
        "gaming": True,
    },
    "f3a1aa5a": {
        "names": ("g2gchannel clips", "g2gchannel", "g2g"),
        "main": {"name": "G2G Channel", "handle": "theg2gchannel"},
        "fan_pages": [],
        "related": [{"name": "Grind to Glory", "handle": ""}],
        "keywords": (
            "g2g", "g2g channel", "theg2gchannel", "grind to glory", "nba", "nfl", "college football", "boxing",
            "sports debate", "watch party", "hot takes",
        ),
        "gaming": False,
    },
    "a3fbbea9": {
        "names": ("vtubers clips", "vtubers"),
        "main": {"name": "vtubers", "handle": ""},
        "fan_pages": [],
        "related": [
            {"name": "hololive", "handle": ""},
            {"name": "NIJISANJI", "handle": ""},
        ],
        "keywords": ("vtuber", "vtubers", "hololive", "holo", "nijisanji", "vtuber debut", "vtuber clips"),
        "gaming": False,
        "platform_seeds": {
            "tiktok": [
                {"name": "hololive", "handle": "suisei_hosimati_hololive", "role": "related"},
                {"name": "hololive", "handle": "hololive_official", "role": "related"},
            ],
            "youtube": [
                {
                    "name": "hololive", "handle": "hololive", "role": "related",
                    "verified_title": "hololive ホロライブ - VTuber Group",
                    "alternate_handles": ("hololiveEnglish",),
                },
            ],
            "instagram": [
                {
                    "name": "hololive", "handle": "hololive_official", "role": "related",
                    "alternate_handles": (
                        "kureijiollie", "robocosan_hololive", "momosuzunene_hololive",
                    ),
                },
            ],
        },
    },
}

_FAN_TOKEN_MIN = 6


def _brand_entry(brand: str) -> dict[str, Any] | None:
    """Find a brand by full id, 8-hex key, or a known name (case-insensitive). Off-limits brands -> None."""
    raw = (brand or "").strip().lower()
    if not raw:
        return None
    if raw in OFF_LIMITS_BRANDS or any(raw == b[:8] for b in OFF_LIMITS_BRANDS):
        return None
    if raw in BRANDS:
        return BRANDS[raw]
    if re.fullmatch(r"[0-9a-f]{32}", raw) and raw[:8] in BRANDS:
        return BRANDS[raw[:8]]
    for entry in BRANDS.values():
        if raw in entry["names"]:
            return entry
    return None


def known_brand(brand: str) -> bool:
    return _brand_entry(brand) is not None


def niche_terms(brand: str, extra_keywords: set[str] | list[str] | None = None) -> set[str]:
    """Words and phrases that mark a clip as niche for ``brand``.

    Known brand: its creators + keywords + ``extra_keywords``, minus the generic gaming words unless the
    brand is a gaming brand (a Fortnite clip is not niche for G2G sports or vtubers: TT-NICHE-1).
    Unknown brand (a new batch brand not yet listed): ``extra_keywords`` as they are.
    """
    extra = {" ".join(str(k).lower().split()) for k in (extra_keywords or []) if str(k).strip()}
    entry = _brand_entry(brand)
    if entry is None:
        return extra
    terms = set(entry["keywords"])
    for c in [entry["main"], *entry["fan_pages"], *entry["related"]]:
        if c.get("name"):
            terms.add(" ".join(c["name"].lower().split()))
        if c.get("handle"):
            terms.add(norm_handle(c["handle"]))
    if entry["gaming"]:
        terms |= extra
    else:
        terms |= extra - set(GAMING_WORDS)
    return {t for t in terms if t}


def _fan_page_hit(text: str, entry: dict[str, Any]) -> bool:
    handles = [norm_handle(c.get("handle") or "") for c in [entry["main"], *entry["fan_pages"]]]
    tokens = [h for h in handles if len(h) >= _FAN_TOKEN_MIN]
    if not tokens:
        return False
    words = re.findall(r"[a-z0-9_.]+", (text or "").lower())
    return any(tok in w.replace("_", "").replace(".", "") for w in words for tok in tokens)


def is_niche(text: str, brand: str, extra_keywords: set[str] | list[str] | None = None) -> bool:
    """True when a clip's caption + creator ``text`` belongs to ``brand``'s niche (empty text -> False)."""
    if not (text or "").strip():
        return False
    entry = _brand_entry(brand)
    if entry is not None and _fan_page_hit(text, entry):
        return True
    terms = niche_terms(brand, extra_keywords)
    return bool(terms) and bool(niche_match(text, terms))


_PLATFORM_ALIASES = {"ig": "instagram", "instagram": "instagram", "tt": "tiktok", "tiktok": "tiktok", "yt": "youtube", "youtube": "youtube"}


def seed_creators(brand: str, *, platform: str = "") -> list[dict[str, Any]]:
    """Seed creators for seed-and-steer search: optional platform seeds, then main, fan pages, and related."""
    entry = _brand_entry(brand)
    if entry is None:
        return []
    out: list[dict[str, Any]] = []
    norm_plat = _PLATFORM_ALIASES.get((platform or "").strip().lower(), "")
    if norm_plat:
        plat_map = entry.get("platform_seeds") or {}
        for c in plat_map.get(norm_plat, ()):
            out.append(
                {
                    "name": str(c.get("name") or ""),
                    "handle": norm_handle(str(c.get("handle") or "")),
                    "role": str(c.get("role") or "related"),
                    "verified_title": str(c.get("verified_title") or ""),
                    "alternate_handles": c.get("alternate_handles", ()),
                }
            )
    for role, items in (("main", [entry["main"]]), ("fan_page", entry["fan_pages"]), ("related", entry["related"])):
        for c in items:
            out.append({"name": str(c.get("name") or ""), "handle": norm_handle(str(c.get("handle") or "")), "role": role})
    return out

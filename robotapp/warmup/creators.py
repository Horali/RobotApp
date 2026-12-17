"""Per-brand creator lists and niche matching (re-exported from :mod:`robotapp.warmup.niche_core`).

All pure-Python niche data and classification rules live in ``niche_core.py`` (stdlib only, no
phone imports) so both RobotApp and ClipMaker's laptop browser workers share one implementation.
Brand JSON files in ``presets/brands/*.json`` refresh ``niche_core.BRANDS`` in place with fallback
to the built-in ``_LEGACY_BRANDS`` entries.
"""

from __future__ import annotations

from typing import Any

from . import brand_files
from . import niche_core as _core
from .niche_core import (  # noqa: F401
    BRANDS,
    GAMING_WORDS,
    OFF_LIMITS_BRANDS,
    _CAMEL_SPLIT_ALLOWED_SHORT,
    _COOCCUR_GENERIC_ONLY,
    _FAN_TOKEN_MIN,
    _INVISIBLE_RE,
    _OCR_AUTO_ROOT_MIN,
    _OCR_CONFUSABLE_ROOTS,
    _OCR_FUZZY_ROOT_MIN,
    _OCR_THIN_DROP_CHARS,
    _PLATFORM_ALIASES,
    _auto_compound_roots,
    _brand_entry,
    _camel_safe_terms,
    _cooccur_hit,
    _fan_page_hit,
    _fan_page_hit_reason,
    _levenshtein_le_one,
    _match_text_static,
    _ocr_fuzzy_hit,
    _ocr_skeleton,
    _ocr_thin_char_drop,
    _seed_handle_set,
    brand_entry,
    is_niche,
    is_off_limits_brand,
    is_vtubers_brand,
    known_brand,
    niche_kind,
    niche_match,
    niche_reason,
    niche_terms,
    norm_handle,
    normalize_niche_text,
    platform_seed_allowlist,
    seed_creators,
    seed_queries,
    split_camel_text,
)

_is_off_limits_brand = is_off_limits_brand
_LEGACY_BRANDS: dict[str, dict[str, Any]] = dict(BRANDS)


def _refresh_brands() -> dict[str, dict[str, Any]]:
    """Sync ``niche_core.BRANDS`` in place from ``presets/brands/*.json`` with ``_LEGACY_BRANDS`` fallback."""
    file_entries = brand_files.load_creator_entries()
    merged: dict[str, dict[str, Any]] = dict(_LEGACY_BRANDS)
    merged.update(file_entries)
    for stale in list(BRANDS.keys()):
        if stale not in merged:
            BRANDS.pop(stale, None)
    for key, entry in merged.items():
        if key not in BRANDS or BRANDS[key] != entry:
            BRANDS[key] = entry
    return BRANDS


_core.register_brand_refresh(_refresh_brands)
_refresh_brands()


def brand_source(brand: str) -> str:
    """Return ``'file'``, ``'legacy'``, or ``'none'`` indicating where ``brand`` resolves."""
    raw = (brand or "").strip().lower()
    if not raw or is_off_limits_brand(raw) or brand_files.is_off_limits_ref(raw):
        return "none"
    if brand_files.find_brand(raw) is not None:
        return "file"
    if raw in _LEGACY_BRANDS or (len(raw) == 32 and raw[:8] in _LEGACY_BRANDS):
        return "legacy"
    for entry in _LEGACY_BRANDS.values():
        if raw in entry["names"]:
            return "legacy"
    return "none"

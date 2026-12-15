"""Per-brand creator lists and niche matching (re-exported from :mod:`robotapp.warmup.niche_core`).

All pure-Python niche data and classification rules live in ``niche_core.py`` (stdlib only, no
phone imports) so both RobotApp and ClipMaker's laptop browser workers share one implementation.
"""

from __future__ import annotations

from .niche_core import (  # noqa: F401
    BRANDS,
    GAMING_WORDS,
    OFF_LIMITS_BRANDS,
    _CAMEL_SPLIT_ALLOWED_SHORT,
    _FAN_TOKEN_MIN,
    _INVISIBLE_RE,
    _OCR_AUTO_ROOT_MIN,
    _OCR_CONFUSABLE_ROOTS,
    _OCR_FUZZY_ROOT_MIN,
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

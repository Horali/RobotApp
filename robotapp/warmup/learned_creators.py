"""Reviewable auto-learned niche creator store (delegates to :mod:`robotapp.warmup.niche_core`).

Supplies RobotApp's default store path ``data/learned_creators.json`` while keeping all storage,
deduplication, and 3-clip promotion rules in the shared pure-Python ``niche_core`` module.
"""

from __future__ import annotations

from pathlib import Path

from . import niche_core as _core

DEFAULT_LEARNED_CREATORS_PATH = Path(__file__).resolve().parents[2] / "data" / "learned_creators.json"


def load_learned_handles(
    brand: str,
    *,
    platform: str = "",
    path: Path | None = None,
) -> set[str]:
    """Return normalized approved creator handles for ``brand`` (excluding rejected handles)."""
    return _core.load_learned_handles(
        brand,
        platform=platform,
        path=path or DEFAULT_LEARNED_CREATORS_PATH,
    )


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
    return _core.observe_matched_clip(
        brand,
        platform,
        handle,
        clip_id,
        caption=caption,
        own_handles=own_handles,
        source=source,
        min_clips=min_clips,
        today=today,
        path=path or DEFAULT_LEARNED_CREATORS_PATH,
    )

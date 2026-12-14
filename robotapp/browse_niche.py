"""Niche-aware watching for the posting browse (warmup fix S5, 2026-12-13).

The upload sandwich (browse before and after each post) used to scroll blind: the same dwell mixture for every clip.
A niche fan watches the clips of its niche and quick-skips the rest (gap map: IG-FEED-2, TT-FEED-2, YT-NICHE-3).
This module reuses S2's numbers (``warmup/rules.py``) and creator lists (``warmup/creators.py``):

- off-niche clips: quick-skip about 35% (1.5-4.5 s), at most 3 in a row;
- niche clips: full watch 65% (20% of those rewatch), the rest partial;
- unreadable caption or unknown brand: a normal watch, never a skip, never a write;
- a like only after the watched % gate (IG 70%, TT 80%, YT 75%), with the per-platform gap and the session cap.

``engage_detailed`` calls :meth:`NicheBrowse.plan` once per clip, with the OCR caption of the clip on screen.
Nothing here touches the phone. ``warmup`` imports are lazy: ``warmup/__init__`` imports the posters, and the
posters import ``engage``.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field

log = logging.getLogger("robotapp")

# engage regime names (stats and the swipe log) for each watch mode of ``warmup.plan.WatchPlan``.
REGIME_FOR_MODE = {
    "quick_skip": "instant_skip",
    "full": "full_watch",
    "rewatch": "rewatch_loop",
    "partial": "quick_glance",
    "watch": "quick_glance",
}

# A caption shorter than this (letters only, OCR) is too thin to call a clip off-niche.
MIN_READABLE_CHARS = 10
_LIKE_MARGIN = 1.03  # watch 3% past the gate before the like, so the estimate error does not break the rule


@dataclass
class NicheBrowse:
    """Per-app niche state for one browse (pre-browse or post-stay)."""

    brand: str
    platform: str
    skip_streak: int = 0
    watch_clock_s: float = 0.0
    next_like_at_s: float = 0.0
    writes: int = 0
    kinds: dict[str, int] = field(default_factory=lambda: {"niche": 0, "off": 0, "unknown": 0, "quick_skips": 0})

    def classify(self, text: str) -> str:
        """``niche`` | ``off`` | ``unknown`` for the OCR caption of the clip on screen."""
        from .warmup.creators import is_niche, known_brand

        low = " ".join((text or "").lower().split())
        if len(low.replace(" ", "")) < MIN_READABLE_CHARS:
            return "unknown"
        if not known_brand(self.brand):
            return "unknown"
        return "niche" if is_niche(low, self.brand) else "off"

    def plan(self, text: str, rng: random.Random):
        """Plan the watch of the clip whose caption is ``text`` (a ``WatchPlan``)."""
        from .warmup.plan import estimate_clip_len_s, plan_item_watch

        kind = self.classify(text)
        est_len_s, _ = estimate_clip_len_s(None, self.platform)
        watch = plan_item_watch(rng, kind=kind, est_len_s=est_len_s, skip_streak=self.skip_streak)
        self.kinds[kind] = self.kinds.get(kind, 0) + 1
        if watch.is_skip:
            self.skip_streak += 1
            self.kinds["quick_skips"] += 1
        else:
            self.skip_streak = 0
        return watch

    def like_after_s(self, watch) -> float | None:
        """Seconds into this clip's watch when a like passes the watched-% gate; None = no like on this clip."""
        from .warmup import rules

        if watch.kind != "niche" or watch.mode not in ("full", "rewatch"):
            return None
        need = float(rules.per_platform("min_watch_pct_before_write", self.platform))
        gate_s = watch.est_len_s * need * _LIKE_MARGIN
        return gate_s if gate_s <= watch.watch_s else None

    def can_like(self, at_s: float) -> bool:
        """True when the session cap and the like gap allow one like ``at_s`` seconds into the current clip."""
        from .warmup import rules

        if self.writes >= int(rules.rule("max_writes_per_session")):
            return False
        return self.watch_clock_s + at_s >= self.next_like_at_s

    def note_like(self, at_s: float, rng: random.Random) -> None:
        from .warmup import rules

        self.writes += 1
        lo, hi = rules.per_platform("gap_s", self.platform)["like"]
        self.next_like_at_s = self.watch_clock_s + at_s + rng.uniform(lo, hi)

    def note_watch(self, seconds: float) -> None:
        self.watch_clock_s += max(0.0, float(seconds))

    def summary(self) -> dict[str, int]:
        return dict(self.kinds)


def make_niche_browse(brand: str, platform: str, enabled: bool) -> NicheBrowse | None:
    """A ``NicheBrowse`` for this app, or None when the switch is off or the brand is not on S2's list."""
    if not enabled:
        return None
    try:
        from .warmup.creators import known_brand

        if not known_brand(brand):
            log.info("browse: brand %r has no creator list; the browse stays plain for %s", brand, platform)
            return None
    except Exception as exc:  # noqa: BLE001 - a broken niche list must never stop a browse
        log.warning("browse: niche list unavailable (%s); the browse stays plain", exc)
        return None
    return NicheBrowse(brand=brand, platform=platform)

"""One place for the warmup watch, skip and write numbers (warmup fix S2, 2026-12-13).

Standard library only and no robotapp imports, so the laptop browser workers (S8) can copy this file as is.
Every number carries its source:
- ``Recipe:<line>`` = ``docs/research/warmup-recipes-2026.md`` line.
- ``default (no research)`` = the research gives no number; this is our safe choice, written down so nobody
  mistakes it for a research value.
"""

from __future__ import annotations

import copy
from typing import Any

PLATFORMS = ("instagram", "tiktok", "youtube")

RULES: dict[str, dict[str, Any]] = {
    # --- Watch / skip (steps 2-3) ------------------------------------------------------------
    "niche_full_watch_ratio": {
        "value": 0.65,
        "src": "Recipe:79 (60-70% full watch on niche clips); Recipe:131/211 JSON 0.65-0.75 -> 0.65 inside both",
    },
    "niche_rewatch_probability": {
        "value": 0.20,
        "src": "Recipe:79 (15-25% chance of a rewatch loop on a full watch); Recipe:132/212 JSON 0.2",
    },
    "rewatch_factor": {"value": (1.2, 2.0), "src": "Recipe:79 (1.2-2x rewatch loop)"},
    "full_watch_factor": {
        "value": (1.0, 1.08),
        "src": "Recipe:79 (100% full watch); +0-8% overshoot = default (no research): a human swipes a beat late",
    },
    "niche_watch_factor": {
        "value": (0.70, 1.30),
        "src": "default (no research): NSF2 phone niche watch rule (random 70-130% of real clip length)",
    },
    "niche_watch_factor_test": {
        "value": (0.85, 1.15),
        "src": "default (no research): NSF2 test-mode niche watch factor",
    },
    "niche_partial_watch_factor": {
        "value": (0.45, 0.95),
        "src": "default (no research): the 30-40% niche items that are not full watches",
    },
    "off_niche_quick_skip_ratio": {
        "value": 0.35,
        "src": "Recipe:79 (quick-skip on 30-40% of off-niche clips) -> middle 0.35",
    },
    "off_niche_quick_skip_s": {"value": (1.5, 4.5), "src": "Recipe:79; Recipe:133/213 JSON off_niche_quick_skip_sec"},
    "feed_off_niche_skip_s": {
        "value": (1.5, 3.0),
        "src": "default (no research): NSF2 fast skip on off-niche feed items during niche steering",
    },
    "off_niche_watch_factor": {
        "value": (0.35, 0.85),
        "src": "default (no research): off-niche items that are not quick-skipped (and owed off-niche items)",
    },
    "unknown_watch_factor": {
        "value": (0.50, 0.90),
        "src": "default (no research): unreadable caption/creator -> normal watch, never a skip, never a write",
    },
    "max_quick_skip_streak": {
        "value": 3,
        "src": "default (no research): research is silent on back-to-back skips; 3 in a row max stops spam-swiping",
    },
    "short_watch_bounds_s": {
        "value": (1.5, 180.0),
        "src": "default (no research): no short-form watch below 1.5 s or above 3 min",
    },
    # --- Clip length estimate (step 5) -------------------------------------------------------
    "typical_short_len_s": {
        "value": {"instagram": 34.0, "tiktok": 38.0, "youtube": 36.0},
        "src": "default (no research): typical clip length when the app shows none; set a bit long so the "
        "watch-% gate errs toward no write",
    },
    "test_mode_len_s": {"value": 6.0, "src": "default (no research): test-mode clips are 4-7 s watches"},
    "long_watch_s": {
        "value": (180.0, 330.0),
        "src": "Recipe:370 (YouTube Day 1: 2 long-form videos 3-5 min+ deep)",
    },
    "long_watch_cap_factor": {"value": 0.95, "src": "default (no research): never more than 95% of a parsed length"},
    "typical_long_len_s": {
        "value": 600.0,
        "src": "default (no research): long-form length when the card shows none (10 min)",
    },
    # --- Write gate (step 6) -----------------------------------------------------------------
    "min_watch_pct_before_write": {
        "value": {"instagram": 0.70, "tiktok": 0.80, "youtube": 0.75},
        "src": "IG Recipe:311/346 (>=70% before like/save); TT Recipe:85 (>=75%) + Recipe:214 Safe JSON 0.8 "
        "(Lean 0.75 at Recipe:134: we take the safe one); YT has no number: middle of the shared 70-80% "
        "(owner 2026-12-13: 'a check of the 70 or 80%')",
    },
    "long_form_min_watch_s_before_write": {
        "value": 180.0,
        "src": "Recipe:370 (long-form watched 3-5 min+ deep); a % gate on a 10-20 min video would block "
        "every long-form write, so long-form uses this seconds floor when 70% is out of reach",
    },
    # --- Caps (step 7) ------------------------------------------------------------------------
    "max_writes_per_session": {
        "value": 15,
        "src": "Recipe:45/346 (likes + saves + follows + comments <= 15 per session); comment hearts and "
        "YT subscribes count too (YT-WRITE-4)",
    },
    "max_comments_per_session": {"value": 1, "src": "Recipe:42/346 (max 1 comment per session)"},
    "save_like_ratio": {
        "value": 0.35,
        "src": "Recipe:44/347 (saves <= floor(likes * 0.35)); checked against likes DONE this session (ALL-WRITE-1)",
    },
    "gap_s": {
        "value": {
            "instagram": {"like": (15.0, 45.0), "follow": (30.0, 90.0), "comment": (60.0, 120.0)},
            "tiktok": {"like": (60.0, 90.0), "follow": (30.0, 90.0), "comment": (60.0, 120.0)},
            "youtube": {"like": (15.0, 45.0), "follow": (30.0, 90.0), "comment": (60.0, 120.0)},
        },
        "src": "IG Recipe:311 (15-45 s likes, 30-90 s follows, 60-120 s around comments); TT Recipe:85 "
        "(>1 like/min = hard risk -> like gap >= 60 s; follows never back-to-back, Recipe:86); YT uses the shared IG "
        "values (YT-WRITE-3: no YT number). 'follow' also covers YT subscribes. Gaps count watch seconds.",
    },
    "comment_heart_chance": {
        "value": 0.35,
        "src": "default (no research): chance to like one comment while reading; counts as a write",
    },
    # --- Niche end-watch like lift (watch variety, 2026-12-16) --------------------------------
    "niche_end_like_rate": {
        "value": {"instagram": 0.25, "tiktok": 0.14, "youtube": 0.12},
        "src": "IG Recipe:44/305 (20-30% likes on Reels); TT Recipe:85 (10-15% likes on watched clips); "
        "YT default (no research): 12% floor on niche clips watched to the end inside Day 2-7 targets (Recipe:370-376)",
    },
    "niche_end_like_boost": {
        "value": 1.25,
        "src": "default (no research): +25% like-chance multiplier on niche clips watched to the end only, "
        "strictly bounded by target likes, gap_s, day1_max, and max_writes_per_session",
    },
    "niche_inline_like_prob": {
        "value": 0.75,
        "src": "default (no research): raised from 0.65 to 0.75 on watched-to-end niche profile clips only, "
        "strictly gated by remaining target likes, gap_s, and max_writes_per_session (Recipe:45/85/311)",
    },
    # --- Day-1 clamps (TT-WRITE-1, YT-WRITE-1) ------------------------------------------------
    "day1_max": {
        "value": {
            "tiktok": {"likes": 4, "follows": 1, "saves": 1, "comments": 0},
            "youtube": {"likes": 0, "subscribes": 0, "comments": 0, "saves": 0},
        },
        "src": "TT Recipe:85-88 (Safe Day 1: 0-4 likes, 0-1 follow, 0-1 save, 0 comments); YT Recipe:370 "
        "(Day 1: 0 likes/subs/comments). IG has no clamp here: owner New Account mode (IG-WRITE-2).",
    },
}


def rule(name: str) -> Any:
    """The value of one rule (raises KeyError on a typo, on purpose)."""
    return RULES[name]["value"]


def per_platform(name: str, platform: str) -> Any:
    """A per-platform rule value; falls back to the Instagram value for an unknown platform."""
    table = rule(name)
    return table.get(platform, table.get("instagram"))


def as_dict() -> dict[str, dict[str, Any]]:
    """A deep copy of every rule with its source, for S8 (laptop workers) and the session log."""
    return copy.deepcopy(RULES)

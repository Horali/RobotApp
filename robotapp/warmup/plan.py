"""Pure, seeded warmup planning and safety rules for native Android warmup.

Ports the core pacing, niche gating, skip guard, and watch-distribution math from ClipMaker's
``niche.py`` and ``warmup_worker_tiktok.py`` using only the Python standard library.
"""

from __future__ import annotations

import hashlib
import random
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from ..human import Humanizer, _clamp
from . import rules
from .clip_length import parse_ui_clip_len_s

G2G_BRAND_ID = "f3a1aa5ae667442fb1f2b799ccad30c7"
OFF_LIMITS_BRANDS: frozenset[str] = frozenset({"a71775cde9e44208b00c71b2be00fdce"})

GAMING_WORDS: frozenset[str] = frozenset(
    {
        "gaming",
        "gamer",
        "gamers",
        "gameplay",
        "twitch",
        "streamer",
        "streamers",
        "stream",
        "fps",
        "r6",
        "siege",
        "rainbow six",
        "valorant",
        "fortnite",
        "warzone",
        "apex",
        "csgo",
        "cs2",
        "minecraft",
        "roblox",
        "esports",
        "clutch",
        "ranked",
        "jynxzi",
        "kai cenat",
        "kaicenat",
        "ishowspeed",
        "xqc",
        "adin ross",
        "pokimane",
        "mrbeast",
    }
)
GENERIC_QUERY_WORDS: frozenset[str] = frozenset(
    {"best", "funny", "moments", "moment", "highlights", "clips", "clip", "top", "the", "and", "of", "streamer", "twitch"}
)
COMMON_WORDS: frozenset[str] = frozenset(
    {
        "only", "challenge", "with", "from", "this", "that", "these", "those", "your", "you", "what", "when",
        "where", "which", "why", "how", "who", "will", "just", "like", "love", "more", "most", "much", "very",
        "really", "into", "over", "about", "after", "before", "then", "than", "them", "they", "their", "there",
        "here", "have", "has", "had", "been", "being", "were", "was", "are", "not", "but", "all", "any", "some",
        "every", "each", "one", "two", "three", "first", "last", "next", "new", "old", "good", "great", "big",
        "small", "full", "part", "time", "times", "day", "days", "week", "year", "today", "live", "video",
        "videos", "reel", "reels", "shorts", "short", "post", "watch", "watching", "react", "reaction",
        "reactions", "edit", "edits", "viral", "trending", "fyp", "foryou", "compilation", "epic", "insane",
        "crazy", "wild", "fail", "fails", "win", "wins", "vs", "versus", "official", "channel", "account",
        "fan", "fans", "life", "world", "people", "make", "made", "get", "got", "go", "going",
    }
)

OFF_NICHE_QUERIES: tuple[str, ...] = (
    "cooking recipes",
    "cute dogs",
    "football skills",
    "travel vlog",
    "satisfying videos",
    "easy life hacks",
    "street food",
    "home workout",
)
OFF_NICHE_FROM_DAY = 2
OFF_NICHE_VIDEOS = (2, 3)
OFF_NICHE_SEARCH_AT = 0.7
READ_COMMENTS_CHANCE = 1.0 / 8.0
READ_COMMENTS_S = (5.0, 15.0)
SAVE_AFTER_LIKE_S = (2.0, 14.0)
AVG_FEED_ITEM_S = 35.0


def _strip_handle_invisibles(value: str) -> str:
    nfkc = unicodedata.normalize("NFKC", value or "")
    return "".join(
        ch for ch in nfkc if unicodedata.category(ch) != "Cf" and ch != "\ufffc"
    )


def norm_handle(value: str) -> str:
    """Normalize ``@User``, ``/@User?x=1``, or ``handle:@user`` to lowercase ``user``."""
    v = _strip_handle_invisibles(value).strip().split("?")[0].split("#")[0].rstrip("/")
    if v.lower().startswith("handle:"):
        v = v[len("handle:") :]
    if "/" in v:
        v = v.rsplit("/", 1)[-1]
    return v.lstrip("@").lower()


def is_own_account(creator: str, own_handles: set[str] | frozenset[str]) -> bool:
    """True when ``creator`` matches any of our own brand handles (never cross-engage)."""
    c = norm_handle(creator)
    if not c:
        return False
    normalized = {norm_handle(h) for h in own_handles if norm_handle(h)}
    return c in normalized


def _clean_words(items: list[str] | None) -> list[str]:
    out: list[str] = []
    for item in items or []:
        if not isinstance(item, str):
            continue
        for part in item.split(","):
            p = " ".join(part.lower().split())
            if p:
                out.append(p)
    return out


def _usable_word(w: str, min_len: int = 4) -> bool:
    return len(w) >= min_len and w not in GENERIC_QUERY_WORDS and w not in COMMON_WORDS


def niche_keywords(queries: list[str], persona_keywords: list[str] | None = None) -> set[str]:
    """Keywords for the niche gate, matching ClipMaker's ``niche_keywords``."""
    kw = set(GAMING_WORDS)
    own = _clean_words(persona_keywords)
    for k in own:
        if " " in k or _usable_word(k, 3) or (len(k) >= 2 and any(c.isdigit() for c in k)):
            kw.add(k)
    for q in _clean_words(queries):
        words = q.split()
        if len(words) <= 3:
            kw.add(q)
        if not own:
            kw.update(w for w in words if _usable_word(w))
    return {k for k in kw if k not in COMMON_WORDS}


_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def split_camel_text(text: str) -> str:
    """Insert spaces at ASCII camelCase boundaries without altering non-ASCII text."""
    return _CAMEL_SPLIT_RE.sub(" ", text or "")


def normalize_niche_text(text: str) -> str:
    """NFKC-normalize, strip invisible/bidi marks, lowercase, and separate hashtag/handle delimiters."""
    cleaned = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    for sep in ("#", "_", ".", "\u30fb", "\u00b7"):
        cleaned = cleaned.replace(sep, " ")
    return " ".join(cleaned.lower().split())


def niche_match(text: str, keywords: set[str]) -> str:
    """Return the longest matching niche keyword/phrase in ``text``, else empty string."""
    t = normalize_niche_text(text)
    if not t:
        return ""
    for kw in sorted(keywords, key=len, reverse=True):
        norm_kw = normalize_niche_text(kw)
        if norm_kw and re.search(rf"(?<![a-z0-9]){re.escape(norm_kw)}(?![a-z0-9])", t):
            return kw
    return ""


def is_off_niche(text: str, keywords: set[str]) -> bool:
    """True when readable ``text`` does not match any niche keyword."""
    return bool(keywords) and bool((text or "").strip()) and not niche_match(text, keywords)


def off_niche_quota(day_index: int, rng: random.Random, test_mode: bool = False) -> int:
    """Off-niche items owed today: 0 on Day 1, 2-3 from Day 2, 1 in test mode."""
    if day_index < OFF_NICHE_FROM_DAY:
        return 0
    return 1 if test_mode else rng.randint(*OFF_NICHE_VIDEOS)


def resolve_off_niche_quota(spec, rng: random.Random) -> int:
    """Off-niche items owed today. A stamped plan that sets its numbers (``niche_searches`` sent) uses
    ``targets["off_niche"]`` exactly; otherwise the default quota applies and a plan number can only raise it."""
    planned = int(spec.targets.get("off_niche") or 0)
    if spec.niche_searches is not None:
        return planned
    return max(planned, off_niche_quota(spec.day_index, rng, spec.test_mode))


def off_niche_shortfall(quota: int, seen: int, accumulated_s: float, target_s: float) -> int:
    """Shortfall to top up via broad search once 70 % of watch time has accumulated."""
    if quota <= seen or target_s <= 0 or accumulated_s < OFF_NICHE_SEARCH_AT * target_s:
        return 0
    return quota - seen


def pick_off_niche_query(rng: random.Random, keywords: set[str], extra_queries: list[str] | None = None) -> str:
    """Pick a broad everyday query outside the persona's niche."""
    source = [q for q in (extra_queries or []) if q.strip()] or list(OFF_NICHE_QUERIES)
    pool = [q for q in source if not niche_match(q, keywords)] or source
    return rng.choice(pool)


def action_probability(remaining: int, est_items_left: float, test_mode: bool = False) -> float:
    """Spread remaining likes/follows/comments smoothly across the remaining items."""
    if remaining <= 0:
        return 0.0
    if test_mode:
        return 1.0
    return min(1.0, remaining / max(float(remaining), est_items_left))


def likes_owed(target_likes: int, likes_done: int, target_saves: int, saves_done: int) -> int:
    """Likes still needed, keeping likes >= saves when both targets exist."""
    return max(0, target_likes - likes_done, target_saves - saves_done)


def save_probability(saves_left: int, likes_left: int, test_mode: bool = False) -> float:
    """Chance to bookmark/save an item that was just liked."""
    return action_probability(saves_left, max(1, likes_left), test_mode)


def save_delay_s(rng: random.Random, test_mode: bool = False) -> float:
    """Human gap between tapping Like and tapping Save on the same video."""
    if test_mode:
        return rng.uniform(0.4, 1.0)
    lo, hi = SAVE_AFTER_LIKE_S
    return min(hi, lo + rng.expovariate(1.0 / 5.0))


def should_read_comments(rng: random.Random, test_mode: bool = False) -> bool:
    """Open and scroll the comment sheet without posting on ~1 in 8 niche items."""
    return test_mode or rng.random() < READ_COMMENTS_CHANCE


@dataclass(frozen=True)
class WatchPlan:
    """One planned watch of one clip: seconds, what kind of clip, how it is watched and the % of its length."""

    watch_s: float
    kind: str  # niche | off | owed | unknown
    mode: str  # full | rewatch | partial | quick_skip | watch
    est_len_s: float
    planned_pct: float

    @property
    def is_skip(self) -> bool:
        return self.mode == "quick_skip"


_SEEK_RE = re.compile(r"\b(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*/\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\b")


def estimate_clip_len_s(texts: list[str] | None, platform: str, *, test_mode: bool = False) -> tuple[float, str]:
    """Estimate a short clip's length: ``(seconds, "ui" | "typical" | "test")``.

    Native apps show no progress bar on most short clips. Explicit seekbar labels (``0:12 / 0:45`` or
    ``0 minutes 0 seconds of 0 minutes 17 seconds``) count as UI evidence. Otherwise use the typical
    length per app, set a bit long on purpose so the watch-% write gate errs toward no write.
    """
    ui_len = parse_ui_clip_len_s(texts)
    if ui_len is not None:
        return ui_len, "ui"
    if test_mode:
        return float(rules.rule("test_mode_len_s")), "test"
    return float(rules.per_platform("typical_short_len_s", platform)), "typical"


def plan_niche_watch_s(
    rng: random.Random,
    est_len_s: float,
    *,
    test_mode: bool = False,
    min_s: float = 3.0,
    max_s: float = 180.0,
) -> tuple[float, float]:
    """Plan a 70-130% niche watch duration around the estimated or measured clip length."""
    factor = rng.uniform(0.85, 1.15) if test_mode else rng.uniform(0.70, 1.30)
    dwell = max(min_s, min(max_s, max(1.0, float(est_len_s)) * factor))
    return round(dwell, 2), round(factor, 3)


def plan_item_watch(
    rng: random.Random,
    *,
    kind: str,
    est_len_s: float,
    skip_streak: int = 0,
    test_mode: bool = False,
) -> WatchPlan:
    """Plan how long to watch one short clip (Reels / TikTok / Shorts), as a fraction of its estimated length.

    - ``niche``: full watch on 65% (Recipe:79), and 20% of those loop 1.2-2x; the rest are partial watches.
    - ``off`` (readable, off-niche, not owed): quick-skip 1.5-4.5 s on 35%; at most 3 skips in a row.
    - ``owed`` (off-niche the day plan wants watched): a normal watch, never a skip.
    - ``unknown`` (no readable text): a normal watch, never a skip (it may be niche).
    - ``test_mode`` (dry runs): niche clips are always a full watch, so a dry run proves the write path.
    """
    lo_b, hi_b = rules.rule("short_watch_bounds_s")
    length = max(1.0, float(est_len_s))

    def _done(mode: str, factor: float) -> WatchPlan:
        watch = _clamp(length * factor, lo_b, hi_b)
        return WatchPlan(round(watch, 2), kind, mode, length, round(watch / length, 3))

    if kind == "niche":
        if test_mode:
            return _done("full", rng.uniform(*rules.rule("full_watch_factor")))
        if rng.random() < rules.rule("niche_full_watch_ratio"):
            if rng.random() < rules.rule("niche_rewatch_probability"):
                return _done("rewatch", rng.uniform(*rules.rule("rewatch_factor")))
            return _done("full", rng.uniform(*rules.rule("full_watch_factor")))
        return _done("partial", rng.uniform(*rules.rule("niche_partial_watch_factor")))
    if kind == "off":
        if skip_streak < rules.rule("max_quick_skip_streak") and rng.random() < rules.rule("off_niche_quick_skip_ratio"):
            watch = rng.uniform(*rules.rule("off_niche_quick_skip_s"))
            return WatchPlan(round(watch, 2), kind, "quick_skip", length, round(watch / length, 3))
        return _done("watch", rng.uniform(*rules.rule("off_niche_watch_factor")))
    if kind == "owed":
        return _done("watch", rng.uniform(*rules.rule("off_niche_watch_factor")))
    return _done("watch", rng.uniform(*rules.rule("unknown_watch_factor")))


def plan_short_watch_s(
    human: Humanizer,
    *,
    is_niche: bool,
    off_niche_owed: int,
    skipped_prev: bool = False,
    skips_so_far: int = 0,
    seen_so_far: int = 0,
    test_mode: bool = False,
    platform: str = "instagram",
    est_len_s: float | None = None,
) -> tuple[float, bool]:
    """Back-compatible ``(watch_seconds, is_quick_skip)`` wrapper around :func:`plan_item_watch`.

    S2 (2026-12-13): the old 20% skip chance, the "never two skips in a row" rule and the 15% session cap
    are gone; they kept the off-niche skip rate near 15-20% while the research wants 30-40% (Recipe:79).
    ``skips_so_far`` / ``seen_so_far`` stay only so old callers keep working.
    """
    del skips_so_far, seen_so_far
    kind = "niche" if is_niche else ("owed" if off_niche_owed > 0 else "off")
    length = est_len_s if est_len_s else estimate_clip_len_s(None, platform, test_mode=test_mode)[0]
    plan = plan_item_watch(
        human.rng, kind=kind, est_len_s=length, skip_streak=1 if skipped_prev else 0, test_mode=test_mode
    )
    return plan.watch_s, plan.is_skip


def plan_long_watch_s(
    rng: random.Random,
    parsed_duration_s: float | None = None,
    *,
    test_mode: bool = False,
) -> float:
    """Watch duration for a long-form YouTube video: 3-5.5 min deep (Recipe:370), or 7-11 s in test mode.

    Never more than 95% of a parsed length; short videos (< 20 s parsed) keep the plain draw.
    """
    if test_mode:
        upper = rng.uniform(7.0, 11.0)
        if parsed_duration_s and parsed_duration_s > 6.0:
            return min(upper, parsed_duration_s * 0.9)
        return upper
    want = rng.uniform(*rules.rule("long_watch_s"))
    if parsed_duration_s and parsed_duration_s >= 20.0:
        return max(15.0, min(want, parsed_duration_s * rules.rule("long_watch_cap_factor")))
    return want


def parse_duration_s(text: str) -> float | None:
    """Parse ``m:ss`` / ``h:mm:ss`` or accessibility durations (``2 minutes, 8 seconds``) from YouTube cards."""
    raw = text or ""
    m = re.search(r"\b(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\b", raw)
    if m:
        hours = int(m.group(1) or 0)
        mins = int(m.group(2))
        secs = int(m.group(3))
        return float(hours * 3600 + mins * 60 + secs)
    low = raw.lower()
    h_m = re.search(r"\b(\d+)\s*hours?\b", low)
    m_m = re.search(r"\b(\d+)\s*minutes?\b", low)
    s_m = re.search(r"\b(\d+)\s*seconds?\b", low)
    if h_m or m_m or s_m:
        return float(
            int(h_m.group(1) if h_m else 0) * 3600
            + int(m_m.group(1) if m_m else 0) * 60
            + int(s_m.group(1) if s_m else 0)
        )
    return None


def stable_target_id(platform: str, creator: str, caption: str, explicit_id: str = "") -> str:
    """Deterministic ledger key for ``content_targets`` and ``engagement_ledger`` (empty when unidentifiable)."""
    clean_id = (explicit_id or "").strip()
    if clean_id:
        return clean_id
    author = norm_handle(creator)
    norm_cap = " ".join((caption or "").lower().split())[:160]
    if not author and not norm_cap:
        return ""
    prefix = (platform or "xx").lower()[:2]
    author_part = author or "anon"
    digest = hashlib.sha1(f"{prefix}|{author_part}|{norm_cap}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}:{author_part}:{digest}"


def evaluate_like_stick(expected_hints: list[str], liked_tab_texts: list[str]) -> dict[str, object]:
    """Evaluate TikTok Like-Stick Check (点赞留存测试, Phase 2.2):
    Verify at least one previously liked video hint still appears in the Liked tab (or the Liked
    tab is not empty/dropped). If prior likes vanished, return ok=False -> trigger 24-48h pause.
    """
    expected = [" ".join(h.strip().lower().lstrip("@").split()) for h in expected_hints if (h or "").strip()]
    if not expected:
        return {"checked": 0, "stuck": 0, "ok": True, "reason": "no prior likes to verify"}
    haystack = " \n ".join(" ".join((t or "").lower().split()) for t in liked_tab_texts if (t or "").strip())
    empty_markers = ("no liked videos", "videos you like will appear here", "liked videos are private", "0 liked")
    if any(m in haystack for m in empty_markers):
        return {
            "checked": len(expected),
            "stuck": 0,
            "ok": False,
            "reason": "Like-Stick Check failed: Liked tab is empty (likes dropped / action_blocked)",
        }
    stuck = 0
    for hint in expected:
        tokens = [tok for tok in re.split(r"[^a-z0-9]+", hint) if len(tok) >= 3]
        if hint in haystack or (tokens and all(tok in haystack for tok in tokens[:3])):
            stuck += 1
    if stuck > 0:
        return {"checked": len(expected), "stuck": stuck, "ok": True, "reason": f"{stuck}/{len(expected)} prior likes stuck"}
    return {
        "checked": len(expected),
        "stuck": 0,
        "ok": False,
        "reason": f"Like-Stick Check failed: 0/{len(expected)} prior likes found in Liked tab (action_blocked)",
    }


def evaluate_fyp_niche_ratio(
    seen_texts: list[str],
    keywords: set[str],
    *,
    min_ratio: float = 0.60,
    min_samples: int = 3,
    matcher: Callable[[str], bool] | None = None,
) -> dict[str, object]:
    """Evaluate TikTok FYP >= 60% niche saturation gate before allowing Post #1."""
    readable = [t.strip() for t in seen_texts if (t or "").strip()]
    if not readable or (not keywords and matcher is None):
        return {"samples": len(readable), "matched": 0, "ratio": 1.0, "min_ratio": min_ratio, "ok": True}
    if matcher is not None:
        matched = sum(1 for txt in readable if matcher(txt))
    else:
        matched = sum(1 for txt in readable if niche_match(txt, keywords))
    ratio = round(matched / len(readable), 4)
    ok = True if len(readable) < min_samples else (ratio >= min_ratio)
    return {
        "samples": len(readable),
        "matched": matched,
        "ratio": ratio,
        "min_ratio": min_ratio,
        "ok": ok,
    }

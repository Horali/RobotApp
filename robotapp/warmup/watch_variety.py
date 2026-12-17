"""Occasional, human watch-variety helpers across YouTube, TikTok, and Instagram.

Keeps edits in ``youtube.py``, ``tiktok.py``, and ``instagram.py`` minimal while:
- Parsing upload age hints (``2 years ago``, ``6 months ago``) and selecting older/deeper unwatched items.
- Scrolling deeper down search results or creator profile grids before choosing a card/tile.
- Occasionally visiting a verified niche creator's channel/Videos tab (YouTube) or profile grid (TT/IG)
  and picking an older unwatched upload while preserving the NSF2 70-130% watch rule.
"""

from __future__ import annotations

import logging
import random
import re
from datetime import datetime
from typing import Any, Callable, TypeVar

from ..ui import Element
from . import rules
from .base import _is_fatal_stop, filter_app_elements, is_safe_warmup_target
from .plan import action_probability, is_own_account, norm_handle, parse_duration_s, plan_long_watch_s
from .seed_steer import handles_equal, is_real_video_player, strip_bidi
from .watched_memory import WatchedVideoMemory, strip_youtube_card_metadata

log = logging.getLogger("robotapp")

_T = TypeVar("_T")

DEFAULT_DEEP_SCROLL_PROB = 0.35
DEFAULT_PREFER_OLDER_PROB = 0.38
DEFAULT_PROFILE_VISIT_PROB = 0.18
OLDER_AGE_DAYS_FLOOR = 30.0
MAX_CONSECUTIVE_WATCHED_SKIPS = 5

_AGE_WORD_RE = re.compile(
    r"\b(?:streamed\s+)?(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago\b",
    re.IGNORECASE,
)
_AGE_SHORT_RE = re.compile(
    r"(?:^|[\s·•|-])(\d+)\s*(y|yr|yrs|mo|mos|w|wk|wks|d|h)(?=$|[\s·•|,-])",
    re.IGNORECASE,
)
_UNIT_TO_DAYS: dict[str, float] = {
    "second": 1.0 / 86400.0,
    "minute": 1.0 / 1440.0,
    "hour": 1.0 / 24.0,
    "h": 1.0 / 24.0,
    "day": 1.0,
    "d": 1.0,
    "week": 7.0,
    "w": 7.0,
    "wk": 7.0,
    "wks": 7.0,
    "month": 30.0,
    "mo": 30.0,
    "mos": 30.0,
    "year": 365.0,
    "y": 365.0,
    "yr": 365.0,
    "yrs": 365.0,
}
_YT_WATCH_NOISE_TITLE_RE = re.compile(
    r"^(?:\d+\s+(?:hour|minute|second)s?(?:\s+\d+\s+(?:minute|second)s?)*\s+of\s+\d+|"
    r"go to channel\b|subscribe\b|tap to watch\b|play video\b|pause video\b|close\b|share\b)",
    re.IGNORECASE,
)
_YT_WATCH_NOISE_CREATOR_RE = re.compile(r"^(?:tap to watch\b|go to channel\b|action menu\b|more options\b)", re.IGNORECASE)
_YT_SUBSCRIBE_PREFIX_RE = re.compile(r"^subscribe\s+to\s+", re.IGNORECASE)
_SEARCH_TILE_AD_RE = re.compile(
    r"\b(?:sponsored|ad|ads|promoted|promotion|shop\s+now|install|download\s+now|paid\s+partnership|learn\s+more)\b",
    re.IGNORECASE,
)
_SEARCH_TILE_LIVE_BADGE_RE = re.compile(r"(?:^|[\s·•|:\[\(])LIVE(?:$|[\s·•|:\]\)])")
_SEARCH_TILE_LIVE_PHRASE_RE = re.compile(
    r"(?:^live(?:\s*[:·•|-]|\s*$)|\b(?:live\s+now|tap\s+to\s+watch\s+live|watching\s+live|"
    r"is\s+live|went\s+live|live\s+room|live\s+video|live\s+stream)\b)",
    re.IGNORECASE,
)
_YT_HEADER_HANDLE_RE = re.compile(r"@([A-Za-z0-9._-]{2,40})")


def _text_is_ad_or_live_tile(raw_text: str) -> bool:
    clean = " ".join(strip_bidi(raw_text or "").split()).strip()
    if not clean:
        return False
    if _SEARCH_TILE_AD_RE.search(clean):
        return True
    if _SEARCH_TILE_LIVE_BADGE_RE.search(clean):
        return True
    return bool(_SEARCH_TILE_LIVE_PHRASE_RE.search(clean.casefold()))


def is_safe_search_tile(el: Element, all_els: list[Element] | None = None) -> bool:
    """Return False for ads (Sponsored/Ad/Shop Now/Install/Promoted), LIVE cards, or unsafe targets."""
    if not (el.enabled and el.clickable and is_safe_warmup_target(el)):
        return False
    if _text_is_ad_or_live_tile(f"{el.text} {el.desc}"):
        return False
    if all_els:
        x1, y1, x2, y2 = el.bounds
        for child in all_els:
            if child is el or not child.area:
                continue
            cx1, cy1, cx2, cy2 = child.bounds
            if x1 <= cx1 and y1 <= cy1 and cx2 <= x2 and cy2 <= y2:
                if not is_safe_warmup_target(child):
                    return False
                if _text_is_ad_or_live_tile(f"{child.text} {child.desc}"):
                    return False
    return True


def clean_youtube_watch_meta(title: str, creator: str, card_label: str = "") -> tuple[str, str]:
    """Replace YouTube watch-page chrome noise (seekbar timestamps, 'Go to channel') with card metadata."""
    card_creator, raw_card_title = strip_youtube_card_metadata(card_label)
    clean_t = " ".join((title or "").strip().split())
    if not clean_t or _YT_WATCH_NOISE_TITLE_RE.match(clean_t):
        clean_t = raw_card_title or card_label.strip()

    clean_c = " ".join((creator or "").strip().split())
    if clean_c:
        clean_c = _YT_SUBSCRIBE_PREFIX_RE.sub("", clean_c).strip().rstrip(".")
    if not clean_c or _YT_WATCH_NOISE_CREATOR_RE.match(clean_c):
        clean_c = card_creator
    return clean_t, clean_c


def parse_age_days(label: str) -> float | None:
    """Parse relative upload age from a video card or tile label, in approximate days."""
    text = label or ""
    m = _AGE_WORD_RE.search(text)
    if m:
        qty = float(m.group(1))
        unit = m.group(2).lower()
        return qty * _UNIT_TO_DAYS.get(unit, 0.0)
    m_short = _AGE_SHORT_RE.search(text)
    if m_short:
        qty = float(m_short.group(1))
        unit = m_short.group(2).lower()
        return qty * _UNIT_TO_DAYS.get(unit, 0.0)
    return None


def plan_deep_scrolls(
    rng: random.Random,
    *,
    test_mode: bool = False,
    prob: float = DEFAULT_DEEP_SCROLL_PROB,
    min_swipes: int = 1,
    max_swipes: int = 3,
    force: bool = False,
) -> int:
    """Decide how many extra human scroll swipes to perform before choosing from results/grids."""
    if test_mode and not force:
        return 0
    if not force and rng.random() >= prob:
        return 0
    lo = max(1, int(min_swipes))
    hi = max(lo, int(max_swipes))
    return rng.randint(lo, hi)


def scroll_surface_deeper(
    driver: Any,
    screen: Any,
    *,
    swipes: int,
    pause_s: float = 1.2,
) -> int:
    """Scroll a list or profile grid downward with natural human Bezier swipes."""
    count = max(0, int(swipes))
    if count <= 0:
        return 0
    width, height = screen.size()
    vrng = getattr(driver, "variety_rng", driver.rng)
    done = 0
    for _ in range(count):
        driver.check_environment()
        x0 = width * vrng.uniform(0.42, 0.62)
        x1 = x0 + vrng.uniform(-24.0, 24.0)
        y0 = height * vrng.uniform(0.74, 0.82)
        y1 = height * vrng.uniform(0.24, 0.34)
        dur = vrng.uniform(0.42, 0.65)
        if hasattr(screen, "swipe_curve"):
            plan = driver.human.curve_swipe((x0, y0), (x1, y1), width=width, height=height, duration_s=dur)
            screen.swipe_curve(plan)
        else:
            driver.phone.swipe(int(x0), int(y0), int(x1), int(y1), int(round(dur * 1000)))
        driver.sleep(pause_s)
        done += 1
    return done


def select_diverse_candidates(
    candidates: list[_T],
    *,
    watched_memory: WatchedVideoMemory | None,
    brand: str,
    platform: str,
    label_fn: Callable[[_T], str],
    creator_fn: Callable[[_T], str] | None = None,
    id_fn: Callable[[_T], str] | None = None,
    rng: random.Random,
    now: datetime | None = None,
    test_mode: bool = False,
    prefer_older_prob: float = DEFAULT_PREFER_OLDER_PROB,
    force_older: bool = False,
) -> list[_T]:
    """Filter out 5-day watched items and occasionally prioritize older or deeper unwatched items."""
    if not candidates:
        return []
    if watched_memory is not None:
        unwatched = watched_memory.filter_unwatched(
            brand,
            platform,
            candidates,
            label_fn=label_fn,
            creator_fn=creator_fn,
            id_fn=id_fn,
            now=now,
        )
    else:
        unwatched = list(candidates)

    if len(unwatched) <= 1:
        return unwatched

    should_diversify = force_older or (not test_mode and rng.random() < prefer_older_prob)
    if not should_diversify:
        return unwatched

    older: list[tuple[float, int, _T]] = []
    rest: list[tuple[int, _T]] = []
    for idx, item in enumerate(unwatched):
        age = parse_age_days(label_fn(item))
        if age is not None and age >= OLDER_AGE_DAYS_FLOOR:
            older.append((age, idx, item))
        else:
            rest.append((idx, item))

    if older:
        # Pick one older upload with mild randomness (not always the single oldest) and place it first.
        older.sort(key=lambda pair: pair[0], reverse=True)
        pool = [item for _, _, item in older[:4]]
        first = rng.choice(pool)
        remaining = [item for item in unwatched if item is not first]
        return [first, *remaining]

    # No explicit age labels (e.g. TikTok/IG grids): pick a deeper non-top unwatched tile first
    # when there are at least 3 candidates (avoid flipping a 2-tile top row).
    if len(unwatched) < 3:
        return unwatched
    deep_pool = unwatched[1 : min(len(unwatched), 6)]
    first = rng.choice(deep_pool)
    remaining = [item for item in unwatched if item is not first]
    return [first, *remaining]


def should_visit_niche_profile(
    driver: Any,
    *,
    visits_done: int,
    max_visits: int = 1,
    prob: float = DEFAULT_PROFILE_VISIT_PROB,
    watch_left_s: float = 0.0,
    force: bool = False,
) -> bool:
    """Occasional human gate for visiting a verified niche creator's profile/channel."""
    if visits_done >= max_visits:
        return False
    if driver.spec.test_mode and not force:
        return False
    if not force and watch_left_s < 45.0:
        return False
    if not force and float(getattr(driver, "watch_s", 0.0)) < float(getattr(driver.spec, "engage_after_s", 0.0)):
        return False
    vrng = getattr(driver, "variety_rng", driver.rng)
    return force or vrng.random() < prob


def watched_to_end(driver: Any) -> bool:
    """True only when the current open item is a niche clip watched to completion (never off-niche)."""
    item = getattr(driver, "item", None)
    if not isinstance(item, dict):
        return False
    if item.get("kind") != "niche" or item.get("mode") == "quick_skip":
        return False
    pct = float(driver.effective_item_pct())
    if item.get("long_form"):
        floor_s = float(rules.rule("long_form_min_watch_s_before_write"))
        return pct >= 0.90 or (not driver.spec.test_mode and float(item.get("watched_s") or 0.0) >= floor_s)
    if pct >= 0.95:
        return True
    need = float(rules.per_platform("min_watch_pct_before_write", driver.spec.platform))
    return item.get("mode") in ("full", "rewatch") and pct >= need


def niche_like_probability(driver: Any, remaining_likes: int, est_items_left: float) -> float:
    """Like chance inside research caps: fail closed unless current item is verified niche."""
    if remaining_likes <= 0:
        return 0.0
    item = getattr(driver, "item", None)
    if not isinstance(item, dict) or item.get("kind") != "niche" or item.get("mode") == "quick_skip":
        return 0.0
    base = action_probability(remaining_likes, est_items_left, driver.spec.test_mode)
    if driver.spec.test_mode:
        return base
    if not watched_to_end(driver):
        return base
    boost = float(rules.rule("niche_end_like_boost"))
    floor = float(rules.per_platform("niche_end_like_rate", driver.spec.platform))
    return min(1.0, max(base * boost, floor))


def _channel_page_matches_creator(
    page: list[Element],
    creator: str,
    *,
    header_bottom: int,
    height: int,
) -> bool:
    """Fail-closed check that an opened YouTube channel header matches ``creator``."""
    clean_creator = norm_handle(creator)
    if not clean_creator:
        return False
    if any(
        e.says("filters") or e.resource_id.endswith((":id/search_query", ":id/search_edit_text", ":id/chip_bar_container"))
        for e in page
    ):
        return False
    cap_y = min(header_bottom, int(height * 0.68))
    header_els = [e for e in page if e.bounds[1] < cap_y]
    header_handles: set[str] = set()
    for e in header_els:
        for raw in (e.text, e.desc):
            if not raw:
                continue
            for m in _YT_HEADER_HANDLE_RE.finditer(strip_bidi(raw)):
                h = norm_handle(m.group(1))
                if h:
                    header_handles.add(h)
    if header_handles:
        return any(handles_equal(h, clean_creator) for h in header_handles) and all(
            handles_equal(h, clean_creator) for h in header_handles
        )
    creator_low = strip_bidi(creator or "").lstrip("@").strip().casefold()
    creator_compact = re.sub(r"[^a-z0-9]+", "", clean_creator)
    for e in header_els:
        for raw in (e.text, e.desc):
            val = strip_bidi(raw or "").strip()
            if not val:
                continue
            low = val.casefold()
            if low.startswith(("subscribe", "go to channel", "action menu", "more options")):
                continue
            if norm_handle(val) == clean_creator or (creator_low and low == creator_low):
                return True
            if len(creator_compact) >= 4:
                val_compact = re.sub(r"[^a-z0-9]+", "", low)
                if val_compact == creator_compact:
                    return True
    return False


def open_youtube_channel_older_upload(
    worker: Any,
    elements: list[Element],
    creator: str,
    *,
    watch_left_s: float,
    force_deep: bool = False,
) -> bool:
    """Occasionally open a niche YouTube creator's channel -> Videos tab -> older unwatched upload."""
    driver = worker.driver
    screen = worker.screen
    clean_creator = norm_handle(creator)
    is_own_fn = getattr(driver, "is_own_handle", None)
    if callable(is_own_fn):
        own_hit = bool(is_own_fn(creator))
    else:
        own = set(worker.spec.own_handles or ())
        if worker.spec.account_handle:
            own.add(worker.spec.account_handle)
        if getattr(driver, "handle", None):
            own.add(driver.handle)
        own_hit = is_own_account(clean_creator, own)
    if not clean_creator or own_hit or watch_left_s < 12.0:
        return False

    width, height = screen.size()
    creator_low = (creator or "").strip().lower()
    link = next(
        (
            e
            for e in elements
            if e.enabled
            and e.clickable
            and is_safe_warmup_target(e)
            and height * 0.20 <= e.center[1] <= height * 0.92
            and (
                (creator_low and (e.says(creator) or e.says(f"Channel {creator}") or e.says(f"Go to channel {creator}")))
                or (f"go to channel {clean_creator}" in f"{e.text} {e.desc}".lower())
                or (f"@{clean_creator}" in f"{e.text} {e.desc}".lower() and "subscribe" not in f"{e.text} {e.desc}".lower())
            )
        ),
        None,
    )
    if link is None or not driver.safe_tap(link):
        return False

    driver.end_item()
    driver.sleep(1.5)
    watched_any = False
    fatal_exc = False
    brand_key = driver.watched_brand_key() if callable(getattr(driver, "watched_brand_key", None)) else driver.brand_ref()
    try:
        raw_page = screen.elements()
        driver.check_environment(raw_page)
        if getattr(driver, "recovered_focus", False):
            raw_page = screen.elements()
        page = filter_app_elements(raw_page)
        videos_tab = next(
            (
                e
                for e in page
                if e.enabled
                and is_safe_warmup_target(e)
                and height * 0.08 <= e.bounds[1] <= height * 0.72
                and e.says("Videos")
            ),
            None,
        )
        if videos_tab is None:
            return False
        if not _channel_page_matches_creator(page, creator, header_bottom=videos_tab.bounds[1], height=height):
            return False
        if not videos_tab.selected:
            if not driver.safe_tap(videos_tab):
                return False
            driver.sleep(1.5)

        swipes = plan_deep_scrolls(
            driver.rng,
            test_mode=worker.spec.test_mode,
            prob=0.65,
            min_swipes=1,
            max_swipes=2,
            force=force_deep,
        )
        if swipes:
            scroll_surface_deeper(driver, screen, swipes=swipes, pause_s=1.2)

        raw_tab = screen.elements()
        driver.check_environment(raw_tab)
        if getattr(driver, "recovered_focus", False):
            raw_tab = screen.elements()
        tab_els = filter_app_elements(raw_tab)
        raw_cards = worker._video_cards(tab_els, width, height)
        niche_cards: list[Element] = []
        for c in raw_cards:
            lbl = f"{c.text} {c.desc}".strip()
            if (
                not is_safe_warmup_target(c)
                or "members only" in lbl.casefold()
                or _text_is_ad_or_live_tile(lbl)
                or not driver.is_niche_text(lbl, creator=creator)
            ):
                continue
            niche_cards.append(c)
        cards = select_diverse_candidates(
            niche_cards,
            watched_memory=getattr(driver, "watched_memory", None),
            brand=brand_key,
            platform="youtube",
            label_fn=lambda c: f"{c.text} {c.desc}".strip(),
            rng=driver.rng,
            now=driver.wall_clock(),
            test_mode=worker.spec.test_mode,
            prefer_older_prob=0.80,
            force_older=force_deep,
        )
        if not cards:
            return False

        card = cards[0]
        card_label = f"{card.text} {card.desc}".strip()
        if not driver.is_niche_text(card_label, creator=creator):
            return False
        if not driver.safe_tap(card):
            return False
        driver.sleep(2.0)
        worker._skip_preroll_if_present()
        raw_after = screen.elements()
        driver.check_environment(raw_after)
        if getattr(driver, "recovered_focus", False):
            raw_after = screen.elements()
        after = filter_app_elements(raw_after)
        if not is_real_video_player("youtube", after, long_form=True):
            return False
        parsed_dur = parse_duration_s(card_label)
        want = plan_long_watch_s(driver.rng, parsed_dur, test_mode=worker.spec.test_mode)
        dwell = min(want, max(6.0, watch_left_s))
        driver.begin_item("niche", est_len_s=parsed_dur, len_src="ui" if parsed_dur else "", long_form=True)
        try:
            spent = driver.watch_slice_loop(dwell)
            if spent > 0:
                driver.videos_seen += 1
                watched_any = True
                driver.record_watched_video(creator=creator, title=card_label, card_label=card_label)
                driver.emit(
                    {
                        "t": "variety_visit",
                        "app": "youtube",
                        "kind": "channel_videos",
                        "creator": clean_creator,
                        "age_days": parse_age_days(card_label),
                        "watch_s": round(spent, 1),
                    }
                )
        finally:
            driver.end_item()
        return watched_any
    except BaseException as exc:
        if _is_fatal_stop(exc):
            fatal_exc = True
        raise
    finally:
        if not fatal_exc:
            # Cleanly back out of the watch/channel screens so the caller's loop resumes safely.
            for _ in range(3):
                cur = filter_app_elements(screen.elements())
                if any(e.enabled and e.bounds[1] > height * 0.85 and (e.says("Shorts") or e.says("Home")) for e in cur):
                    break
                screen.press_back()
                driver.sleep(1.0)

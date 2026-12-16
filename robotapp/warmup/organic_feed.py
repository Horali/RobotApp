"""Passive nightly organic feed niche measurement for vtubers ([NSF2]).

Collects up to the first 20 distinct eligible organic items already read on-screen
during Instagram ``_reels_loop``, TikTok ``_feed_loop``, and YouTube ``_shorts_loop``
with zero extra phone actions, zero extra UI reads, and strict active source proof.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..engage import is_live_overlay_text
from ..fake import FakePhone
from ..ui import Element
from ..window import WIB, build_mode
from . import creators
from .base import filter_app_elements
from .niche_extract import extract_niche_signals
from .plan import is_own_account, norm_handle, stable_target_id
from .seed_steer import is_real_video_player, strip_bidi

VTUBERS_BRAND_ID = "a3fbbea9b9fb493bb1473577aa94ad95"
VTUBERS_USER = 11
VTUBERS_HANDLES: dict[str, str] = {
    "instagram": "horalixscripts8",
    "tiktok": "vtubersclips70",
    "youtube": "vtubersclips90",
}
SOURCE_BY_APP: dict[str, str] = {
    "instagram": "instagram_reels_organic",
    "tiktok": "tiktok_foryou_organic",
    "youtube": "youtube_shorts_organic",
}
MAX_ORGANIC_ITEMS = 20

_COLLECTOR_ATTR = "_nsf2_organic_feed_collector"

_AD_RE = re.compile(
    r"\b(?:sponsored|paid partnership|advertisement|skip ads?|shop now|learn more|install now|visit advertiser)\b",
    re.IGNORECASE,
)
_AD_PREFIX_RE = re.compile(
    r"^(?:sponsored\b|paid partnership\b|advertisement\b|skip ads?\b|ad(?:\s+\d+(?:\s+of\s+\d+)?)?$)",
    re.IGNORECASE,
)
_PHOTO_RE = re.compile(
    r"\b(?:photo mode|photo carousel|image attachment|photo by|swipe to see more photos|community post|poll)\b"
    r"|slide\s+\d+\s*(?:of|/)\s*\d+",
    re.IGNORECASE,
)
_LIVE_BADGE_RE = re.compile(
    r"\b(?:tap to watch live|watch live|live now|join live|tap to enter live|live video|live room|live preview|live chat|watching now)\b",
    re.IGNORECASE,
)
_COUNT_OR_TIME_RE = re.compile(
    r"^(?:[\d.,]+\s*[kmb]?|\d{1,2}:\d{2}(?:\s*/\s*\d{1,2}:\d{2})?)$",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]")

_BLOCKER_IDS: tuple[str, ...] = (
    ":id/search_query",
    ":id/search_edit_text",
    ":id/action_bar_search_edit_text",
    ":id/layout_comment_thread_edittext_multiline",
    ":id/erj",
    ":id/reel_playback_loading_spinner",
    ":id/immersive_live_preview_player",
    ":id/play_pause_button",
    ":id/player_control_play_pause_replay_button",
    ":id/profile_tab_icon_view",
    ":id/profile_header_container",
    ":id/photo_mode",
    ":id/ad_badge",
)
_BLOCKER_LABELS: frozenset[str] = frozenset(
    {
        "add a comment",
        "add comment",
        "join the conversation",
        "edit profile",
        "view channel",
        "edit channel",
        "tiktok studio",
        "settings and privacy",
        "balance",
        "search results",
        "related reels",
        "suggested reels",
        "up next",
        "please wait",
        "instagram home feed",
        "i'm not interested in this ad.",
        "i'm interested in this ad.",
    }
)
_CHROME_WORDS: frozenset[str] = frozenset(
    {
        "follow",
        "following",
        "subscribe",
        "subscribed",
        "like",
        "likes",
        "liked",
        "dislike",
        "comment",
        "comments",
        "share",
        "shares",
        "save",
        "saved",
        "bookmark",
        "remix",
        "more",
        "see",
        "less",
        "reels",
        "reel",
        "shorts",
        "short",
        "for",
        "you",
        "home",
        "profile",
        "search",
        "explore",
        "audio",
        "original",
        "sound",
        "music",
        "sponsored",
        "ad",
        "live",
        "video",
        "videos",
        "play",
        "pause",
        "back",
        "next",
        "unknown",
        "user",
    }
)
_CAPTION_RESOURCE_IDS: tuple[str, ...] = (
    ":id/clips_caption_text",
    ":id/clips_caption_component",
    ":id/clips_caption_text_view",
    ":id/caption_text_view",
    ":id/igds_text_footer",
    ":id/desc",
)


def handle_verified_for_vtubers(spec: Any, verified_handle: str | None) -> bool:
    """True when ``verified_handle`` matches the expected vtubers User 11 handle for ``spec.platform``."""
    expected = VTUBERS_HANDLES.get(str(getattr(spec, "platform", "") or "").strip().lower(), "")
    if not expected:
        return False
    actual = norm_handle(verified_handle or "")
    if not actual or actual != expected:
        return False
    declared = str(getattr(spec, "account_handle", "") or "").strip()
    if declared and norm_handle(declared) != expected:
        return False
    return True


def is_vtubers_nightly_spec(spec: Any) -> bool:
    """True only for exact vtubers brand ID on User 11 for a supported app, non-test."""
    return (
        str(getattr(spec, "brand_id", "") or "") == VTUBERS_BRAND_ID
        and getattr(spec, "user", None) == VTUBERS_USER
        and str(getattr(spec, "platform", "") or "").strip().lower() in VTUBERS_HANDLES
        and not bool(getattr(spec, "test_mode", False))
    )


def is_vtubers_nightly_eligible(
    spec: Any,
    *,
    is_fake: bool = False,
    is_build: bool = False,
    verified_handle: str | None = None,
    outcome: str | None = None,
) -> bool:
    """Strict eligibility gate for passive nightly vtubers organic feed reporting."""
    if not is_vtubers_nightly_spec(spec):
        return False
    if is_fake or is_build:
        return False
    if outcome is not None and outcome != "done":
        return False
    return handle_verified_for_vtubers(spec, verified_handle)


def _clean_text(value: str) -> str:
    return " ".join(strip_bidi(value or "").replace("\xa0", " ").split()).strip()


def _clean_caption(caption: str) -> str:
    cleaned = _clean_text(caption)
    cleaned = re.sub(r"(?:\s*[.\u2026]+)?\s*\bsee more$", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s*[.\u2026]+$", "", cleaned).strip()
    return cleaned


def _is_valid_creator(creator: str, own_handles: set[str]) -> bool:
    cleaned = _clean_text(creator)
    if not cleaned:
        return False
    if _AD_PREFIX_RE.match(cleaned):
        return False
    handle = norm_handle(cleaned)
    if len(handle) < 2 or not _ALNUM_RE.search(handle):
        return False
    if handle in _CHROME_WORDS:
        return False
    if is_own_account(handle, own_handles):
        return False
    return True


def _is_meaningful_caption(caption: str, creator: str) -> bool:
    cleaned = _clean_caption(caption)
    if not cleaned:
        return False
    if _AD_PREFIX_RE.match(cleaned) or _COUNT_OR_TIME_RE.match(cleaned):
        return False
    if norm_handle(cleaned) == norm_handle(creator) or cleaned.casefold() == _clean_text(creator).casefold():
        return False
    cjk_chars = _CJK_RE.findall(cleaned)
    if len(cjk_chars) >= 2:
        return True
    alnum_chars = _ALNUM_RE.findall(cleaned)
    if len(alnum_chars) < 3:
        return False
    words = [w.casefold() for w in re.findall(r"[A-Za-z0-9]+", cleaned)]
    meaningful_words = [w for w in words if w not in _CHROME_WORDS and not w.isdigit()]
    return bool(meaningful_words)


def _has_active_organic_feed_context(
    platform: str,
    app_els: list[Element],
    screen_size: tuple[int, int],
    *,
    creator: str,
    caption: str,
) -> bool:
    """Require active organic feed context + real current player + absence of ad/live/photo/chrome/search/profile."""
    if not app_els:
        return False
    _, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2400)

    # Top-bar Back / Navigate up indicates a pushed screen (search, profile, channel, related), never the organic tab.
    for el in app_els:
        if el.bounds[1] < height * 0.22 and (el.says("Back") or el.says("Navigate up")):
            return False
        if el.resource_id and el.resource_id.endswith(_BLOCKER_IDS):
            return False

    creator_cf = _clean_text(creator).casefold()
    caption_cf = _clean_text(caption).casefold()
    chrome_texts: list[str] = []
    for el in app_els:
        is_caption_node = bool(el.resource_id and el.resource_id.endswith(_CAPTION_RESOURCE_IDS))
        for raw in (el.text, el.desc):
            val = _clean_text(raw)
            if not val:
                continue
            low = val.casefold()
            if low in _BLOCKER_LABELS or low.startswith("more from "):
                return False
            if is_caption_node or (caption_cf and low == caption_cf) or (creator_cf and low == creator_cf):
                continue
            chrome_texts.append(val)

    chrome_blob = " ".join(chrome_texts)
    if _AD_RE.search(chrome_blob) or _PHOTO_RE.search(chrome_blob) or _LIVE_BADGE_RE.search(chrome_blob):
        return False
    if is_live_overlay_text(chrome_blob):
        return False

    if platform == "instagram":
        if not is_real_video_player("instagram", app_els):
            return False
        bottom = [e for e in app_els if e.bounds[1] >= height * 0.75]
        if any(
            e.selected and any(e.says(tab) for tab in ("Home", "Search and explore", "Profile", "Create"))
            for e in bottom
        ):
            return False
        reels_bottom_selected = any(e.says("Reels") and e.selected for e in bottom)
        reels_top_header = any(e.bounds[1] < height * 0.22 and e.says("Reels") for e in app_els)
        return reels_bottom_selected or reels_top_header

    if platform == "tiktok":
        if not is_real_video_player("tiktok", app_els):
            return False
        top = [e for e in app_els if e.bounds[1] < height * 0.25]
        bottom = [e for e in app_els if e.bounds[1] >= height * 0.78]
        other_top = ("Following", "Friends", "Explore", "Shop", "LIVE", "Nearby", "STEM")
        if any(e.selected and any(e.says(tab) for tab in other_top) for e in top):
            return False
        if any(e.selected and any(e.says(tab) for tab in ("Friends", "Inbox", "Profile", "Shop")) for e in bottom):
            return False
        for_you_tabs = [e for e in top if e.says("For You")]
        if not for_you_tabs:
            return False
        any_top_selected = any(e.selected for e in top)
        if any_top_selected and not any(e.selected for e in for_you_tabs):
            return False
        return True

    if platform == "youtube":
        if not is_real_video_player("youtube", app_els, long_form=False):
            return False
        # Reject channel tab headers in upper/mid screen.
        if any(
            height * 0.08 <= e.bounds[1] <= height * 0.75
            and any(e.says(tab) for tab in ("Videos", "Playlists", "Community"))
            for e in app_els
        ):
            return False
        bottom = [e for e in app_els if e.bounds[1] >= height * 0.78]
        if any(e.selected and any(e.says(tab) for tab in ("Home", "Subscriptions", "You")) for e in bottom):
            return False
        shorts_tabs = [e for e in bottom if e.says("Shorts")]
        if not shorts_tabs:
            return False
        any_bottom_selected = any(e.selected for e in bottom)
        if any_bottom_selected and not any(e.selected for e in shorts_tabs):
            return False
        return True

    return False


@dataclass(frozen=True)
class OrganicFeedItem:
    item_id: str
    creator: str
    caption: str
    niche: bool


class OrganicFeedCollector:
    """Collects the first ``limit`` distinct eligible organic feed items without selection bias."""

    def __init__(
        self,
        spec: Any,
        brand_ref: str,
        *,
        own_handles: set[str] | frozenset[str] = frozenset(),
        limit: int = MAX_ORGANIC_ITEMS,
    ) -> None:
        self.spec = spec
        self.platform = str(getattr(spec, "platform", "") or "").strip().lower()
        self.brand_ref = brand_ref
        self.limit = max(1, int(limit))
        expected = VTUBERS_HANDLES.get(self.platform, "")
        self.own_handles: set[str] = {
            norm_handle(h)
            for h in (*own_handles, getattr(spec, "account_handle", ""), expected)
            if norm_handle(h)
        }
        self._seen_ids: set[str] = set()
        self.items: list[OrganicFeedItem] = []

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def hits(self) -> int:
        return sum(1 for item in self.items if item.niche)

    def observe(
        self,
        elements: list[Element],
        *,
        creator: str,
        caption: str,
        screen_size: tuple[int, int] = (1080, 2400),
        image_reason: str = "",
        image_dhash: str = "",
    ) -> bool:
        """Evaluate one already-read organic feed frame. Returns True if newly recorded."""
        if len(self.items) >= self.limit:
            return False
        app_els = filter_app_elements(elements)
        resolved_creator = _clean_text(creator)
        resolved_caption = _clean_caption(caption)

        if self.platform == "instagram":
            from .instagram import _reel_caption, reel_authors

            authors = reel_authors(app_els)
            if not authors:
                return False
            resolved_creator = authors[0]
            has_caption_node = any(
                el.resource_id and el.resource_id.endswith(_CAPTION_RESOURCE_IDS)
                for el in app_els
            )
            ig_caption = _reel_caption(app_els, resolved_creator)
            resolved_caption = _clean_caption(ig_caption if has_caption_node else (ig_caption or resolved_caption))

        if not _has_active_organic_feed_context(
            self.platform,
            app_els,
            screen_size,
            creator=resolved_creator,
            caption=resolved_caption,
        ):
            return False
        if not _is_valid_creator(resolved_creator, self.own_handles):
            return False
        clean_image_reason = _clean_text(image_reason)
        if not clean_image_reason and not _is_meaningful_caption(resolved_caption, resolved_creator):
            return False

        if resolved_caption:
            id_basis = resolved_caption
        else:
            clean_hash = _clean_text(image_dhash)
            if clean_hash:
                id_basis = f"img:{clean_hash}"
            else:
                el_sig = "#".join(
                    f"{e.resource_id}|{e.text}|{e.desc}|{e.bounds}"
                    for e in app_els
                    if e.text or e.desc or e.resource_id
                )
                id_basis = f"img:{hashlib.sha256(f'{clean_image_reason}|{el_sig}'.encode('utf-8')).hexdigest()[:16]}"

        item_id = stable_target_id(self.platform, resolved_creator, id_basis)
        if not item_id or item_id in self._seen_ids:
            return False

        self._seen_ids.add(item_id)
        sig = extract_niche_signals(
            self.platform,
            app_els,
            creator=resolved_creator,
            caption=resolved_caption,
            screen_size=screen_size,
        )
        niche_text = sig.text or f"{resolved_creator} {resolved_caption}".strip()
        niche = bool(clean_image_reason) or bool(
            creators.is_niche(
                niche_text,
                self.brand_ref,
                getattr(self.spec, "niche_keywords", set()),
                creator_handle=sig.primary_handle or resolved_creator,
                ocr_text=sig.ocr_text,
            )
        )
        self.items.append(
            OrganicFeedItem(
                item_id=item_id,
                creator=resolved_creator,
                caption=resolved_caption,
                niche=niche,
            )
        )
        return True


def get_organic_feed_collector(driver: Any) -> OrganicFeedCollector | None:
    """Return the passive organic feed collector attached to ``driver``, if any."""
    collector = getattr(driver, _COLLECTOR_ATTR, None)
    return collector if isinstance(collector, OrganicFeedCollector) else None


def observe_organic_feed_item(
    driver: Any,
    *,
    platform: str,
    elements: list[Element],
    creator: str,
    caption: str,
    screen_size: tuple[int, int] = (1080, 2400),
    image_reason: str = "",
    image_dhash: str = "",
) -> bool:
    """Passively record one already-read organic feed item for eligible vtubers User 11 runs.

    Does zero extra UI reads or phone actions, and is a no-op for other brands, fake/test/build runs.
    """
    spec = getattr(driver, "spec", None)
    if spec is None or not is_vtubers_nightly_spec(spec):
        return False
    if str(getattr(spec, "platform", "") or "").strip().lower() != platform:
        return False
    if isinstance(getattr(driver, "phone", None), FakePhone) or build_mode():
        return False

    collector = get_organic_feed_collector(driver)
    if collector is None:
        own = set(getattr(spec, "own_handles", ()) or ())
        if getattr(driver, "handle", None):
            own.add(str(driver.handle))
        collector = OrganicFeedCollector(spec, driver.brand_ref(), own_handles=own)
        setattr(driver, _COLLECTOR_ATTR, collector)
    return collector.observe(
        elements,
        creator=creator,
        caption=caption,
        screen_size=screen_size,
        image_reason=image_reason,
        image_dhash=image_dhash,
    )


def build_passive_feed_niche(
    collector: OrganicFeedCollector | None,
    *,
    spec: Any,
    driver: Any,
    day_index_provided: bool = True,
) -> dict[str, Any]:
    """Build ClipMaker-compatible ``feed_niche`` summary dict for passive nightly reporting."""
    platform = str(getattr(spec, "platform", "") or "").strip().lower()
    hits = collector.hits if collector is not None else 0
    total = collector.total if collector is not None else 0
    pct = round(100.0 * hits / total, 1) if total > 0 else None
    status = "ok" if total > 0 else "unavailable"
    wall_fn = getattr(driver, "wall_clock", None)
    now_dt = wall_fn() if callable(wall_fn) else datetime.now(WIB)
    observed_wib_date = now_dt.astimezone(WIB).strftime("%Y-%m-%d")
    day_index = int(spec.day_index) if day_index_provided and getattr(spec, "day_index", None) is not None else None
    return {
        "hits": hits,
        "total": total,
        "pct": pct,
        "status": status,
        "observed_wib_date": observed_wib_date,
        "source": SOURCE_BY_APP.get(platform, f"{platform}_organic"),
        "day_index": day_index,
    }

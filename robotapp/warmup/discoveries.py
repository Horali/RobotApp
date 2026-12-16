"""Close-to-niche discovery extraction and bridge reporting (never acted on unvetted).

Reads candidate creator names, hashtags, Instagram "Suggested for you" accounts,
and TikTok/YouTube "Others searched for" phrases from screens already verified as
in-niche, and sends them to ``POST /v1/brands/{id}/discoveries`` (or
``data/bridge_outbox.jsonl`` when the bridge is down).

Hard rule: discoveries are NEVER added to local search queries, allowlists, or
niche keywords on the phone. Only the ClipMaker bridge + Sonnet vetting promotes
them into a future search plan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterable

from ..ui import Element
from ..window import WIB
from .base import filter_app_elements
from .plan import OFF_LIMITS_BRANDS, is_own_account, norm_handle
from .search_budget import normalize_app
from .search_plan import SearchPlanBridgeClient, VALID_DISCOVERY_KINDS, VALID_DISCOVERY_WHERES, norm_query_text
from .seed_steer import strip_bidi

MAX_DISCOVERIES_PER_SESSION = 20

_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]{3,40})")
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.])@([A-Za-z0-9][A-Za-z0-9_.]{2,30})")
_HANDLE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.]{2,30}$")
_COUNT_OR_TIME_RE = re.compile(
    r"^(?:[\d.,]+\s*[kmb%]?(?:\s*(?:followers?|following|posts?|views?|likes?|videos?))?|"
    r"\d{1,2}:\d{2}(?::\d{2})?)$",
    re.IGNORECASE,
)

_GENERIC_HASHTAGS = frozenset(
    {
        "fyp",
        "foryou",
        "foryoupage",
        "viral",
        "trending",
        "shorts",
        "short",
        "reels",
        "reel",
        "explore",
        "explorepage",
        "instagood",
        "instagram",
        "tiktok",
        "youtube",
        "youtubeshorts",
        "funny",
        "comedy",
        "clips",
        "clip",
        "edit",
        "edits",
        "video",
        "videos",
        "meme",
        "memes",
        "live",
        "gaming",
        "gamer",
        "stream",
        "streamer",
        "highlights",
        "moments",
        "subscribe",
        "follow",
        "like",
        "xyzbca",
        "blowthisup",
        "relatable",
        "daily",
    }
)

_UI_CHROME_STOPWORDS = frozenset(
    {
        "follow",
        "following",
        "follow back",
        "requested",
        "subscribe",
        "subscribed",
        "message",
        "email",
        "see all",
        "view all",
        "see more",
        "see less",
        "more",
        "dismiss",
        "close",
        "cancel",
        "back",
        "home",
        "reels",
        "shorts",
        "videos",
        "users",
        "accounts",
        "top",
        "live",
        "shop",
        "audio",
        "places",
        "tags",
        "for you",
        "channels",
        "playlists",
        "posts",
        "profile",
        "search",
        "clear",
        "feedback",
        "report",
        "not interested",
        "suggested for you",
        "similar accounts",
        "others searched for",
        "related searches",
        "people also searched for",
        "sponsored",
        "ad",
        "original sound",
        "original audio",
    }
)

_SUGGESTED_HEADERS = ("suggested for you", "similar accounts")
_OTHERS_SEARCHED_HEADERS = (
    "others searched for",
    "related searches",
    "people also searched for",
    "searches related to",
)


@dataclass(frozen=True)
class DiscoveryCandidate:
    kind: str  # creator | topic | hashtag
    text: str
    where: str  # title | suggested_accounts | others_searched | channel | caption


def _clean_text(value: str | None) -> str:
    return " ".join(strip_bidi(value or "").replace("\xa0", " ").split()).strip()


def _is_valid_creator_name(raw: str, own_handles: set[str] | frozenset[str]) -> str:
    cleaned = _clean_text(raw)
    if not cleaned:
        return ""
    low = cleaned.casefold()
    if low in _UI_CHROME_STOPWORDS or _COUNT_OR_TIME_RE.match(cleaned):
        return ""
    if low.startswith(("followed by ", "suggested ", "sponsored", "view ", "tap to ", "reel by ")):
        return ""
    handle = norm_handle(cleaned)
    if len(handle) < 3 or len(handle) > 40:
        return ""
    if handle in _UI_CHROME_STOPWORDS or is_own_account(handle, own_handles):
        return ""
    if not any(ch.isalnum() for ch in handle):
        return ""
    return handle


def _is_valid_topic(raw: str, *, current_query: str = "") -> str:
    cleaned = _clean_text(raw)
    cleaned = re.sub(r"^search\s*[·•:\"]?\s*", "", cleaned, flags=re.IGNORECASE).strip(' "\'….')
    if not (3 <= len(cleaned) <= 55):
        return ""
    low = cleaned.casefold()
    if low in _UI_CHROME_STOPWORDS or _COUNT_OR_TIME_RE.match(cleaned):
        return ""
    if current_query and norm_query_text(cleaned) == norm_query_text(current_query):
        return ""
    if low.startswith(("followed by ", "watch ", "tap to ", "view ", "http://", "https://")):
        return ""
    words = cleaned.split()
    if len(words) > 7:
        return ""
    if not any(ch.isalpha() for ch in cleaned):
        return ""
    return cleaned


def extract_niche_video_discoveries(
    platform: str,
    *,
    creator: str = "",
    title_or_caption: str = "",
    search_topic: str = "",
    own_handles: Iterable[str] = (),
    max_items: int = 5,
) -> list[DiscoveryCandidate]:
    """Extract close-to-niche creator, hashtag, and topic pill discoveries from a niche-verified video."""
    norm_plat = normalize_app(platform)
    own = {norm_handle(h) for h in own_handles if norm_handle(h)}
    out: list[DiscoveryCandidate] = []
    seen: set[tuple[str, str]] = set()

    def _add(kind: str, text: str, where: str) -> None:
        if len(out) >= max_items:
            return
        key = (kind, norm_query_text(text))
        if key in seen or not text:
            return
        seen.add(key)
        out.append(DiscoveryCandidate(kind=kind, text=text, where=where))

    clean_creator = _is_valid_creator_name(creator, own)
    if clean_creator:
        _add("creator", clean_creator, "channel")

    text_where = "title" if norm_plat == "youtube" else "caption"
    raw_text = _clean_text(title_or_caption)
    if raw_text:
        for m in _MENTION_RE.finditer(raw_text):
            mh = _is_valid_creator_name(m.group(1), own)
            if mh:
                _add("creator", mh, text_where)
        for m in _HASHTAG_RE.finditer(raw_text):
            tag = m.group(1).strip("_").lower()
            if len(tag) >= 3 and tag not in _GENERIC_HASHTAGS and not tag.isdigit():
                _add("hashtag", f"#{tag}", text_where)

    if search_topic:
        topic_where = "others_searched" if norm_plat == "tiktok" else "title"
        clean_topic = _is_valid_topic(search_topic)
        if clean_topic:
            _add("topic", clean_topic, topic_where)

    return out


def extract_ig_suggested_accounts(
    elements: list[Element],
    *,
    own_handles: Iterable[str] = (),
    current_handle: str = "",
    screen_size: tuple[int, int] = (1080, 2400),
    max_items: int = 5,
) -> list[DiscoveryCandidate]:
    """Read Instagram 'Suggested for you' / 'Similar accounts' usernames on a niche creator profile."""
    app_els = filter_app_elements(elements)
    if not app_els:
        return []
    _, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2400)
    header = next(
        (
            e
            for e in app_els
            if any(_clean_text(v).casefold().startswith(_SUGGESTED_HEADERS) for v in (e.text, e.desc) if v)
        ),
        None,
    )
    if header is None:
        return []

    own = {norm_handle(h) for h in own_handles if norm_handle(h)}
    cur_norm = norm_handle(current_handle)
    min_y = header.bounds[1]
    max_y = min(int(height * 0.88), header.bounds[3] + int(height * 0.42))

    out: list[DiscoveryCandidate] = []
    seen: set[str] = set()
    for e in sorted(app_els, key=lambda el: (el.bounds[1], el.bounds[0])):
        if e is header or not (min_y < e.bounds[1] <= max_y):
            continue
        rid = e.resource_id or ""
        raw_val = _clean_text(e.text or e.desc)
        if not raw_val:
            continue
        # Strip IG accessibility wrappers like "Profile picture of <handle>" or "<handle>, Suggested for you".
        m_pic = re.match(r"^profile\s+picture\s+of\s+([A-Za-z0-9_.]+)$", raw_val, re.IGNORECASE)
        if m_pic:
            raw_val = m_pic.group(1)
        elif "," in raw_val and "suggested" in raw_val.casefold():
            raw_val = raw_val.split(",", 1)[0].strip()

        is_username_node = rid.endswith(
            (
                ":id/row_user_username",
                ":id/suggested_entity_card_name",
                ":id/recommended_user_card_username",
                ":id/username",
            )
        )
        if not is_username_node and not _HANDLE_TOKEN_RE.fullmatch(raw_val.lstrip("@")):
            continue
        cand = _is_valid_creator_name(raw_val, own)
        if not cand or cand == cur_norm or cand in seen:
            continue
        seen.add(cand)
        out.append(DiscoveryCandidate(kind="creator", text=cand, where="suggested_accounts"))
        if len(out) >= max_items:
            break
    return out


def extract_others_searched(
    elements: list[Element],
    *,
    platform: str,
    current_query: str = "",
    screen_size: tuple[int, int] = (1080, 2400),
    max_items: int = 5,
) -> list[DiscoveryCandidate]:
    """Read TikTok/YouTube 'Others searched for' / 'Related searches' phrases from search results."""
    normalize_app(platform)
    app_els = filter_app_elements(elements)
    if not app_els:
        return []
    _, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2400)
    header = next(
        (
            e
            for e in app_els
            if any(_clean_text(v).casefold().startswith(_OTHERS_SEARCHED_HEADERS) for v in (e.text, e.desc) if v)
        ),
        None,
    )
    if header is None:
        return []

    min_y = header.bounds[1]
    max_y = min(int(height * 0.88), header.bounds[3] + int(height * 0.38))
    out: list[DiscoveryCandidate] = []
    seen: set[str] = set()
    for e in sorted(app_els, key=lambda el: (el.bounds[1], el.bounds[0])):
        if e is header or not (min_y < e.bounds[1] <= max_y):
            continue
        if (e.bounds[3] - e.bounds[1]) > int(height * 0.14):
            continue
        raw = _clean_text(e.text or e.desc)
        topic = _is_valid_topic(raw, current_query=current_query)
        if not topic:
            continue
        nt = norm_query_text(topic)
        if nt in seen:
            continue
        seen.add(nt)
        out.append(DiscoveryCandidate(kind="topic", text=topic, where="others_searched"))
        if len(out) >= max_items:
            break
    return out


class DiscoveryReporter:
    """Session-scoped deduped & bounded bridge reporter for close-to-niche discoveries."""

    def __init__(
        self,
        *,
        brand_id: str,
        app: str,
        client: SearchPlanBridgeClient | None = None,
        emit: Callable[[dict[str, Any]], None] | None = None,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(WIB),
        max_per_session: int = MAX_DISCOVERIES_PER_SESSION,
    ) -> None:
        self.brand_id = (brand_id or "").strip()
        self.app = normalize_app(app)
        self.client = client
        self.emit = emit
        self.wall_clock = wall_clock
        self.max_per_session = max(1, int(max_per_session))
        self._seen: set[tuple[str, str]] = set()
        self.reported: list[dict[str, Any]] = []

    def report(
        self,
        candidates: Iterable[DiscoveryCandidate],
        *,
        query_id: str | None = None,
    ) -> int:
        """Send deduped discoveries to the bridge (or outbox). Returns number of newly reported items."""
        if not self.brand_id or self.brand_id.lower() in OFF_LIMITS_BRANDS:
            return 0
        count = 0
        now_dt = self.wall_clock()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=WIB)
        ts = now_dt.astimezone(WIB).isoformat(timespec="seconds")

        for cand in candidates:
            if len(self.reported) >= self.max_per_session:
                break
            if cand.kind not in VALID_DISCOVERY_KINDS or cand.where not in VALID_DISCOVERY_WHERES:
                continue
            text = _clean_text(cand.text)
            if not text:
                continue
            key = (cand.kind, norm_query_text(text))
            if key in self._seen:
                continue
            self._seen.add(key)

            sent = False
            if self.client is not None:
                sent = self.client.post_discovery(
                    self.brand_id,
                    app=self.app,
                    kind=cand.kind,
                    text=text,
                    where=cand.where,
                    query_id=query_id,
                    ts=ts,
                )
            rec = {
                "app": self.app,
                "kind": cand.kind,
                "text": text,
                "where": cand.where,
                "query_id": query_id,
                "ts": ts,
                "sent": sent,
            }
            self.reported.append(rec)
            if self.emit is not None:
                self.emit({"t": "discovery", **rec})
            count += 1
        return count

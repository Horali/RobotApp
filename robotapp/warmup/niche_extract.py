"""Extract all on-screen text signals for zero-AI niche matching across IG, TT, and YT."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..ui import Element
from .base import filter_app_elements
from .seed_steer import strip_bidi

_FOLLOW_PREFIX_RE = re.compile(r"^follow\s+", re.I)
_IG_NOISE_AUDIO_RE = re.compile(r"^(?:template from\b|original audio$)", re.I)
_TT_PSC_HANDLE_RE = re.compile(r"original sound\s*-\s*([a-z0-9_.]+)\s+by\b", re.I)
_TT_SOUND_PREFIX_RE = re.compile(r"^(?:sound:\s*)?(?:original sound\s*-\s*|original sound\s+by\s+)?", re.I)
_TT_PTM_PREFIX_RE = re.compile(r"^(?:contains:\s*|original sound\s*-\s*)?", re.I)
_TT_SEARCH_PREFIX_RE = re.compile(r"^search\s*[·:]?\s*", re.I)
_TT_NOISE_AUDIO = frozenset({"original sound", "promoted music"})
_YT_SEARCH_PILL_RE = re.compile(r'^search\s*["\'](.+?)["\']?\.{0,3}$', re.I)
_YT_HANDLE_RE = re.compile(r"(?:^|\s)(@[A-Za-z0-9._-]+)")
_YT_DURATION_RE = re.compile(r"^\d+\s+minutes?\s+\d+\s+seconds?\s+of\s+\d+\s+minutes?", re.I)
_YT_CHROME_IGNORE = frozenset(
    {
        "subscribe",
        "subscribed",
        "tap to watch live",
        "use template",
        "remix this scene",
        "add me to this scene",
        "see more videos using this sound",
        "save",
        "share",
        "remix",
        "like",
        "dislike",
        "comments",
        "home",
        "shorts",
        "create",
        "you",
        "please wait",
        "more actions",
        "search",
    }
)


def _clean(value: str | None) -> str:
    return " ".join(strip_bidi(value or "").replace("\xa0", " ").split()).strip()


def _dedupe(items: list[str]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        val = _clean(raw)
        if not val:
            continue
        key = val.casefold()
        if key not in seen:
            seen.add(key)
            out.append(val)
    return tuple(out)


@dataclass(frozen=True)
class NicheSignals:
    """All readable creator, audio, search-pill, and caption signals from one screen."""

    handles: tuple[str, ...] = ()
    display_name: str = ""
    audio: str = ""
    search_topic: str = ""
    caption: str = ""
    extra: tuple[str, ...] = ()

    @property
    def primary_handle(self) -> str:
        return self.handles[0] if self.handles else ""

    @property
    def text(self) -> str:
        parts = _dedupe(
            [
                *self.handles,
                self.display_name,
                self.audio,
                self.search_topic,
                self.caption,
                *self.extra,
            ]
        )
        return " ".join(parts)


def _extract_instagram_signals(
    app_els: list[Element],
    *,
    creator: str,
    caption: str,
    screen_size: tuple[int, int],
) -> NicheSignals:
    from .instagram import _reel_caption, reel_authors

    width, _ = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    authors = reel_authors(app_els)
    clean_creator = _clean(creator)
    handles = _dedupe(list(authors) if authors else ([clean_creator] if clean_creator else []))

    display_name = ""
    for e in app_els:
        if e.resource_id.endswith(":id/inline_follow_button"):
            desc = _clean(e.desc or e.text)
            if desc and _FOLLOW_PREFIX_RE.match(desc):
                display_name = _FOLLOW_PREFIX_RE.sub("", desc).strip()
                break

    audio = ""
    author_y2 = next(
        (e.bounds[3] for e in app_els if e.resource_id.endswith(":id/clips_author_username")),
        0,
    )
    if author_y2:
        for e in app_els:
            if e.resource_id:
                continue
            if (
                width * 0.10 <= e.bounds[0] <= width * 0.28
                and author_y2 - 8 <= e.bounds[1] <= author_y2 + 65
                and e.bounds[2] < width * 0.85
            ):
                val = _clean(e.desc or e.text)
                if val and not _IG_NOISE_AUDIO_RE.match(val):
                    audio = val
                    break

    resolved_caption = _clean(caption)
    if not resolved_caption and handles:
        resolved_caption = _clean(_reel_caption(app_els, handles[0]))
    return NicheSignals(
        handles=handles,
        display_name=display_name,
        audio=audio,
        caption=resolved_caption,
    )


def _extract_tiktok_signals(
    app_els: list[Element],
    *,
    creator: str,
    caption: str,
) -> NicheSignals:
    # Explicitly ignore :id/tv_upvote ("<user> reposted") so off-niche reposts never false-match.
    title_txt = next(
        (_clean(e.text) for e in app_els if e.resource_id.endswith(":id/title") and _clean(e.text)),
        "",
    )
    clean_creator = _clean(creator)
    display_name = title_txt or clean_creator

    psc_raw = next(
        (_clean(e.desc) for e in app_els if e.resource_id.endswith(":id/psc") and _clean(e.desc)),
        "",
    )
    ptm_raw = next(
        (_clean(e.text) for e in app_els if e.resource_id.endswith(":id/ptm") and _clean(e.text)),
        "",
    )
    vp6_raw = next(
        (_clean(e.text) for e in app_els if e.resource_id.endswith(":id/vp6") and _clean(e.text)),
        "",
    )
    be2_items = [
        _clean(e.text)
        for e in app_els
        if e.resource_id.endswith(":id/be2") and _clean(e.text)
    ]

    handle_candidates: list[str] = []
    if psc_raw:
        m = _TT_PSC_HANDLE_RE.search(psc_raw)
        if m:
            handle_candidates.append(m.group(1))
    if clean_creator and (
        clean_creator.startswith("@") or re.fullmatch(r"[a-z0-9_.]{2,32}", clean_creator, re.I)
    ):
        handle_candidates.append(clean_creator)

    audio_parts: list[str] = []
    if psc_raw:
        cleaned_psc = _TT_SOUND_PREFIX_RE.sub("", psc_raw).strip()
        if cleaned_psc and cleaned_psc.casefold() not in _TT_NOISE_AUDIO:
            audio_parts.append(cleaned_psc)
    if ptm_raw:
        cleaned_ptm = _TT_PTM_PREFIX_RE.sub("", ptm_raw).strip()
        if cleaned_ptm and cleaned_ptm.casefold() not in _TT_NOISE_AUDIO:
            audio_parts.append(cleaned_ptm)

    search_topic = _TT_SEARCH_PREFIX_RE.sub("", vp6_raw).strip() if vp6_raw else ""

    resolved_caption = _clean(caption)
    if not resolved_caption:
        desc_parts = [
            _clean(e.text or e.desc)
            for e in app_els
            if e.resource_id.endswith(":id/desc") and _clean(e.text or e.desc)
        ]
        resolved_caption = " ".join(desc_parts)

    return NicheSignals(
        handles=_dedupe(handle_candidates),
        display_name=display_name,
        audio=" ".join(_dedupe(audio_parts)),
        search_topic=search_topic,
        caption=resolved_caption,
        extra=_dedupe(be2_items),
    )


def _extract_youtube_signals(
    app_els: list[Element],
    *,
    creator: str,
    caption: str,
    screen_size: tuple[int, int],
) -> NicheSignals:
    width, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    clean_creator = _clean(creator)
    clean_caption = _clean(caption)

    handle_candidates: list[str] = []
    if clean_creator:
        handle_candidates.append(clean_creator)
    search_topics: list[str] = []
    extra_lines: list[str] = []
    display_name = ""

    for e in app_els:
        if e.resource_id.endswith(":id/reel_playback_loading_spinner"):
            continue
        val = _clean(e.text or e.desc)
        if not val:
            continue
        low = val.casefold()
        if e.bounds[0] < width * 0.85 and height * 0.58 <= e.bounds[1] <= height * 0.92:
            for raw in (_clean(e.text), _clean(e.desc)):
                if not raw:
                    continue
                if (mh := _YT_HANDLE_RE.search(raw)):
                    tok = mh.group(1).rstrip(".,")
                    if len(tok) > 1:
                        handle_candidates.append(tok)
                for prefix in ("go to channel ", "subscribe to "):
                    if raw.casefold().startswith(prefix):
                        name = raw[len(prefix) :].rstrip(".").strip()
                        if name and not display_name and not name.startswith("@"):
                            display_name = name
                if (ms := _YT_SEARCH_PILL_RE.match(raw)):
                    search_topics.append(ms.group(1).strip())

        if (
            e.bounds[0] < width * 0.82
            and height * 0.68 <= e.bounds[1] <= height * 0.92
            and low not in _YT_CHROME_IGNORE
            and not low.startswith(("go to channel ", "subscribe to "))
            and not _YT_SEARCH_PILL_RE.match(val)
            and not _YT_DURATION_RE.match(val)
            and val.casefold() not in {clean_creator.casefold(), clean_caption.casefold()}
        ):
            extra_lines.append(val)

    return NicheSignals(
        handles=_dedupe(handle_candidates),
        display_name=display_name,
        search_topic=" ".join(_dedupe(search_topics)),
        caption=clean_caption,
        extra=_dedupe(extra_lines),
    )


def extract_niche_signals(
    platform: str,
    elements: list[Element],
    *,
    creator: str = "",
    caption: str = "",
    screen_size: tuple[int, int] = (1080, 2460),
) -> NicheSignals:
    """Extract all zero-cost niche signals visible on the current player screen."""
    app_els = filter_app_elements(elements)
    plat = (platform or "").strip().lower()
    if plat == "instagram":
        return _extract_instagram_signals(
            app_els, creator=creator, caption=caption, screen_size=screen_size,
        )
    if plat == "tiktok":
        return _extract_tiktok_signals(app_els, creator=creator, caption=caption)
    if plat == "youtube":
        return _extract_youtube_signals(
            app_els, creator=creator, caption=caption, screen_size=screen_size,
        )
    clean_creator = _clean(creator)
    return NicheSignals(
        handles=(clean_creator,) if clean_creator else (),
        caption=_clean(caption),
    )


def extract_niche_text(
    platform: str,
    elements: list[Element],
    *,
    creator: str = "",
    caption: str = "",
    screen_size: tuple[int, int] = (1080, 2460),
) -> str:
    """Convenience helper returning the combined niche-classification string for ``platform``."""
    return extract_niche_signals(
        platform,
        elements,
        creator=creator,
        caption=caption,
        screen_size=screen_size,
    ).text

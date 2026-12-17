"""Extract all on-screen text signals for zero-AI niche matching across IG, TT, and YT."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..ui import Element
from .base import filter_app_elements
from .seed_steer import strip_bidi

_FOLLOW_PREFIX_RE = re.compile(r"^follow\s+", re.I)
_IG_NOISE_AUDIO_RE = re.compile(
    r"^(?:template from\b|original audio$|meta ai$|followed by\b|liked by\b|reposted by\b|"
    r"saved by\b|suggested for you\b|because you\b|sponsored\b|paid partnership\b)",
    re.I,
)
_IG_FOLLOWED_BY_RE = re.compile(r"^followed by\s+(.+)$", re.I)
_IG_TOPIC_IGNORE_RE = re.compile(
    r"^(?:made with edits|use template|watch full feature|not interested|interested|"
    r"follow\b|following$|followed by\b|liked by\b|reposted by\b|saved by\b|"
    r"suggested for you\b|because you\b|template from\b|meta ai$|sponsored\b|"
    r"paid partnership\b|reels$|friends$|tune$|see more$|see less$|more$|"
    r"profile picture of\b|reel by\b)",
    re.I,
)
_TT_PSC_ORIGINAL_RE = re.compile(r"original sound\s*-\s*([a-z0-9_.]+)\s+by\s+(.+)$", re.I)
_TT_PSC_HANDLE_RE = re.compile(r"original sound\s*-\s*([a-z0-9_.]+)\s+by\b", re.I)
_TT_SOUND_PREFIX_RE = re.compile(r"^(?:sound:\s*)?(?:original sound\s*-\s*|original sound\s+by\s+)?", re.I)
_TT_PTM_PREFIX_RE = re.compile(r"^(?:contains:\s*|original sound\s*-\s*)?", re.I)
_TT_SEARCH_PREFIX_RE = re.compile(r"^search\s*[·:]?\s*", re.I)
_TT_TRUNCATED_RE = re.compile(
    r"(?:[\u2026.]+\u2060?|\s+)more(?:\u2060?\s*[|/]\s*(?:see original|translating\.*))?$",
    re.I,
)
_TT_NOISE_AUDIO = frozenset({"original sound", "promoted music"})
_YT_SEARCH_PILL_RE = re.compile(r'^search\s*["\'](.+?)["\']?\.{0,3}$', re.I)
_YT_HANDLE_RE = re.compile(r"(?:^|\s)(@(?=[\w.-]*[^\W_])[\w.-]+)")
_YT_DURATION_RE = re.compile(r"^\d+\s+minutes?\s+\d+\s+seconds?\s+of\s+\d+\s+minutes?", re.I)
_OCR_COUNT_OR_TIME_RE = re.compile(
    r"^(?:[\d.,]+\s*[kmb%]?|\d{1,2}:\d{2}(?:\s*(?:am|pm|/\s*\d{1,2}:\d{2}))?)$",
    re.I,
)
_OCR_CTA_WATERMARK_RE = re.compile(r"\b(?:subscribe|follow)\s+(?:to\s+)?@[\w.-]+\b", re.I)
_OCR_CHROME_IGNORE = frozenset(
    {
        "subscribe",
        "subscribed",
        "follow",
        "following",
        "like",
        "dislike",
        "comment",
        "comments",
        "share",
        "save",
        "save music",
        "remix",
        "home",
        "shorts",
        "reels",
        "friends",
        "for you",
        "create",
        "you",
        "profile",
        "inbox",
        "shop",
        "search",
        "full screen",
        "fullscreen",
        "see more",
        "see less",
        "more",
        "hide",
        "sponsored",
        "original audio",
        "original sound",
        "use template",
        "made with edits",
        "meta ai",
        "add comment",
        "please wait",
    }
)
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
        "save music",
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


def _loose_name_key(value: str) -> str:
    cleaned = _clean(value).rstrip(".…").strip().casefold()
    return re.sub(r"[^a-z0-9\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+", "", cleaned)


def _tt_sound_owned_by_creator(sound_owner: str, title_display: str, sound_handle: str) -> bool:
    """True when a TikTok ``original sound - <handle> by <owner>`` belongs to the video's creator."""
    raw_title = (title_display or "").strip()
    if not raw_title:
        return False
    title_key = _loose_name_key(raw_title)
    if not title_key:
        # Fail closed for symbol/emoji-only display names (e.g. ".." or "....") so stranger sounds never hijack handles.
        return False
    owner_key = _loose_name_key(sound_owner)
    handle_key = _loose_name_key(sound_handle)
    for cand in (owner_key, handle_key):
        if not cand:
            continue
        if cand == title_key:
            return True
        if len(cand) >= 6 and len(title_key) >= 6 and (
            title_key.startswith(cand) or cand.startswith(title_key)
        ):
            return True
    return False


def _extract_ocr_canvas_text(
    app_els: list[Element],
    *,
    width: int,
    height: int,
    min_y_ratio: float = 0.08,
    max_y_ratio: float = 0.84,
    strip_cta_watermarks: bool = True,
) -> str:
    """Collect cleaned ``vision:ocr`` text lines from the video canvas (excluding chrome & CTA watermarks)."""
    lines: list[str] = []
    for e in app_els:
        if e.resource_id != "vision:ocr":
            continue
        if e.bounds[0] >= width * 0.88:
            continue
        if not (height * min_y_ratio <= e.bounds[1] <= height * max_y_ratio):
            continue
        val = _clean(e.text or e.desc)
        if not val:
            continue
        if strip_cta_watermarks:
            val = _clean(_OCR_CTA_WATERMARK_RE.sub(" ", val))
        if not val or len(val) < 2:
            continue
        low = val.casefold()
        if low in _OCR_CHROME_IGNORE or _OCR_COUNT_OR_TIME_RE.match(val) or _YT_DURATION_RE.match(val):
            continue
        lines.append(val)
    return " ".join(_dedupe(lines))


@dataclass(frozen=True)
class NicheSignals:
    """All readable creator, audio, search-pill, caption, and optional OCR signals from one screen."""

    handles: tuple[str, ...] = ()
    display_name: str = ""
    audio: str = ""
    search_topic: str = ""
    caption: str = ""
    extra: tuple[str, ...] = ()
    ocr_text: str = ""
    hints: tuple[str, ...] = ()
    landscape: bool = False
    truncated: bool = False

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


def merge_niche_signals(base: NicheSignals, newer: NicheSignals) -> NicheSignals:
    """Merge two reads of the same feed item (preserving audio/handles across caption expand or settle)."""
    base_cap = _clean(base.caption)
    new_cap = _clean(newer.caption)
    if len(new_cap) > len(base_cap):
        caption = new_cap
        truncated = newer.truncated
    elif len(base_cap) > len(new_cap):
        caption = base_cap
        truncated = base.truncated and newer.truncated
    else:
        caption = new_cap or base_cap
        truncated = base.truncated and newer.truncated

    display_name = newer.display_name if len(newer.display_name) > len(base.display_name) else (base.display_name or newer.display_name)
    audio = " ".join(_dedupe([base.audio, newer.audio]))
    search_topic = " ".join(_dedupe([base.search_topic, newer.search_topic]))
    ocr_text = " ".join(_dedupe([base.ocr_text, newer.ocr_text]))
    return NicheSignals(
        handles=_dedupe([*base.handles, *newer.handles]),
        display_name=display_name,
        audio=audio,
        search_topic=search_topic,
        caption=caption,
        extra=_dedupe([*base.extra, *newer.extra]),
        ocr_text=ocr_text,
        hints=_dedupe([*base.hints, *newer.hints]),
        landscape=base.landscape or newer.landscape,
        truncated=truncated,
    )


def _extract_instagram_signals(
    app_els: list[Element],
    *,
    creator: str,
    caption: str,
    screen_size: tuple[int, int],
) -> NicheSignals:
    from .instagram import _reel_caption, reel_authors

    width, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    authors = reel_authors(app_els)
    clean_creator = _clean(creator)
    handles = _dedupe(list(authors) if authors else ([clean_creator] if clean_creator else []))

    display_name = ""
    for e in app_els:
        if e.resource_id.endswith(":id/inline_follow_button"):
            desc = _clean(e.desc or e.text)
            if desc and _FOLLOW_PREFIX_RE.match(desc):
                cand_disp = _FOLLOW_PREFIX_RE.sub("", desc).strip()
                if any(ch.isalnum() for ch in cand_disp):
                    display_name = cand_disp
                break

    author_box = next(
        (e.bounds for e in app_els if e.resource_id.endswith(":id/clips_author_username")),
        None,
    )
    author_y1 = author_box[1] if author_box else 0
    author_y2 = author_box[3] if author_box else 0

    audio = ""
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

    has_expanded_sheet = any(
        e.resource_id.endswith(":id/layout_comment_thread_edittext_multiline")
        for e in app_els
    )
    search_topics: list[str] = []
    if author_y1:
        handle_cf = {h.casefold() for h in handles}
        min_pill_y = max(int(height * 0.52), author_y1 - 150)
        for e in app_els:
            if e.resource_id:
                continue
            val = _clean(e.text or e.desc)
            if not val:
                continue
            if (
                has_expanded_sheet
                and author_y2
                and author_y2 < e.bounds[1] <= height * 0.85
                and re.match(r"^search\s*[·•:]\s*", val, re.I)
            ):
                topic_val = re.sub(r"^search\s*[·•:]\s*", "", val, flags=re.I).strip()
                if len(topic_val) >= 3:
                    search_topics.append(topic_val)
                continue
            if (
                width * 0.08 <= e.bounds[0] <= width * 0.28
                and min_pill_y <= e.bounds[1] <= author_y1 - 4
                and e.bounds[2] < width * 0.85
            ):
                if (
                    len(val) >= 3
                    and val.casefold() not in handle_cf
                    and not _IG_TOPIC_IGNORE_RE.match(val)
                    and not _OCR_COUNT_OR_TIME_RE.match(val)
                ):
                    search_topics.append(val)

    hints: list[str] = []
    landscape = False
    for e in app_els:
        if not has_expanded_sheet and e.resource_id.endswith(":id/clips_video_container"):
            box_h = e.bounds[3] - e.bounds[1]
            if 0 < box_h < height * 0.58:
                landscape = True
        if not e.resource_id:
            val = _clean(e.text or e.desc)
            if val and (mf := _IG_FOLLOWED_BY_RE.match(val)):
                who = _clean(mf.group(1))
                if who:
                    hints.append(f"followed_by:{who}")

    raw_caption_nodes: list[str] = []
    cap_boxes = [e.bounds for e in app_els if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0]
    for box in cap_boxes:
        for e in app_els:
            val = _clean(e.text or e.desc)
            if not val or e.area <= 0:
                continue
            if (
                e.bounds[0] >= box[0] - 4
                and e.bounds[2] <= box[2] + 4
                and e.bounds[1] >= box[1] - 4
                and e.bounds[3] <= box[3] + 4
            ):
                raw_caption_nodes.append(val)

    resolved_caption = _clean(caption)
    if (not resolved_caption or has_expanded_sheet) and handles:
        sheet_cap = _clean(_reel_caption(app_els, handles[0]))
        if len(sheet_cap) > len(resolved_caption):
            resolved_caption = sheet_cap

    truncated = (
        not has_expanded_sheet
        and (
            not resolved_caption
            or any(
                raw.endswith(("\u2026", "...")) or raw.casefold() in {"see more", "more"}
                for raw in raw_caption_nodes
            )
            or resolved_caption.endswith(("\u2026", "..."))
        )
    )
    ocr_text = _extract_ocr_canvas_text(app_els, width=width, height=height)

    return NicheSignals(
        handles=handles,
        display_name=display_name,
        audio=audio,
        search_topic=" ".join(_dedupe(search_topics)),
        caption=resolved_caption,
        ocr_text=ocr_text,
        hints=_dedupe(hints),
        landscape=landscape,
        truncated=truncated,
    )


def _extract_tiktok_signals(
    app_els: list[Element],
    *,
    creator: str,
    caption: str,
    screen_size: tuple[int, int] = (1080, 2460),
) -> NicheSignals:
    width, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    # Explicitly ignore :id/tv_upvote ("<user> reposted") so off-niche reposts never false-match.
    title_txt = next(
        (_clean(e.text) for e in app_els if e.resource_id.endswith(":id/title") and _clean(e.text)),
        "",
    )
    clean_creator = _clean(creator).replace("\ufff4", "").strip()
    display_name = (title_txt or clean_creator).replace("\ufff4", "").strip()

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
    elt_items = [
        _clean(e.text)
        for e in app_els
        if e.resource_id.endswith(":id/elt") and _clean(e.text)
    ]
    dvc_items = [
        _clean(e.text)
        for e in app_els
        if e.resource_id.endswith(":id/dvc") and _clean(e.text)
    ]
    landscape = any(
        e.resource_id.endswith((":id/jc4", ":id/jc2"))
        or _clean(e.text or e.desc).casefold() == "full screen"
        for e in app_els
    )

    handle_candidates: list[str] = []
    psc_owned = True
    psc_is_original = False
    if psc_raw:
        m_orig = _TT_PSC_ORIGINAL_RE.search(psc_raw)
        if m_orig:
            psc_is_original = True
            sound_handle = m_orig.group(1)
            sound_owner = m_orig.group(2)
            psc_owned = _tt_sound_owned_by_creator(sound_owner, display_name, sound_handle)
            if psc_owned:
                handle_candidates.append(sound_handle)
        elif (m := _TT_PSC_HANDLE_RE.search(psc_raw)):
            psc_is_original = True
            sound_handle = m.group(1)
            psc_owned = _tt_sound_owned_by_creator("", display_name, sound_handle)
            if psc_owned:
                handle_candidates.append(sound_handle)
        elif "original sound" in psc_raw.casefold():
            psc_is_original = True
            cleaned_orig = _TT_SOUND_PREFIX_RE.sub("", psc_raw).strip()
            parts = [p.strip() for p in cleaned_orig.split(" - ") if p.strip()]
            sound_handle = parts[0] if parts else ""
            sound_owner = parts[-1] if parts else ""
            psc_owned = _tt_sound_owned_by_creator(sound_owner, display_name, sound_handle)
            if psc_owned and sound_handle and re.fullmatch(r"[a-z0-9_.]{2,32}", sound_handle, re.I):
                handle_candidates.append(sound_handle)
    if (
        clean_creator
        and any(ch.isalnum() for ch in clean_creator)
        and (clean_creator.startswith("@") or re.fullmatch(r"[a-z0-9_.]{2,32}", clean_creator, re.I))
    ):
        handle_candidates.append(clean_creator)

    audio_parts: list[str] = []
    if psc_raw and (not psc_is_original or psc_owned):
        cleaned_psc = _TT_SOUND_PREFIX_RE.sub("", psc_raw).strip()
        if cleaned_psc and cleaned_psc.casefold() not in _TT_NOISE_AUDIO:
            audio_parts.append(cleaned_psc)
    if ptm_raw:
        ptm_is_original = "original sound" in ptm_raw.casefold()
        ptm_allowed = True
        if ptm_is_original:
            if psc_is_original:
                ptm_allowed = psc_owned
            else:
                ptm_owner = re.sub(r"^(?:contains:\s*)?original sound\s*(?:-\s*|by\s+)?", "", ptm_raw, flags=re.I).strip()
                ptm_parts = [p.strip() for p in ptm_owner.split(" - ") if p.strip()]
                ptm_handle = ptm_parts[0] if ptm_parts else ""
                ptm_disp = ptm_parts[-1] if ptm_parts else ""
                ptm_allowed = _tt_sound_owned_by_creator(ptm_disp, display_name, ptm_handle)
        if ptm_allowed:
            cleaned_ptm = _TT_PTM_PREFIX_RE.sub("", ptm_raw).strip()
            if cleaned_ptm and cleaned_ptm.casefold() not in _TT_NOISE_AUDIO:
                audio_parts.append(cleaned_ptm)

    search_topic = _TT_SEARCH_PREFIX_RE.sub("", vp6_raw).strip() if vp6_raw else ""

    raw_desc_parts = [
        _clean(e.text or e.desc)
        for e in app_els
        if e.resource_id.endswith(":id/desc") and _clean(e.text or e.desc)
    ]
    resolved_caption = _clean(caption) or " ".join(raw_desc_parts)
    truncated = (
        not raw_desc_parts
        or any(bool(_TT_TRUNCATED_RE.search(raw)) for raw in raw_desc_parts)
    )
    ocr_text = _extract_ocr_canvas_text(app_els, width=width, height=height)

    return NicheSignals(
        handles=_dedupe(handle_candidates),
        display_name=display_name,
        audio=" ".join(_dedupe(audio_parts)),
        search_topic=search_topic,
        caption=resolved_caption,
        extra=_dedupe([*be2_items, *elt_items, *dvc_items]),
        ocr_text=ocr_text,
        landscape=landscape,
        truncated=truncated,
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
        if e.resource_id == "vision:ocr" or e.resource_id.endswith(":id/reel_playback_loading_spinner"):
            continue
        val = _clean(e.text or e.desc)
        if not val:
            continue
        low = val.casefold()
        if e.bounds[0] < width * 0.85 and height * 0.58 <= e.bounds[1] <= height * 0.92:
            for raw in (_clean(e.text), _clean(e.desc)):
                if not raw:
                    continue
                if (mh := _YT_HANDLE_RE.search(raw)) and not _OCR_CTA_WATERMARK_RE.search(raw):
                    tok = mh.group(1).rstrip(".,;:!?…·")
                    if len(tok) > 1 and any(ch.isalnum() for ch in tok[1:]):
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
            and not val.endswith(", ,")
            and val.casefold() not in {clean_creator.casefold(), clean_caption.casefold()}
        ):
            extra_lines.append(val)

    # Read full-canvas OCR text (including lower title OCR like "BIBo0") strictly into ocr_text (never creator_handle).
    ocr_text = _extract_ocr_canvas_text(
        app_els,
        width=width,
        height=height,
        min_y_ratio=0.08,
        max_y_ratio=0.90,
        strip_cta_watermarks=True,
    )
    truncated = not clean_caption or clean_caption.endswith(("\u2026", "..."))

    return NicheSignals(
        handles=_dedupe(handle_candidates),
        display_name=display_name,
        search_topic=" ".join(_dedupe(search_topics)),
        caption=clean_caption,
        extra=_dedupe(extra_lines),
        ocr_text=ocr_text,
        truncated=truncated,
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
        return _extract_tiktok_signals(
            app_els, creator=creator, caption=caption, screen_size=screen_size,
        )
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

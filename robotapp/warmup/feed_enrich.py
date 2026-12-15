"""Zero-AI feed niche enrichment: initial settle, safe caption expand, and selective local OCR."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from ..ui import Element
from . import creators
from .base import filter_app_elements
from .niche_extract import NicheSignals, extract_niche_signals, merge_niche_signals
from .plan import norm_handle
from .seed_steer import is_real_video_player, strip_bidi

_PERMANENT_BLOCK_RE = re.compile(
    r"^(?:post|repost|share|upload|download|publish|join|save to device)\b",
    re.I,
)
_OPTIONAL_WRITE_RE = re.compile(r"^(?:follow|subscribe|like|comment|save|send)\b", re.I)
_SEARCH_LABEL_RE = re.compile(r"^search(?:\s+(?:youtube|tiktok|instagram|and\s+explore))?$", re.I)
_AD_OR_SEARCH_RE = re.compile(
    r"^(?:sponsored\b|paid partnership\b|advertisement\b|skip ads?\b|ad(?:\s+\d+\s+of\s+\d+)?$)",
    re.I,
)
_FORBIDDEN_CONTROL_IDS = frozenset(
    {
        "post_button",
        "repost_button",
        "share_button",
        "upload_button",
        "publish_button",
        "ufr",
        "fvz",
        "ggb",
        "j40",
        "like_button",
        "comment_button",
        "save_button",
        "inline_follow_button",
        "row_search_user_follow_button",
        "profile_header_follow_button",
        "action_bar_search_edit_text",
        "search_bar_text",
        "search_edit_text",
        "i3_",
        "i2t",
        "search_tab",
        "menu_search",
        "search_button",
        "search_bar",
        "search_query",
        "clips_author_username",
        "clips_author_profile_pic",
        "user_avatar",
        "title",
        "psc",
        "ptm",
        "vp6",
    }
)
_SEARCH_RESIDUE_IDS = (
    ":id/search_query",
    ":id/search_edit_text",
    ":id/action_bar_search_edit_text",
    ":id/search_bar_text",
    ":id/i3_",
    ":id/i2t",
)
_TT_TRUNCATED_RE = re.compile(r"(?:[\u2026.]+\u2060?|\s+)more$", re.I)
_COLLAPSE_LABELS = frozenset({"hide", "see less", "less"})
_LETTER_RE = re.compile(r"[A-Za-z\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


@dataclass(frozen=True)
class EnrichedFeedResult:
    """Final feed-item signals and classification after optional zero-AI enrichment."""

    elements: list[Element]
    creator: str
    caption: str
    signals: NicheSignals
    reason: str
    source: str  # "initial" | "settle" | "caption_expand" | "local_ocr" | "none"
    caption_expanded: bool = False
    ocr_used: bool = False
    settled: bool = False


def _clean(value: str | None) -> str:
    return " ".join(strip_bidi(value or "").replace("\xa0", " ").split()).strip()


def _meaningful_letter_count(text: str) -> int:
    cleaned = re.sub(r"(?:[\u2026.]+\u2060?|\s+)(?:see\s+)?more$", "", _clean(text), flags=re.I)
    return len(_LETTER_RE.findall(cleaned))


def _has_ad_or_search(elements: list[Element]) -> bool:
    for el in elements:
        if el.resource_id.endswith(_SEARCH_RESIDUE_IDS):
            return True
        for raw in (el.text, el.desc):
            val = _clean(raw)
            if val and _AD_OR_SEARCH_RE.match(val):
                return True
    return False


def _element_is_forbidden_control(screen: Any, el: Element) -> bool:
    """True when ``el`` could trip GuardedScreen or trigger any write/publish/search action."""
    if el.resource_id.startswith("com.android.systemui:"):
        return True
    control = el.resource_id.rsplit("/", 1)[-1]
    if control in _FORBIDDEN_CONTROL_IDS:
        return True
    for raw in (el.text, el.desc):
        label = (raw or "").strip()
        if not label:
            continue
        if (
            _PERMANENT_BLOCK_RE.match(label)
            or _OPTIONAL_WRITE_RE.match(label)
            or _SEARCH_LABEL_RE.fullmatch(label)
        ):
            return True
    screen_forbidden = getattr(screen, "_forbidden", None)
    if callable(screen_forbidden):
        try:
            if screen_forbidden(el):
                return True
        except Exception:  # noqa: BLE001 - stay fail-closed
            return True
    screen_search = getattr(screen, "_is_search_control", None)
    if callable(screen_search) and getattr(screen, "forbid_search", False):
        try:
            if screen_search(el):
                return True
        except Exception:  # noqa: BLE001 - stay fail-closed
            return True
    return False


def _boxes_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], pad: int = 4) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def element_is_safe_to_tap(screen: Any, elements: list[Element], target: Element) -> bool:
    """Verify ``target`` and every overlapping element on screen are safe read-only controls."""
    if not target.enabled or target.area <= 0:
        return False
    if _element_is_forbidden_control(screen, target):
        return False
    for el in elements:
        if el is target or el.area <= 0:
            continue
        if _boxes_overlap(target.bounds, el.bounds, pad=4) and _element_is_forbidden_control(screen, el):
            return False
    return True


def point_is_safe_to_tap(screen: Any, elements: list[Element], x: int, y: int) -> bool:
    """Verify a tap coordinate ``(x, y)`` hits an enabled visible node and zero forbidden controls."""
    has_target = False
    probe_box = (x - 8, y - 8, x + 8, y + 8)
    for el in elements:
        if el.area <= 0:
            continue
        x1, y1, x2, y2 = el.bounds
        if x1 <= x < x2 and y1 <= y < y2:
            if el.enabled and (el.clickable or el.text or el.desc):
                has_target = True
        if _boxes_overlap(probe_box, el.bounds, pad=0) and _element_is_forbidden_control(screen, el):
            return False
    return has_target


def is_caption_truncated(platform: str, caption: str, elements: list[Element]) -> bool:
    """True when the visible caption on ``platform`` is cut off behind ``…more`` / ``…`` / ``See more``."""
    plat = (platform or "").strip().lower()
    if plat == "tiktok":
        for e in elements:
            if e.resource_id.endswith(":id/desc"):
                raw = _clean(e.text or e.desc)
                if raw and (_TT_TRUNCATED_RE.search(raw) or raw.endswith(("\u2026", "..."))):
                    return True
        clean_cap = _clean(caption)
        return bool(clean_cap and (_TT_TRUNCATED_RE.search(clean_cap) or clean_cap.endswith(("\u2026", "..."))))
    if plat == "instagram":
        cap_boxes = [
            e.bounds for e in elements if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0
        ]
        for box in cap_boxes:
            for e in elements:
                if e.area <= 0:
                    continue
                val = _clean(e.text or e.desc)
                if not val:
                    continue
                if (
                    e.bounds[0] >= box[0] - 4
                    and e.bounds[2] <= box[2] + 4
                    and e.bounds[1] >= box[1] - 4
                    and e.bounds[3] <= box[3] + 4
                ):
                    if val.endswith(("\u2026", "...")) or val.casefold() in {"see more", "more"}:
                        return True
        clean_cap = _clean(caption)
        return bool(clean_cap.endswith(("\u2026", "...")) or clean_cap.casefold() in {"see more", "more"})
    return False


def find_caption_expand_target(
    platform: str,
    elements: list[Element],
    screen_size: tuple[int, int],
) -> Element | None:
    """Locate the safe clickable caption node that expands truncated feed text on TT or IG."""
    width, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    plat = (platform or "").strip().lower()
    if plat == "tiktok":
        for e in elements:
            if not e.resource_id.endswith(":id/desc"):
                continue
            if not e.enabled or e.area <= 0:
                continue
            if e.bounds[2] > width * 0.88 or not (height * 0.55 <= e.bounds[1] <= height * 0.94):
                continue
            raw = _clean(e.text or e.desc)
            if raw and (_TT_TRUNCATED_RE.search(raw) or raw.endswith(("\u2026", "..."))):
                return e
        return None
    if plat == "instagram":
        cap_boxes = [
            e.bounds for e in elements if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0
        ]
        for box in cap_boxes:
            for e in elements:
                if e.resource_id.endswith(":id/clips_caption_component"):
                    continue
                if not e.enabled or not e.clickable or e.area <= 0:
                    continue
                if e.bounds[2] > width * 0.88:
                    continue
                if (
                    e.bounds[0] >= box[0] - 4
                    and e.bounds[2] <= box[2] + 4
                    and e.bounds[1] >= box[1] - 4
                    and e.bounds[3] <= box[3] + 4
                ):
                    val = _clean(e.text or e.desc)
                    if val and (val.endswith(("\u2026", "...")) or val.casefold() in {"see more", "more"}):
                        return e
        return None
    return None


def _has_niche_hint(sig: NicheSignals, brand: str, extra_keywords: set[str] | list[str] | None = None) -> bool:
    for hint in sig.hints:
        if ":" in hint:
            _, val = hint.split(":", 1)
        else:
            val = hint
        if val and creators.is_niche(val, brand, extra_keywords, creator_handle=val):
            return True
    return False


def should_run_feed_ocr(
    platform: str,
    sig: NicheSignals,
    elements: list[Element],
    *,
    brand: str = "vtubers",
    extra_keywords: set[str] | list[str] | None = None,
    expanded: bool = False,
) -> bool:
    """True when an unmatched feed item warrants one local RapidOCR pass for burned-in text."""
    if any(e.resource_id == "vision:ocr" for e in elements):
        return False
    plat = (platform or "").strip().lower()
    if plat == "youtube":
        return True
    if sig.landscape:
        return True
    if _meaningful_letter_count(sig.caption) < 18:
        return True
    if _has_niche_hint(sig, brand, extra_keywords):
        return True
    if sig.truncated and not expanded:
        return True
    return False


def _extract_platform_meta(platform: str, elements: list[Element], screen_size: tuple[int, int]) -> tuple[str, str]:
    plat = (platform or "").strip().lower()
    if plat == "instagram":
        from .instagram import reel_metadata

        return reel_metadata(elements)
    if plat == "tiktok":
        from .tiktok import TikTokWarmup

        shim = object.__new__(TikTokWarmup)
        shim.screen = type("_S", (), {"size": staticmethod(lambda: screen_size)})()
        return shim._extract_meta(elements)
    if plat == "youtube":
        from .youtube import YouTubeWarmup

        shim = object.__new__(YouTubeWarmup)
        shim.screen = type("_S", (), {"size": staticmethod(lambda: screen_size)})()
        return shim._extract_shorts_meta(elements)
    return "", ""


def _has_time_budget(deadline: datetime | None, now: Callable[[], datetime] | None, min_s: float = 10.0) -> bool:
    if deadline is None or now is None:
        return True
    return (deadline - now()).total_seconds() >= min_s


def _same_creator(a: str, b: str) -> bool:
    na = norm_handle(a)
    nb = norm_handle(b)
    if not na or not nb:
        return True
    return na == nb


def _collapse_expanded_caption(
    platform: str,
    screen: Any,
    before_els: list[Element],
    after_els: list[Element],
    screen_size: tuple[int, int],
    sleep: Callable[[float], None],
) -> None:
    """Dismiss an expanded caption overlay cleanly so the next feed swipe always moves items."""
    width, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    plat = (platform or "").strip().lower()

    # 1. Explicit "Hide" / "See less" / "Less" button if present and safe.
    for el in after_els:
        val = _clean(el.text or el.desc).casefold()
        if (
            val in _COLLAPSE_LABELS
            and el.bounds[0] < width * 0.88
            and el.bounds[1] >= height * 0.45
            and element_is_safe_to_tap(screen, after_els, el)
        ):
            try:
                screen.tap(el)
                sleep(0.25)
                return
            except Exception:  # noqa: BLE001 - best-effort collapse
                return

    # 2. On Instagram, if clips_caption_component grew upward into a modal scrim, tap the upper video area.
    if plat == "instagram":
        before_y1 = min(
            (e.bounds[1] for e in before_els if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0),
            default=height,
        )
        after_y1 = min(
            (e.bounds[1] for e in after_els if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0),
            default=height,
        )
        if after_y1 < before_y1 - 80:
            tx, ty = int(width * 0.50), int(height * 0.24)
            if point_is_safe_to_tap(screen, after_els, tx, ty):
                try:
                    screen.tap_xy(tx, ty)
                    sleep(0.25)
                except Exception:  # noqa: BLE001 - best-effort collapse
                    pass


def _recover_if_left_player(
    platform: str,
    screen: Any,
    elements: list[Element],
    sleep: Callable[[float], None],
) -> list[Element]:
    """Self-heal back to the video player if a caption tap accidentally opened an overlay/sheet."""
    if is_real_video_player(platform, elements, long_form=False):
        return elements
    try:
        screen.press_back()
        sleep(0.35)
        return filter_app_elements(screen.elements())
    except Exception:  # noqa: BLE001 - keep existing elements if recovery fails
        return elements


_REPLAY_SCREEN_CLASSES = frozenset({"CapturedScreen", "CaptureSessionScreen", "XmlReplayScreen", "FakeScreen"})


def _supports_live_taps(screen: Any) -> bool:
    """True when ``screen`` can safely perform interactive caption-expand taps (never replay screens)."""
    if screen is None or not hasattr(screen, "tap"):
        return False
    cls_name = type(screen).__name__
    if cls_name in _REPLAY_SCREEN_CLASSES:
        return False
    raw = getattr(screen, "raw", None)
    if raw is not None and type(raw).__name__ in _REPLAY_SCREEN_CLASSES:
        return False
    return True


def _supports_force_ocr(screen: Any) -> bool:
    """True when ``screen.elements(force_ocr=True)`` can run real local OCR (never on replay dumps)."""
    if screen is None:
        return False
    cls_name = type(screen).__name__
    if cls_name in _REPLAY_SCREEN_CLASSES:
        return False
    raw = getattr(screen, "raw", None)
    if raw is not None and type(raw).__name__ in _REPLAY_SCREEN_CLASSES:
        return False
    return hasattr(screen, "elements")


def enrich_feed_niche(
    platform: str,
    screen: Any,
    elements: list[Element],
    *,
    brand: str,
    creator: str = "",
    caption: str = "",
    extra_keywords: set[str] | list[str] | None = None,
    learned_handles: set[str] | frozenset[str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    allow_tap_expand: bool = True,
    allow_ocr: bool = True,
    deadline: datetime | None = None,
    now: Callable[[], datetime] | None = None,
) -> EnrichedFeedResult:
    """Enrich an unmatched feed item via settle, safe caption expand, and selective local OCR."""
    plat = (platform or "").strip().lower()
    screen_size = screen.size() if screen is not None and hasattr(screen, "size") else (1080, 2460)
    app_els = filter_app_elements(elements)
    cur_creator = _clean(creator)
    cur_caption = _clean(caption)

    def _eval(sig_obj: NicheSignals, creator_hint: str) -> str:
        text_blob = sig_obj.text or f"{creator_hint} {cur_caption}".strip()
        cref = sig_obj.primary_handle or creator_hint
        return creators.niche_reason(
            text_blob,
            brand,
            extra_keywords,
            creator_handle=cref,
            learned_handles=learned_handles,
            ocr_text=sig_obj.ocr_text,
        )

    sig = extract_niche_signals(
        plat,
        app_els,
        creator=cur_creator,
        caption=cur_caption,
        screen_size=screen_size,
    )
    reason = _eval(sig, cur_creator)
    if reason:
        return EnrichedFeedResult(
            elements=app_els,
            creator=cur_creator or sig.primary_handle,
            caption=cur_caption or sig.caption,
            signals=sig,
            reason=reason,
            source="initial",
        )

    settled = False
    expanded = False
    ocr_used = False

    # Step 1: Zero-tap settle on unhydrated initial frames (e.g. IG "See more"-only first Reel).
    needs_settle = (
        allow_tap_expand
        and _supports_live_taps(screen)
        and _has_time_budget(deadline, now, min_s=10.0)
        and (
            (plat == "instagram" and not sig.caption)
            or (plat == "tiktok" and not sig.caption and not sig.audio and not sig.search_topic)
        )
    )
    if needs_settle:
        try:
            sleep(0.6)
            settle_els = filter_app_elements(screen.elements())
            if (
                settle_els
                and not _has_ad_or_search(settle_els)
                and is_real_video_player(plat, settle_els, long_form=False)
            ):
                s_creator, s_caption = _extract_platform_meta(plat, settle_els, screen_size)
                if _same_creator(cur_creator, s_creator):
                    s_sig = extract_niche_signals(
                        plat,
                        settle_els,
                        creator=s_creator or cur_creator,
                        caption=s_caption,
                        screen_size=screen_size,
                    )
                    sig = merge_niche_signals(sig, s_sig)
                    app_els = settle_els
                    cur_creator = s_creator or cur_creator
                    cur_caption = s_caption or cur_caption
                    settled = True
                    reason = _eval(sig, cur_creator)
                    if reason:
                        return EnrichedFeedResult(
                            elements=app_els,
                            creator=cur_creator or sig.primary_handle,
                            caption=sig.caption or cur_caption,
                            signals=sig,
                            reason=reason,
                            source="settle",
                            settled=True,
                        )
        except Exception:  # noqa: BLE001 - best-effort settle
            pass

    # Step 2: Safe 1-tap caption expand ("…more" on TT, "…" / "See more" on IG).
    if (
        allow_tap_expand
        and _supports_live_taps(screen)
        and _has_time_budget(deadline, now, min_s=10.0)
        and is_caption_truncated(plat, cur_caption or sig.caption, app_els)
    ):
        target = find_caption_expand_target(plat, app_els, screen_size)
        if target is not None and element_is_safe_to_tap(screen, app_els, target):
            pre_expand_els = app_els
            pre_len = len(sig.caption)
            try:
                screen.tap(target)
                sleep(0.45)
                exp_els = filter_app_elements(screen.elements())
                if exp_els and not _has_ad_or_search(exp_els) and is_real_video_player(plat, exp_els, long_form=False):
                    e_creator, e_caption = _extract_platform_meta(plat, exp_els, screen_size)
                    if _same_creator(cur_creator, e_creator):
                        e_sig = extract_niche_signals(
                            plat,
                            exp_els,
                            creator=e_creator or cur_creator,
                            caption=e_caption,
                            screen_size=screen_size,
                        )
                        sig = merge_niche_signals(sig, e_sig)
                        expanded = len(sig.caption) > pre_len or (bool(e_caption) and e_caption != cur_caption)
                        cur_creator = e_creator or cur_creator
                        cur_caption = sig.caption or e_caption or cur_caption
                        _collapse_expanded_caption(plat, screen, pre_expand_els, exp_els, screen_size, sleep)
                        reason = _eval(sig, cur_creator)
                        if reason:
                            return EnrichedFeedResult(
                                elements=exp_els,
                                creator=cur_creator or sig.primary_handle,
                                caption=cur_caption,
                                signals=sig,
                                reason=reason,
                                source="caption_expand",
                                caption_expanded=expanded,
                                settled=settled,
                            )
                else:
                    app_els = _recover_if_left_player(plat, screen, exp_els, sleep)
            except Exception:  # noqa: BLE001 - never break feed sampling on expand error
                pass

    # Step 3: Selective local RapidOCR pass on unmatched sparse / landscape / high-prior / YT items.
    if (
        allow_ocr
        and _supports_force_ocr(screen)
        and _has_time_budget(deadline, now, min_s=10.0)
        and should_run_feed_ocr(
            plat,
            sig,
            app_els,
            brand=brand,
            extra_keywords=extra_keywords,
            expanded=expanded,
        )
    ):
        try:
            ocr_els = filter_app_elements(screen.elements(force_ocr=True))
            if (
                ocr_els
                and not _has_ad_or_search(ocr_els)
                and is_real_video_player(plat, ocr_els, long_form=False)
            ):
                o_creator, o_caption = _extract_platform_meta(plat, ocr_els, screen_size)
                if _same_creator(cur_creator, o_creator):
                    o_sig = extract_niche_signals(
                        plat,
                        ocr_els,
                        creator=o_creator or cur_creator,
                        caption=o_caption or cur_caption,
                        screen_size=screen_size,
                    )
                    sig = merge_niche_signals(sig, o_sig)
                    app_els = ocr_els
                    cur_creator = o_creator or cur_creator
                    cur_caption = sig.caption or o_caption or cur_caption
                    ocr_used = True
                    reason = _eval(sig, cur_creator)
                    if reason:
                        return EnrichedFeedResult(
                            elements=app_els,
                            creator=cur_creator or sig.primary_handle,
                            caption=cur_caption,
                            signals=sig,
                            reason=reason,
                            source="local_ocr",
                            caption_expanded=expanded,
                            ocr_used=True,
                            settled=settled,
                        )
        except TypeError:
            pass
        except Exception:  # noqa: BLE001 - OCR fallback must stay non-fatal
            pass

    return EnrichedFeedResult(
        elements=app_els,
        creator=cur_creator or sig.primary_handle,
        caption=sig.caption or cur_caption,
        signals=sig,
        reason="",
        source="none",
        caption_expanded=expanded,
        ocr_used=ocr_used,
        settled=settled,
    )

"""Zero-AI feed niche enrichment: initial settle, safe caption expand, and selective local OCR."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from ..adb import AdbLinkLostError
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..ui import Element
from ..window import LockHeld, OutsideWindow
from . import creators, niche_image, niche_ml
from .base import SessionCutoff, filter_app_elements
from .niche_extract import NicheSignals, extract_niche_signals, merge_niche_signals
from .plan import norm_handle
from .seed_steer import is_real_video_player, strip_bidi

_FATAL_STOP = (
    SessionCutoff,
    NeedsHuman,
    NonRecoverableStop,
    RobotError,
    OutsideWindow,
    LockHeld,
    AdbLinkLostError,
)
_PERMANENT_BLOCK_RE = re.compile(
    r"^(?:post|repost|share|upload|download|publish|join|save to device)\b",
    re.I,
)
_OPTIONAL_WRITE_RE = re.compile(r"^(?:follow|subscribe|like|comment|save|send)\b", re.I)
_SEARCH_LABEL_RE = re.compile(r"^search(?:\s+(?:youtube|tiktok|instagram|and\s+explore))?$", re.I)
_AD_OR_SEARCH_RE = re.compile(
    r"^(?:sponsored\b|paid partnership\b|advertisement\b|promoted\b|"
    r"shop now\b|install(?:\s+(?:now|app|free|on\s+google\s+play))?$|"
    r"live now\b|watch live\b|tap to watch live\b|"
    r"skip ads?\b|ad(?:\s+\d+\s+of\s+\d+)?$)",
    re.I,
)
_AD_OR_LIVE_NON_CAPTION_RE = re.compile(
    r"\b(?:sponsored|paid partnership|advertisement|promoted|shop now|live now|watch live|tap to watch live)\b",
    re.I,
)
_CAPTION_NODE_IDS = (
    ":id/desc",
    ":id/title",
    ":id/clips_caption_text",
    ":id/clips_caption_text_view",
    ":id/caption_text_view",
    ":id/reel_main_title",
    ":id/reel_player_title",
)
_BLOCKING_FOCUS_TOKENS: tuple[str, ...] = (
    "com.android.systemui",
    "notificationshade",
    "statusbar",
    "keyguard",
    "bouncer",
    "lockscreen",
    "permissioncontroller",
    "packageinstaller",
    "resolveractivity",
    "chooseractivity",
    "usbdebugging",
    "application not responding",
    "not responding",
    "challengeactivity",
    "checkpoint",
    "captcha",
    "loginactivity",
    "signin",
    "authactivity",
    "twofactor",
    "securitycheck",
    "com.android.vending",
    "xoslauncher",
    "android/com.android.internal",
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
_TT_TRUNCATED_RE = re.compile(
    r"(?:[\u2026.]+\u2060?|\s+)more(?:\u2060?\s*[|/]\s*(?:see original|translating\.*))?$",
    re.I,
)
_TT_SEE_ORIG_RE = re.compile(r"\u2060?\s*[|/]\s*(?:see original|translating\.*)$", re.I)
_TT_INLINE_HIDE_RE = re.compile(r"(?:[\u2026.]*\u2060?|\s+)(?:hide|less)(?:\u2060?\s*[|/]\s*(?:see original|translating\.*))?$", re.I)
_COLLAPSE_LABELS = frozenset({"hide", "see less", "less"})
_LETTER_RE = re.compile(r"[A-Za-z\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_REPLAY_SCREEN_CLASSES = frozenset({"CapturedScreen", "CaptureSessionScreen", "XmlReplayScreen", "FakeScreen"})


@dataclass(frozen=True)
class EnrichedFeedResult:
    """Final feed-item signals and classification after optional zero-AI enrichment."""

    elements: list[Element]
    creator: str
    caption: str
    signals: NicheSignals
    reason: str
    source: str  # "initial" | "settle" | "caption_expand" | "local_ocr" | "local_image" | "none"
    caption_expanded: bool = False
    ocr_used: bool = False
    settled: bool = False
    image_used: bool = False
    image_dhash: str = ""


def _clean(value: str | None) -> str:
    return " ".join(strip_bidi(value or "").replace("\xa0", " ").split()).strip()


def _meaningful_letter_count(text: str) -> int:
    cleaned = re.sub(
        r"(?:[\u2026.]+\u2060?|\s+)(?:see\s+)?more(?:\u2060?\s*[|/]\s*(?:see original|translating\.*))?$",
        "",
        _clean(text),
        flags=re.I,
    )
    return len(_LETTER_RE.findall(cleaned))


def _has_ad_or_search(elements: list[Element]) -> bool:
    for el in elements:
        if el.resource_id.endswith(_SEARCH_RESIDUE_IDS):
            return True
        is_caption_node = el.resource_id.endswith(_CAPTION_NODE_IDS)
        for raw in (el.text, el.desc):
            val = _clean(raw)
            if not val:
                continue
            if _AD_OR_SEARCH_RE.match(val):
                return True
            if (
                not is_caption_node
                and (bool(el.resource_id) or len(val) <= 48)
                and _AD_OR_LIVE_NON_CAPTION_RE.search(val)
            ):
                return True
    return False


def _focused_window_is_blocking(screen: Any, *, expected_package: str | None = None) -> bool:
    """True when ``screen`` or its phone reports a SystemUI/dialog/non-target focused window."""
    fw_fn = None
    for obj in (
        screen,
        getattr(screen, "raw", None),
        getattr(screen, "phone", None),
        getattr(getattr(screen, "raw", None), "phone", None),
    ):
        if obj is None:
            continue
        cand = getattr(obj, "focused_window", None)
        if callable(cand):
            fw_fn = cand
            break
    if fw_fn is None:
        return False
    try:
        focus = str(fw_fn() or "").strip()
    except _FATAL_STOP:
        raise
    except Exception:  # noqa: BLE001 - fail closed if focused window cannot be verified
        return True
    if not focus:
        return False
    low = focus.lower()
    if low.endswith("=null"):
        return True
    if any(tok in low for tok in _BLOCKING_FOCUS_TOKENS):
        return True
    if expected_package and ("/" in focus or "window{" in low) and expected_package.lower() not in low:
        return True
    return False


def _has_blocking_systemui_or_focus(
    screen: Any,
    raw_els: list[Element],
    *,
    has_unfiltered_raw: bool,
    expected_package: str | None = None,
) -> bool:
    """True when a SystemUI/blocking overlay is visible in raw elements or the focused window."""
    if niche_image._has_blocking_systemui_overlay(raw_els):
        return True
    if not has_unfiltered_raw:
        return _focused_window_is_blocking(screen, expected_package=expected_package)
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
    """Verify ``target`` and every strictly overlapping element on screen are safe read-only controls."""
    if not target.enabled or target.area <= 0:
        return False
    if _element_is_forbidden_control(screen, target):
        return False
    for el in elements:
        if el is target or el.area <= 0:
            continue
        if _boxes_overlap(target.bounds, el.bounds, pad=0) and _element_is_forbidden_control(screen, el):
            return False
    return True


def point_is_safe_to_tap(screen: Any, elements: list[Element], x: int, y: int) -> bool:
    """Verify a tap coordinate ``(x, y)`` hits an enabled visible node and zero forbidden controls."""
    has_target = False
    probe_box = (x - 12, y - 12, x + 12, y + 12)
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
                if raw and _TT_TRUNCATED_RE.search(raw):
                    return True
        clean_cap = _clean(caption)
        return bool(clean_cap and _TT_TRUNCATED_RE.search(clean_cap))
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


_TT_ELLIPSIS_MORE_RE = re.compile(
    r"[\u2026.]+\u2060?\s*more(?:\u2060?\s*[|/]\s*(?:see original|translating\.*))?$",
    re.I,
)


def _tt_desc_has_expand(desc_el: Element, elements: list[Element]) -> bool:
    """True for real TikTok truncated captions (ellipsis/…more or :id/cqd), excluding Tako ' more' buttons."""
    raw = _clean(desc_el.text or desc_el.desc)
    if not raw or not _TT_TRUNCATED_RE.search(raw):
        return False
    return bool(_TT_ELLIPSIS_MORE_RE.search(raw) or _find_tt_cqd_for(desc_el, elements) is not None)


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
            if _tt_desc_has_expand(e, elements):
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


def _find_tt_cqd_for(target: Element, elements: list[Element] | None) -> Element | None:
    if not elements:
        return None
    tx1, ty1, tx2, ty2 = target.bounds
    for e in elements:
        if e.resource_id.endswith(":id/cqd") and e.area > 0:
            x1, y1, x2, y2 = e.bounds
            # Collapsed :id/cqd sits inside :id/desc; expanded Hide :id/cqd sits immediately below :id/desc.y2.
            if x1 >= tx1 - 8 and x2 <= tx2 + 8 and y1 >= ty1 - 8 and y1 <= ty2 + 24 and y2 <= ty2 + 90:
                return e
    return None


def caption_expand_tap_point(
    platform: str,
    target: Element,
    elements: list[Element] | None = None,
) -> tuple[int, int]:
    """Compute a precise coordinate on ``…more`` / ``…`` / ``See more`` to avoid ``#hashtag`` / ``@mention`` links."""
    x1, y1, x2, y2 = target.bounds
    box_w = max(1, x2 - x1)
    box_h = max(1, y2 - y1)
    plat = (platform or "").strip().lower()
    raw = strip_bidi(target.text or target.desc or "").replace("\xa0", " ")
    if plat == "tiktok":
        has_see_orig = bool(_TT_SEE_ORIG_RE.search(raw))
        cqd = _find_tt_cqd_for(target, elements)
        if cqd is not None:
            cx1, cy1, cx2, cy2 = cqd.bounds
            cqd_w = max(1, cx2 - cx1)
            ty = (cy1 + cy2) // 2
            if has_see_orig:
                # Real Infinix dumps expose :id/cqd spanning "…more | See original"; "…more" sits on the left (~116px).
                tx = cx1 + min(60, max(24, cqd_w // 6))
            else:
                tx = (cx1 + cx2) // 2
            return int(tx), int(ty)
        ty = max(y1 + 14, y2 - min(24, max(12, box_h // 4)))
        last_line = raw.rsplit("\n", 1)[-1].strip()
        prefix_before_more = _TT_TRUNCATED_RE.sub("", last_line).strip()
        if has_see_orig:
            tx = max(x1 + 60, x2 - min(410, max(260, box_w // 2)))
        elif "\n" in raw and len(prefix_before_more) <= 14:
            tx = min(x2 - 40, x1 + max(52, len(prefix_before_more) * 18 + 44))
        else:
            tx = max(x1 + 60, x2 - min(55, max(24, box_w // 12)))
        return int(tx), int(ty)

    val = _clean(raw)
    if val.casefold() in {"see more", "more"}:
        tx = min(x2 - 48, x1 + min(96, max(40, box_w // 4)))
        ty = (y1 + y2) // 2
        return int(tx), int(ty)
    if "#" in val or "@" in val or len(val) > 24:
        tx = max(x1 + 60, x2 - min(48, max(24, box_w // 12)))
        ty = max(y1 + 16, y2 - min(28, max(14, box_h // 3)))
        return int(tx), int(ty)
    tx = min(x2 - 48, x1 + max(110, len(val) * 20))
    ty = (y1 + y2) // 2
    return int(tx), int(ty)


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


def _same_creator(a: str, b: str, *, allow_empty_after: bool = True) -> bool:
    na = norm_handle(a)
    nb = norm_handle(b)
    if not na:
        return True
    if not nb:
        return allow_empty_after
    return na == nb


def _tap_point_safe(screen: Any, raw_elements: list[Element], x: int, y: int, target: Element | None = None) -> bool:
    """Tap ``(x, y)`` via ``tap_xy`` when available, else ``tap(target)``, strictly guarded."""
    if niche_image._has_blocking_systemui_overlay(raw_elements):
        return False
    if not point_is_safe_to_tap(screen, raw_elements, x, y):
        return False
    if hasattr(screen, "tap_xy"):
        screen.tap_xy(x, y)
        return True
    if target is not None and hasattr(screen, "tap") and element_is_safe_to_tap(screen, raw_elements, target):
        screen.tap(target)
        return True
    return False


def _is_optional_tap_guard_cutoff(exc: BaseException) -> bool:
    """True only when GuardedScreen declined an optional expand coordinate that missed a visible target."""
    return (
        isinstance(exc, SessionCutoff)
        and getattr(exc, "reason_code", "") == "write_guard"
        and "without a visible target" in str(exc).lower()
    )


def _collapse_expanded_caption(
    platform: str,
    screen: Any,
    before_els: list[Element],
    after_raw_els: list[Element],
    after_app_els: list[Element],
    screen_size: tuple[int, int],
    sleep: Callable[[float], None],
    *,
    expanded: bool = False,
) -> None:
    """Dismiss an expanded caption overlay cleanly so the next feed swipe always moves items."""
    width, height = screen_size if screen_size and screen_size[1] > 0 else (1080, 2460)
    plat = (platform or "").strip().lower()

    # 1. Explicit standalone "Hide" / "See less" / "Less" node if present and safe.
    for el in after_app_els:
        val = _clean(el.text or el.desc).casefold()
        if (
            val in _COLLAPSE_LABELS
            and el.bounds[0] < width * 0.88
            and el.bounds[1] >= height * 0.45
        ):
            cx, cy = el.center
            try:
                if _tap_point_safe(screen, after_raw_els, cx, cy, el):
                    sleep(0.25)
                    return
            except _FATAL_STOP as exc:
                if not _is_optional_tap_guard_cutoff(exc):
                    raise
                return
            except Exception:  # noqa: BLE001 - best-effort collapse
                return

    # 2. On TikTok, inline "Hide" / "Hide | See original" sits inside :id/cqd or bottom-right of :id/desc.
    if plat == "tiktok":
        before_h = max(
            (e.bounds[3] - e.bounds[1] for e in before_els if e.resource_id.endswith(":id/desc") and e.area > 0),
            default=0,
        )
        after_desc = next(
            (e for e in after_app_els if e.resource_id.endswith(":id/desc") and e.area > 0),
            None,
        )
        if after_desc is not None:
            after_h = after_desc.bounds[3] - after_desc.bounds[1]
            raw_desc = _clean(after_desc.text or after_desc.desc)
            if after_h > before_h + 30 or bool(_TT_INLINE_HIDE_RE.search(raw_desc)):
                has_see_orig = bool(_TT_SEE_ORIG_RE.search(raw_desc))
                cqd = _find_tt_cqd_for(after_desc, after_app_els)
                if cqd is not None:
                    cx1, cy1, cx2, cy2 = cqd.bounds
                    cqd_w = max(1, cx2 - cx1)
                    tx = (cx1 + min(48, max(20, cqd_w // 8))) if has_see_orig else ((cx1 + cx2) // 2)
                    ty = (cy1 + cy2) // 2
                else:
                    x1, y1, x2, y2 = after_desc.bounds
                    tx = max(x1 + 60, x2 - 410) if has_see_orig else max(x1 + 60, x2 - 55)
                    ty = max(y1 + 14, y2 - 24)
                try:
                    if _tap_point_safe(screen, after_raw_els, int(tx), int(ty), after_desc):
                        sleep(0.25)
                        return
                except _FATAL_STOP as exc:
                    if not _is_optional_tap_guard_cutoff(exc):
                        raise
                    return
                except Exception:  # noqa: BLE001 - best-effort collapse
                    return

    # 3. On Instagram, dismiss expanded caption/comment sheet via Back, or inline growth via upper scrim.
    if plat == "instagram":
        before_cap_ys = [
            e.bounds[1] for e in before_els if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0
        ]
        after_cap_ys = [
            e.bounds[1] for e in after_app_els if e.resource_id.endswith(":id/clips_caption_component") and e.area > 0
        ]
        before_author_y = min(
            (e.bounds[1] for e in before_els if e.resource_id.endswith(":id/clips_author_username") and e.area > 0),
            default=0,
        )
        after_author_y = min(
            (e.bounds[1] for e in after_app_els if e.resource_id.endswith(":id/clips_author_username") and e.area > 0),
            default=0,
        )
        opened_sheet = (
            any(e.resource_id.endswith(":id/layout_comment_thread_edittext_multiline") for e in after_app_els)
            or (bool(before_cap_ys) and not after_cap_ys)
            or (before_author_y > 0 and 0 < after_author_y < before_author_y - 200)
        )
        if opened_sheet:
            try:
                for _ in range(2):
                    screen.press_back()
                    sleep(0.35)
                    check_els = filter_app_elements(screen.elements())
                    still_sheet = any(
                        e.resource_id.endswith(":id/layout_comment_thread_edittext_multiline") for e in check_els
                    ) or (
                        bool(before_cap_ys)
                        and not any(e.resource_id.endswith(":id/clips_caption_component") for e in check_els)
                    )
                    if not still_sheet:
                        break
            except _FATAL_STOP:
                raise
            except Exception:  # noqa: BLE001 - best-effort sheet close
                pass
            return
        before_y1 = min(before_cap_ys, default=height)
        after_y1 = min(after_cap_ys, default=height)
        if after_y1 < before_y1 - 30 or (expanded and after_y1 < before_y1):
            tx, ty = int(width * 0.50), int(height * 0.24)
            try:
                if _tap_point_safe(screen, after_raw_els, tx, ty):
                    sleep(0.25)
            except _FATAL_STOP as exc:
                if not _is_optional_tap_guard_cutoff(exc):
                    raise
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
    if not elements:
        # Guard against pressing Back on a transient empty dump: re-read once first.
        try:
            retry_els = filter_app_elements(screen.elements())
            if is_real_video_player(platform, retry_els, long_form=False) or not retry_els:
                return retry_els
            elements = retry_els
        except _FATAL_STOP:
            raise
        except Exception:  # noqa: BLE001
            return elements
    try:
        for _ in range(2):
            screen.press_back()
            sleep(0.35)
            recovered = filter_app_elements(screen.elements())
            if is_real_video_player(platform, recovered, long_form=False) or not recovered:
                return recovered
            elements = recovered
        return elements
    except _FATAL_STOP:
        raise
    except Exception:  # noqa: BLE001 - keep existing elements if recovery fails
        return elements


def _supports_live_taps(screen: Any) -> bool:
    """True when ``screen`` can safely perform interactive caption-expand taps (never replay screens)."""
    if screen is None or not (hasattr(screen, "tap_xy") or hasattr(screen, "tap")):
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
    allow_image_check: bool | None = None,
    allow_ml_niche: bool | None = None,
    ml_classifier: Any = None,
    own_handles: set[str] | frozenset[str] = frozenset(),
    image_classifier: Any = None,
    frame_provider: Callable[[], Any] | None = None,
    deadline: datetime | None = None,
    now: Callable[[], datetime] | None = None,
    remaining_items: int = 1,
    expected_user: int | None = None,
    expected_package: str | None = None,
    raw_elements: list[Element] | None = None,
) -> EnrichedFeedResult:
    """Enrich an unmatched feed item via settle, safe caption expand, and selective local OCR."""
    plat = (platform or "").strip().lower()
    screen_size = screen.size() if screen is not None and hasattr(screen, "size") else (1080, 2460)
    screen_current = getattr(screen, "current", None)
    has_unfiltered_raw = raw_elements is not None or screen_current is not None
    raw_els = list(raw_elements) if raw_elements is not None else list(screen_current or elements)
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
    ui_mutated = False
    screen_drifted = False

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
            settle_raw = list(screen.elements())
            settle_els = filter_app_elements(settle_raw)
            if (
                settle_els
                and not niche_image._has_blocking_systemui_overlay(settle_raw)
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
                    raw_els = settle_raw
                    has_unfiltered_raw = True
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
                else:
                    screen_drifted = True
            else:
                screen_drifted = True
        except _FATAL_STOP:
            raise
        except Exception:  # noqa: BLE001 - best-effort settle; block Step 4 from trusting stale state
            screen_drifted = True

    # Step 2: Safe 1-tap caption expand ("…more" on TT, "…" / "See more" on IG).
    extra_items = max(0, int(remaining_items) - 1)
    expand_min_s = 10.0 + min(30.0, extra_items * 1.5)
    if (
        not screen_drifted
        and allow_tap_expand
        and _supports_live_taps(screen)
        and _has_time_budget(deadline, now, min_s=expand_min_s)
        and bool(app_els)
        and not _has_ad_or_search(app_els)
        and is_real_video_player(plat, app_els, long_form=False)
        and not _has_blocking_systemui_or_focus(
            screen,
            raw_els,
            has_unfiltered_raw=has_unfiltered_raw,
            expected_package=expected_package,
        )
        and is_caption_truncated(plat, cur_caption or sig.caption, app_els)
    ):
        target = find_caption_expand_target(plat, app_els, screen_size)
        if target is not None:
            tx, ty = caption_expand_tap_point(plat, target, app_els)
            if point_is_safe_to_tap(screen, raw_els, tx, ty):
                pre_expand_els = app_els
                pre_len = len(sig.caption)
                try:
                    tapped = _tap_point_safe(screen, raw_els, tx, ty, target)
                    if tapped:
                        ui_mutated = True
                        sleep(0.45)
                        exp_raw = list(screen.elements())
                        exp_els = filter_app_elements(exp_raw)
                        if (
                            exp_els
                            and not niche_image._has_blocking_systemui_overlay(exp_raw)
                            and not _has_ad_or_search(exp_els)
                            and is_real_video_player(plat, exp_els, long_form=False)
                        ):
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
                                _collapse_expanded_caption(
                                    plat,
                                    screen,
                                    pre_expand_els,
                                    exp_raw,
                                    exp_els,
                                    screen_size,
                                    sleep,
                                    expanded=expanded,
                                )
                                reason = _eval(sig, cur_creator)
                                if reason:
                                    return EnrichedFeedResult(
                                        elements=pre_expand_els,
                                        creator=cur_creator or sig.primary_handle,
                                        caption=cur_caption,
                                        signals=sig,
                                        reason=reason,
                                        source="caption_expand",
                                        caption_expanded=expanded,
                                        settled=settled,
                                    )
                            else:
                                screen_drifted = True
                        else:
                            rec_els = _recover_if_left_player(plat, screen, exp_els, sleep)
                            if (
                                rec_els
                                and not _has_ad_or_search(rec_els)
                                and is_real_video_player(plat, rec_els, long_form=False)
                            ):
                                r_creator, _ = _extract_platform_meta(plat, rec_els, screen_size)
                                if _same_creator(cur_creator, r_creator, allow_empty_after=False):
                                    # Re-read unfiltered raw elements if screen lacks `.current` so SystemUI nodes stay visible.
                                    rec_raw = getattr(screen, "current", None)
                                    if rec_raw is None and screen is not None and hasattr(screen, "elements"):
                                        try:
                                            rec_raw = list(screen.elements())
                                        except _FATAL_STOP:
                                            raise
                                        except Exception:  # noqa: BLE001
                                            rec_raw = None
                                    if rec_raw is not None:
                                        app_els = rec_els
                                        raw_els = list(rec_raw)
                                        ui_mutated = False
                                    else:
                                        screen_drifted = True
                                else:
                                    screen_drifted = True
                            else:
                                screen_drifted = True
                except _FATAL_STOP as exc:
                    if not _is_optional_tap_guard_cutoff(exc):
                        raise
                except Exception:  # noqa: BLE001 - never break feed sampling on expand error
                    pass

    # Step 3: Selective local RapidOCR pass on unmatched sparse / landscape / high-prior / YT items.
    ocr_min_s = (18.0 if plat == "youtube" else 12.0) + min(30.0, extra_items * 1.5)
    if (
        not screen_drifted
        and allow_ocr
        and _supports_force_ocr(screen)
        and _has_time_budget(deadline, now, min_s=ocr_min_s)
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
            ocr_raw = list(screen.elements(force_ocr=True))
            ocr_els = filter_app_elements(ocr_raw)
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
                    raw_els = ocr_raw
                    cur_creator = o_creator or cur_creator
                    cur_caption = sig.caption or o_caption or cur_caption
                    ocr_used = True
                    ui_mutated = False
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
                else:
                    screen_drifted = True
            else:
                screen_drifted = True
        except _FATAL_STOP:
            raise
        except TypeError:
            pass
        except Exception:  # noqa: BLE001 - OCR fallback must stay non-fatal; do not trust stale state in Step 4
            screen_drifted = True

    # Step 3.5: Opt-in local CPU ONNX M1a text classifier (default OFF behind ROBOTAPP_ML_NICHE=1, 100% fail-open).
    ml_enabled = niche_ml.is_ml_niche_enabled() if allow_ml_niche is None else bool(allow_ml_niche)
    if (
        not screen_drifted
        and ml_enabled
        and not getattr(creators, "is_off_limits_brand", creators._is_off_limits_brand)(brand)
        and not niche_ml.is_off_limits_brand(brand)
        and bool(app_els)
        and not _has_ad_or_search(app_els)
        and not any(str(h).casefold().startswith("ad:") for h in sig.hints)
        and not (own_handles and niche_ml.is_own_account(cur_creator or sig.primary_handle, own_handles))
    ):
        try:
            ml_clf = ml_classifier if ml_classifier is not None else niche_ml.get_ml_niche_classifier()
            if ml_clf is not None and ml_clf.is_text_ready():
                ml_res = ml_clf.score_text(
                    brand=brand,
                    platform=plat,
                    author=cur_creator or sig.primary_handle,
                    display_name=sig.display_name,
                    caption=sig.caption or cur_caption,
                    audio=sig.audio,
                    search_topic=sig.search_topic,
                    ocr_text=sig.ocr_text,
                    extra_keywords=list(extra_keywords or ()),
                    own_handles=own_handles,
                )
                if ml_res.available and ml_res.is_ad:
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
                if ml_res.available and ml_res.matched and ml_res.reason:
                    return EnrichedFeedResult(
                        elements=app_els,
                        creator=cur_creator or sig.primary_handle,
                        caption=sig.caption or cur_caption,
                        signals=sig,
                        reason=ml_res.reason,
                        source="ml_text",
                        caption_expanded=expanded,
                        ocr_used=ocr_used,
                        settled=settled,
                    )
        except _FATAL_STOP:
            raise
        except Exception:  # noqa: BLE001 - M1a text hook must remain 100% fail-open
            pass

    # Step 4: Opt-in free local CPU image check (default OFF behind ROBOTAPP_NICHE_IMAGE_CHECK=1).
    image_enabled = niche_image.is_image_check_enabled() if allow_image_check is None else bool(allow_image_check)
    image_used = False
    image_min_s = 10.0 + min(extra_items, 6) * 1.5
    if (
        not screen_drifted
        and image_enabled
        and niche_image.supports_brand(brand)
        and (frame_provider is not None or not niche_image._is_replay_screen(screen))
        and _has_time_budget(deadline, now, min_s=image_min_s)
    ):
        # Never validate Step 4 against stale pre_expand_els or a different creator after Step 2 mutated the UI.
        step4_raw_els = raw_els
        step4_app_els = app_els
        step4_ready = True
        if ui_mutated:
            if screen is not None and hasattr(screen, "elements"):
                try:
                    post_raw = list(screen.elements())
                    post_app = filter_app_elements(post_raw)
                    if (
                        post_app
                        and not _has_ad_or_search(post_app)
                        and is_real_video_player(plat, post_app, long_form=False)
                    ):
                        p_creator, _ = _extract_platform_meta(plat, post_app, screen_size)
                        if _same_creator(cur_creator, p_creator, allow_empty_after=False):
                            step4_raw_els = post_raw
                            step4_app_els = post_app
                            raw_els = post_raw
                            app_els = post_app
                            ui_mutated = False
                        else:
                            step4_ready = False
                            screen_drifted = True
                    else:
                        step4_ready = False
                        screen_drifted = True
                except _FATAL_STOP:
                    raise
                except Exception:  # noqa: BLE001 - fail closed without wiping caller app_els
                    step4_ready = False
            else:
                step4_ready = False
        if (
            step4_ready
            and step4_app_els
            and not _has_ad_or_search(step4_app_els)
            and is_real_video_player(plat, step4_app_els, long_form=False)
        ):
            try:
                img_res = niche_image.check_live_screen_niche(
                    screen,
                    brand=brand,
                    classifier=image_classifier,
                    frame_provider=frame_provider,
                    platform=plat,
                    expected_user=expected_user,
                    expected_package=expected_package,
                    raw_elements=step4_raw_els,
                    deadline=deadline,
                    now=now,
                    reuse_cached_frame=not ui_mutated,
                )
                image_used = img_res.frames_checked > 0
                if img_res.matched and img_res.reason:
                    return EnrichedFeedResult(
                        elements=step4_app_els,
                        creator=cur_creator or sig.primary_handle,
                        caption=sig.caption or cur_caption,
                        signals=sig,
                        reason=img_res.reason,
                        source="local_image",
                        caption_expanded=expanded,
                        ocr_used=ocr_used,
                        settled=settled,
                        image_used=True,
                        image_dhash=img_res.frame_dhash,
                    )
            except _FATAL_STOP:
                raise
            except Exception:  # noqa: BLE001 - image fallback must stay fail-closed and non-fatal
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
        image_used=image_used,
    )

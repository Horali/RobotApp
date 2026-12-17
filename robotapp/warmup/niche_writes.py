"""Guarded in-player like and inline follow helpers for watched niche items."""

from __future__ import annotations

import logging
from difflib import SequenceMatcher

from ..ui import Element, find_exact
from . import rules
from .base import SessionCutoff, filter_app_elements, is_already_liked
from .plan import is_own_account, norm_handle

log = logging.getLogger(__name__)

_YT_SHORTS_PLAYER_IDS = (
    ":id/reel_watch_fragment_root",
    ":id/reel_watch_player",
    ":id/reel_player_page_container",
)


def _needs_youtube_shorts_ocr(elements: list[Element]) -> bool:
    """Return True when a YouTube Litho Shorts player has no accessibility creator/action text."""
    has_player = any(e.resource_id.endswith(_YT_SHORTS_PLAYER_IDS) for e in elements)
    if not has_player:
        return False
    for e in elements:
        txt = (e.text or "").strip()
        desc = (e.desc or "").strip()
        low = f"{txt} {desc}".lower()
        if txt.startswith("@") or e.says("Like") or e.says("Liked") or e.says("Unlike"):
            return False
        if e.says("Subscribe") or e.says("Subscribed") or desc.lower().startswith("subscribe to "):
            return False
        if "like this video" in low:
            return False
    return True


def _read_live_write_elements(worker, fallback_elements: list[Element], platform: str) -> tuple[list[Element], bool]:
    """Read current live elements (with YouTube Litho Shorts OCR when needed) before a write tap."""
    driver = worker.driver
    screen = getattr(worker, "screen", None)
    if screen is not None and callable(getattr(screen, "elements", None)):
        raw_unfiltered = screen.elements()
        driver.check_environment(raw_unfiltered)
        if getattr(driver, "recovered_focus", False):
            raw_unfiltered = screen.elements()
        raw = filter_app_elements(raw_unfiltered)
        if platform == "youtube" and _needs_youtube_shorts_ocr(raw):
            try:
                ocr_unfiltered = screen.elements(force_ocr=True)
            except TypeError:
                ocr_unfiltered = None
            if ocr_unfiltered:
                driver.check_environment(ocr_unfiltered)
                if getattr(driver, "recovered_focus", False):
                    try:
                        retry_ocr = screen.elements(force_ocr=True)
                    except TypeError:
                        retry_ocr = None
                    if retry_ocr is not None:
                        ocr_unfiltered = retry_ocr
                raw = filter_app_elements(ocr_unfiltered)
        if raw:
            return raw, True
        return [], False
    raw_fallback = list(fallback_elements) if fallback_elements else []
    driver.check_environment(raw_fallback if raw_fallback else None)
    cur = filter_app_elements(raw_fallback) if raw_fallback else []
    return cur, False


def _extract_live_authors(worker, elements: list[Element], platform: str) -> list[str]:
    """Extract normalized live creator identifiers from fresh player elements."""
    raw_candidates: list[str] = []
    if platform == "youtube":
        if callable(getattr(worker, "_extract_shorts_meta", None)):
            creator, _ = worker._extract_shorts_meta(elements)
            if creator:
                raw_candidates.append(creator)
        else:
            for e in elements:
                txt = (e.text or "").strip()
                if txt.startswith("@") and len(txt) > 1 and not e.says("Subscribe"):
                    raw_candidates.append(txt)
                    break
    elif platform == "tiktok":
        creator = ""
        if callable(getattr(worker, "_extract_meta", None)):
            creator, _ = worker._extract_meta(elements)
        else:
            creator = next(
                (e.text.strip() for e in elements if e.resource_id.endswith(":id/title") and e.text.strip()),
                "",
            )
        from .niche_extract import extract_niche_signals

        sig = extract_niche_signals("tiktok", elements, creator=creator)
        if sig.primary_handle:
            raw_candidates.append(sig.primary_handle)
        if creator:
            raw_candidates.append(creator)
    elif platform == "instagram":
        from .instagram import reel_metadata

        creator, _ = reel_metadata(elements)
        if creator:
            raw_candidates.append(creator)
    out: list[str] = []
    for cand in raw_candidates:
        norm = norm_handle(cand)
        if norm and norm not in out:
            out.append(norm)
    return out


def _extract_live_author(worker, elements: list[Element], platform: str) -> str:
    """Extract the currently visible creator handle from fresh player elements."""
    authors = _extract_live_authors(worker, elements, platform)
    return authors[0] if authors else ""


def _is_ad_or_live_overlay(worker, elements: list[Element]) -> bool:
    """True when the active frame is an ad/sponsored promo or LIVE stream that must never be liked/followed."""
    checker = getattr(worker, "_is_ad_or_live", None)
    if callable(checker) and checker(elements):
        return True
    for el in elements:
        if (el.resource_id or "").endswith((":id/desc", ":id/clips_caption_text", ":id/caption_text_view")):
            continue
        label = f"{el.text} {el.desc}".strip().lower()
        if label in {"sponsored", "paid partnership", "advertisement", "ad", "live", "live now", "tap to watch live"}:
            return True
    return False


def _author_matches(expected: str, live: str) -> bool:
    """Return True only when both expected and live creator handles are present and match."""
    want = norm_handle(expected)
    got = norm_handle(live)
    if not want or not got:
        return False
    if want == got:
        return True
    if len(want) >= 6 and len(got) >= 6 and SequenceMatcher(None, want, got).ratio() >= 0.88:
        return True
    return False


def _find_like_control(worker, elements: list[Element], platform: str, width: int) -> tuple[Element | None, bool]:
    """Return ``(like_button, already_liked)`` for the active short-form player."""
    if platform == "instagram" and callable(getattr(worker, "_find_rail", None)):
        already = worker._find_rail(elements, width, ("liked", "unlike"))
        if already is not None:
            return already, True
        return worker._find_rail(elements, width, ("like",)), False

    if platform == "tiktok":
        for el in elements:
            if not (el.enabled and el.clickable and el.bounds[0] >= width * 0.72):
                continue
            low = f"{el.desc} {el.text}".strip().lower()
            if "share" in low or "comment" in low:
                continue
            if "like video" in low or el.says("Like") or el.says("Liked") or el.says("Unlike"):
                return el, is_already_liked(el)
        if callable(getattr(worker, "_find_rail_button", None)):
            btn = worker._find_rail_button(elements, width, ("liked", "unlike", "remove like", "like video", "like"))
            if btn is not None and "share" not in f"{btn.desc} {btn.text}".lower():
                return btn, is_already_liked(btn)
        return None, False

    if platform == "youtube":
        btn = next(
            (
                e for e in elements
                if e.enabled
                and e.clickable
                and not (e.resource_id or "").endswith((":id/title", ":id/video_title", ":id/description", ":id/caption"))
                and "dislike" not in f"{e.desc} {e.text}".lower()
                and "share" not in f"{e.desc} {e.text}".lower()
                and (
                    any(k in f"{e.desc} {e.text}".lower() for k in ("like this video", "unlike", "remove like", "liked"))
                    or e.says("Like")
                )
            ),
            None,
        )
        return (btn, is_already_liked(btn)) if btn is not None else (None, False)

    return None, False


def _find_inline_follow_control(elements: list[Element], platform: str, width: int, height: int) -> Element | None:
    """Find an inline Follow/Subscribe button without navigating off the active player."""
    if platform == "instagram":
        return next(
            (
                e for e in elements
                if e.enabled
                and e.clickable
                and height * 0.15 <= e.center[1] <= height * 0.93
                and (e.resource_id.endswith(":id/inline_follow_button") or e.says("Follow"))
                and not (e.says("Following") or e.says("Requested"))
            ),
            None,
        )

    if platform == "tiktok":
        return next(
            (
                e for e in elements
                if e.enabled
                and e.clickable
                and e.bounds[0] >= width * 0.72
                and height * 0.25 <= e.center[1] <= height * 0.75
                and (
                    e.resource_id.endswith((":id/j40", ":id/ufr", ":id/fvz"))
                    or (e.desc or "").strip().lower().startswith("follow ")
                    or e.says("Follow")
                )
                and "following" not in f"{e.desc} {e.text}".lower()
                and "friends" not in f"{e.desc} {e.text}".lower()
            ),
            None,
        )

    if platform == "youtube":
        return next(
            (
                e for e in elements
                if e.enabled
                and e.clickable
                and (e.says("Subscribe") or (e.desc or "").strip().lower().startswith("subscribe to "))
                and not e.says("Subscribed")
            ),
            None,
        )

    return None


def _is_own_driver_handle(driver, worker, handle: str) -> bool:
    if not (handle or "").strip():
        return False
    is_own_fn = getattr(driver, "is_own_handle", None)
    if callable(is_own_fn):
        return bool(is_own_fn(handle))
    own = set(worker.spec.own_handles or ())
    if worker.spec.account_handle:
        own.add(worker.spec.account_handle)
    if getattr(driver, "handle", None):
        own.add(driver.handle)
    return is_own_account(handle, own)


def maybe_like_current_niche_item(
    worker,
    elements: list[Element],
    *,
    target_id: str,
    author_handle: str,
    caption: str = "",
    prob: float | None = None,
) -> bool:
    """Like the active watched niche item when target, watch-% gate, and gap rules pass."""
    driver = worker.driver
    if not getattr(driver, "allow_writes", True):
        return False
    if not isinstance(driver.item, dict) or driver.item.get("kind") != "niche":
        return False
    if _is_own_driver_handle(driver, worker, author_handle):
        return False
    if not target_id or driver.remaining("likes") <= 0 or driver.has_engaged("like", target_id):
        return False
    vtubers_probe = bool(driver.is_vtubers_test_brand())
    if not vtubers_probe and driver.watch_s < worker.spec.engage_after_s:
        return False
    if not driver.can_write("like"):
        return False
    eff_prob = float(rules.rule("niche_inline_like_prob")) if prob is None else float(prob)
    if not worker.spec.test_mode and (not vtubers_probe or driver.likes > 0) and driver.rng.random() >= eff_prob:
        return False

    width, _ = worker.screen.size()
    platform = worker.spec.platform
    cur, _is_live = _read_live_write_elements(worker, elements, platform)
    if not cur or _is_ad_or_live_overlay(worker, cur):
        return False
    live_authors = _extract_live_authors(worker, cur, platform)
    if any(_is_own_driver_handle(driver, worker, cand) for cand in live_authors):
        return False
    if not any(_author_matches(author_handle, cand) for cand in live_authors):
        log.warning(
            "niche_writes: skipping like on %s because active creator %r != expected %r",
            platform,
            live_authors[0] if live_authors else "",
            author_handle,
        )
        return False
    btn, already = _find_like_control(worker, cur, platform, width)
    if btn is None:
        return False
    clean_author = norm_handle(author_handle)
    if already:
        driver.emit_engagement("like", target_id, author_handle=clean_author, backfill=True)
        return False
    if not driver.safe_tap(btn):
        return False
    driver.sleep(0.8)
    if platform == "tiktok" and not worker.spec.test_mode:
        from ..adb import AdbPhone

        if isinstance(getattr(worker, "phone", None), AdbPhone):
            chk_els = filter_app_elements(worker.screen.elements())
            chk_btn, liked_now = _find_like_control(worker, chk_els, platform, width)
            if not liked_now and chk_btn is not None:
                live_after = _extract_live_authors(worker, chk_els, platform)
                if not live_after or any(_author_matches(author_handle, c) for c in live_after):
                    heart_icon = next(
                        (e for e in chk_els if e.enabled and e.resource_id.endswith(":id/gfv") and e.bounds[0] >= width * 0.72),
                        None,
                    )
                    driver.safe_tap(heart_icon or chk_btn)
                    driver.sleep(0.6)
                    chk_els = filter_app_elements(worker.screen.elements())
                    chk_btn, liked_now = _find_like_control(worker, chk_els, platform, width)
            log.info(
                "tiktok inline like verify: creator=%r liked_now=%s desc=%r",
                clean_author[:32],
                liked_now,
                (chk_btn.desc if chk_btn is not None else "")[:40],
            )
    if platform == "instagram" and callable(getattr(worker, "_action_blocked", None)):
        after = filter_app_elements(worker.screen.elements())
        if worker._action_blocked(after):
            raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
    driver.emit_engagement("like", target_id, author_handle=clean_author, niche=caption[:80])
    return True


def maybe_follow_inline_niche_creator(
    worker,
    elements: list[Element],
    *,
    author_handle: str,
    prob: float = 0.50,
) -> bool:
    """Follow/Subscribe inline on the active watched niche clip without leaving the player."""
    driver = worker.driver
    handle_key = norm_handle(author_handle)
    if not handle_key or _is_own_driver_handle(driver, worker, author_handle):
        return False

    platform = worker.spec.platform
    action = "subscribe" if platform == "youtube" else "follow"
    target_key = "subscribes" if platform == "youtube" else "follows"
    target_id = f"handle:@{handle_key}"
    if driver.remaining(target_key) <= 0 or driver.has_engaged(action, target_id):
        return False
    vtubers_probe = bool(driver.is_vtubers_test_brand())
    if not vtubers_probe:
        if worker.spec.day_index <= 1:
            return False
        if driver.watch_s < worker.spec.engage_after_s:
            return False
    if not driver.can_write(action):
        return False
    count_done = driver.subscribes if action == "subscribe" else driver.follows
    if not worker.spec.test_mode and (not vtubers_probe or count_done > 0) and driver.rng.random() >= prob:
        return False

    width, height = worker.screen.size()
    cur, _is_live = _read_live_write_elements(worker, elements, platform)
    if not cur or _is_ad_or_live_overlay(worker, cur):
        return False
    live_authors = _extract_live_authors(worker, cur, platform)
    if any(_is_own_driver_handle(driver, worker, cand) for cand in live_authors):
        return False
    if not any(_author_matches(author_handle, cand) for cand in live_authors):
        log.warning(
            "niche_writes: skipping %s on %s because active creator %r != expected %r",
            action,
            platform,
            live_authors[0] if live_authors else "",
            author_handle,
        )
        return False
    if platform == "youtube" and find_exact(cur, "Subscribed") is not None:
        driver.emit_engagement(
            "subscribe", target_id, target_kind="channel", author_handle=handle_key, backfill=True
        )
        return False
    btn = _find_inline_follow_control(cur, platform, width, height)
    if btn is None or not driver.safe_tap(btn):
        return False
    driver.sleep(1.0)
    if platform == "instagram":
        after = filter_app_elements(worker.screen.elements())
        if callable(getattr(worker, "_action_blocked", None)) and worker._action_blocked(after):
            raise SessionCutoff("action_blocked", "Instagram action blocked notice seen")
        if not (find_exact(after, "Following") or _find_inline_follow_control(after, platform, width, height) is None):
            return False
    driver.emit_engagement(action, target_id, target_kind="channel", author_handle=handle_key)
    return True

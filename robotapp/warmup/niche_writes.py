"""Guarded in-player like and inline follow helpers for watched niche items."""

from __future__ import annotations

from ..ui import Element, find_exact
from .base import SessionCutoff, filter_app_elements, is_already_liked
from .plan import is_own_account, norm_handle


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


def maybe_like_current_niche_item(
    worker,
    elements: list[Element],
    *,
    target_id: str,
    author_handle: str,
    caption: str = "",
    prob: float = 0.65,
) -> bool:
    """Like the active watched niche item when target, watch-% gate, and gap rules pass."""
    driver = worker.driver
    if not target_id or driver.remaining("likes") <= 0 or driver.has_engaged("like", target_id):
        return False
    if not driver.can_write("like"):
        return False
    if not worker.spec.test_mode and driver.likes > 0 and driver.rng.random() >= prob:
        return False

    width, _ = worker.screen.size()
    platform = worker.spec.platform
    cur = filter_app_elements(elements) if elements else []
    btn, already = _find_like_control(worker, cur, platform, width) if cur else (None, False)
    if btn is None:
        cur = filter_app_elements(worker.screen.elements())
        driver.check_environment(cur)
        btn, already = _find_like_control(worker, cur, platform, width)
    else:
        driver.check_environment()
    if btn is None:
        return False
    clean_author = norm_handle(author_handle)
    if already:
        driver.emit_engagement("like", target_id, author_handle=clean_author, backfill=True)
        return False
    if not driver.safe_tap(btn):
        return False
    driver.sleep(0.8)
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
    own = set(worker.spec.own_handles or ())
    if worker.spec.account_handle:
        own.add(worker.spec.account_handle)
    if not handle_key or is_own_account(handle_key, own):
        return False

    platform = worker.spec.platform
    action = "subscribe" if platform == "youtube" else "follow"
    target_key = "subscribes" if platform == "youtube" else "follows"
    target_id = f"handle:@{handle_key}"
    if driver.remaining(target_key) <= 0 or driver.has_engaged(action, target_id):
        return False
    if not driver.can_write(action):
        return False
    count_done = driver.subscribes if action == "subscribe" else driver.follows
    if not worker.spec.test_mode and count_done > 0 and driver.rng.random() >= prob:
        return False

    width, height = worker.screen.size()
    cur = filter_app_elements(elements) if elements else []
    btn = _find_inline_follow_control(cur, platform, width, height) if cur else None
    if btn is None and not elements:
        cur = filter_app_elements(worker.screen.elements())
        driver.check_environment(cur)
        btn = _find_inline_follow_control(cur, platform, width, height)
    elif btn is not None:
        driver.check_environment()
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

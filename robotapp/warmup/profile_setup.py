"""Native Android profile setup (avatar, display name, bio, banner) for TikTok, Instagram, and YouTube."""

from __future__ import annotations

import logging
import re
import time
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

from ..media import push_image
from ..post.tiktok import PLAY_PACKAGE, _dismiss_control, _says_play_sheet
from ..ui import Element, find, find_exact, is_system_nav
from .base import WarmupSessionDriver, filter_app_elements, is_safe_warmup_target

log = logging.getLogger("robotapp")

_SAVE_LABELS = ("save", "done", "apply", "confirm", "next", "ok", "use photo", "save as profile picture")
_STORY_TOGGLE_WORDS = ("post to story", "share to story", "add to your story", "share to feed")
_FORBIDDEN_SAVE_WORDS = ("save & post", "save and post", "post to story", "share to story")


def _safe_tap(driver: WarmupSessionDriver, el: Element | None) -> bool:
    if el is None or not is_safe_warmup_target(el):
        return False
    low = f"{el.text} {el.desc}".strip().lower()
    if any(bad in low for bad in _FORBIDDEN_SAVE_WORDS):
        log.warning("profile_setup: refused story-post control %r/%r", el.text, el.desc)
        return False
    driver.screen.tap(el)
    return True


def _dismiss_play_if_shown(driver: WarmupSessionDriver) -> None:
    for _ in range(2):
        els = driver.screen.elements()
        if _says_play_sheet(els) or driver.phone.fore_app()[0] == PLAY_PACKAGE:
            btn = _dismiss_control(els)
            if btn is not None:
                driver.screen.tap(btn)
            else:
                driver.screen.press_back()
            driver.sleep(1.2)
            continue
        break


def _handle_media_permission(driver: WarmupSessionDriver) -> None:
    els = driver.screen.elements()
    low = " ".join(f"{e.text} {e.desc}".lower() for e in els)
    if "allow" in low and any(w in low for w in ("photos", "media", "videos", "access")):
        allow = (
            find_exact(els, "Allow all")
            or find_exact(els, "Allow")
            or find_exact(els, "While using the app")
            or find(els, "Allow access")
        )
        if _safe_tap(driver, allow):
            driver.sleep(1.2)


def _find_save_button(els: list[Element]) -> Element | None:
    for label in _SAVE_LABELS:
        cand = find_exact(els, label)
        if cand is not None and cand.enabled:
            low = f"{cand.text} {cand.desc}".strip().lower()
            if not any(bad in low for bad in _FORBIDDEN_SAVE_WORDS):
                return cand
    for e in els:
        if is_system_nav(e) or not e.enabled:
            continue
        low = f"{e.text} {e.desc}".strip().lower()
        if any(bad in low for bad in _FORBIDDEN_SAVE_WORDS):
            continue
        if e.resource_id.endswith(":id/action_bar_button_action") or any(
            low == k or low.startswith(k + " ") for k in ("save as profile", "save", "done")
        ):
            return e
    return None


def _pick_recent_photo_and_confirm(driver: WarmupSessionDriver) -> bool:
    """Pick the most recently staged photo tile in Android picker, uncheck Story toggles, and confirm."""
    width, height = driver.screen.size()
    deadline = time.monotonic() + 8.0
    picked = False
    while True:
        _handle_media_permission(driver)
        els = [e for e in driver.screen.elements() if not is_system_nav(e)]
        tiles = sorted(
            [
                e
                for e in els
                if e.enabled
                and e.clickable
                and height * 0.16 <= e.bounds[1] <= height * 0.86
                and (width * height) * 0.018 <= e.area <= (width * height) * 0.18
                and "video" not in (e.desc or "").lower()
                and not re.fullmatch(r"\d+:\d{2}", (e.text or "").strip())
                and not any(
                    w in f"{e.text} {e.desc}".lower()
                    for w in ("recents", "albums", "cancel", "camera", "take photo", "avatar", "choose from", "remove")
                )
            ],
            key=lambda e: (e.bounds[1], e.bounds[0]),
        )
        if tiles:
            if "selected" in (tiles[0].desc or "").lower():
                picked = True
            else:
                picked = _safe_tap(driver, tiles[0])
                driver.sleep(1.5)
            break
        if time.monotonic() >= deadline:
            break
        driver.sleep(0.8)

    if not picked:
        return False

    for _ in range(4):
        _handle_media_permission(driver)
        els = [e for e in driver.screen.elements() if not is_system_nav(e)]
        # Never accidentally share an avatar update to Story
        for e in els:
            low = f"{e.text} {e.desc}".lower()
            if any(w in low for w in _STORY_TOGGLE_WORDS) and (e.checked or e.selected):
                driver.screen.tap(e)
                driver.sleep(0.6)
        confirm = _find_save_button(els)
        if confirm is not None and _safe_tap(driver, confirm):
            driver.sleep(1.6)
            continue
        break
    return True


def _back_until(driver: WarmupSessionDriver, check_fn, max_steps: int = 4) -> list[Element]:
    for _ in range(max_steps):
        els = driver.screen.elements()
        if check_fn(els):
            return els
        driver.screen.press_back()
        driver.sleep(1.1)
    return driver.screen.elements()


def _replace_text(driver: WarmupSessionDriver, text: str) -> None:
    if hasattr(driver.screen, "clear_field"):
        try:
            driver.screen.clear_field()
        except Exception:  # noqa: BLE001
            pass
        driver.sleep(0.15)
    driver.screen.set_text(text)


def _find_form_field(elements: list[Element], y_min: float, y_max: float) -> Element | None:
    cands = [
        e
        for e in elements
        if e.enabled
        and e.clickable
        and y_min <= e.bounds[1] <= y_max
        and e.bounds[2] > 450
        and e.area >= 20000
        and not e.resource_id.endswith(":id/form_field_second_right_add_on_button_card")
        and "change font" not in f"{e.text} {e.desc}".lower()
    ]
    if not cands:
        return None
    cands.sort(key=lambda e: e.area)
    return cands[0]


def _instagram_inner_row_target(els: list[Element], row: Element) -> Element:
    """For Instagram Prism form rows (:id/bio, :id/full_name), prefer the inner clickable EditText."""
    rx1, ry1, rx2, ry2 = row.bounds
    inners = [
        e
        for e in els
        if e.enabled
        and e.clickable
        and e.bounds != row.bounds
        and e.area < row.area
        and e.bounds[0] >= rx1
        and e.bounds[1] > ry1
        and e.bounds[2] <= rx2
        and e.bounds[3] <= ry2
        and not e.resource_id.endswith((":id/prism_form_field_container", ":id/form_field_second_right_add_on_button_card"))
        and "change font" not in f"{e.text} {e.desc}".lower()
    ]
    if not inners:
        return row
    inners.sort(key=lambda e: (-e.bounds[1], e.area))
    return inners[0]


def _instagram_on_edit_profile_root(els: list[Element]) -> bool:
    """True when Instagram is still on the root Edit profile screen rather than Bio/Name editor."""
    if any(e.resource_id.endswith(":id/action_bar_title") and e.says("Edit profile") for e in els):
        return True
    has_avatar = any(
        e.resource_id.endswith((":id/change_avatar_button", ":id/profile_pic_imageview"))
        or e.says("Edit picture or avatar")
        or e.says("Edit profile picture")
        for e in els
    )
    has_fields = any(e.resource_id.endswith((":id/bio", ":id/full_name")) for e in els)
    return has_avatar and has_fields


def _instagram_open_prism_subscreen(driver: WarmupSessionDriver, eels: list[Element], row: Element) -> list[Element] | None:
    """Tap an Instagram Edit profile row (preferring its Prism inner EditText) and confirm it opened."""
    target = _instagram_inner_row_target(eels, row)
    if not _safe_tap(driver, target):
        return None
    driver.sleep(1.5)
    sub = filter_app_elements(driver.screen.elements())
    if not _instagram_on_edit_profile_root(sub):
        return sub
    # Retry tapping the lower half of the row (where Prism places the clickable EditText below the label).
    rx1, ry1, rx2, ry2 = row.bounds
    tap_xy = getattr(driver.screen, "tap_xy", None)
    if callable(tap_xy) and ry2 > ry1:
        tap_xy((rx1 + rx2) // 2, ry1 + int((ry2 - ry1) * 0.78))
    else:
        _safe_tap(driver, row)
    driver.sleep(1.5)
    sub = filter_app_elements(driver.screen.elements())
    if _instagram_on_edit_profile_root(sub):
        return None
    return sub


def _instagram_find_sub_field(
    sub: list[Element],
    height: int,
    *,
    ids: tuple[str, ...],
    y_max_ratio: float,
) -> Element | None:
    """Locate the editable field inside Instagram's Bio/Name sub-screen, avoiding Change font overlays."""
    prism = next((e for e in sub if e.enabled and e.resource_id.endswith(":id/prism_form_field_container")), None)
    if prism is not None:
        inner = _instagram_inner_row_target(sub, prism)
        if inner is not prism:
            return inner
        return prism
    by_id = next((e for e in sub if e.enabled and e.resource_id.endswith(ids)), None)
    if by_id is not None:
        return by_id
    return _find_form_field(sub, height * 0.10, height * y_max_ratio)


def _tap_instagram_field_safely(driver: WarmupSessionDriver, sub: list[Element], field: Element) -> None:
    """Tap the text input without hitting overlapping add-on cards such as Bio's 'Change font' button."""
    fx1, fy1, fx2, fy2 = field.bounds
    add_on = next(
        (
            e
            for e in sub
            if e.enabled
            and (
                e.resource_id.endswith(":id/form_field_second_right_add_on_button_card")
                or "change font" in f"{e.text} {e.desc}".lower()
            )
            and e.bounds[0] < fx2
            and e.bounds[2] > fx1
            and e.bounds[1] < fy2
            and e.bounds[3] > fy1
        ),
        None,
    )
    tap_xy = getattr(driver.screen, "tap_xy", None)
    if add_on is not None and callable(tap_xy) and fx2 > fx1 and fy2 > fy1:
        safe_x = min(fx2 - 40, fx1 + max(40, int((fx2 - fx1) * 0.25)))
        safe_y = min(add_on.bounds[1] - 24, fy1 + max(30, int((fy2 - fy1) * 0.25)))
        if safe_y > fy1:
            tap_xy(safe_x, safe_y)
            return
    driver.screen.tap(field)


def _extract_setup(driver: WarmupSessionDriver) -> tuple[bool, str, str, str, str, set[str]]:
    cfg = driver.spec.profile_setup or {}
    raw_fields = cfg.get("fields")
    ordered = [str(f).strip().lower() for f in raw_fields if str(f).strip()] if raw_fields else ["avatar", "name", "bio"]
    # One profile field a day (ClipMaker stamped plans send max_fields=1): never stack edits in one visit, even if
    # a caller sends more.  The first field in the caller's order wins.
    try:
        max_fields = int(cfg.get("max_fields") or 0)
    except (TypeError, ValueError):
        max_fields = 0
    if max_fields > 0:
        ordered = ordered[:max_fields]
    fields = set(ordered)
    return (
        bool(cfg.get("dry_run")),
        str(cfg.get("display_name") or cfg.get("name") or "").strip(),
        str(cfg.get("bio") or "").strip(),
        str(cfg.get("avatar_path") or cfg.get("avatar") or "").strip(),
        str(cfg.get("banner_path") or cfg.get("banner") or "").strip(),
        fields,
    )


def _record_name_cooldown(driver: WarmupSessionDriver, platform: str, verified: dict[str, Any]) -> None:
    verified["name"] = "cooldown"
    days = 7 if platform == "tiktok" else 14
    verified["name_retry_after"] = (driver.wall_clock() + timedelta(days=days)).astimezone(timezone.utc).isoformat()


def _evaluate_setup_verified(
    fields: set[str],
    display_name: str,
    bio: str,
    avatar_path: str,
    verified: dict[str, Any],
    banner_path: str = "",
) -> tuple[bool, str]:
    wanted: list[str] = []
    if "avatar" in fields and avatar_path:
        wanted.append("avatar")
    if "name" in fields and display_name:
        wanted.append("name")
    if "bio" in fields and bio:
        wanted.append("bio")
    if "banner" in fields and banner_path:
        wanted.append("banner")
    if not wanted:
        return False, "no profile fields requested"

    avatar_ok = verified.get("avatar") is True
    bio_ok = verified.get("bio") is True
    banner_ok = verified.get("banner") is True
    name_val = verified.get("name")
    non_name_wanted = [w for w in wanted if w != "name"]
    ok_of = {"avatar": avatar_ok, "bio": bio_ok, "banner": banner_ok}
    non_name_ok = all(ok_of[w] for w in non_name_wanted)
    name_ok = (bool(name_val) and name_val != "cooldown") or (
        name_val == "cooldown" and bool(non_name_wanted) and non_name_ok
    )
    passed = {"avatar": avatar_ok, "name": name_ok, "bio": bio_ok, "banner": banner_ok}
    failed = [w for w in wanted if not passed[w]]
    if failed:
        return False, f"missing: {', '.join(failed)}"
    return True, ""


def _natural_image_name(driver: WarmupSessionDriver, path: Path) -> str:
    ext = path.suffix.lower() if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
    stamp = driver.wall_clock().strftime("%Y%m%d_%H%M%S")
    suffix = f"{driver.rng.randint(100, 999)}"
    return f"IMG_{stamp}_{suffix}{ext}"


def _apply_avatar(driver: WarmupSessionDriver, avatar_path: str, *, suffix: str) -> str:
    del suffix  # keep parameter for callers without leaking platform tags into gallery filenames
    path = Path(avatar_path)
    if not path.is_file():
        return "missing_file"
    push_image(driver.phone, path, driver.spec.user, name=_natural_image_name(driver, path))
    return "pushed"


def setup_instagram_profile(driver: WarmupSessionDriver, poster: Any) -> bool:
    """Open IG Edit profile; verify controls in ``dry_run`` or update avatar, name, and bio."""
    dry_run, display_name, bio, avatar_path, _, fields = _extract_setup(driver)
    driver.emit({"t": "step", "job": driver.spec.job_id, "name": "profile_setup", "platform": "instagram", "dry_run": dry_run})
    if not poster._tap_nav("Profile"):
        driver.emit_profile_setup(False, dry_run=dry_run, error="Profile tab not found")
        return False
    driver.sleep(2.0)
    p_els = filter_app_elements(driver.screen.elements())
    ep = find_exact(p_els, "Edit profile") or find(p_els, "Edit profile")
    if not _safe_tap(driver, ep):
        driver.emit_profile_setup(False, dry_run=dry_run, error="Edit profile button not found")
        return False
    driver.sleep(2.0)

    eels = filter_app_elements(driver.screen.elements())
    pic_btn = next(
        (
            e
            for e in eels
            if e.enabled
            and (
                e.resource_id.endswith((":id/change_avatar_button", ":id/profile_pic_imageview"))
                or e.says("Edit picture or avatar")
                or e.says("Edit profile picture")
            )
        ),
        None,
    )
    name_row = next((e for e in eels if e.enabled and e.resource_id.endswith(":id/full_name")), None) or find_exact(eels, "Name")
    bio_row = next((e for e in eels if e.enabled and e.resource_id.endswith(":id/bio")), None) or find_exact(eels, "Bio")

    if dry_run:
        ok = bool(pic_btn or name_row or bio_row)
        _back_until(driver, lambda cur: bool(find_exact(cur, "Edit profile") or find(cur, "Share profile")))
        poster._tap_nav("Reels")
        driver.sleep(1.5)
        driver.emit_profile_setup(
            ok,
            dry_run=True,
            verified={"controls_found": ok, "pic": bool(pic_btn), "name": bool(name_row), "bio": bool(bio_row)},
        )
        return ok

    verified: dict[str, Any] = {}
    _, height = driver.screen.size()
    try:
        if "avatar" in fields and avatar_path:
            if pic_btn is None:
                log.info(
                    "profile_setup instagram avatar button missing; eels=%s",
                    [(e.resource_id.rsplit("/", 1)[-1], e.desc[:30], e.text[:30]) for e in eels if e.desc or e.text or "pic" in e.resource_id or "avatar" in e.resource_id][:14],
                )
            elif _apply_avatar(driver, avatar_path, suffix="ig") == "pushed":
                if _safe_tap(driver, pic_btn):
                    driver.sleep(1.5)
                    sels = filter_app_elements(driver.screen.elements())
                    lib = (
                        find(sels, "Choose from library")
                        or find(sels, "Choose from gallery")
                        or find(sels, "New profile picture")
                        or find(sels, "Select from library")
                    )
                    if _safe_tap(driver, lib):
                        driver.sleep(1.5)
                        verified["avatar"] = _pick_recent_photo_and_confirm(driver)
                    else:
                        log.info(
                            "profile_setup instagram photo sheet missing library option; sels=%s",
                            [(e.desc[:30], e.text[:30]) for e in sels if e.desc or e.text][:12],
                        )
                        driver.screen.press_back()
                    _back_until(driver, lambda cur: any(e.says("Edit profile") for e in cur), max_steps=3)

        if "name" in fields and display_name:
            eels = filter_app_elements(driver.screen.elements())
            nr = (
                next((e for e in eels if e.enabled and e.resource_id.endswith((":id/full_name", ":id/name_text"))), None)
                or find_exact(eels, "Name")
                or find(eels, "Name")
            )
            sub = _instagram_open_prism_subscreen(driver, eels, nr) if nr is not None else None
            if sub is not None:
                field = _instagram_find_sub_field(
                    sub,
                    height,
                    ids=(":id/full_name", ":id/caption_edit_text", ":id/edit_text"),
                    y_max_ratio=0.40,
                )
                if field is not None and (field.text or "").strip() == display_name[:30]:
                    verified["name"] = display_name[:30]
                    driver.screen.press_back()
                elif field is not None:
                    _tap_instagram_field_safely(driver, sub, field)
                    driver.sleep(0.5)
                    _replace_text(driver, display_name[:30])
                    driver.sleep(0.8)
                    after = filter_app_elements(driver.screen.elements())
                    done = (
                        find_exact(after, "Done")
                        or find_exact(after, "Save")
                        or next(
                            (e for e in after if e.enabled and e.resource_id.endswith((":id/action_bar_button_action", ":id/save"))),
                            None,
                        )
                        or _find_save_button(after)
                    )
                    if done is not None and done.enabled and _safe_tap(driver, done):
                        verified["name"] = display_name[:30]
                        driver.sleep(1.5)
                    else:
                        _record_name_cooldown(driver, "instagram", verified)
                        driver.screen.press_back()
                else:
                    log.info(
                        "profile_setup instagram name field missing; sub=%s",
                        [(e.resource_id.rsplit("/", 1)[-1], e.desc[:28], e.text[:28], e.bounds) for e in sub if e.clickable or e.text or e.desc][:12],
                    )
                    driver.screen.press_back()
                _back_until(driver, lambda cur: any(e.says("Edit profile") for e in cur), max_steps=3)
            elif nr is not None:
                log.info("profile_setup instagram name row tap stayed on Edit profile; nr=%s", nr.bounds)

        if "bio" in fields and bio:
            eels = filter_app_elements(driver.screen.elements())
            br = (
                next((e for e in eels if e.enabled and e.resource_id.endswith((":id/bio", ":id/bio_text"))), None)
                or find_exact(eels, "Bio")
                or find(eels, "Add bio")
                or find(eels, "Bio")
            )
            sub = _instagram_open_prism_subscreen(driver, eels, br) if br is not None else None
            if sub is not None:
                field = _instagram_find_sub_field(
                    sub,
                    height,
                    ids=(":id/caption_edit_text", ":id/bio_edit_text", ":id/edit_text"),
                    y_max_ratio=0.45,
                )
                if field is not None and (field.text or "").strip() == bio[:150]:
                    verified["bio"] = True
                    driver.screen.press_back()
                elif field is not None:
                    _tap_instagram_field_safely(driver, sub, field)
                    driver.sleep(0.5)
                    _replace_text(driver, bio[:150])
                    driver.sleep(0.8)
                    after = filter_app_elements(driver.screen.elements())
                    done = (
                        find_exact(after, "Done")
                        or find_exact(after, "Save")
                        or next(
                            (e for e in after if e.enabled and e.resource_id.endswith((":id/action_bar_button_action", ":id/save"))),
                            None,
                        )
                        or _find_save_button(after)
                    )
                    if done is not None and done.enabled and _safe_tap(driver, done):
                        verified["bio"] = True
                        driver.sleep(1.5)
                    else:
                        log.info(
                            "profile_setup instagram bio save missing; after=%s",
                            [(e.resource_id.rsplit("/", 1)[-1], e.desc[:28], e.text[:28]) for e in after if e.desc or e.text or e.clickable][:12],
                        )
                        driver.screen.press_back()
                else:
                    log.info(
                        "profile_setup instagram bio field missing; sub=%s",
                        [(e.resource_id.rsplit("/", 1)[-1], e.desc[:28], e.text[:28], e.bounds) for e in sub if e.clickable or e.text or e.desc][:12],
                    )
                    driver.screen.press_back()
                _back_until(driver, lambda cur: any(e.says("Edit profile") for e in cur), max_steps=3)
            elif br is not None:
                log.info("profile_setup instagram bio row tap stayed on Edit profile; br=%s", br.bounds)
            else:
                log.info(
                    "profile_setup instagram bio row missing; eels=%s",
                    [(e.resource_id.rsplit("/", 1)[-1], e.desc[:28], e.text[:28]) for e in eels if e.desc or e.text][:14],
                )
    finally:
        _back_until(driver, lambda cur: bool(find_exact(cur, "Edit profile") or find(cur, "Share profile")), max_steps=3)
        poster._tap_nav("Reels")
        driver.sleep(1.5)
        after_nav = filter_app_elements(driver.screen.elements())
        if any(e.says("Edit profile") or e.says("Share profile") for e in after_nav):
            poster._tap_nav("Reels")
            driver.sleep(1.5)

    ok, err = _evaluate_setup_verified(fields, display_name, bio, avatar_path, verified)
    driver.emit_profile_setup(ok, dry_run=False, verified=verified, error=err)
    return ok


def setup_tiktok_profile(driver: WarmupSessionDriver, poster: Any) -> bool:
    """Inspect or update TikTok Profile (supports both Edit profile screen and inline teq/tax/bw8 UI)."""
    dry_run, display_name, bio, avatar_path, _, fields = _extract_setup(driver)
    driver.emit({"t": "step", "job": driver.spec.job_id, "name": "profile_setup", "platform": "tiktok", "dry_run": dry_run})
    if not poster._tap_nav("Profile"):
        driver.emit_profile_setup(False, dry_run=dry_run, error="Profile tab not found")
        return False
    driver.sleep(2.2)
    _dismiss_play_if_shown(driver)

    pels = filter_app_elements(driver.screen.elements())
    promo_close = next(
        (
            e
            for e in pels
            if e.enabled and (e.resource_id.endswith((":id/hsx", ":id/egs")) or (e.says("Close") and e.bounds[1] > 1000))
        ),
        None,
    )
    if promo_close is not None:
        _safe_tap(driver, promo_close)
        driver.sleep(0.8)
        pels = filter_app_elements(driver.screen.elements())

    width, height = driver.screen.size()
    ep_btn = (
        find_exact(pels, "Edit profile")
        or find(pels, "Edit profile")
        or next(
            (
                e
                for e in pels
                if e.enabled and e.says("Edit") and e.bounds[1] < height * 0.16 and e.bounds[0] < width * 0.25
            ),
            None,
        )
    )
    name_inline = next((e for e in pels if e.enabled and e.resource_id.endswith((":id/teq", ":id/tdz"))), None)
    bio_inline = next(
        (
            e
            for e in pels
            if e.enabled
            and (
                e.resource_id.endswith((":id/tb5", ":id/tbw"))
                or (e.clickable and e.resource_id.endswith(":id/tax"))
                or e.says("Add bio")
            )
        ),
        None,
    )
    photo_inline = next(
        (
            e
            for e in pels
            if e.enabled
            and (
                e.resource_id.endswith((":id/by_", ":id/tbm", ":id/bw8"))
                or (e.says("Profile photo") and e.bounds[2] - e.bounds[0] >= 120)
            )
        ),
        None,
    )

    if dry_run:
        verified: dict[str, Any] = {
            "edit_btn": bool(ep_btn),
            "name_inline": bool(name_inline),
            "bio_inline": bool(bio_inline),
            "photo_inline": bool(photo_inline),
        }
        if ep_btn is not None and _safe_tap(driver, ep_btn):
            driver.sleep(1.5)
            ed_els = filter_app_elements(driver.screen.elements())
            verified["edit_screen_fields"] = bool(find(ed_els, "Name") or find(ed_els, "Bio") or find(ed_els, "photo"))
            driver.screen.press_back()
            driver.sleep(1.0)
        ok = bool(ep_btn or (name_inline and (bio_inline or photo_inline)))
        poster._tap_nav("Home")
        driver.sleep(1.5)
        driver.emit_profile_setup(ok, dry_run=True, verified={**verified, "controls_found": ok})
        return ok

    verified_live: dict[str, Any] = {}
    in_edit_screen = False
    if ep_btn is not None and _safe_tap(driver, ep_btn):
        driver.sleep(1.5)
        after_ep = filter_app_elements(driver.screen.elements())
        in_edit_screen = any(e.says("Edit profile") for e in after_ep) or (
            any(e.says("Change photo") or e.says("Edit photo") or e.says("Bio") for e in after_ep)
            and not any(e.says("Following") or e.says("Follower") or e.says("Followers") for e in after_ep)
        )

    def _on_profile_root(cur: list[Element]) -> bool:
        return any(
            e.says("Followers")
            or e.says("Follower")
            or e.says("Following")
            or e.resource_id.endswith((":id/teq", ":id/taw", ":id/ta5", ":id/tdz", ":id/tb5", ":id/by_"))
            for e in cur
        )

    def _on_step_screen(cur: list[Element]) -> bool:
        if in_edit_screen:
            return any(e.says("Edit profile") for e in cur) and any(
                e.says("Name") or e.says("Bio") or e.says("photo") for e in cur
            )
        return _on_profile_root(cur)

    try:
        if "avatar" in fields and avatar_path and _apply_avatar(driver, avatar_path, suffix="tt") == "pushed":
            cur = filter_app_elements(driver.screen.elements())
            if in_edit_screen:
                p_target = (
                    find(cur, "Change photo")
                    or find(cur, "Edit photo")
                    or find(cur, "Add photo")
                    or find(cur, "Profile photo")
                    or find(cur, "photo")
                    or find(cur, "avatar")
                    or next((e for e in cur if e.enabled and e.resource_id.endswith((":id/by_", ":id/tbm", ":id/bw8"))), None)
                )
            else:
                p_target = (
                    next((e for e in cur if e.enabled and e.clickable and e.resource_id.endswith((":id/by_", ":id/tbm", ":id/bw8"))), None)
                    or next((e for e in cur if e.enabled and e.says("Profile photo") and e.bounds[2] - e.bounds[0] >= 120), None)
                    or find(cur, "Change photo")
                    or find(cur, "Profile photo")
                )
            if p_target is not None and _safe_tap(driver, p_target):
                driver.sleep(1.5)
                sels = filter_app_elements(driver.screen.elements())
                up = (
                    find(sels, "Select from gallery")
                    or find(sels, "Choose from gallery")
                    or find(sels, "Upload photo")
                    or find(sels, "Select photo")
                    or find(sels, "Change photo")
                    or find(sels, "Edit photo")
                    or find(sels, "Add photo")
                )
                if up is not None:
                    _safe_tap(driver, up)
                    driver.sleep(1.5)
                verified_live["avatar"] = _pick_recent_photo_and_confirm(driver)
                _back_until(driver, _on_step_screen, max_steps=3)
            else:
                log.info(
                    "profile_setup tiktok avatar target missing (in_edit=%s); cur=%s",
                    in_edit_screen,
                    [(e.resource_id.rsplit("/", 1)[-1], e.desc[:30], e.text[:30]) for e in cur if e.desc or e.text][:14],
                )

        if "name" in fields and display_name:
            cur = filter_app_elements(driver.screen.elements())
            n_target = (
                (find_exact(cur, "Name") or find(cur, "Name"))
                if in_edit_screen
                else next((e for e in cur if e.enabled and e.resource_id.endswith((":id/teq", ":id/tdz"))), None)
            )
            if n_target is not None and (n_target.text or "").strip() == display_name[:30]:
                verified_live["name"] = display_name[:30]
            elif _safe_tap(driver, n_target):
                driver.sleep(1.5)
                sub = filter_app_elements(driver.screen.elements())
                low_all = " ".join(f"{e.text} {e.desc}".lower() for e in sub)
                if "once every 7 days" in low_all or ("change your nickname" in low_all and "days" in low_all):
                    _record_name_cooldown(driver, "tiktok", verified_live)
                    driver.screen.press_back()
                else:
                    field = _find_form_field(sub, height * 0.12, height * 0.40)
                    if (field is not None and (field.text or "").strip() == display_name[:30]) or any(
                        (e.text or "").strip() == display_name[:30] for e in sub
                    ):
                        verified_live["name"] = display_name[:30]
                        driver.screen.press_back()
                    else:
                        if field is not None:
                            driver.screen.tap(field)
                            driver.sleep(0.5)
                        _replace_text(driver, display_name[:30])
                        driver.sleep(0.8)
                        save = _find_save_button(filter_app_elements(driver.screen.elements()))
                        if _safe_tap(driver, save):
                            driver.sleep(1.5)
                            verified_live["name"] = display_name[:30]
                _back_until(driver, _on_step_screen, max_steps=3)

        if "bio" in fields and bio:
            cur = filter_app_elements(driver.screen.elements())
            b_target = (
                (find_exact(cur, "Bio") or find(cur, "Bio"))
                if in_edit_screen
                else (
                    next((e for e in cur if e.enabled and e.resource_id.endswith((":id/tb5", ":id/tbw"))), None)
                    or next((e for e in cur if e.enabled and e.clickable and e.resource_id.endswith(":id/tax")), None)
                    or find(cur, "Add bio")
                    or find_exact(cur, "Bio")
                )
            )
            if b_target is not None and (b_target.text or "").strip() == bio[:80]:
                verified_live["bio"] = True
            elif _safe_tap(driver, b_target):
                driver.sleep(1.5)
                sub = filter_app_elements(driver.screen.elements())
                field = _find_form_field(sub, height * 0.12, height * 0.45)
                if (field is not None and (field.text or "").strip() == bio[:80]) or any(
                    (e.text or "").strip() == bio[:80] for e in sub
                ):
                    verified_live["bio"] = True
                    driver.screen.press_back()
                else:
                    if field is not None:
                        driver.screen.tap(field)
                        driver.sleep(0.5)
                    _replace_text(driver, bio[:80])
                    driver.sleep(0.8)
                    after_bio = filter_app_elements(driver.screen.elements())
                    save = _find_save_button(after_bio)
                    if _safe_tap(driver, save):
                        driver.sleep(1.5)
                        verified_live["bio"] = True
                    elif any((e.text or "").strip() == bio[:80] for e in after_bio):
                        verified_live["bio"] = True
                        driver.screen.press_back()
                    else:
                        log.info(
                            "profile_setup tiktok bio save missing (in_edit=%s); after=%s",
                            in_edit_screen,
                            [(e.resource_id.rsplit("/", 1)[-1], e.enabled, e.desc[:28], e.text[:28]) for e in after_bio if e.desc or e.text or e.clickable][:14],
                        )
                _back_until(driver, _on_step_screen, max_steps=3)
            else:
                log.info(
                    "profile_setup tiktok bio target missing (in_edit=%s); cur=%s",
                    in_edit_screen,
                    [(e.resource_id.rsplit("/", 1)[-1], e.desc[:28], e.text[:28]) for e in cur if e.desc or e.text][:14],
                )
    finally:
        _back_until(driver, _on_profile_root, max_steps=3)
        poster._tap_nav("Home")
        driver.sleep(1.5)

    ok, err = _evaluate_setup_verified(fields, display_name, bio, avatar_path, verified_live)
    driver.emit_profile_setup(ok, dry_run=False, verified=verified_live, error=err)
    return ok


def setup_youtube_profile(driver: WarmupSessionDriver, poster: Any) -> bool:
    """Open YT You -> View channel -> Edit channel; verify or update name, description, avatar, and banner."""
    dry_run, display_name, bio, avatar_path, banner_path, fields = _extract_setup(driver)
    driver.emit({"t": "step", "job": driver.spec.job_id, "name": "profile_setup", "platform": "youtube", "dry_run": dry_run})
    poster._open_you()
    driver.sleep(1.8)
    vc = None
    already_on_channel = False
    for idx in range(4):
        els = driver.screen.elements()
        if find(els, "Edit channel") is not None:
            already_on_channel = True
            break
        vc = find_exact(els, "View channel") or find(els, "View channel")
        if vc is not None:
            break
        if idx == 1:
            poster._back_to_feed()
            poster._open_you()
            driver.sleep(1.5)
        elif idx < 3:
            driver.sleep(1.0)
    if not already_on_channel:
        if not _safe_tap(driver, vc):
            log.info(
                "profile_setup youtube View channel missing; els=%s",
                [(e.resource_id.rsplit("/", 1)[-1], e.desc[:28], e.text[:28]) for e in filter_app_elements(driver.screen.elements()) if e.desc or e.text][:14],
            )
            poster._back_to_feed()
            driver.emit_profile_setup(False, dry_run=dry_run, error="View channel button not found")
            return False
        driver.sleep(1.8)
    if driver.handle is None:
        from .youtube import extract_youtube_handle

        ch_els = driver.screen.elements()
        driver.handle = extract_youtube_handle(ch_els, driver.screen.size()[1])

    ed = None
    for idx in range(4):
        ed = find(driver.screen.elements(), "Edit channel")
        if ed is not None or idx == 3:
            break
        driver.sleep(1.0)
    if not _safe_tap(driver, ed):
        poster._back_to_feed()
        driver.emit_profile_setup(False, dry_run=dry_run, error="Edit channel button not found")
        return False
    driver.sleep(2.0)

    eels = filter_app_elements(driver.screen.elements())
    photo_btn = find(eels, "Update profile photo")
    banner_btn = find(eels, "Update channel banner")
    name_btn = find(eels, "Edit name")
    desc_btn = find(eels, "Edit description")

    if dry_run:
        ok = bool(photo_btn and name_btn and desc_btn)
        poster._back_to_feed()
        home_tab = find_exact(filter_app_elements(driver.screen.elements()), "Home")
        if home_tab is not None:
            _safe_tap(driver, home_tab)
        driver.sleep(1.5)
        driver.emit_profile_setup(
            ok,
            dry_run=True,
            verified={
                "controls_found": ok,
                "photo": bool(photo_btn),
                "banner": bool(banner_btn),
                "name": bool(name_btn),
                "desc": bool(desc_btn),
            },
        )
        return ok

    verified: dict[str, Any] = {}
    _, height = driver.screen.size()

    def _on_edit_channel(cur: list[Element]) -> bool:
        return any(e.says("Edit channel") or e.says("Edit name") for e in cur)

    try:
        if "name" in fields and display_name and _safe_tap(driver, name_btn):
            driver.sleep(1.5)
            sub = filter_app_elements(driver.screen.elements())
            field = _find_form_field(sub, height * 0.45, height * 0.80)
            if field is not None and (field.text or "").strip() == display_name[:100]:
                verified["name"] = display_name[:100]
                driver.screen.press_back()
            elif field is not None:
                driver.screen.tap(field)
                driver.sleep(0.5)
                _replace_text(driver, display_name[:100])
                driver.sleep(0.8)
                save = find_exact(filter_app_elements(driver.screen.elements()), "Save")
                if save is not None and save.enabled and _safe_tap(driver, save):
                    verified["name"] = display_name[:100]
                    driver.sleep(1.5)
                else:
                    _record_name_cooldown(driver, "youtube", verified)
                    driver.screen.press_back()
            else:
                driver.screen.press_back()
            _back_until(driver, _on_edit_channel, max_steps=3)

        if "bio" in fields and bio:
            cur_eels = filter_app_elements(driver.screen.elements())
            desc_btn = (
                find(cur_eels, "Edit description")
                or find(cur_eels, "Edit channel description")
                or find(cur_eels, "Add a description")
                or next(
                    (
                        e
                        for e in cur_eels
                        if e.enabled
                        and e.clickable
                        and ("description" in f"{e.text} {e.desc}".lower())
                        and height * 0.15 <= e.bounds[1] <= height * 0.85
                    ),
                    None,
                )
                or find(cur_eels, "Description")
            )
            if desc_btn is None:
                log.info(
                    "profile_setup youtube description button missing; eels=%s",
                    [(e.resource_id.rsplit("/", 1)[-1], e.clickable, e.desc[:30], e.text[:30], e.bounds) for e in cur_eels if e.desc or e.text or e.clickable][:16],
                )
            elif _safe_tap(driver, desc_btn):
                driver.sleep(1.5)
                sub = filter_app_elements(driver.screen.elements())
                field = _find_form_field(sub, height * 0.10, height * 0.85)
                if (field is not None and (field.text or "").strip() == bio[:200]) or any(
                    (e.text or "").strip() == bio[:200] for e in sub
                ):
                    verified["bio"] = True
                    driver.screen.press_back()
                elif field is not None:
                    driver.screen.tap(field)
                    driver.sleep(0.5)
                    _replace_text(driver, bio[:200])
                    driver.sleep(0.8)
                    after_sub = filter_app_elements(driver.screen.elements())
                    save = find_exact(after_sub, "Save") or _find_save_button(after_sub)
                    if save is not None and save.enabled and _safe_tap(driver, save):
                        verified["bio"] = True
                        driver.sleep(1.5)
                    elif any((e.text or "").strip() == bio[:200] for e in after_sub):
                        verified["bio"] = True
                        driver.screen.press_back()
                    else:
                        log.info(
                            "profile_setup youtube bio save missing; after=%s",
                            [(e.resource_id.rsplit("/", 1)[-1], e.enabled, e.desc[:28], e.text[:28], e.bounds) for e in after_sub if e.desc or e.text or e.clickable][:14],
                        )
                        driver.screen.press_back()
                else:
                    log.info(
                        "profile_setup youtube bio field missing; sub=%s",
                        [(e.resource_id.rsplit("/", 1)[-1], e.clickable, e.desc[:28], e.text[:28], e.bounds) for e in sub if e.desc or e.text or e.clickable][:14],
                    )
                    driver.screen.press_back()
                _back_until(driver, _on_edit_channel, max_steps=3)

        if "avatar" in fields and avatar_path and _apply_avatar(driver, avatar_path, suffix="yt") == "pushed":
            photo_btn = find(filter_app_elements(driver.screen.elements()), "Update profile photo")
            if _safe_tap(driver, photo_btn):
                driver.sleep(1.5)
                sels = filter_app_elements(driver.screen.elements())
                dev = (
                    find(sels, "Choose from your photos")
                    or find(sels, "Device photos")
                    or find(sels, "Gallery")
                    or find(sels, "Choose photo")
                )
                if dev is not None:
                    _safe_tap(driver, dev)
                    driver.sleep(1.5)
                verified["avatar"] = _pick_recent_photo_and_confirm(driver)
                _back_until(driver, _on_edit_channel, max_steps=3)

        if "banner" in fields and banner_path and Path(banner_path).is_file():
            banner_p = Path(banner_path)
            push_image(driver.phone, banner_p, driver.spec.user, name=_natural_image_name(driver, banner_p))
            banner_btn = find(filter_app_elements(driver.screen.elements()), "Update channel banner")
            if _safe_tap(driver, banner_btn):
                driver.sleep(1.5)
                sels = filter_app_elements(driver.screen.elements())
                dev = find(sels, "Choose from your photos") or find(sels, "Gallery")
                if dev is not None:
                    _safe_tap(driver, dev)
                    driver.sleep(1.5)
                verified["banner"] = _pick_recent_photo_and_confirm(driver)
                _back_until(driver, _on_edit_channel, max_steps=3)
    finally:
        poster._back_to_feed()
        home_tab = find_exact(filter_app_elements(driver.screen.elements()), "Home")
        if home_tab is not None:
            _safe_tap(driver, home_tab)
        driver.sleep(1.5)

    ok, err = _evaluate_setup_verified(fields, display_name, bio, avatar_path, verified, banner_path)
    driver.emit_profile_setup(ok, dry_run=False, verified=verified, error=err)
    return ok

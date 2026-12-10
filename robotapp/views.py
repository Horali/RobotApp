"""Reading a post's view count from the phone (PLAN section 6.8).

The 24-hour views come from the account's own profile: every phone app shows the play count on
each post's tile. The robot reads the newest unpinned tile's number in the brand's next morning
sitting, right before that app's new post, so the reading is about 23 h 50 min old - which
ClipMaker counts as the 24-hour one from 23 h 30 min on (the user's answer, 2026-11-18).

No taps that post anything: the profile is opened, the number is read, the profile is left.
"""

from __future__ import annotations

import logging
import re
import time

from .adb import Phone
from .post.tiktok import tiktok_package
from .ui import Element, Screen, Signature, clear_blockers, find, find_exact, is_system_nav, wait_for

log = logging.getLogger("robotapp")

PROFILE = {
    "tiktok": Signature("tiktok profile", any_of=("Edit profile", "Followers", "Following")),
    "instagram": Signature("instagram profile", any_of=("Edit profile", "Followers", "Following", "Posts")),
}

_HEADER_METRIC_IDS = ("profile_header_", "row_profile_header")

_VIEWS_BEFORE_WORD_RE = re.compile(
    r"(?<!\d)(\d[\d,]*(?:\.\d+)?)\s*([KkMm]?)\s+(?:views?|plays?)\b",
    re.I,
)
_VIEWS_AFTER_WORD_RE = re.compile(
    r"\b(?:view\s+count|views?|plays?)\s*[:\-]?\s*(\d[\d,]*(?:\.\d+)?)\s*([KkMm]?)\b",
    re.I,
)


def _scale_number(num_text: str, unit: str) -> int | None:
    try:
        value = float(num_text.replace(",", ""))
    except ValueError:
        return None
    u = unit.upper()
    if u == "K":
        value *= 1_000
    elif u == "M":
        value *= 1_000_000
    return int(round(value))


def parse_count(text: str) -> int | None:
    """'1,234' -> 1234; '1.2K' -> 1200; '▶ 812' -> 812; 'Reel by x, 142 views' -> 142; else None."""
    raw = (text or "").strip().replace("\u00a0", " ")
    if not raw:
        return None
    stripped = re.sub(r"^[\u25b6\u25b7\u25ba\u25b8\u25b2\u25bc\s]+", "", raw).replace(",", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KkMm]?)", stripped)
    if m:
        return _scale_number(m.group(1), m.group(2))
    for pattern in (_VIEWS_BEFORE_WORD_RE, _VIEWS_AFTER_WORD_RE):
        found = pattern.search(raw)
        if found:
            return _scale_number(found.group(1), found.group(2))
    return None


def _overlaps_pinned(element: Element, pinned_boxes: list[tuple[int, int, int, int]]) -> bool:
    if not pinned_boxes:
        return False
    cx, cy = element.center
    for x1, y1, x2, y2 in pinned_boxes:
        if x1 <= cx <= x2 and y1 <= cy <= y2:
            return True
    return False


def _numbers_on_tiles(elements: list[Element], screen_height: int) -> list[int]:
    """The play counts on unpinned profile grid tiles: lower part of the screen, top-left first."""
    pinned_boxes: list[tuple[int, int, int, int]] = []
    for element in elements:
        if is_system_nav(element):
            continue
        combined = f"{element.text} {element.desc}".lower()
        if "pinned" in combined and element.bounds[1] >= screen_height * 0.25:
            x1, y1, x2, y2 = element.bounds
            # Expand a small "Pinned" icon/badge to cover its surrounding grid tile (~360x600 px).
            if (x2 - x1) < 220 and (y2 - y1) < 220:
                pinned_boxes.append((max(0, x1 - 180), max(0, y1 - 120), x2 + 220, y2 + 520))
            else:
                pinned_boxes.append((x1, y1, x2, y2))

    found: list[tuple[int, int, int]] = []
    for element in elements:
        if is_system_nav(element) or (element.resource_id or "").startswith("com.android.systemui:"):
            continue
        rid_low = (element.resource_id or "").lower()
        if any(marker in rid_low for marker in _HEADER_METRIC_IDS):
            continue
        x1, y1, x2, y2 = element.bounds
        if y1 < screen_height * 0.30:  # header follower/following counts live above this line
            continue
        if element.bounds != (0, 0, 0, 0) and y1 >= screen_height * 0.89:  # bottom tab bar badges
            continue
        combined_low = f"{element.text} {element.desc}".lower()
        if "pinned" in combined_low or _overlaps_pinned(element, pinned_boxes):
            continue
        count = parse_count(element.text or "")
        if count is None:
            count = parse_count(element.desc or "")
        if count is None:
            continue
        found.append((y1, x1, count))
    found.sort()
    return [count for _, _, count in found]


def _tap_profile_tab(screen: Screen, elements: list[Element], height: int) -> bool:
    for element in elements:
        if is_system_nav(element) or (element.resource_id or "").startswith("com.android.systemui:"):
            continue
        if not element.enabled:
            continue
        in_bar = element.bounds == (0, 0, 0, 0) or element.bounds[1] >= height * 0.85
        if in_bar and (element.says("Profile") or (element.resource_id or "").endswith(":id/profile_tab")):
            screen.tap(element)
            return True
    return False


def _tap_reels_tab(screen: Screen, elements: list[Element], height: int) -> bool:
    candidates = [
        e for e in elements
        if not is_system_nav(e)
        and not (e.resource_id or "").startswith("com.android.systemui:")
        and e.enabled
        and height * 0.20 <= e.bounds[1] < height * 0.85
    ]
    exact = next((e for e in candidates if e.says("Reels")), None)
    target = exact or next(
        (e for e in candidates if "reels" in f"{e.text} {e.desc}".lower()),
        None,
    )
    if target is None:
        return False
    screen.tap(target)
    return True


def _clear_saved_chooser(screen: Screen, elements: list[Element]) -> str:
    """Handle Meta's one-tap saved-profile chooser (including Bloks spinner states).

    Returns `'tapped'` when Continue was tapped, `'waiting'` when the chooser is visible without
    a ready button yet (spinner over slow proxy), or `''` when not on the chooser.
    """
    app_els = [e for e in elements if not (e.resource_id or "").startswith("com.android.systemui:")]
    text = " ".join(f"{e.text} {e.desc}" for e in app_els).lower()
    markers = ("use another profile", "log into another account", "log in to another account")
    has_marker = any(m in text for m in markers) or (
        "create new account" in text and "password" not in text and find_exact(app_els, "Log in") is None
    )
    if not has_marker:
        return ""
    cont = (
        next((e for e in app_els if e.enabled and e.clickable and e.says("Continue")), None)
        or find_exact(app_els, "Continue")
        or next(
            (
                e for e in app_els
                if e.enabled
                and (
                    (e.text or "").strip().lower().startswith("continue as ")
                    or (e.desc or "").strip().lower().startswith("continue as ")
                )
            ),
            None,
        )
    )
    if cont is not None and cont.enabled:
        screen.tap(cont)
        return "tapped"
    return "waiting"


def _scroll_profile_grid(screen: Screen, width: int, height: int) -> bool:
    """Scroll profile grid up gently so 'Discover people' carousels reveal clipped Row 1 play counts."""
    drag = getattr(screen, "drag", None)
    if callable(drag):
        try:
            drag(width // 2, int(height * 0.72), width // 2, int(height * 0.35), steps=14)
            return True
        except TypeError:
            try:
                drag(width // 2, int(height * 0.72), width // 2, int(height * 0.35))
                return True
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
    swipe = getattr(screen, "swipe_up", None)
    if callable(swipe):
        try:
            swipe()
            return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _screen_sample(elements: list[Element], limit: int = 12) -> list[str]:
    out: list[str] = []
    for e in elements:
        if (e.resource_id or "").startswith("com.android.systemui:"):
            continue
        lbl = (e.text or e.desc or "").strip()
        if lbl and lbl not in out:
            out.append(lbl[:50])
            if len(out) >= limit:
                break
    return out


def read_views(phone: Phone, screen: Screen, platform: str, user: int) -> int | None:
    """Open the app's own profile and read the newest unpinned post's play count. None when unread."""
    package = {
        "tiktok": tiktok_package(user),        # trill in the owner user, the US build in a space
        "instagram": "com.instagram.android",
    }.get(platform)
    signature = PROFILE.get(platform)
    if package is None or signature is None:
        return None
    phone.start_app(package, user)
    width, height = screen.size()

    tapped_profile = False
    empty_polls = 0
    back_tries = 0
    chooser_taps = 0
    is_fake = getattr(phone, "serial", "") == "fake"
    for attempt in range(14):
        time.sleep(2.0)
        elements = screen.elements()
        if not elements:
            empty_polls += 1
            if is_fake and empty_polls >= 3:
                break
            continue
        empty_polls = 0
        if signature.matches(elements):
            tapped_profile = True
            break
        if platform == "instagram":
            chooser = _clear_saved_chooser(screen, elements)
            if chooser == "tapped":
                chooser_taps += 1
                if chooser_taps <= 3:
                    continue
            elif chooser == "waiting":
                continue
        if _tap_profile_tab(screen, elements, height):
            tapped_profile = True
            break
        try:
            if clear_blockers(screen, elements, ("Profile", "Home", "Reels"), platform=platform):
                continue
        except Exception:  # noqa: BLE001 - best effort on minimal fake screens
            pass
        # Sub-screens (e.g. own-Reel viewer with 'Boost reel' or modal sheet without bottom Profile tab):
        # back out cleanly instead of stalling until wait_for times out.
        if attempt >= 2 and back_tries < 3:
            app_els = [e for e in elements if not (e.resource_id or "").startswith("com.android.systemui:")]
            in_app_back = next(
                (
                    e for e in app_els
                    if e.enabled
                    and e.says("Back")
                    and (e.bounds == (0, 0, 0, 0) or e.bounds[1] < height * 0.30)
                ),
                None,
            )
            home_tab = next(
                (
                    e for e in app_els
                    if e.enabled
                    and e.says("Home")
                    and (e.bounds == (0, 0, 0, 0) or e.bounds[1] >= height * 0.85)
                ),
                None,
            )
            if in_app_back is not None:
                screen.tap(in_app_back)
                back_tries += 1
            elif home_tab is not None:
                screen.tap(home_tab)
                back_tries += 1
            elif hasattr(screen, "press_back"):
                screen.press_back()
                back_tries += 1
    if not tapped_profile:
        elements = screen.elements()
        _tap_profile_tab(screen, elements, height)

    try:
        wait_for(screen, signature, 30)
    except Exception as exc:  # noqa: BLE001 - the profile did not open (logged out, an update): the caller asks
        try:
            sample = _screen_sample(screen.elements())
        except Exception:  # noqa: BLE001
            sample = []
        log.warning("views: %s (user=%d) profile did not open (%s); on screen: %s", platform, user, exc, sample)
        return None
    time.sleep(1.5)
    try:
        clear_blockers(screen, screen.elements(), ("Edit profile", "Reels", "Profile", "Posts"), platform=platform)
    except Exception:  # noqa: BLE001
        pass

    if platform == "instagram":
        # Instagram's main grid shows no play counts; its Reels tab does (under the header).
        reels_tapped = _tap_reels_tab(screen, screen.elements(), height)
        if reels_tapped:
            time.sleep(2.5)
        for poll in range(6):
            els = screen.elements()
            counts = _numbers_on_tiles(els, height)
            if counts:
                return counts[0]
            if not reels_tapped and _tap_reels_tab(screen, els, height):
                reels_tapped = True
                time.sleep(2.5)
                continue
            # 2026-12-10: Instagram's 'Discover people' carousel pushes profile_tab_layout down so
            # Row 1 play counts sit below y=2196 off-screen until scrolled gently upward.
            if poll in (2, 4):
                if _scroll_profile_grid(screen, width, height):
                    time.sleep(1.5)
                    continue
            if poll < 5:
                time.sleep(2.5)
        log.warning(
            "views: instagram (user=%d) no Reel tile play counts found (reels_tapped=%s); on screen: %s",
            user,
            reels_tapped,
            _screen_sample(screen.elements()),
        )
        return None

    for poll in range(4):
        els = screen.elements()
        counts = _numbers_on_tiles(els, height)
        if counts:
            return counts[0]
        if poll == 2 and _scroll_profile_grid(screen, width, height):
            time.sleep(1.5)
            continue
        if poll < 3:
            time.sleep(2.0)
    log.warning(
        "views: %s (user=%d) no profile tile play counts found; on screen: %s",
        platform,
        user,
        _screen_sample(screen.elements()),
    )
    return None

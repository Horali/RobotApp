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
from .ui import Element, Screen, Signature, clear_blockers, find_exact, is_system_nav, wait_for

log = logging.getLogger("robotapp")

PROFILE = {
    "tiktok": Signature("tiktok profile", any_of=("Edit profile", "Followers", "Following")),
    "instagram": Signature("instagram profile", any_of=("Edit profile", "Followers", "Following", "Posts")),
}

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
        if is_system_nav(element):
            continue
        x1, y1, x2, y2 = element.bounds
        if y1 < screen_height * 0.30:  # header follower/following counts live above this line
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
        if is_system_nav(element):
            continue
        if element.enabled and element.says("Profile") and element.bounds[1] >= height * 0.85:
            screen.tap(element)
            return True
    return False


def _tap_reels_tab(screen: Screen, elements: list[Element], height: int) -> bool:
    candidates = [
        e for e in elements
        if not is_system_nav(e) and e.enabled and height * 0.20 <= e.bounds[1] < height * 0.85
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


def _clear_saved_chooser(screen: Screen, elements: list[Element]) -> bool:
    text = " ".join(f"{e.text} {e.desc}" for e in elements).lower()
    if "use another profile" not in text and "log into another account" not in text:
        return False
    cont = find_exact(elements, "Continue")
    if cont is not None and cont.enabled:
        screen.tap(cont)
        return True
    return False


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
    height = screen.size()[1]

    tapped_profile = False
    for attempt in range(3):
        time.sleep(2.0)
        elements = screen.elements()
        if not elements:
            continue
        if signature.matches(elements):
            tapped_profile = True
            break
        if platform == "instagram" and _clear_saved_chooser(screen, elements):
            continue
        if _tap_profile_tab(screen, elements, height):
            tapped_profile = True
            break
        try:
            clear_blockers(screen, elements, ("Profile", "Home", "Reels"), platform=platform)
        except Exception:  # noqa: BLE001 - best effort on minimal fake screens
            pass
    if not tapped_profile:
        elements = screen.elements()
        _tap_profile_tab(screen, elements, height)

    try:
        wait_for(screen, signature, 30)
    except Exception:  # noqa: BLE001 - the profile did not open (logged out, an update): the caller asks
        return None
    time.sleep(1.5)
    if platform == "instagram":
        # Instagram's main grid shows no play counts; its Reels tab does (under the header).
        if _tap_reels_tab(screen, screen.elements(), height):
            time.sleep(2.5)
        for poll in range(6):
            counts = _numbers_on_tiles(screen.elements(), height)
            if counts:
                return counts[0]
            if poll < 5:
                time.sleep(2.5)
        return None

    for poll in range(4):
        counts = _numbers_on_tiles(screen.elements(), height)
        if counts:
            return counts[0]
        if poll < 3:
            time.sleep(2.0)
    return None

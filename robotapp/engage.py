"""Watching, not liking (PLAN §6.3, §6.4 step 12).

The guide's rule: after posting, do not just post and close the app. The robot watches 3-5 minutes with uneven
swipes, likes nothing, follows nobody and comments nowhere. Plain `input swipe` is used, so uiautomator2 is not
attached while the feed scrolls.
"""

from __future__ import annotations

import logging
import random
import time
from datetime import datetime

from .adb import Phone
from .human import Humanizer
from .window import WIB, build_mode, in_window

log = logging.getLogger("robotapp")


def engage(
    phone: Phone,
    minutes: tuple[float, float] = (3.0, 5.0),
    stop_at: datetime | None = None,
    *,
    screen=None,
    human: Humanizer | None = None,
    input_driver=None,
) -> float:
    """Scroll the current feed for a random time in `minutes`. Returns the seconds actually spent.

    Detaches uiautomator2 before scrolling whenever an `input_driver` (e.g. `/dev/uhid`) is available
    so AccessibilityManager stays disabled throughout post-post engagement.
    """
    h = human or Humanizer()
    driver = input_driver or getattr(screen, "input_driver", None)
    if driver is not None and screen is not None:
        detach = getattr(screen, "detach", None)
        if callable(detach):
            try:
                detach()
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: screen.detach() skipped (%s)", exc)
    target = random.uniform(*minutes) * 60.0
    started = time.monotonic()
    width, height = _size(phone)
    swipes = 0
    while time.monotonic() - started < target:
        now = datetime.now(WIB)
        if (not in_window(now) and not build_mode()) or (stop_at and now >= stop_at):
            break  # the window is a hard stop, engagement included (§7.2)
        remaining = target - (time.monotonic() - started)
        if remaining <= 0:
            break
        # Log-normal watch dwell (ClipMaker HumanSimulator) with occasional quick-skips.
        dwell = min(remaining, h.dwell_time("medium", allow_quick_skip=True))
        time.sleep(dwell)
        now = datetime.now(WIB)
        if (not in_window(now) and not build_mode()) or (stop_at and now >= stop_at):
            break
        plan = h.feed_swipe(width, height)
        swiped = False
        if driver is not None and hasattr(driver, "feed_swipe"):
            try:
                driver.feed_swipe(width, height)
                swiped = True
            except Exception as exc:  # noqa: BLE001 - fall back to screen / adb
                log.debug("engage: input_driver.feed_swipe fell back (%s)", exc)
        if not swiped and screen is not None and hasattr(screen, "swipe_curve"):
            try:
                screen.swipe_curve(plan)
                swiped = True
            except Exception as exc:  # noqa: BLE001 - dropped u2 socket falls back to adb swipe
                log.debug("engage: swipe_curve fell back to adb (%s)", exc)
        if not swiped:
            x0, y0 = plan.points[0]
            x1, y1 = plan.points[-1]
            phone.swipe(x0, y0, x1, y1, int(round(plan.duration_s * 1000)))
        swipes += 1
        # One line per swipe: ClipMaker's stall watch reads the log's age (no step for 2 min = stuck).
        log.info("engage: swipe %d (%.0f s of %.0f s)", swipes, time.monotonic() - started, target)
        time.sleep(max(0.25, h.post_tap_pause_s() * h.rng.uniform(1.1, 2.2)))
    return time.monotonic() - started


def _size(phone: Phone) -> tuple[int, int]:
    """Screen size from `wm size` (1080x2400 on this phone). Falls back to a common size."""
    try:
        out = phone.shell("wm size")
        part = out.strip().split(":")[-1].strip()
        width, height = part.lower().split("x")
        return int(width), int(height)
    except Exception:  # noqa: BLE001
        return 1080, 2400

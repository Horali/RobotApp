"""Read a space's clipboard (a copied post link) by pasting it inside that space.

uiautomator2's clipboard is the owner user's, so in a space it reads nothing. Pasting into an app of
the space itself reads the right clipboard. Chrome's address bar keeps the text as it is; Instagram's
search box lowercases it (2026-11-30: a Reel code came back as "dgwe0f-g3i0", which is a wrong link,
because Instagram codes are case-sensitive).
"""

from __future__ import annotations

import logging
import re
import time

from .adb import Phone
from .leakcheck import dismiss_chrome_intro, open_url
from .post.base import poll_elements
from .ui import Screen

log = logging.getLogger("robotapp")

_URL_BAR = ("url_bar", "search_box_text", "omnibox")
_URL_BAR_TEXT = ("search or type url", "search or type web address", "search google or type a url")


def paste_in_chrome(phone: Phone, screen: Screen, user: int, pattern: str) -> str | None:
    """Open Chrome in `user`, paste into the address bar, return the first match of `pattern`."""
    try:
        open_url(phone, user, "about:blank")
        dismiss_chrome_intro(screen, timeout_s=1.0)
        bar = poll_elements(
            screen,
            lambda els: next(
                (e for e in els if e.resource_id.split("/")[-1] in _URL_BAR or (e.text or "").strip().lower() in _URL_BAR_TEXT),
                None,
            ),
            timeout_s=6.0,
            delays=(0.12, 0.2, 0.32, 0.5, 0.6),
        )
        if bar is None:
            log.warning("paste in chrome: no address bar on screen")
            return None
        screen.tap(bar)
        time.sleep(0.15)
        phone.shell("input keyevent 279")   # KEYCODE_PASTE
        found = poll_elements(
            screen,
            lambda els: next((m.group(0) for e in els if (m := re.search(pattern, f"{e.text} {e.desc}"))), None),
            timeout_s=2.5,
            delays=(0.1, 0.18, 0.32, 0.5),
        )
        for _ in range(2):   # leave the typed text unsent
            screen.press_back()
            time.sleep(0.1)
        return found
    except Exception as exc:  # noqa: BLE001 - best effort; the caller has other routes
        log.warning("paste in chrome failed: %s", exc)
        return None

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
from .ui import Screen

log = logging.getLogger("robotapp")

_URL_BAR = ("url_bar", "search_box_text", "omnibox")
_URL_BAR_TEXT = ("search or type url", "search or type web address", "search google or type a url")


def paste_in_chrome(phone: Phone, screen: Screen, user: int, pattern: str) -> str | None:
    """Open Chrome in `user`, paste into the address bar, return the first match of `pattern`."""
    try:
        open_url(phone, user, "about:blank")
        dismiss_chrome_intro(screen, timeout_s=1.0)
        bar = None
        deadline = time.monotonic() + 6.0
        delay = 0.12
        while True:
            for e in screen.elements():
                rid = e.resource_id.split("/")[-1]
                if rid in _URL_BAR or (e.text or "").strip().lower() in _URL_BAR_TEXT:
                    bar = e
                    break
            if bar is not None or time.monotonic() >= deadline:
                break
            time.sleep(delay)
            delay = min(0.6, delay * 1.6)
        if bar is None:
            log.warning("paste in chrome: no address bar on screen")
            return None
        screen.tap(bar)
        time.sleep(0.15)
        phone.shell("input keyevent 279")   # KEYCODE_PASTE
        found = None
        paste_deadline = time.monotonic() + 2.5
        paste_delay = 0.1
        while True:
            for e in screen.elements():
                m = re.search(pattern, f"{e.text} {e.desc}")
                if m:
                    found = m.group(0)
                    break
            if found is not None or time.monotonic() >= paste_deadline:
                break
            time.sleep(paste_delay)
            paste_delay = min(0.5, paste_delay * 1.8)
        for _ in range(2):   # leave the typed text unsent
            screen.press_back()
            time.sleep(0.1)
        return found
    except Exception as exc:  # noqa: BLE001 - best effort; the caller has other routes
        log.warning("paste in chrome failed: %s", exc)
        return None

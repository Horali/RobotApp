"""Play's "TikTok needs to download additional files" sheet: close it at once, never download.

The installed TikTok is a Play bundle whose on-demand feature module is not installed, so Play Core opens
"Download additional files from Google Play?" over the app a few seconds after a cold start, and again after
Create. The owner's rule (2026-12-14): never tap Download, never touch Play settings, never update TikTok. We
only close the sheet. This module is the one place that does it, so every TikTok flow (app open, posting,
warmup browse/search/seed, first-post gate reads) closes it the same way and within one or two seconds.

Close = tap the sheet's own Dismiss/Close/Not now control when it is in the tree, else press Back. It never waits
for the control to load: when Play owns the screen over TikTok, a Back press is the safe default.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from .ui import Element

log = logging.getLogger("robotapp")

PLAY_PACKAGE = "com.android.vending"
PLAY_SHEET_WORDS = ("additional files", "download from play", "dismiss update dialog")


def says_play_sheet(elements: list[Element] | None) -> bool:
    if not elements:
        return False
    text = " ".join(((e.text or "") + " " + (e.desc or "")) for e in elements).lower()
    return any(word in text for word in PLAY_SHEET_WORDS)


def dismiss_control(elements: list[Element] | None) -> Element | None:
    """The sheet's own way out ("Dismiss update dialog" on this Play build). Never a Download button."""
    fallback = None
    for element in elements or []:
        # Never Android's own bars (Overview/Home/Back): tapping those left the phone on the recent-apps
        # screen with the sheet still up (2026-11-30).
        if not element.enabled or element.resource_id.startswith("com.android.systemui:"):
            continue
        label = ((element.desc or "") + " " + (element.text or "")).strip().lower()
        if "download" in label:
            continue
        if "dismiss" in label:
            return element
        if label in ("close", "cancel", "not now", "no thanks") and fallback is None:
            fallback = element
    return fallback


def play_in_front(phone) -> bool:
    """True when Play owns the screen. A phone (or fake) that cannot say is not Play."""
    try:
        package, _ = phone.fore_app()
    except Exception:  # noqa: BLE001
        return False
    return package == PLAY_PACKAGE


def close_play_sheet(
    phone,
    screen,
    elements: list[Element] | None = None,
    *,
    package: str = "",
    user: int = 0,
    check_package: bool = True,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Close the sheet if it is there; True when it was. Never taps Download. Never waits for a control to load.

    `elements` is the screen the caller already read (its words are checked first, for free). `check_package`
    adds one `fore_app` read, which catches the sheet when its words are not in the tree.
    """
    over = says_play_sheet(elements)
    if not over and not (check_package and play_in_front(phone)):
        return False
    if not elements or not says_play_sheet(elements):
        try:
            elements = screen.elements()
        except Exception:  # noqa: BLE001
            elements = None
    button = dismiss_control(elements)
    used_back = button is None
    if button is not None:
        try:
            screen.tap(button)
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "reason_code", "") != "write_guard":
                raise
            screen.press_back()
            used_back = True
    else:
        screen.press_back()
    sleep(0.35)
    if play_in_front(phone):  # the tap did not take: one Back, then resume the app as a last resort
        screen.press_back()
        sleep(0.35)
        if package and play_in_front(phone):
            try:
                phone.start_app(package, user)
            except Exception as exc:  # noqa: BLE001
                log.info("play sheet: could not resume %s (%s)", package, type(exc).__name__)
    log.info("play sheet closed (%s)", "back" if used_back else "dismiss control")
    return True

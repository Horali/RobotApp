"""Watching, not liking (PLAN §6.3, §6.4 step 12; Phase 2.3 Behavioral Engine).

Replaces uniform swipe+sleep with a 4-regime bimodal dwell mixture (instant skip, quick glance,
full watch, rewatch/loop), deterministic per-account behavioral persona seeds, hold-to-pause,
read-only comment-drawer browsing, and occasional reverse-scroll back up 1 clip.

Detaches uiautomator2 whenever an `InputDriver` (`/dev/uinput`) is available so AccessibilityManager
stays disabled throughout pre-upload and post-publish Upload Sandwich browsing.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from .adb import Phone
from .human import AccountPersona, Humanizer, SwipePlan, persona_for_account
from .window import WIB, build_mode, in_window, window_bounds

log = logging.getLogger("robotapp")

_STATIC_CHROME_WORDS: frozenset[str] = frozenset(
    {
        "home", "shorts", "subscriptions", "subscription", "you", "shop", "inbox", "profile",
        "create", "search", "following", "friends", "for", "subscribe", "subscribed", "follow",
        "like", "likes", "comment", "comments", "share", "shares", "remix", "audio", "original",
        "reels", "reel", "more", "sponsored", "ad", "add", "drafts", "views", "view", "boost",
        "insights", "save", "send", "music", "sound", "live", "explore", "back", "next",
    }
)
_LIVE_WORD_RE = re.compile(r"\blive\b")
_LIVE_ROOM_PHRASES: tuple[str, ...] = (
    "say something",
    "tap to chat",
    "send a gift",
    "top viewers",
    "live goal",
    "live match",
    "co-host",
    "multi-guest",
    "weekly ranking",
    "rising stars",
)
_LIVE_PREVIEW_PHRASES: tuple[str, ...] = (
    "tap to watch live",
    "watch live",
    "live now",
    "join live",
    "tap to enter live",
    "live video",
)
_LIVE_ROOM_PHRASE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _LIVE_ROOM_PHRASES) + r")\b"
)
_LIVE_PREVIEW_PHRASE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _LIVE_PREVIEW_PHRASES) + r")\b"
)
_LIVE_ADD_COMMENT_RE = re.compile(r"\badd comment\b")
# List only the real UI inflections: broad stems also match gift/rosemary/commentary/hostel in normal captions.
_LIVE_COMMENT_WORD_RE = re.compile(r"\b(?:live|gift(?:s|ing)?|explore|viewers?|hosts?|roses?|watching)\b")
_LIVE_EXPLORE_RE = re.compile(r"\bexplore\b")
_LIVE_EXPLORE_WORD_RE = re.compile(r"\b(?:comments?|gift(?:s|ing)?|follow(?:s|ing|ers?)?|watching)\b")
_LIVE_PREVIEW_WORD_RE = re.compile(r"\b(?:watching|tap to watch|tap to enter)\b")
_ENGAGE_POPUP_PHRASES: tuple[str, ...] = (
    "isn't responding",
    "not responding",
    "keeps stopping",
    "has stopped",
    "add to desktop",
    "add to home screen",
    "send you notifications",
    "overlay on the lock screen",
    "requests to display an overlay",
    "use usb for",
    "download from play",
)


@dataclass
class EngageStats:
    """Telemetry returned by `engage_detailed` for observability and tests."""

    seconds: float = 0.0
    swipes: int = 0
    regimes: dict[str, int] = field(
        default_factory=lambda: {"instant_skip": 0, "quick_glance": 0, "full_watch": 0, "rewatch_loop": 0}
    )
    reverse_scrolls: int = 0
    hold_pauses: int = 0
    comment_opens: int = 0
    likes: int = 0
    extended_for_upload: bool = False
    persona_key: str = ""
    stopped_reason: str = ""
    stuck_swipes: int = 0
    live_escapes: int = 0
    popup_escapes: int = 0
    niche_kinds: dict = field(default_factory=dict)  # S5: clips seen per kind when the niche browse is on


def is_live_overlay_text(text: str) -> str:
    """Classify OCR/UI text for TikTok LIVE overlays: returns `'live_room'`, `'live_preview'`, or `''`."""
    low = " ".join((text or "").lower().replace("\u2019", "'").split())
    if not low:
        return ""
    if _LIVE_ROOM_PHRASE_RE.search(low):
        return "live_room"
    if _LIVE_ADD_COMMENT_RE.search(low) and _LIVE_COMMENT_WORD_RE.search(low):
        return "live_room"
    if _LIVE_WORD_RE.search(low) and _LIVE_EXPLORE_RE.search(low) and _LIVE_EXPLORE_WORD_RE.search(low):
        return "live_room"
    if _LIVE_PREVIEW_PHRASE_RE.search(low):
        return "live_preview"
    if _LIVE_WORD_RE.search(low) and _LIVE_PREVIEW_WORD_RE.search(low):
        return "live_preview"
    return ""


def is_popup_overlay_text(text: str) -> bool:
    """True when OCR text on a non-u2 frame shows a blocking OS/app popup or ANR dialog."""
    low = " ".join((text or "").lower().replace("\u2019", "'").split())
    return bool(low and any(p in low for p in _ENGAGE_POPUP_PHRASES))


_SYSTEM_ANR_OVERLAY_RE = re.compile(
    r"\b(?:process\s+system|system\s*ui|systemui|android\s+system|system_server|system|android)\s+(?:isn't|not)\s+responding\b"
)


def is_system_anr_overlay_text(text: str) -> bool:
    """True when OCR text shows a system / SystemUI ANR dialog."""
    low = " ".join((text or "").lower().replace("\u2019", "'").split())
    if not low or not any(p in low for p in ("isn't responding", "not responding")):
        return False
    if _SYSTEM_ANR_OVERLAY_RE.search(low):
        return True
    return any(m in low for m in ("process system", "system ui", "systemui", "android system", "system_server"))


def _is_distinctive_overlay_text(text: str) -> bool:
    """True when `text` contains real video-specific caption/creator text, not just static nav/chrome words."""
    tokens = [tok for tok in (text or "").lower().split() if len(tok) >= 2 and tok not in _STATIC_CHROME_WORDS]
    joined = " ".join(tokens)
    return len(joined) >= 10 or (len(tokens) >= 2 and len(joined) >= 7)


def _fingerprint_meta(fp) -> tuple[int | None, str, str, bool]:
    """Unpack a fingerprint tuple `(dhash, overlay_text[, live_kind[, popup_hit]])` safely."""
    if fp is None:
        return None, "", "", False
    if isinstance(fp, tuple) and len(fp) >= 2:
        dhash = fp[0] if (isinstance(fp[0], int) and not isinstance(fp[0], bool)) else None
        text = fp[1] if isinstance(fp[1], str) else ""
        live = fp[2] if (len(fp) >= 3 and isinstance(fp[2], str)) else is_live_overlay_text(text)
        popup = bool(fp[3]) if len(fp) >= 4 else is_popup_overlay_text(text)
        return dhash, text, live, popup
    if isinstance(fp, int) and not isinstance(fp, bool):
        return fp, "", "", False
    return None, "", "", False


def _capture_screen_fingerprint(phone: Phone, screen):
    """Non-u2 screen fingerprint `(dhash, overlay_text, live_kind, popup_hit)` for engage self-healing.

    Preserves the stealth invariant: never touches `U2Screen.elements()` or `U2Screen.screenshot()`,
    using raw `adb exec-out screencap` (or `VisionScreen.capture_frame`) only on real devices.
    2026-12-10: crops dHash to content area (`0.12..0.86`) and caption OCR to `0.68..0.87` (strictly
    above the `0.89` bottom nav bar), and scans a stacked top/mid/bottom band for TikTok LIVE & popups.
    """
    frame = None
    try:
        cap = getattr(screen, "capture_frame", None)
        if callable(cap):
            got = cap()
            frame = got[0] if isinstance(got, tuple) else got
        elif hasattr(phone, "adb") and hasattr(phone, "serial"):
            from .vision_screen import capture_frame_adb

            frame, _, _ = capture_frame_adb(phone.adb, phone.serial, timeout=8.0)
    except Exception:  # noqa: BLE001 - best effort; never crash engage on screencap hiccup
        return None
    if frame is None:
        return None
    try:
        from .vision_screen import compute_dhash

        h_px, w_px = frame.shape[:2]
        content = frame[int(h_px * 0.12):int(h_px * 0.86), :]
        dhash = compute_dhash(content if content.size > 0 else frame)
    except Exception:  # noqa: BLE001
        return None
    overlay_text = ""
    live_kind = ""
    popup_hit = False
    try:
        import numpy as np
        from .vision_screen import get_rapidocr_engine

        engine = get_rapidocr_engine()
        caption_crop = frame[int(h_px * 0.68):int(h_px * 0.87), :int(w_px * 0.80)]
        raw_caption = ""
        if caption_crop.size > 0:
            res, _ = engine(caption_crop)
            if res:
                raw_caption = " ".join(str(item[1] or "") for item in res if len(item) >= 2)
                # Strip digits/punctuation so ticking counters do not hide a looping same video.
                cleaned = "".join(ch for ch in raw_caption.lower() if ("a" <= ch <= "z") or ch in (" ", "@", "#"))
                overlay_text = " ".join(cleaned.split())[:120]

        # Stack thin top/mid/bottom bands into ONE fast OCR pass to spot TikTok LIVE rooms & popups.
        bands = [
            frame[int(h_px * 0.04):int(h_px * 0.16), :],
            frame[int(h_px * 0.42):int(h_px * 0.60), :],
            frame[int(h_px * 0.84):int(h_px * 0.96), :],
        ]
        valid_bands = [b for b in bands if b.size > 0]
        raw_extra = ""
        if valid_bands:
            stacked = np.vstack(valid_bands)
            res2, _ = engine(stacked)
            if res2:
                raw_extra = " ".join(str(item[1] or "") for item in res2 if len(item) >= 2)
        combined = f"{raw_caption} {raw_extra}".strip()
        live_kind = is_live_overlay_text(combined)
        popup_hit = is_popup_overlay_text(combined)
    except Exception:  # noqa: BLE001
        overlay_text = ""
        live_kind = ""
        popup_hit = False
    return (dhash, overlay_text, live_kind, popup_hit)


def _fingerprints_same(prev, cur) -> bool:
    """True when two screen fingerprints show the same frozen frame or same looping video overlay."""
    if prev is None or cur is None:
        return False
    if isinstance(prev, tuple) and isinstance(cur, tuple) and len(prev) >= 2 and len(cur) >= 2:
        d1, t1, _, _ = _fingerprint_meta(prev)
        d2, t2, _, _ = _fingerprint_meta(cur)
        if d1 is not None and d2 is not None:
            if t1 and t2 and _is_distinctive_overlay_text(t1) and _is_distinctive_overlay_text(t2):
                return t1 == t2
            return (d1 ^ d2).bit_count() <= 4
    if isinstance(prev, int) and isinstance(cur, int) and not isinstance(prev, bool) and not isinstance(cur, bool):
        return (prev ^ cur).bit_count() <= 4
    return prev == cur


def _wall_remaining(now_dt: datetime, stop_at: datetime | None) -> tuple[float | None, str]:
    """Seconds left before `stop_at` or the posting window end (None when unbounded)."""
    local = now_dt.astimezone(WIB) if now_dt.tzinfo else now_dt.replace(tzinfo=WIB)
    best: float | None = None
    why = ""
    if not build_mode():
        if not in_window(local):
            return 0.0, "window_closed"
        win_end = window_bounds(local.date())[1]
        rem_win = max(0.0, (win_end - local).total_seconds())
        best = rem_win
        why = "window_closed"
    if stop_at is not None:
        sa = stop_at.astimezone(WIB) if stop_at.tzinfo else stop_at.replace(tzinfo=WIB)
        rem_stop = max(0.0, (sa - local).total_seconds())
        if best is None or rem_stop < best:
            best = rem_stop
            why = "deadline"
    return best, why


def _dispatch_swipe(phone: Phone, screen, driver, plan: SwipePlan, width: int, height: int, *, reverse: bool = False) -> bool:
    """Route a forward or reverse swipe through `InputDriver` first, then `screen`, then `adb`."""
    if driver is not None:
        if not reverse and hasattr(driver, "feed_swipe"):
            try:
                driver.feed_swipe(width, height)
                return True
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: input_driver.feed_swipe fell back (%s)", exc)
        if reverse and hasattr(driver, "swipe"):
            try:
                driver.swipe(plan.points[0], plan.points[-1], width=width, height=height, duration_s=plan.duration_s)
                return True
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: input_driver.swipe fell back (%s)", exc)
        if hasattr(driver, "swipe_points"):
            try:
                driver.swipe_points(plan.points, duration_s=plan.duration_s)
                return True
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: input_driver.swipe_points fell back (%s)", exc)
        # Never fall back to raw `input swipe` when a hardware InputDriver is attached (stealth invariant).
        if reverse:
            return False
    if screen is not None and hasattr(screen, "swipe_curve"):
        try:
            screen.swipe_curve(plan)
            return True
        except Exception as exc:  # noqa: BLE001
            log.debug("engage: swipe_curve fell back (%s)", exc)
    x0, y0 = plan.points[0]
    x1, y1 = plan.points[-1]
    phone.swipe(x0, y0, x1, y1, int(round(plan.duration_s * 1000)))
    return True


def _dispatch_hold_pause(phone: Phone, driver, width: int, height: int, hold_ms: int, rng: random.Random) -> bool:
    """Press-and-hold safe mid-left video area to simulate pausing a clip (never touches right action rail)."""
    x = int(round(width * rng.uniform(0.28, 0.44)))
    y = int(round(height * rng.uniform(0.42, 0.56)))
    if driver is not None:
        if hasattr(driver, "long_press"):
            try:
                driver.long_press(x, y, duration_ms=hold_ms, width=width, height=height)
                return True
            except TypeError:
                try:
                    driver.long_press(x, y, hold_ms)
                    return True
                except Exception:  # noqa: BLE001
                    return False
            except Exception:  # noqa: BLE001
                return False
        # Do not leak raw `input swipe` while an InputDriver owns touch events.
        return False
    phone.swipe(x, y, x, y, hold_ms)
    return True


def _dispatch_comment_browse(
    phone: Phone,
    screen,
    driver,
    h: Humanizer,
    width: int,
    height: int,
    budget_s: float,
) -> bool:
    """Read-only comment-drawer open, brief scroll, and Back dismiss (never taps composer or posts)."""
    if budget_s < 4.5:
        return False
    # Right-rail comment icon sits below Like on TikTok/IG Reels/YT Shorts (~x=0.91w, y=0.61h).
    cx = int(round(width * h.rng.uniform(0.89, 0.94)))
    cy = int(round(height * h.rng.uniform(0.59, 0.63)))
    if driver is not None:
        if hasattr(driver, "tap"):
            try:
                driver.tap(cx, cy, width=width, height=height)
            except TypeError:
                try:
                    driver.tap(cx, cy)
                except Exception:  # noqa: BLE001
                    return False
            except Exception:  # noqa: BLE001
                return False
        else:
            return False
    else:
        phone.tap(cx, cy)

    read_s = min(max(2.0, budget_s - 1.5), h.rng.uniform(2.8, 6.2))
    half = read_s * 0.55
    time.sleep(half)
    # Short scroll inside comments drawer (lower half of screen) if time permits.
    scroll_plan = h.curve_swipe(
        (width * 0.50, height * 0.80),
        (width * 0.50 + h.rng.uniform(-24, 24), height * 0.52),
        width=width,
        height=height,
        duration_s=h.rng.uniform(0.24, 0.38),
    )
    _dispatch_swipe(phone, screen, driver, scroll_plan, width, height, reverse=True)
    time.sleep(max(0.5, read_s - half))
    try:
        phone.shell("input keyevent KEYCODE_BACK", timeout=10)
    except Exception:  # noqa: BLE001
        if screen is not None and hasattr(screen, "press_back"):
            try:
                screen.press_back()
            except Exception:  # noqa: BLE001
                pass
    time.sleep(h.rng.uniform(0.4, 0.9))
    return True


def _dispatch_double_tap_like(phone: Phone, driver, width: int, height: int, rng: random.Random) -> bool:
    """Double-tap safe mid-video area to like a clip across TikTok, IG Reels, and YT Shorts.

    Never touches the right action rail (avoids accidental Follow or Comment taps while u2 is detached).
    """
    x = int(round(width * rng.uniform(0.42, 0.56)))
    y = int(round(height * rng.uniform(0.42, 0.54)))
    gap_s = rng.uniform(0.085, 0.145)
    x2 = x + int(round(rng.uniform(-10.0, 10.0)))
    y2 = y + int(round(rng.uniform(-10.0, 10.0)))
    if driver is not None:
        if not hasattr(driver, "tap"):
            return False
        for tx, ty in ((x, y), (x2, y2)):
            try:
                driver.tap(tx, ty, width=width, height=height)
            except TypeError:
                try:
                    driver.tap(tx, ty)
                except Exception:  # noqa: BLE001
                    return False
            except Exception:  # noqa: BLE001
                return False
            if tx == x and ty == y:
                time.sleep(gap_s)
        return True
    phone.tap(x, y)
    time.sleep(gap_s)
    phone.tap(x2, y2)
    return True


def _dispatch_decisive_swipe(
    phone: Phone,
    screen,
    driver,
    h: Humanizer,
    width: int,
    height: int,
) -> bool:
    """Strong center-screen upward swipe used to unstick a feed without breaking InputDriver stealth."""
    x_mid = width * h.rng.uniform(0.45, 0.56)
    y0 = height * h.rng.uniform(0.76, 0.82)
    y1 = height * h.rng.uniform(0.18, 0.25)
    dur_s = h.rng.uniform(0.24, 0.36)
    if driver is not None:
        if hasattr(driver, "swipe"):
            try:
                driver.swipe((x_mid, y0), (x_mid + h.rng.uniform(-18, 18), y1), width=width, height=height, duration_s=dur_s)
                return True
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: decisive driver.swipe failed (%s)", exc)
        if hasattr(driver, "feed_swipe"):
            try:
                driver.feed_swipe(width, height)
                return True
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: decisive driver.feed_swipe failed (%s)", exc)
        return False
    plan = h.curve_swipe((x_mid, y0), (x_mid, y1), width=width, height=height, duration_s=dur_s)
    return _dispatch_swipe(phone, screen, None, plan, width, height, reverse=False)


def _press_back_stealth(phone: Phone, screen=None) -> None:
    """Press Back via ADB without waking uiautomator2."""
    try:
        phone.shell("input keyevent KEYCODE_BACK", timeout=10)
    except Exception:  # noqa: BLE001
        if screen is not None and hasattr(screen, "press_back"):
            try:
                screen.press_back()
            except Exception:  # noqa: BLE001
                pass


def escape_tiktok_live_if_needed(
    phone: Phone,
    *,
    screen=None,
    driver=None,
    human: Humanizer | None = None,
    probe=None,
    fp=None,
) -> str:
    """Detect and exit a TikTok LIVE room or preview using the non-u2 screencap/OCR path.

    Returns `'live_room'`, `'live_preview'`, or `''` (not on LIVE). Never attaches u2.
    """
    active_driver = driver or getattr(screen, "input_driver", None)
    cur_fp = fp if fp is not None else (probe() if probe is not None else _capture_screen_fingerprint(phone, screen))
    _, _, live_kind, _ = _fingerprint_meta(cur_fp)
    if not live_kind:
        return ""
    h = human or Humanizer()
    width, height = _size(phone)
    if live_kind == "live_room":
        log.warning("engage: detected TikTok LIVE room; escaping with Back")
        _press_back_stealth(phone, screen)
        time.sleep(0.8)
        re_fp = probe() if probe is not None else _capture_screen_fingerprint(phone, screen)
        _, _, still_live, _ = _fingerprint_meta(re_fp)
        if still_live:
            _press_back_stealth(phone, screen)
            time.sleep(0.6)
            plan = h.feed_swipe(width, height)
            _dispatch_swipe(phone, screen, active_driver, plan, width, height, reverse=False)
        return "live_room"
    log.info("engage: detected TikTok LIVE preview; swiping past immediately")
    plan = h.feed_swipe(width, height)
    _dispatch_swipe(phone, screen, active_driver, plan, width, height, reverse=False)
    return "live_preview"


def engage_detailed(
    phone: Phone,
    minutes: tuple[float, float] = (3.0, 5.0),
    stop_at: datetime | None = None,
    *,
    screen=None,
    human: Humanizer | None = None,
    input_driver=None,
    account_key: str = "",
    allow_comment_drawer: bool = True,
    allow_reverse_scroll: bool = True,
    allow_hold_pause: bool = True,
    max_likes: int = 0,
    upload_done_fn=None,
    max_wait_minutes: float | None = None,
    screen_probe=None,
    max_stuck_swipes: int = 3,
    platform: str = "",
    package: str = "",
    niche=None,
) -> EngageStats:
    """Scroll the current feed using 4-regime bimodal dwell, persona seeds, and human micro-behaviors.

    Duration is drawn from a skewed log-normal curve inside ``minutes`` (05-opus-reply.md §4).
    When ``max_likes > 0`` (e.g. pre-browse: 0-2 likes, no follows or comments), performs occasional
    safe center-screen double-tap likes during deep watches. When ``upload_done_fn`` is given (post-stay),
    scrolls for at least the drawn target (e.g. 3-5 min) and keeps watching the same app calmly until
    ``upload_done_fn()`` returns True or ``max_wait_minutes`` (cap HOLD_MINUTES) / ``stop_at`` is reached.
    Stops early if ``max_stuck_swipes`` consecutive forward swipes do not change the screen.
    ``niche`` (a ``browse_niche.NicheBrowse``, default None = off): watch niche clips longer and quick-skip off-niche
    ones from the OCR caption of the clip on screen, and gate likes on the watched % (warmup fix S5).
    """
    persona: AccountPersona | None = None
    if human is not None:
        h = human
        persona = h.persona or (persona_for_account(account_key) if account_key else None)
    elif account_key:
        h = Humanizer.for_account(account_key, session_salt=str(int(time.time())))
        persona = h.persona
    else:
        h = Humanizer()

    driver = input_driver or getattr(screen, "input_driver", None)
    if driver is not None and screen is not None:
        detach = getattr(screen, "detach", None)
        if callable(detach):
            try:
                detach()
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: screen.detach() skipped (%s)", exc)

    jitter = persona.session_jitter_mult if persona is not None else 1.0
    lo_s = max(0.0, float(minutes[0]) * 60.0)
    hi_s = max(lo_s, float(minutes[1]) * 60.0)
    raw_target = h.skewed_duration(lo_s, hi_s) if hi_s > lo_s else lo_s
    target = max(lo_s, min(hi_s, raw_target * jitter)) if hi_s > lo_s else lo_s
    if max_wait_minutes is not None:
        hard_cap_s = max(0.0, float(max_wait_minutes) * 60.0)
        target = min(target, hard_cap_s)
    else:
        hard_cap_s = target
    like_budget = h.rng.randint(0, max(0, int(max_likes))) if max_likes > 0 else 0

    started = time.monotonic()
    width, height = _size(phone)
    stats = EngageStats(persona_key=persona.account_key if persona else "")
    reverse_prob = persona.reverse_scroll_prob if persona is not None else 0.04
    hold_prob = persona.hold_pause_prob if persona is not None else 0.06
    comment_prob = persona.comment_browse_prob if persona is not None else 0.16

    probe = screen_probe if screen_probe is not None else (lambda: _capture_screen_fingerprint(phone, screen))
    try:
        last_fp = probe()
    except Exception:  # noqa: BLE001
        last_fp = None
    consecutive_stuck = 0
    logged_extension = False
    log.info(
        "engage: start (target %.0fs, cap %.0fs%s)",
        target,
        hard_cap_s,
        ", upload_wait=True" if upload_done_fn is not None else "",
    )

    while True:
        elapsed = time.monotonic() - started
        if elapsed + 1e-3 >= hard_cap_s and (upload_done_fn is not None or elapsed + 1e-3 >= target):
            stats.stopped_reason = "hard_cap" if stats.extended_for_upload else "target_reached"
            break
        if elapsed + 1e-3 >= target:
            if upload_done_fn is None:
                stats.stopped_reason = "target_reached"
                break
            try:
                if upload_done_fn():
                    stats.stopped_reason = "upload_done"
                    break
            except Exception as exc:  # noqa: BLE001
                log.debug("engage: upload_done_fn check failed (%s)", exc)
                stats.stopped_reason = "upload_check_error"
                break
            stats.extended_for_upload = True
            if not logged_extension:
                logged_extension = True
                log.info("engage: entering upload-wait extension (elapsed %.0fs, cap %.0fs)", elapsed, hard_cap_s)
        now = datetime.now(WIB)
        wall_rem, wall_why = _wall_remaining(now, stop_at)
        if wall_rem is not None and wall_rem <= 0.05:
            stats.stopped_reason = wall_why
            break  # the window / must_finish_by is a hard stop, engagement included (§7.2)
        in_extension = elapsed + 1e-3 >= target
        remaining = (hard_cap_s - elapsed) if in_extension else (target - elapsed)
        if wall_rem is not None:
            remaining = min(remaining, wall_rem)
        if remaining <= 0.05:
            stats.stopped_reason = "hard_cap" if in_extension else "target_reached"
            break

        def _cap_left() -> float:
            cur_elapsed = time.monotonic() - started
            cap_rem = max(0.0, (hard_cap_s if in_extension else target) - cur_elapsed)
            w_rem, _ = _wall_remaining(datetime.now(WIB), stop_at)
            return min(cap_rem, w_rem) if w_rem is not None else cap_rem

        # Auto-escape TikTok LIVE screens and blocking system/app popups BEFORE dwelling.
        health_guard = getattr(phone, "health_guard", None) or getattr(screen, "health_guard", None)
        if health_guard is not None and callable(getattr(health_guard, "check_periodic", None)):
            health_guard.check_periodic(allow_heal=(upload_done_fn is None))
        _, cur_text, cur_live, cur_popup = _fingerprint_meta(last_fp)
        if cur_live:
            escaped = escape_tiktok_live_if_needed(
                phone,
                screen=screen,
                driver=driver,
                human=h,
                probe=probe,
                fp=last_fp,
            )
            if escaped:
                stats.live_escapes += 1
                if escaped == "live_preview":
                    stats.swipes += 1
                consecutive_stuck = 0
                pause_s = min(_cap_left(), h.rng.uniform(0.4, 0.9))
                if pause_s > 0:
                    time.sleep(pause_s)
                try:
                    last_fp = probe()
                except Exception as exc:  # noqa: BLE001
                    from .adb import _is_fatal_adb_guard

                    if _is_fatal_adb_guard(exc):
                        raise
                    last_fp = None
                continue
        if cur_popup:
            from .health import is_system_anr_focus

            sys_anr = is_system_anr_overlay_text(cur_text)
            if not sys_anr and health_guard is not None and hasattr(phone, "focused_window"):
                try:
                    sys_anr = is_system_anr_focus(phone.focused_window() or "")
                except Exception as exc:  # noqa: BLE001
                    from .adb import _is_fatal_adb_guard

                    if _is_fatal_adb_guard(exc):
                        raise
                    sys_anr = False
            log.warning(
                "engage: detected %s overlay on screen; dismissing safely with Back",
                "system ANR" if sys_anr else "popup/ANR",
            )
            _press_back_stealth(phone, screen)
            stats.popup_escapes += 1
            consecutive_stuck = 0
            pause_s = min(_cap_left(), 0.8)
            if pause_s > 0:
                time.sleep(pause_s)
            if sys_anr and health_guard is not None and callable(getattr(health_guard, "record_system_anr", None)):
                health_guard.record_system_anr("engage_popup", cur_text or "system ANR overlay")
            try:
                last_fp = probe()
            except Exception as exc:  # noqa: BLE001
                from .adb import _is_fatal_adb_guard

                if _is_fatal_adb_guard(exc):
                    raise
                last_fp = None
            continue

        niche_plan = None
        if niche is not None and not in_extension:
            try:
                niche_plan = niche.plan(_fingerprint_meta(last_fp)[1], h.rng)
            except Exception as exc:  # noqa: BLE001 - a niche fault must never stop the browse
                log.warning("engage: niche browse off after an error (%s)", exc)
                niche = None
        if niche_plan is not None:
            from .browse_niche import REGIME_FOR_MODE

            regime, raw_dwell = REGIME_FOR_MODE.get(niche_plan.mode, "quick_glance"), niche_plan.watch_s
        else:
            regime, raw_dwell = h.bimodal_dwell(persona)
        if in_extension:
            # Slower dwell while waiting for a slow VPN upload so feed pre-fetching does not starve upload bytes.
            raw_dwell = max(raw_dwell, h.skewed_duration(14.0, 28.0))
        dwell = min(remaining, raw_dwell)
        stats.regimes[regime] = stats.regimes.get(regime, 0) + 1

        # Optional human micro-behaviors during deeper watches (full_watch / rewatch_loop).
        if regime in ("full_watch", "rewatch_loop") and dwell >= 8.0:
            like_at = None
            if niche_plan is not None:
                # S5 write gate: no like before the watched-% gate (IG 70%, TT 80%, YT 75%), niche clips only.
                like_at = niche.like_after_s(niche_plan)
                first_watch = min(like_at if like_at is not None else dwell * 0.5, dwell, _cap_left())
            else:
                first_watch = min(dwell * h.rng.uniform(0.35, 0.55), _cap_left())
            if first_watch > 0:
                time.sleep(first_watch)
            rem_clip = min(max(0.0, dwell - first_watch), _cap_left())
            like_ok = niche_plan is None or (
                like_at is not None and first_watch + 1e-6 >= like_at and niche.can_like(first_watch)
            )
            if like_ok and stats.likes < like_budget and rem_clip >= 2.0 and h.rng.random() < 0.45:
                if _dispatch_double_tap_like(phone, driver, width, height, h.rng):
                    stats.likes += 1
                    if niche_plan is not None:
                        niche.note_like(first_watch, h.rng)
                    like_pause = min(rem_clip, _cap_left(), h.rng.uniform(0.6, 1.4))
                    if like_pause > 0:
                        time.sleep(like_pause)
                    rem_clip = max(0.0, rem_clip - like_pause)
            if allow_hold_pause and rem_clip >= 2.5 and h.rng.random() < hold_prob:
                hold_ms = int(min(rem_clip * 1000.0, h.rng.uniform(1200, 3200)))
                if hold_ms >= 500 and _dispatch_hold_pause(phone, driver, width, height, hold_ms, h.rng):
                    stats.hold_pauses += 1
                    rem_clip = max(0.0, rem_clip - hold_ms / 1000.0)
            if allow_comment_drawer and rem_clip >= 5.0 and h.rng.random() < comment_prob:
                if _dispatch_comment_browse(phone, screen, driver, h, width, height, min(rem_clip, _cap_left())):
                    stats.comment_opens += 1
                    rem_clip = min(_cap_left(), h.rng.uniform(0.8, 2.5))
            rem_clip = min(rem_clip, _cap_left())
            if rem_clip > 0:
                time.sleep(rem_clip)
        else:
            if dwell > 0:
                time.sleep(dwell)
        if niche_plan is not None:
            niche.note_watch(dwell)

        now = datetime.now(WIB)
        wall_rem, wall_why = _wall_remaining(now, stop_at)
        if wall_rem is not None and wall_rem <= 0.05:
            stats.stopped_reason = wall_why
            break
        if stats.swipes > 0 and time.monotonic() - started + 1e-3 >= hard_cap_s:
            stats.stopped_reason = "hard_cap" if in_extension else "target_reached"
            break

        # Occasional reverse-scroll back up 1 clip after watching a clip.
        if (
            allow_reverse_scroll
            and not in_extension
            and stats.swipes >= 2
            and _cap_left() >= 4.0
            and h.rng.random() < reverse_prob
        ):
            rev_plan = h.reverse_swipe(width, height)
            if _dispatch_swipe(phone, screen, driver, rev_plan, width, height, reverse=True):
                stats.reverse_scrolls += 1
                stats.swipes += 1
                glance_back = min(_cap_left(), h.rng.uniform(2.0, 5.5))
                if glance_back > 0:
                    time.sleep(glance_back)
                if time.monotonic() - started >= target:
                    continue

        if consecutive_stuck >= 1:
            if package and hasattr(phone, "fore_app"):
                try:
                    fore_pkg, fore_user = phone.fore_app()
                    if fore_pkg and fore_pkg != package and hasattr(phone, "start_app"):
                        log.warning("engage: focus left %s (%s); bringing app back", package, fore_pkg)
                        phone.start_app(package, fore_user)
                        time.sleep(min(_cap_left(), 1.5))
                except Exception:  # noqa: BLE001
                    pass
            _dispatch_decisive_swipe(phone, screen, driver, h, width, height)
        else:
            plan = h.feed_swipe(width, height)
            _dispatch_swipe(phone, screen, driver, plan, width, height, reverse=False)
        stats.swipes += 1
        # One line per swipe: ClipMaker's stall watch reads the log's age (no step for 2 min = stuck).
        log.info(
            "engage: swipe %d [%s] (%.0f s of %.0f s%s)",
            stats.swipes,
            f"{regime}/{niche_plan.kind}" if niche_plan is not None else regime,
            time.monotonic() - started,
            target,
            f", upload wait (cap {hard_cap_s:.0f} s)" if in_extension else "",
        )
        post_pause = min(_cap_left(), max(0.25, h.post_tap_pause_s() * h.rng.uniform(1.1, 2.2)))
        if post_pause > 0:
            time.sleep(post_pause)

        # Detect when forward swipes fail to move the feed (same frozen screen or looping same video).
        try:
            cur_fp = probe()
        except Exception:  # noqa: BLE001
            cur_fp = None
        _, _, next_live, next_popup = _fingerprint_meta(cur_fp)
        if next_live or next_popup:
            # Handle LIVE / popup immediately on the next loop iteration before dwelling; do not count as stuck.
            consecutive_stuck = 0
            last_fp = cur_fp
            continue
        if _fingerprints_same(last_fp, cur_fp):
            consecutive_stuck += 1
            stats.stuck_swipes = max(stats.stuck_swipes, consecutive_stuck)
            d_prev, t_prev, _, _ = _fingerprint_meta(last_fp)
            d_cur, t_cur, _, _ = _fingerprint_meta(cur_fp)
            dist = (d_prev ^ d_cur).bit_count() if (d_prev is not None and d_cur is not None) else -1
            log.warning(
                "engage: screen did not change after swipe %d (%d/%d) [dhash bits=%d, caption=%r]",
                stats.swipes,
                consecutive_stuck,
                max_stuck_swipes,
                dist,
                (t_cur or "")[:60],
            )
            if max_stuck_swipes > 0 and consecutive_stuck >= max_stuck_swipes:
                stats.stopped_reason = "screen_stuck"
                log.warning(
                    "engage: stopping early because %d consecutive swipes did not change the screen",
                    consecutive_stuck,
                )
                break
        elif cur_fp is not None:
            consecutive_stuck = 0
            last_fp = cur_fp

    stats.seconds = time.monotonic() - started
    if niche is not None:
        stats.niche_kinds = niche.summary()
    log.info(
        "engage: finished (%s) after %.0fs (%d swipes%s%s)",
        stats.stopped_reason or "done",
        stats.seconds,
        stats.swipes,
        f", stuck={stats.stuck_swipes}" if stats.stuck_swipes else "",
        f", niche={stats.niche_kinds}" if stats.niche_kinds else "",
    )
    return stats


def engage(
    phone: Phone,
    minutes: tuple[float, float] = (3.0, 5.0),
    stop_at: datetime | None = None,
    *,
    screen=None,
    human: Humanizer | None = None,
    input_driver=None,
    account_key: str = "",
    allow_comment_drawer: bool = True,
    max_likes: int = 0,
    upload_done_fn=None,
    max_wait_minutes: float | None = None,
    screen_probe=None,
    max_stuck_swipes: int = 3,
    platform: str = "",
    package: str = "",
    niche=None,
) -> float:
    """Scroll the current feed for a skewed random time in `minutes`. Returns the seconds actually spent."""
    return engage_detailed(
        phone,
        minutes=minutes,
        stop_at=stop_at,
        screen=screen,
        human=human,
        input_driver=input_driver,
        account_key=account_key,
        allow_comment_drawer=allow_comment_drawer,
        max_likes=max_likes,
        upload_done_fn=upload_done_fn,
        max_wait_minutes=max_wait_minutes,
        screen_probe=screen_probe,
        max_stuck_swipes=max_stuck_swipes,
        platform=platform,
        package=package,
        niche=niche,
    ).seconds


def _size(phone: Phone) -> tuple[int, int]:
    """Screen size from `wm size` (1080x2400 on this phone). Falls back to a common size."""
    try:
        out = phone.shell("wm size")
        part = out.strip().split(":")[-1].strip()
        width, height = part.lower().split("x")
        return int(width), int(height)
    except Exception:  # noqa: BLE001
        return 1080, 2400

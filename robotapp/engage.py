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
import time
from dataclasses import dataclass, field
from datetime import datetime

from .adb import Phone
from .human import AccountPersona, Humanizer, SwipePlan, persona_for_account
from .window import WIB, build_mode, in_window

log = logging.getLogger("robotapp")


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


def _capture_screen_fingerprint(phone: Phone, screen):
    """Non-u2 screen fingerprint `(dhash, overlay_text)` for stuck-feed detection during engage.

    Preserves the stealth invariant: never touches `U2Screen.elements()` or `U2Screen.screenshot()`,
    using raw `adb exec-out screencap` (or `VisionScreen.capture_frame`) only on real devices.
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

        dhash = compute_dhash(frame)
    except Exception:  # noqa: BLE001
        return None
    overlay_text = ""
    try:
        h_px, w_px = frame.shape[:2]
        crop = frame[int(h_px * 0.72):int(h_px * 0.90), :int(w_px * 0.78)]
        if crop.size > 0:
            from .vision_screen import get_rapidocr_engine

            engine = get_rapidocr_engine()
            res, _ = engine(crop)
            if res:
                raw = " ".join(str(item[1] or "") for item in res if len(item) >= 2)
                # Strip digits/punctuation so ticking counters do not hide a looping same video.
                cleaned = "".join(ch for ch in raw.lower() if ("a" <= ch <= "z") or ch in (" ", "@", "#"))
                overlay_text = " ".join(cleaned.split())[:120]
    except Exception:  # noqa: BLE001
        overlay_text = ""
    return (dhash, overlay_text)


def _fingerprints_same(prev, cur) -> bool:
    """True when two screen fingerprints show the same frozen frame or same looping video overlay."""
    if prev is None or cur is None:
        return False
    if (
        isinstance(prev, tuple)
        and isinstance(cur, tuple)
        and len(prev) == 2
        and len(cur) == 2
        and isinstance(prev[0], int)
        and isinstance(cur[0], int)
        and isinstance(prev[1], str)
        and isinstance(cur[1], str)
    ):
        d1, t1 = prev
        d2, t2 = cur
        if t1 and t2:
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
        win_end = local.replace(hour=10, minute=0, second=0, microsecond=0)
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
) -> EngageStats:
    """Scroll the current feed using 4-regime bimodal dwell, persona seeds, and human micro-behaviors.

    Duration is drawn from a skewed log-normal curve inside ``minutes`` (05-opus-reply.md §4).
    When ``max_likes > 0`` (e.g. pre-browse: 0-2 likes, no follows or comments), performs occasional
    safe center-screen double-tap likes during deep watches. When ``upload_done_fn`` is given (post-stay),
    scrolls for at least the drawn target (e.g. 3-5 min) and keeps watching the same app calmly until
    ``upload_done_fn()`` returns True or ``max_wait_minutes`` (cap HOLD_MINUTES) / ``stop_at`` is reached.
    Stops early if ``max_stuck_swipes`` consecutive forward swipes do not change the screen.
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

        regime, raw_dwell = h.bimodal_dwell(persona)
        if in_extension:
            # Slower dwell while waiting for a slow VPN upload so feed pre-fetching does not starve upload bytes.
            raw_dwell = max(raw_dwell, h.skewed_duration(14.0, 28.0))
        dwell = min(remaining, raw_dwell)
        stats.regimes[regime] = stats.regimes.get(regime, 0) + 1

        def _cap_left() -> float:
            cur_elapsed = time.monotonic() - started
            cap_rem = max(0.0, (hard_cap_s if in_extension else target) - cur_elapsed)
            w_rem, _ = _wall_remaining(datetime.now(WIB), stop_at)
            return min(cap_rem, w_rem) if w_rem is not None else cap_rem

        # Optional human micro-behaviors during deeper watches (full_watch / rewatch_loop).
        if regime in ("full_watch", "rewatch_loop") and dwell >= 8.0:
            first_watch = min(dwell * h.rng.uniform(0.35, 0.55), _cap_left())
            if first_watch > 0:
                time.sleep(first_watch)
            rem_clip = min(max(0.0, dwell - first_watch), _cap_left())
            if stats.likes < like_budget and rem_clip >= 2.0 and h.rng.random() < 0.45:
                if _dispatch_double_tap_like(phone, driver, width, height, h.rng):
                    stats.likes += 1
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

        now = datetime.now(WIB)
        wall_rem, wall_why = _wall_remaining(now, stop_at)
        if wall_rem is not None and wall_rem <= 0.05:
            stats.stopped_reason = wall_why
            break
        if time.monotonic() - started + 1e-3 >= hard_cap_s:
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

        plan = h.feed_swipe(width, height)
        _dispatch_swipe(phone, screen, driver, plan, width, height, reverse=False)
        stats.swipes += 1
        # One line per swipe: ClipMaker's stall watch reads the log's age (no step for 2 min = stuck).
        log.info(
            "engage: swipe %d [%s] (%.0f s of %.0f s%s)",
            stats.swipes,
            regime,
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
        if _fingerprints_same(last_fp, cur_fp):
            consecutive_stuck += 1
            stats.stuck_swipes = max(stats.stuck_swipes, consecutive_stuck)
            log.warning(
                "engage: screen did not change after swipe %d (%d/%d)",
                stats.swipes,
                consecutive_stuck,
                max_stuck_swipes,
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
    log.info(
        "engage: finished (%s) after %.0fs (%d swipes%s)",
        stats.stopped_reason or "done",
        stats.seconds,
        stats.swipes,
        f", stuck={stats.stuck_swipes}" if stats.stuck_swipes else "",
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

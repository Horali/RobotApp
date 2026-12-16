"""Adaptive clip-length detection (UI seekbar labels, progress bar fill, and replay loop) for warmup."""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageChops, ImageStat

from ..adb import AdbLinkLostError
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..ui import Element
from ..window import LockHeld, OutsideWindow

NICHE_WATCH_FACTOR: tuple[float, float] = (0.70, 1.30)
_SHORT_CROP_BOX: tuple[float, float, float, float] = (0.14, 0.18, 0.78, 0.64)

_SEEK_PAIR_RE = re.compile(r"\b(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s*/\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\b")
_SEEK_WORDS_OF_RE = re.compile(
    r"\b(?:\d+\s*(?:hours?|minutes?|seconds?)[,\s]+)+\bof\s+((?:\d+\s*(?:hours?|minutes?|seconds?)[,\s]*)+)\b",
    re.IGNORECASE,
)
_HOURS_RE = re.compile(r"\b(\d+)\s*hours?\b", re.IGNORECASE)
_MINUTES_RE = re.compile(r"\b(\d+)\s*minutes?\b", re.IGNORECASE)
_SECONDS_RE = re.compile(r"\b(\d+)\s*seconds?\b", re.IGNORECASE)

_HARD_STOP_EXCS = (NeedsHuman, NonRecoverableStop, RobotError, OutsideWindow, LockHeld, AdbLinkLostError)


def _is_control_stop(exc: BaseException) -> bool:
    if isinstance(exc, _HARD_STOP_EXCS):
        return True
    from .base import SessionCutoff

    return isinstance(exc, SessionCutoff)


def parse_ui_clip_len_s(texts: list[str] | None) -> float | None:
    """Parse clip duration in seconds from explicit UI seekbar text (``0:12 / 0:45`` or ``... of 0 minutes 17 seconds``)."""
    for raw in texts or ():
        text = raw or ""
        m_pair = _SEEK_PAIR_RE.search(text)
        if m_pair:
            total = int(m_pair.group(4) or 0) * 3600 + int(m_pair.group(5)) * 60 + int(m_pair.group(6))
            if 3 <= total <= 3600:
                return float(total)
        m_words = _SEEK_WORDS_OF_RE.search(text)
        if m_words:
            tail = m_words.group(1)
            h_m = _HOURS_RE.search(tail)
            m_m = _MINUTES_RE.search(tail)
            s_m = _SECONDS_RE.search(tail)
            if h_m or m_m or s_m:
                total = (
                    int(h_m.group(1) if h_m else 0) * 3600
                    + int(m_m.group(1) if m_m else 0) * 60
                    + int(s_m.group(1) if s_m else 0)
                )
                if 3 <= total <= 3600:
                    return float(total)
    return None


def find_seekbar_info(
    elements: list[Element],
    platform: str,
    screen_h: int = 2460,
) -> tuple[float | None, tuple[int, int, int, int] | None]:
    """Return ``(scrubber_ms, bar_bounds)`` from player accessibility nodes when present."""
    scrubber_ms: float | None = None
    bar_bounds: tuple[int, int, int, int] | None = None

    for el in elements:
        rid = (el.resource_id or "").lower()
        x1, y1, x2, y2 = el.bounds
        wide = (x2 - x1) >= 600 and 2 <= (y2 - y1) <= 250
        if platform == "instagram":
            is_scrubber = rid.endswith(":id/scrubber") or (
                (el.desc or "").strip().lower() == "seekbar" and y1 >= screen_h * 0.75
            )
            if not is_scrubber:
                continue
            if wide and bar_bounds is None:
                bar_bounds = el.bounds
            raw_val = (el.text or "").strip()
            if raw_val:
                try:
                    ms_val = float(raw_val)
                except ValueError:
                    ms_val = -1.0
                if ms_val >= 0.0:
                    scrubber_ms = ms_val
        elif platform == "tiktok":
            if rid.endswith(":id/video_seek_bar") and wide and bar_bounds is None:
                bar_bounds = el.bounds
            if rid.endswith(":id/vxb"):
                raw_val = (el.text or "").strip()
                if raw_val:
                    try:
                        val = float(raw_val)
                    except ValueError:
                        val = -1.0
                    if 0.0 <= val <= 10000.0:
                        scrubber_ms = val
        elif platform == "youtube":
            desc_low = (el.desc or el.text or "").lower()
            is_yt_bar = (rid.endswith(":id/reel_time_bar") and wide) or (
                " of " in desc_low and ("second" in desc_low or "minute" in desc_low) and wide and y1 >= screen_h * 0.65
            )
            if is_yt_bar:
                bar_bounds = el.bounds
                if " of " in desc_low:
                    break
    if platform == "tiktok" and bar_bounds is not None and scrubber_ms is None:
        bx1, by1, bx2, by2 = bar_bounds
        for el in elements:
            x1, y1, x2, y2 = el.bounds
            if (x2 - x1) < 400 or x1 < bx1 - 4 or x2 > bx2 + 4 or y1 < by1 - 4 or y2 > by2 + 4:
                continue
            raw_val = (el.text or "").strip()
            if not raw_val:
                continue
            try:
                val = float(raw_val)
            except ValueError:
                continue
            if 0.0 <= val <= 10000.0:
                scrubber_ms = val
                break
    return scrubber_ms, bar_bounds


def measure_bar_fraction(img: Image.Image, bar_bounds: tuple[int, int, int, int]) -> tuple[int, float] | None:
    """Detect active bright progress fill in ``bar_bounds`` and return ``(row_y, fill_fraction)``."""
    cx1 = max(0, min(img.width, int(bar_bounds[0])))
    cy1 = max(0, min(img.height, int(bar_bounds[1])))
    cx2 = max(cx1, min(img.width, int(bar_bounds[2])))
    cy2 = max(cy1, min(img.height, int(bar_bounds[3])))
    sw = cx2 - cx1
    sh = cy2 - cy1
    if sw < 100 or sh < 2:
        return None

    strip = img.crop((cx1, cy1, cx2, cy2)).convert("RGB")
    px = strip.load()
    if px is None:
        return None

    y_start = 1 if sh >= 6 else 0
    y_end = sh - 1 if sh >= 6 else sh
    best_score = -1.0
    best_result: tuple[int, float] | None = None

    for y in range(y_start, y_end):
        x_start: int | None = None
        for x in range(min(60, sw)):
            r, g, b = px[x, y]
            if min(r, g, b) >= 155 and (max(r, g, b) - min(r, g, b)) <= 50:
                x_start = x
                break
        if x_start is None:
            continue

        last_bright = x_start
        gap = 0
        for x in range(x_start + 1, sw):
            r, g, b = px[x, y]
            if min(r, g, b) >= 155 and (max(r, g, b) - min(r, g, b)) <= 50:
                last_bright = x
                gap = 0
            else:
                gap += 1
                if gap > 2:
                    break

        x_end = last_bright + 1
        frac = x_end / float(sw)
        if not (0.02 <= frac <= 0.96) or x_end >= sw - 2:
            continue

        left_sum = 0.0
        for x in range(x_start, x_end):
            r, g, b = px[x, y]
            left_sum += (r + g + b) / 3.0
        avg_left = left_sum / float(x_end - x_start)

        right_end = min(sw, x_end + 20)
        right_sum = 0.0
        for x in range(x_end, right_end):
            r, g, b = px[x, y]
            right_sum += (r + g + b) / 3.0
        avg_right = right_sum / float(right_end - x_end)

        drop = avg_left - avg_right
        if drop >= 24.0 and drop > best_score:
            best_score = drop
            best_result = (y, frac)

    return best_result


class LiveClipLengthTracker:
    """Measure real reel/Short duration during live playback via progress-bar growth, visual loop, or IG scrubber wrap."""

    def __init__(
        self,
        phone: Any,
        screen: Any,
        platform: str,
        elements: list[Element],
        *,
        factor: float,
        min_s: float = 3.0,
        max_s: float = 180.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.phone = phone
        self.screen = screen
        self.platform = platform
        self.factor = float(factor)
        self.min_s = float(min_s)
        self.max_s = float(max_s)
        self.clock = clock
        try:
            screen_h = int(screen.size()[1]) if hasattr(screen, "size") else 2460
        except Exception:  # noqa: BLE001
            screen_h = 2460
        self._screen_h = screen_h
        init_ms, init_bounds = find_seekbar_info(elements, platform, screen_h)
        self.bar_bounds: tuple[int, int, int, int] | None = init_bounds
        self.first_bar: tuple[float, int, float] | None = None
        self.last_bar: tuple[float, int, float] | None = None
        start_t = float(clock()) if clock is not None else 0.0
        self.last_scrubber: tuple[float, float] | None = (
            (start_t, init_ms) if (platform == "instagram" and init_ms is not None) else None
        )
        self._has_tt_seekbar: bool = platform == "tiktok" and init_ms is not None
        self.first_tt_progress: tuple[float, float] | None = (
            (start_t, init_ms) if (platform == "tiktok" and init_ms is not None and init_ms > 0.0) else None
        )
        self.last_tt_progress: tuple[float, float] | None = (
            (start_t, init_ms) if (platform == "tiktok" and init_ms is not None and init_ms > 0.0) else None
        )
        self.ref_crop: tuple[float, Image.Image] | None = None
        self._crop_history: list[list[Any]] = []
        self.max_ref_mad: float = 0.0
        self._bar_misses: int = 0
        self.resolved_len_s: float | None = None
        self.len_src: str = ""

    def is_active(self) -> bool:
        return getattr(self.phone, "serial", "") != "fake:5555" and self.resolved_len_s is None

    def planned_watch_s(self, real_len_s: float) -> float:
        return max(self.min_s, min(self.max_s, float(real_len_s) * self.factor))

    def _resolve(self, real_len_s: float, src: str) -> tuple[float, str]:
        self.resolved_len_s = round(float(real_len_s), 1)
        self.len_src = src
        return self.resolved_len_s, self.len_src

    def sample(self, elapsed_s: float, *, allow_screen_read: bool = True) -> tuple[float, str] | None:
        if not self.is_active():
            return None
        now_t = float(self.clock()) if self.clock is not None else float(elapsed_s)

        skip_screencap = (
            (
                self.platform == "instagram"
                and self.last_scrubber is not None
                and self.first_bar is None
                and self._bar_misses >= 2
            )
            or (self.platform == "tiktok" and (self._has_tt_seekbar or self.last_tt_progress is not None))
        )
        screencap_bytes = getattr(self.phone, "screencap_bytes", None)
        if callable(screencap_bytes) and not skip_screencap:
            try:
                raw = screencap_bytes()
                if raw:
                    with Image.open(io.BytesIO(raw)) as full_img:
                        if self.bar_bounds is not None:
                            bar = measure_bar_fraction(full_img, self.bar_bounds)
                            if bar is not None:
                                row_y, frac = bar
                                bar_t = float(self.clock()) if self.clock is not None else now_t
                                dropped = self.last_bar is not None and (frac + 0.02) < self.last_bar[2]
                                if dropped or self.first_bar is None:
                                    self.first_bar = (bar_t, row_y, frac)
                                else:
                                    for ref in (self.last_bar, self.first_bar):
                                        if ref is None:
                                            continue
                                        ref_t, ref_y, ref_frac = ref
                                        dt = bar_t - ref_t
                                        df = frac - ref_frac
                                        if 2.0 <= dt <= 12.0 and abs(row_y - ref_y) <= 2 and 0.02 <= df <= 0.85:
                                            est = dt / df
                                            if 3.5 <= est <= 240.0:
                                                self.last_bar = (bar_t, row_y, frac)
                                                return self._resolve(est, "progress_bar")
                                    if (bar_t - self.first_bar[0]) > 12.0:
                                        self.first_bar = (bar_t, row_y, frac)
                                self.last_bar = (bar_t, row_y, frac)
                            else:
                                self._bar_misses += 1
                        else:
                            self._bar_misses += 1

                        w, h = full_img.size
                        box = (
                            max(0, min(w - 2, int(round(w * _SHORT_CROP_BOX[0])))),
                            max(0, min(h - 2, int(round(h * _SHORT_CROP_BOX[1])))),
                            max(2, min(w, int(round(w * _SHORT_CROP_BOX[2])))),
                            max(2, min(h, int(round(h * _SHORT_CROP_BOX[3])))),
                        )
                        gray = full_img.crop(box).convert("L").resize((64, 64), Image.Resampling.BILINEAR)
                        stat = ImageStat.Stat(gray)
                        stddev = float(stat.stddev[0]) if stat.stddev else 0.0
                        if stddev >= 6.0:
                            if self.ref_crop is None:
                                self.ref_crop = (now_t, gray)
                            for entry in self._crop_history:
                                ref_t, ref_img, peak_mad = entry[0], entry[1], float(entry[2])
                                mad = float(ImageStat.Stat(ImageChops.difference(ref_img, gray)).mean[0])
                                if mad > peak_mad:
                                    peak_mad = mad
                                    entry[2] = peak_mad
                                if mad > self.max_ref_mad:
                                    self.max_ref_mad = mad
                                dt_ref = now_t - ref_t
                                if (
                                    peak_mad >= 12.0
                                    and dt_ref >= 4.0
                                    and mad <= 5.0
                                    and mad <= peak_mad * 0.35
                                ):
                                    return self._resolve(dt_ref, "loop")
                            if (
                                len(self._crop_history) < 24
                                and (not self._crop_history or (now_t - float(self._crop_history[-1][0])) >= 1.5)
                            ):
                                self._crop_history.append([now_t, gray, 0.0])
            except Exception as exc:  # noqa: BLE001
                if _is_control_stop(exc):
                    raise

        if self.platform == "tiktok" and allow_screen_read and elapsed_s > 0 and self.resolved_len_s is None:
            try:
                t_before = float(self.clock()) if self.clock is not None else now_t
                els = self.screen.elements()
                t_after = float(self.clock()) if self.clock is not None else t_before
                t_el = 0.5 * (t_before + t_after)
                cur_val, cur_bounds = find_seekbar_info(els, "tiktok", self._screen_h)
                if self.bar_bounds is None and cur_bounds is not None:
                    self.bar_bounds = cur_bounds
                if cur_val is not None:
                    dropped = False
                    if self.last_tt_progress is not None:
                        prev_t, prev_val = self.last_tt_progress
                        dt_prev = t_el - prev_t
                        if cur_val < prev_val:
                            dropped = True
                            if prev_val >= 4000.0 and cur_val + 800.0 < prev_val and 0.5 <= dt_prev <= 15.0:
                                wrapped_dv = (10000.0 - prev_val) + cur_val
                                if 200.0 <= wrapped_dv <= 9500.0:
                                    est = dt_prev / (wrapped_dv / 10000.0)
                                    if 3.5 <= est <= 240.0:
                                        self.last_tt_progress = (t_el, cur_val)
                                        return self._resolve(est, "loop")
                            # Video looped or restarted: never subtract pre-loop baseline from post-loop progress.
                            self.first_tt_progress = (t_el, cur_val) if cur_val > 0.0 else None
                            if cur_val <= 0.0:
                                self.last_tt_progress = None
                        elif prev_val > 0.0:
                            dv_prev = cur_val - prev_val
                            if 2.0 <= dt_prev <= 12.0 and 200.0 <= dv_prev <= 8500.0:
                                est = dt_prev / (dv_prev / 10000.0)
                                if 3.5 <= est <= 240.0:
                                    self.last_tt_progress = (t_el, cur_val)
                                    return self._resolve(est, "progress_bar")
                    if not dropped and self.first_tt_progress is not None:
                        first_t, first_val = self.first_tt_progress
                        dt_first = t_el - first_t
                        dv_first = cur_val - first_val
                        if 2.0 <= dt_first <= 12.0 and 200.0 <= dv_first <= 8500.0:
                            est = dt_first / (dv_first / 10000.0)
                            if 3.5 <= est <= 240.0:
                                self.last_tt_progress = (t_el, cur_val)
                                return self._resolve(est, "progress_bar")
                        elif dt_first > 12.0 and cur_val > 0.0:
                            self.first_tt_progress = (t_el, cur_val)
                    elif not dropped and cur_val > 0.0:
                        self.first_tt_progress = (t_el, cur_val)
                    if cur_val > 0.0:
                        self.last_tt_progress = (t_el, cur_val)
            except Exception as exc:  # noqa: BLE001
                if _is_control_stop(exc):
                    raise

        if self.platform == "instagram" and allow_screen_read and elapsed_s > 0 and self.resolved_len_s is None:
            try:
                t_before = float(self.clock()) if self.clock is not None else now_t
                els = self.screen.elements()
                t_after = float(self.clock()) if self.clock is not None else t_before
                t_ig = 0.5 * (t_before + t_after)
                cur_ms, cur_bounds = find_seekbar_info(els, "instagram", self._screen_h)
                if self.bar_bounds is None and cur_bounds is not None:
                    self.bar_bounds = cur_bounds
                if cur_ms is not None:
                    if self.last_scrubber is None:
                        self.last_scrubber = (t_ig, cur_ms)
                    else:
                        prev_t, prev_ms = self.last_scrubber
                        dt = t_ig - prev_t
                        if cur_ms + 800.0 < prev_ms and 0.5 <= dt <= 15.0:
                            real_len = (prev_ms / 1000.0 + dt) - (cur_ms / 1000.0)
                            if 3.0 <= real_len <= 240.0:
                                self.last_scrubber = (t_ig, cur_ms)
                                return self._resolve(real_len, "loop")
                        self.last_scrubber = (t_ig, cur_ms)
            except Exception as exc:  # noqa: BLE001
                if _is_control_stop(exc):
                    raise

        return None

"""Mathematical humanizer for phone swipes, taps, watch dwell, and typing.

Ports the timing and motion distributions from ClipMaker's ``HumanSimulator`` and ``FlowHuman``
using only the Python standard library (so RobotApp stays light and fast under tests and base Python):
- Cubic Bezier swipe curves with normalized sigmoid velocity easing, Gaussian micro-jitter,
  and Android 13 edge-gesture / home-pill safety margins.
- Fitts's Law inter-tap preparation time, Gaussian target scatter, and real touch-hold durations.
- Log-normal feed dwell times with occasional quick-skips.
- Per-character Gaussian typing with digraph speedup (``th``, ``he``, ``in``, ...),
  word/thinking pauses, and QWERTY neighbor typo-and-backspace recovery on plain prose words.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass

DIGRAPHS: frozenset[str] = frozenset({"th", "he", "in", "er", "an", "re", "on", "at", "en", "nd"})

_QWERTY_NEIGHBORS: dict[str, str] = {
    "a": "qwsz",
    "b": "vghn",
    "c": "xdfv",
    "d": "serfcx",
    "e": "wsdr",
    "f": "drtgvc",
    "g": "ftyhbv",
    "h": "gyujnb",
    "i": "ujko",
    "j": "huikmn",
    "k": "jiolm",
    "l": "kop",
    "m": "njk",
    "n": "bhjm",
    "o": "iklp",
    "p": "ol",
    "q": "wa",
    "r": "edft",
    "s": "awedxz",
    "t": "rfgy",
    "u": "yhji",
    "v": "cfgb",
    "w": "qase",
    "x": "zsdc",
    "y": "tghu",
    "z": "asx",
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class KeystrokeStep:
    """One progressive edit state sent to an Android EditText."""

    buffer: str
    char: str
    delay_s: float
    is_typo: bool = False


@dataclass(frozen=True)
class SwipePlan:
    """A sampled Bezier touch trajectory with UiAutomator segment step timing."""

    points: list[tuple[int, int]]
    duration_s: float
    segment_steps: int


class Humanizer:
    """Stateful human timing and trajectory planner for one phone screen session."""

    def __init__(self, seed: int | None = None) -> None:
        self.rng = random.Random(seed) if seed is not None else random.Random()
        self.fitts_a = 0.050
        self.fitts_b = 0.150
        self.keystroke_mean = 0.220
        self.keystroke_std = 0.060
        self.caption_keystroke_mean = 0.110
        self.caption_keystroke_std = 0.035
        self.digraph_speedup = 0.5
        self.thinking_probability = 0.15
        self.thinking_range = (0.4, 1.2)
        self.word_pause_probability = 0.30
        self.word_pause_range = (0.10, 0.30)
        self.typo_probability = 0.02
        self.backspace_mean = 0.120
        self.backspace_std = 0.030
        self.jitter_sigma = 0.8
        self.last_pos: tuple[float, float] | None = None

    @staticmethod
    def bezier_point(
        t: float,
        p0: tuple[float, float],
        p1: tuple[float, float],
        p2: tuple[float, float],
        p3: tuple[float, float],
    ) -> tuple[float, float]:
        """Point on a cubic Bezier curve at parameter ``t`` in ``[0, 1]``."""
        u = 1.0 - t
        uu = u * u
        tt = t * t
        uuu = uu * u
        ttt = tt * t
        x = uuu * p0[0] + 3.0 * uu * t * p1[0] + 3.0 * u * tt * p2[0] + ttt * p3[0]
        y = uuu * p0[1] + 3.0 * uu * t * p1[1] + 3.0 * u * tt * p2[1] + ttt * p3[1]
        return x, y

    @staticmethod
    def sigmoid_easing(t: float) -> float:
        """Normalized sigmoid easing centered at 0.5 with exact 0.0 and 1.0 endpoints."""
        t = _clamp(t, 0.0, 1.0)
        if t <= 0.0:
            return 0.0
        if t >= 1.0:
            return 1.0
        lo = 1.0 / (1.0 + math.exp(6.0))
        hi = 1.0 / (1.0 + math.exp(-6.0))
        raw = 1.0 / (1.0 + math.exp(-12.0 * (t - 0.5)))
        return _clamp((raw - lo) / (hi - lo), 0.0, 1.0)

    def fitts_time(self, distance: float, target_width: float = 16.0) -> float:
        """Movement time from Fitts's Law: ``MT = a + b * log2(D / W + 1)``."""
        w = max(target_width, 1.0)
        idx = math.log2(max(0.0, distance) / w + 1.0)
        base = self.fitts_a + self.fitts_b * idx
        scale = _clamp(self.rng.gauss(1.0, 0.12), 0.75, 1.30)
        return base * scale

    def tap_point(self, bounds: tuple[int, int, int, int]) -> tuple[int, int]:
        """Gaussian tap coordinate inside ``bounds`` that stays clear of the border."""
        x1, y1, x2, y2 = bounds
        w = max(1, x2 - x1)
        h = max(1, y2 - y1)
        cx = (x1 + x2) / 2.0
        cy = (y1 + y2) / 2.0
        if w <= 2 or h <= 2:
            return int(round(cx)), int(round(cy))
        sigma_x = min(18.0, max(1.0, w * 0.14))
        sigma_y = min(14.0, max(1.0, h * 0.14))
        pad_x = min(4.0, w * 0.20)
        pad_y = min(4.0, h * 0.20)
        x = _clamp(self.rng.gauss(cx, sigma_x), x1 + pad_x, x2 - pad_x)
        y = _clamp(self.rng.gauss(cy, sigma_y), y1 + pad_y, y2 - pad_y)
        return int(round(x)), int(round(y))

    def tap_press_ms(self) -> int:
        """Finger contact duration in ms, safely below Android's 400 ms long-press threshold."""
        return int(_clamp(round(self.rng.gauss(68.0, 18.0)), 35, 115))

    def pre_tap_pause_s(self, x: int, y: int, target_width: float = 48.0) -> float:
        """Thumb travel time before the next tap based on Fitts's Law from ``last_pos``."""
        if self.last_pos is not None:
            dist = math.hypot(x - self.last_pos[0], y - self.last_pos[1])
            pause = _clamp(self.fitts_time(dist, target_width) * 0.45, 0.04, 0.40)
        else:
            pause = _clamp(abs(self.rng.gauss(0.08, 0.03)), 0.03, 0.18)
        self.last_pos = (float(x), float(y))
        return pause

    def post_tap_pause_s(self) -> float:
        """Log-normal settle pause after lifting a finger from a tap."""
        return _clamp(math.exp(self.rng.gauss(-0.72, 0.28)), 0.25, 0.85)

    def curve_swipe(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        *,
        width: int = 1080,
        height: int = 2400,
        sample_points: int = 12,
        duration_s: float | None = None,
        arc_scale: float = 0.09,
        offset_px: float = 22.0,
        clamp_edges: bool = True,
    ) -> SwipePlan:
        """Sample a cubic Bezier swipe with sigmoid easing and micro-jitter."""
        samples = max(4, sample_points)
        p0 = (float(start[0]), float(start[1]))
        p3 = (float(end[0]), float(end[1]))
        dx = p3[0] - p0[0]
        dy = p3[1] - p0[1]
        arc = self.rng.choice((-1.0, 1.0)) * self.rng.uniform(arc_scale * 0.5, arc_scale)
        perp_x = -dy * arc
        perp_y = dx * arc
        p1 = (
            p0[0] + dx * 0.28 + perp_x + self.rng.uniform(-offset_px, offset_px),
            p0[1] + dy * 0.28 + perp_y + self.rng.uniform(-offset_px, offset_px),
        )
        p2 = (
            p0[0] + dx * 0.72 + perp_x * 0.85 + self.rng.uniform(-offset_px, offset_px),
            p0[1] + dy * 0.72 + perp_y * 0.85 + self.rng.uniform(-offset_px, offset_px),
        )
        min_x = max(54, int(width * 0.06)) if clamp_edges and width > 140 else 1
        max_x = min(width - 54, int(width * 0.94)) if clamp_edges and width > 140 else max(1, width - 1)
        min_y = 24 if clamp_edges and height > 60 else 1
        max_y = int(height * 0.94) if clamp_edges and height > 60 else max(1, height - 1)
        if max_x < min_x:
            min_x, max_x = 1, max(1, width - 1)

        points: list[tuple[int, int]] = []
        for i in range(samples + 1):
            eased_t = self.sigmoid_easing(i / samples)
            x, y = self.bezier_point(eased_t, p0, p1, p2, p3)
            if 0 < i < samples:
                x += self.rng.gauss(0.0, self.jitter_sigma)
                y += self.rng.gauss(0.0, self.jitter_sigma)
            ix = int(round(_clamp(x, float(min_x), float(max_x))))
            iy = int(round(_clamp(y, float(min_y), float(max_y))))
            points.append((ix, iy))

        dur = duration_s if duration_s is not None else _clamp(math.exp(self.rng.gauss(math.log(0.26), 0.20)), 0.17, 0.40)
        # UiDevice.swipe(Point[], segmentSteps): each segment runs segmentSteps * 5 ms.
        segment_steps = max(2, round(dur / (samples * 0.005)))
        self.last_pos = (float(points[-1][0]), float(points[-1][1]))
        return SwipePlan(points=points, duration_s=dur, segment_steps=segment_steps)

    def feed_swipe(self, width: int = 1080, height: int = 2400) -> SwipePlan:
        """Human upward feed swipe with randomized thumb zone and curved trajectory."""
        x0 = _clamp(self.rng.gauss(0.54 * width, 0.065 * width), 0.28 * width, 0.78 * width)
        y0 = _clamp(self.rng.gauss(0.76 * height, 0.045 * height), 0.65 * height, 0.85 * height)
        y1 = _clamp(self.rng.gauss(0.24 * height, 0.045 * height), 0.14 * height, 0.35 * height)
        x1 = _clamp(x0 + self.rng.gauss(16.0, 26.0), 0.20 * width, 0.84 * width)
        dur = _clamp(math.exp(self.rng.gauss(math.log(0.26), 0.20)), 0.17, 0.40)
        return self.curve_swipe((x0, y0), (x1, y1), width=width, height=height, duration_s=dur, clamp_edges=True)

    def dwell_time(self, complexity: str = "medium", *, allow_quick_skip: bool = True) -> float:
        """Log-normal watch dwell time matching ClipMaker's ``generate_dwell_time``."""
        if allow_quick_skip and self.rng.random() < 0.14:
            return _clamp(math.exp(self.rng.gauss(0.65, 0.30)), 1.3, 3.2)
        mu, sigma = {"simple": (1.5, 0.5), "complex": (2.5, 0.7)}.get(complexity, (2.0, 0.6))
        raw = math.exp(self.rng.gauss(mu, sigma)) * self.rng.uniform(0.8, 1.2)
        return _clamp(raw, 4.5, 34.0)

    def plan_keystrokes(
        self,
        text: str,
        *,
        mean_s: float | None = None,
        std_s: float | None = None,
        allow_typos: bool = True,
        allow_thinking: bool = True,
    ) -> list[KeystrokeStep]:
        """Plan Gaussian per-character typing with digraph speedup, pauses, and safe typos."""
        if not text:
            return []
        long_text = len(text) > 45
        if mean_s is None:
            mean = self.caption_keystroke_mean if long_text else self.keystroke_mean
            std = self.caption_keystroke_std if long_text else self.keystroke_std
            think_range = (0.25, 0.65) if long_text else self.thinking_range
        else:
            mean = mean_s
            std = std_s if std_s is not None else max(0.01, mean_s * 0.28)
            think_range = self.thinking_range

        steps: list[KeystrokeStep] = []
        buf = ""
        prev_char = ""
        for token in re.findall(r"\s+|\S+", text):
            if token.isspace():
                for idx, ch in enumerate(token):
                    buf += ch
                    delay = _clamp(abs(self.rng.gauss(mean, std)), 0.03, mean * 3.0)
                    if idx == len(token) - 1:
                        if allow_thinking and " " in token and self.rng.random() < self.thinking_probability:
                            delay += self.rng.uniform(*think_range)
                        elif self.rng.random() < self.word_pause_probability:
                            delay += self.rng.uniform(*self.word_pause_range)
                    steps.append(KeystrokeStep(buffer=buf, char=ch, delay_s=delay, is_typo=False))
                    prev_char = ch
                continue

            plain_word = allow_typos and len(token) >= 3 and token.isalpha() and token.isascii()
            for char_idx, ch in enumerate(token):
                if plain_word and char_idx > 0 and self.rng.random() < self.typo_probability:
                    choices = _QWERTY_NEIGHBORS.get(ch.lower(), "aeioustnr")
                    wrong = self.rng.choice(choices)
                    if ch.isupper():
                        wrong = wrong.upper()
                    wrong_delay = _clamp(abs(self.rng.gauss(mean, std)), 0.03, mean * 3.0)
                    steps.append(KeystrokeStep(buffer=buf + wrong, char=wrong, delay_s=wrong_delay, is_typo=True))
                    back_delay = _clamp(abs(self.rng.gauss(self.backspace_mean, self.backspace_std)), 0.04, 0.35)
                    steps.append(KeystrokeStep(buffer=buf, char="\b", delay_s=back_delay, is_typo=True))
                buf += ch
                delay = _clamp(abs(self.rng.gauss(mean, std)), 0.03, mean * 3.0)
                if prev_char and (prev_char + ch).lower() in DIGRAPHS:
                    delay *= self.digraph_speedup
                steps.append(KeystrokeStep(buffer=buf, char=ch, delay_s=delay, is_typo=False))
                prev_char = ch
        return steps

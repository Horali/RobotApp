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

import hashlib
import math
import random
import re
from dataclasses import dataclass
from typing import Literal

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


@dataclass(frozen=True)
class AccountPersona:
    """Deterministic per-account behavioral fingerprint so co-hosted accounts never share identical habits."""

    account_key: str
    seed: int
    hand: Literal["right", "left"]
    swipe_x_bias: float
    watch_speed_mult: float
    regime_weights: tuple[float, float, float, float]  # (instant_skip, quick_glance, full_watch, rewatch_loop)
    reverse_scroll_prob: float
    hold_pause_prob: float
    comment_browse_prob: float
    session_jitter_mult: float


def persona_for_account(account_key: str) -> AccountPersona:
    """Derive a stable per-account behavioral persona from `account_key` via SHA-256."""
    clean = (account_key or "default").strip().lower()
    digest = hashlib.sha256(clean.encode("utf-8")).digest()
    seed = int.from_bytes(digest[:8], "big") & 0x7FFFFFFF
    rng = random.Random(seed)
    hand: Literal["right", "left"] = "left" if rng.random() < 0.28 else "right"
    swipe_x_bias = rng.uniform(0.36, 0.44) if hand == "left" else rng.uniform(0.55, 0.64)
    watch_speed_mult = rng.uniform(0.84, 1.18)
    raw_weights = (
        max(0.20, 0.30 + rng.uniform(-0.05, 0.05)),
        max(0.18, 0.25 + rng.uniform(-0.04, 0.04)),
        max(0.22, 0.30 + rng.uniform(-0.04, 0.04)),
        max(0.10, 0.15 + rng.uniform(-0.03, 0.03)),
    )
    total = sum(raw_weights)
    regime_weights = tuple(w / total for w in raw_weights)  # type: ignore[assignment]
    return AccountPersona(
        account_key=clean,
        seed=seed,
        hand=hand,
        swipe_x_bias=round(swipe_x_bias, 4),
        watch_speed_mult=round(watch_speed_mult, 4),
        regime_weights=regime_weights,  # type: ignore[arg-type]
        reverse_scroll_prob=round(rng.uniform(0.025, 0.055), 4),
        hold_pause_prob=round(rng.uniform(0.035, 0.080), 4),
        comment_browse_prob=round(rng.uniform(0.12, 0.24), 4),
        session_jitter_mult=round(rng.uniform(0.85, 1.15), 4),
    )


class Humanizer:
    """Stateful human timing and trajectory planner for one phone screen session."""

    def __init__(self, seed: int | None = None, *, persona: AccountPersona | None = None) -> None:
        self.persona = persona
        effective_seed = seed if seed is not None else (persona.seed if persona is not None else None)
        self.rng = random.Random(effective_seed) if effective_seed is not None else random.Random()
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

    @classmethod
    def for_account(cls, account_key: str, *, session_salt: str = "") -> "Humanizer":
        """Build a Humanizer seeded for `account_key` with distinct per-session RNG if `session_salt` is given."""
        persona = persona_for_account(account_key)
        if session_salt:
            raw = f"{persona.account_key}:{session_salt}".encode("utf-8")
            seed = int.from_bytes(hashlib.sha256(raw).digest()[:8], "big") & 0x7FFFFFFF
        else:
            seed = persona.seed
        return cls(seed=seed, persona=persona)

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
        """Human upward feed swipe with persona-biased thumb zone and curved trajectory."""
        x_center = self.persona.swipe_x_bias if self.persona is not None else 0.54
        x0 = _clamp(self.rng.gauss(x_center * width, 0.065 * width), 0.22 * width, 0.78 * width)
        y0 = _clamp(self.rng.gauss(0.76 * height, 0.045 * height), 0.65 * height, 0.85 * height)
        y1 = _clamp(self.rng.gauss(0.24 * height, 0.045 * height), 0.14 * height, 0.35 * height)
        drift = -14.0 if (self.persona is not None and self.persona.hand == "left") else 16.0
        x1 = _clamp(x0 + self.rng.gauss(drift, 26.0), 0.18 * width, 0.84 * width)
        dur = _clamp(math.exp(self.rng.gauss(math.log(0.26), 0.20)), 0.17, 0.40)
        return self.curve_swipe((x0, y0), (x1, y1), width=width, height=height, duration_s=dur, clamp_edges=True)

    def reverse_swipe(self, width: int = 1080, height: int = 2400) -> SwipePlan:
        """Human downward swipe scrolling back up 1 clip in a vertical feed."""
        x_center = self.persona.swipe_x_bias if self.persona is not None else 0.52
        x0 = _clamp(self.rng.gauss(x_center * width, 0.06 * width), 0.24 * width, 0.76 * width)
        y0 = _clamp(self.rng.gauss(0.30 * height, 0.04 * height), 0.22 * height, 0.40 * height)
        y1 = _clamp(self.rng.gauss(0.74 * height, 0.04 * height), 0.64 * height, 0.83 * height)
        x1 = _clamp(x0 + self.rng.gauss(0.0, 24.0), 0.20 * width, 0.82 * width)
        dur = _clamp(math.exp(self.rng.gauss(math.log(0.29), 0.18)), 0.20, 0.44)
        return self.curve_swipe((x0, y0), (x1, y1), width=width, height=height, duration_s=dur, clamp_edges=True)

    def bimodal_dwell(self, persona: AccountPersona | None = None) -> tuple[str, float]:
        """4-regime bimodal watch dwell model (CHI 2024 / KuaiRand consensus, Phase 2.3):
          1. instant_skip: 1.0 - 2.8 s (~25-35%)
          2. quick_glance: 3.0 - 7.5 s (~25%)
          3. full_watch:   10.0 - 35.0 s (~30%)
          4. rewatch_loop: 35.0 - 75.0 s (~10-15%)
        Returns `(regime_name, dwell_seconds)`.
        """
        p = persona or self.persona
        weights = p.regime_weights if p is not None else (0.30, 0.25, 0.30, 0.15)
        speed = p.watch_speed_mult if p is not None else 1.0
        r = self.rng.random()
        acc = 0.0
        regime = "rewatch_loop"
        for name, w in zip(("instant_skip", "quick_glance", "full_watch", "rewatch_loop"), weights):
            acc += w
            if r <= acc:
                regime = name
                break
        if regime == "instant_skip":
            raw = math.exp(self.rng.gauss(math.log(1.75), 0.26)) * speed
            return regime, _clamp(raw, 1.0, 2.8)
        if regime == "quick_glance":
            raw = math.exp(self.rng.gauss(math.log(4.8), 0.28)) * speed
            return regime, _clamp(raw, 3.0, 7.5)
        if regime == "full_watch":
            raw = math.exp(self.rng.gauss(math.log(19.0), 0.34)) * speed
            return regime, _clamp(raw, 10.0, 35.0)
        raw = math.exp(self.rng.gauss(math.log(48.0), 0.28)) * speed
        return regime, _clamp(raw, 35.0, 75.0)

    def dwell_time(self, complexity: str = "medium", *, allow_quick_skip: bool = True) -> float:
        """Log-normal watch dwell time matching ClipMaker's ``generate_dwell_time``."""
        if allow_quick_skip and self.rng.random() < 0.14:
            return _clamp(math.exp(self.rng.gauss(0.65, 0.30)), 1.3, 3.2)
        mu, sigma = {"simple": (1.5, 0.5), "complex": (2.5, 0.7)}.get(complexity, (2.0, 0.6))
        raw = math.exp(self.rng.gauss(mu, sigma)) * self.rng.uniform(0.8, 1.2)
        return _clamp(raw, 4.5, 34.0)

    def skewed_duration(self, lo: float, hi: float, *, sigma: float = 0.45) -> float:
        """Draw a right-skewed log-normal duration strictly within ``[lo, hi]``.

        Used for per-post browse/stay durations (docs/debate/05-opus-reply.md §4) so no two posts
        share a flat uniform shape while still respecting exact window bounds.
        """
        low = max(0.0, float(lo))
        high = max(low, float(hi))
        if high <= low:
            return low
        # Map a log-normal draw (median ~0.38 of span, right-skewed tail) cleanly into [low, high].
        span = high - low
        # Rejection-sample a right-skewed log-normal on [0, 1] so tails never pile up at the clamp.
        for _ in range(12):
            u = math.exp(self.rng.gauss(math.log(0.38), sigma))
            if 0.0 <= u <= 1.0:
                return low + span * u
        return _clamp(low + span * (1.0 - math.exp(-abs(self.rng.gauss(0.0, 0.6)))), low, high)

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

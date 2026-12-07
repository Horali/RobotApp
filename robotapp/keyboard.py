"""Stealth stock-keyboard calibration and `mtk-tpd` typing (Phase 3.2).

Replaces `AdbKeyboard` (`com.github.uiautomator/.AdbKeyboard`) and `adb shell input text` with
native `/dev/uinput` (`mtk-tpd`) finger taps directly onto the device's stock OEM/Google soft
keyboard (`SimejiIME` / `Gboard`).

- One-time auto-calibration (`calibrate_keyboard`, CLI `robot keyboard-calibrate`) captures the
  open stock keyboard, runs local `RapidOCR` on the keyboard strip, fits the 3 QWERTY rows +
  modifier keys (`shift`, `backspace`, `?123`, `space`, `enter`) + suggestion clipboard pill, and
  persists `data/keyboard_layout_<model>.json`.
- Short inputs, queries, usernames, comments, and passwords type 100% key-by-key through
  `InputDriver.tap()` with `Humanizer.plan_keystrokes()` timing (digraph speedup, shift/symbol
  layer switching, rare realistic typo + backspace).
- Long captions or emoji/non-ASCII text use the safe clipboard-pill path: write clipboard safely
  and tap the stock keyboard's suggestion pill via `mtk-tpd` (never `AdbKeyboard`, never
  synthetic `KEYCODE_PASTE`).
"""

from __future__ import annotations

import base64
import inspect
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from .human import Humanizer

log = logging.getLogger("robotapp")

Bounds = tuple[int, int, int, int]
OcrDetection = tuple[str, Bounds]

# Short bounded hold duration (ms) for stock soft-keyboard key taps.
# Kept well below Android / SimejiIME top-row digit long-press thresholds (~250-400 ms).
KEY_TAP_MIN_MS = 40.0
KEY_TAP_MAX_MS = 75.0


def _accepts_duration_ms(fn: Callable) -> bool:
    """Return True if `fn` accepts a `duration_ms` keyword argument."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == "duration_ms":
            return True
    return False

QWERTY_ROWS: tuple[str, str, str] = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
SYMBOL_ROWS: tuple[str, str, str] = ("1234567890", "@#$&_-()+/", "*\"':;!?")
SYMBOL_ROW2_ALT: dict[str, tuple[int, int]] = {
    # Common secondary punctuation mapped cleanly on stock Android `?123` row 2 (index, total)
    "*": (0, 7),
    '"': (1, 7),
    "'": (2, 7),
    ":": (3, 7),
    ";": (4, 7),
    "!": (5, 7),
    "?": (6, 7),
}

_SYMBOL_LABELS = {"?123", "123", "?12", "123?", "!#1", "sym"}
_ALPHA_LABELS = {"abc", "ab", "a/b"}
_ENTER_LABELS = {"enter", "done", "search", "go", "next", "send", "return"}
_SPACE_LABELS = {"space", "english", "english (us)", "en", "us"}


def safe_model_slug(model: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (model or "default").strip().lower()).strip("_")
    return slug or "default"


def layout_path_for_model(data_dir: Path, model: str) -> Path:
    return Path(data_dir) / f"keyboard_layout_{safe_model_slug(model)}.json"


@dataclass
class KeyboardLayout:
    """Calibrated pixel bounding boxes for one device model's stock keyboard."""

    model: str
    width: int
    height: int
    ime: str = ""
    keyboard_top_y: int = 0
    calibrated_at: str = ""
    layers: dict[str, dict[str, Bounds]] = field(default_factory=dict)
    clipboard_pill: Bounds = (0, 0, 0, 0)
    calibrated: bool = False

    def key_bounds(self, key: str, layer: str = "alpha") -> Bounds | None:
        table = self.layers.get(layer) or {}
        b = table.get(key)
        if b is not None:
            return b
        return table.get(key.lower())

    def to_dict(self) -> dict[str, object]:
        return {
            "model": self.model,
            "ime": self.ime,
            "width": int(self.width),
            "height": int(self.height),
            "keyboard_top_y": int(self.keyboard_top_y),
            "calibrated_at": self.calibrated_at,
            "calibrated": bool(self.calibrated),
            "clipboard_pill": list(self.clipboard_pill),
            "layers": {
                layer: {k: list(v) for k, v in keys.items()}
                for layer, keys in self.layers.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "KeyboardLayout":
        raw_layers = data.get("layers") or {}
        layers: dict[str, dict[str, Bounds]] = {}
        if isinstance(raw_layers, dict):
            for layer_name, mapping in raw_layers.items():
                if not isinstance(mapping, dict):
                    continue
                layers[str(layer_name)] = {
                    str(k): (int(v[0]), int(v[1]), int(v[2]), int(v[3]))
                    for k, v in mapping.items()
                    if isinstance(v, (list, tuple)) and len(v) == 4
                }
        pill_raw = data.get("clipboard_pill")
        pill: Bounds = (
            (int(pill_raw[0]), int(pill_raw[1]), int(pill_raw[2]), int(pill_raw[3]))
            if isinstance(pill_raw, (list, tuple)) and len(pill_raw) == 4
            else (0, 0, 0, 0)
        )
        return cls(
            model=str(data.get("model") or "default"),
            ime=str(data.get("ime") or ""),
            width=int(data.get("width") or 1080),
            height=int(data.get("height") or 2460),
            keyboard_top_y=int(data.get("keyboard_top_y") or 0),
            calibrated_at=str(data.get("calibrated_at") or ""),
            layers=layers,
            clipboard_pill=pill,
            calibrated=bool(data.get("calibrated", True)),
        )

    def save(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> "KeyboardLayout":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _make_box(cx: float, cy: float, kw: float, kh: float, width: int, height: int) -> Bounds:
    x1 = max(2, int(round(cx - kw / 2.0)))
    y1 = max(2, int(round(cy - kh / 2.0)))
    x2 = min(width - 2, int(round(cx + kw / 2.0)))
    y2 = min(height - 2, int(round(cy + kh / 2.0)))
    return (x1, y1, max(x1 + 4, x2), max(y1 + 4, y2))


def default_qwerty_layout(
    width: int = 1080,
    height: int = 2460,
    *,
    model: str = "default",
    ime: str = "",
) -> KeyboardLayout:
    """Proportional Android 13 portrait QWERTY + `?123` layout (fallback before live calibration)."""
    kb_top = int(round(height * 0.625))
    kb_bottom = int(round(height * 0.945))
    kb_h = max(200, kb_bottom - kb_top)
    row_h = kb_h / 4.0
    key_h = row_h * 0.78
    margin_x = width * 0.012
    usable_w = width - 2 * margin_x

    alpha: dict[str, Bounds] = {}
    symbols: dict[str, Bounds] = {}

    # Row 0: qwertyuiop / 1234567890
    step0 = usable_w / 10.0
    cy0 = kb_top + row_h * 0.5
    for idx, ch in enumerate(QWERTY_ROWS[0]):
        cx = margin_x + step0 * (idx + 0.5)
        alpha[ch] = _make_box(cx, cy0, step0 * 0.84, key_h, width, height)
    for idx, ch in enumerate(SYMBOL_ROWS[0]):
        cx = margin_x + step0 * (idx + 0.5)
        symbols[ch] = _make_box(cx, cy0, step0 * 0.84, key_h, width, height)

    # Row 1: asdfghjkl (centered 9 keys) / @#$&_-()+/ (10 keys)
    cy1 = kb_top + row_h * 1.5
    pad1 = step0 * 0.5
    for idx, ch in enumerate(QWERTY_ROWS[1]):
        cx = margin_x + pad1 + step0 * (idx + 0.5)
        alpha[ch] = _make_box(cx, cy1, step0 * 0.84, key_h, width, height)
    for idx, ch in enumerate(SYMBOL_ROWS[1]):
        cx = margin_x + step0 * (idx + 0.5)
        symbols[ch] = _make_box(cx, cy1, step0 * 0.84, key_h, width, height)

    # Row 2: shift + zxcvbnm + backspace / =\\< + *"':;!? + backspace
    cy2 = kb_top + row_h * 2.5
    alpha["shift"] = _make_box(margin_x + step0 * 0.72, cy2, step0 * 1.32, key_h, width, height)
    alpha["backspace"] = _make_box(width - margin_x - step0 * 0.72, cy2, step0 * 1.32, key_h, width, height)
    symbols["backspace"] = alpha["backspace"]
    symbols["shift"] = alpha["shift"]
    for idx, ch in enumerate(QWERTY_ROWS[2]):
        cx = margin_x + step0 * (1.5 + idx + 0.5)
        alpha[ch] = _make_box(cx, cy2, step0 * 0.84, key_h, width, height)
    for ch, (idx, _total) in SYMBOL_ROW2_ALT.items():
        cx = margin_x + step0 * (1.5 + idx + 0.5)
        symbols[ch] = _make_box(cx, cy2, step0 * 0.84, key_h, width, height)

    # Row 3: ?123 | , | space | . | enter
    cy3 = kb_top + row_h * 3.5
    alpha["symbols"] = _make_box(margin_x + step0 * 0.78, cy3, step0 * 1.44, key_h, width, height)
    symbols["alpha"] = alpha["symbols"]
    alpha[","] = _make_box(margin_x + step0 * 2.0, cy3, step0 * 0.86, key_h, width, height)
    symbols[","] = alpha[","]
    alpha["space"] = _make_box(width * 0.50, cy3, step0 * 4.5, key_h, width, height)
    symbols["space"] = alpha["space"]
    alpha["."] = _make_box(width - margin_x - step0 * 2.0, cy3, step0 * 0.86, key_h, width, height)
    symbols["."] = alpha["."]
    alpha["enter"] = _make_box(width - margin_x - step0 * 0.78, cy3, step0 * 1.44, key_h, width, height)
    symbols["enter"] = alpha["enter"]

    # Suggestion / clipboard pill sits in the strip directly above row 0.
    pill_cy = kb_top - row_h * 0.42
    clipboard_pill = _make_box(width * 0.50, pill_cy, width * 0.44, row_h * 0.62, width, height)

    return KeyboardLayout(
        model=model,
        ime=ime,
        width=width,
        height=height,
        keyboard_top_y=max(0, int(round(kb_top - row_h * 0.80))),
        calibrated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        layers={"alpha": alpha, "symbols": symbols},
        clipboard_pill=clipboard_pill,
        calibrated=False,
    )


def _fit_line(xs: list[float], ys: list[float]) -> tuple[float, float] | None:
    """Simple least-squares fit y = slope * x + intercept."""
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom <= 1e-6:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
    return slope, my - slope * mx


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    m = len(s) // 2
    if len(s) % 2 == 1:
        return s[m]
    return (s[m - 1] + s[m]) / 2.0


def calibrate_keyboard_from_detections(
    detections: Iterable[OcrDetection],
    width: int,
    height: int,
    *,
    model: str = "default",
    ime: str = "",
    keyboard_top_ratio: float = 0.50,
    symbol_detections: Iterable[OcrDetection] | None = None,
) -> KeyboardLayout:
    """Fit exact stock-keyboard key bounding boxes from RapidOCR detections on a keyboard frame.

    Uses detected single-letter keys (`a-z`) to measure the exact row Y positions and column pitch,
    then linearly interpolates any thin letters OCR missed (`i`, `l`) and places modifier keys
    (`shift`, `backspace`, `?123`, `space`, `enter`) and the suggestion `clipboard_pill` accurately.
    """
    base = default_qwerty_layout(width, height, model=model, ime=ime)
    min_y = int(round(height * keyboard_top_ratio))

    letter_hits: dict[str, Bounds] = {}
    special_hits: dict[str, Bounds] = {}

    for raw_text, bounds in detections:
        x1, y1, x2, y2 = bounds
        if x2 <= x1 or y2 <= y1:
            continue
        cy = (y1 + y2) / 2.0
        if cy < min_y:
            continue
        txt = (raw_text or "").strip()
        if not txt:
            continue
        low = txt.lower()
        bw = x2 - x1
        bh = y2 - y1
        if len(low) == 1 and "a" <= low <= "z" and bw <= width * 0.18 and bh <= height * 0.12:
            # Keep the lowest/most-central single-letter detection if duplicated.
            prev = letter_hits.get(low)
            if prev is None or (y1 + y2) > (prev[1] + prev[3]):
                letter_hits[low] = (int(x1), int(y1), int(x2), int(y2))
        elif low in _SYMBOL_LABELS:
            special_hits["symbols"] = (int(x1), int(y1), int(x2), int(y2))
        elif low in _ENTER_LABELS:
            special_hits["enter"] = (int(x1), int(y1), int(x2), int(y2))
        elif low in _SPACE_LABELS:
            special_hits["space"] = (int(x1), int(y1), int(x2), int(y2))

    if len(letter_hits) < 6:
        # Not enough keys visible (e.g., keyboard closed): return proportional fallback marked uncalibrated.
        return base

    # Estimate row Y centers, key widths/heights, and linear column pitch for each of the 3 QWERTY rows.
    row_ys: list[float | None] = [None, None, None]
    row_fits: list[tuple[float, float] | None] = [None, None, None]
    all_ws: list[float] = []
    all_hs: list[float] = []

    for r_idx, row_chars in enumerate(QWERTY_ROWS):
        cols: list[float] = []
        cxs: list[float] = []
        cys: list[float] = []
        for c_idx, ch in enumerate(row_chars):
            b = letter_hits.get(ch)
            if b is None:
                continue
            cols.append(float(c_idx))
            cxs.append((b[0] + b[2]) / 2.0)
            cys.append((b[1] + b[3]) / 2.0)
            all_ws.append(float(b[2] - b[0]))
            all_hs.append(float(b[3] - b[1]))
        if cys:
            row_ys[r_idx] = _median(cys)
        fit = _fit_line(cols, cxs)
        if fit is not None and fit[0] > width * 0.05:
            row_fits[r_idx] = fit

    # Derive global horizontal pitch and vertical row spacing from fitted rows.
    pitches = [f[0] for f in row_fits if f is not None]
    pitch = _median(pitches) if pitches else (width * 0.976 / 10.0)

    spacings: list[float] = []
    if row_ys[0] is not None and row_ys[1] is not None:
        spacings.append(row_ys[1] - row_ys[0])
    if row_ys[1] is not None and row_ys[2] is not None:
        spacings.append(row_ys[2] - row_ys[1])
    if row_ys[0] is not None and row_ys[2] is not None:
        spacings.append((row_ys[2] - row_ys[0]) / 2.0)
    row_step = _median([s for s in spacings if s > 20.0]) if any(s > 20.0 for s in spacings) else (height * 0.075)

    # Fill any missing row_y from known rows.
    if row_ys[0] is None:
        if row_ys[1] is not None:
            row_ys[0] = row_ys[1] - row_step
        elif row_ys[2] is not None:
            row_ys[0] = row_ys[2] - 2.0 * row_step
        else:
            row_ys[0] = height * 0.66
    if row_ys[1] is None:
        row_ys[1] = row_ys[0] + row_step
    if row_ys[2] is None:
        row_ys[2] = row_ys[1] + row_step
    row3_y = row_ys[2] + row_step

    key_w = max(pitch * 0.72, min(pitch * 0.92, _median(all_ws) * 1.45 if all_ws else pitch * 0.84))
    key_h = max(row_step * 0.62, min(row_step * 0.86, _median(all_hs) * 1.65 if all_hs else row_step * 0.76))

    alpha: dict[str, Bounds] = {}
    symbols: dict[str, Bounds] = {}

    default_offsets = (0.5, 1.0, 2.0)  # column-0 center in pitch units relative to left edge
    for r_idx, row_chars in enumerate(QWERTY_ROWS):
        cy = float(row_ys[r_idx])  # type: ignore[arg-type]
        fit = row_fits[r_idx]
        for c_idx, ch in enumerate(row_chars):
            if ch in letter_hits:
                bx1, by1, bx2, by2 = letter_hits[ch]
                cx = (bx1 + bx2) / 2.0
                alpha[ch] = _make_box(cx, cy, key_w, key_h, width, height)
            elif fit is not None:
                cx = fit[0] * c_idx + fit[1]
                alpha[ch] = _make_box(cx, cy, key_w, key_h, width, height)
            else:
                cx = (width - pitch * 10.0) / 2.0 + pitch * (default_offsets[r_idx] + c_idx)
                alpha[ch] = _make_box(cx, cy, key_w, key_h, width, height)

    # Anchor left/right edges from row 0 ('q' and 'p').
    q_cx = (alpha["q"][0] + alpha["q"][2]) / 2.0
    p_cx = (alpha["p"][0] + alpha["p"][2]) / 2.0
    left_edge = max(2.0, q_cx - pitch * 0.5)
    right_edge = min(float(width - 2), p_cx + pitch * 0.5)
    z_cx = (alpha["z"][0] + alpha["z"][2]) / 2.0
    m_cx = (alpha["m"][0] + alpha["m"][2]) / 2.0

    # Row 2 modifiers: shift on left of 'z', backspace on right of 'm'.
    shift_cx = (left_edge + (z_cx - pitch * 0.5)) / 2.0
    shift_w = max(pitch * 1.1, (z_cx - pitch * 0.5) - left_edge)
    bs_cx = ((m_cx + pitch * 0.5) + right_edge) / 2.0
    bs_w = max(pitch * 1.1, right_edge - (m_cx + pitch * 0.5))
    alpha["shift"] = _make_box(shift_cx, float(row_ys[2]), shift_w * 0.90, key_h, width, height)
    alpha["backspace"] = _make_box(bs_cx, float(row_ys[2]), bs_w * 0.90, key_h, width, height)

    # Row 3 modifiers: ?123, ',', space, '.', enter.
    alpha["symbols"] = special_hits.get(
        "symbols",
        _make_box(left_edge + pitch * 0.78, row3_y, pitch * 1.40, key_h, width, height),
    )
    alpha[","] = _make_box(left_edge + pitch * 2.05, row3_y, pitch * 0.86, key_h, width, height)
    alpha["space"] = special_hits.get(
        "space",
        _make_box((left_edge + right_edge) / 2.0, row3_y, pitch * 4.4, key_h, width, height),
    )
    alpha["."] = _make_box(right_edge - pitch * 2.05, row3_y, pitch * 0.86, key_h, width, height)
    alpha["enter"] = special_hits.get(
        "enter",
        _make_box(right_edge - pitch * 0.78, row3_y, pitch * 1.40, key_h, width, height),
    )

    # Build aligned `symbols` layer on exact calibrated row geometry, overlaying explicit symbol detections if given.
    for idx, ch in enumerate(SYMBOL_ROWS[0]):
        alpha_key = QWERTY_ROWS[0][idx]
        symbols[ch] = alpha[alpha_key]
    for idx, ch in enumerate(SYMBOL_ROWS[1]):
        cx = left_edge + pitch * (idx + 0.5)
        symbols[ch] = _make_box(cx, float(row_ys[1]), key_w, key_h, width, height)
    for ch, (idx, _total) in SYMBOL_ROW2_ALT.items():
        alpha_key = QWERTY_ROWS[2][idx]
        symbols[ch] = alpha[alpha_key]
    symbols["backspace"] = alpha["backspace"]
    symbols["shift"] = alpha["shift"]
    symbols["alpha"] = alpha["symbols"]
    symbols[","] = alpha[","]
    symbols["space"] = alpha["space"]
    symbols["."] = alpha["."]
    symbols["enter"] = alpha["enter"]

    if symbol_detections:
        for raw_text, bounds in symbol_detections:
            x1, y1, x2, y2 = bounds
            if x2 <= x1 or y2 <= y1 or (y1 + y2) / 2.0 < min_y:
                continue
            txt = (raw_text or "").strip()
            low = txt.lower()
            if low in _ALPHA_LABELS:
                symbols["alpha"] = (int(x1), int(y1), int(x2), int(y2))
            elif len(txt) == 1 and (txt in symbols or txt.isdigit()):
                symbols[txt] = (int(x1), int(y1), int(x2), int(y2))

    # Clipboard / suggestion strip directly above row 0.
    kb_top_y = max(0, int(round(float(row_ys[0]) - row_step * 0.5)))
    pill_cy = max(16.0, float(row_ys[0]) - row_step * 0.95)
    clipboard_pill = _make_box(width * 0.50, pill_cy, width * 0.48, row_step * 0.65, width, height)

    return KeyboardLayout(
        model=model,
        ime=ime,
        width=width,
        height=height,
        keyboard_top_y=max(0, int(round(kb_top_y - row_step * 0.75))),
        calibrated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        layers={"alpha": alpha, "symbols": symbols},
        clipboard_pill=clipboard_pill,
        calibrated=True,
    )


def _ocr_keyboard_crop(frame, *, ocr_engine=None, keyboard_top_ratio: float = 0.50) -> list[OcrDetection]:
    """Run local RapidOCR at full resolution on just the bottom keyboard strip for crisp single-letter boxes."""
    h, w = frame.shape[:2]
    y_off = int(round(h * keyboard_top_ratio))
    crop = frame[y_off:, :]
    if ocr_engine is None:
        from .vision_screen import get_rapidocr_engine

        ocr_engine = get_rapidocr_engine()
    res, _ = ocr_engine(crop)
    out: list[OcrDetection] = []
    if not res:
        return out
    for item in res:
        box, txt = item[0], str(item[1] or "").strip()
        if not txt:
            continue
        xs = [int(round(pt[0])) for pt in box]
        ys = [int(round(pt[1])) + y_off for pt in box]
        out.append((txt, (min(xs), min(ys), max(xs), max(ys))))
    return out


def calibrate_keyboard(
    capture_fn: Callable[[], object],
    *,
    ocr_fn: Callable[[object], list[OcrDetection]] | None = None,
    model: str = "default",
    ime: str = "",
    output_path: Path | None = None,
    tap_fn: Callable[[int, int, int, int], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> KeyboardLayout:
    """Capture the open stock keyboard, calibrate all key bounds with RapidOCR, and optionally save JSON."""
    frame = capture_fn()
    h, w = frame.shape[:2]  # type: ignore[attr-defined]
    detect = ocr_fn or _ocr_keyboard_crop
    alpha_hits = detect(frame)
    layout = calibrate_keyboard_from_detections(alpha_hits, w, h, model=model, ime=ime)

    # If a tap function is available and alpha calibrated, briefly inspect the ?123 symbols layer too.
    if layout.calibrated and tap_fn is not None and "symbols" in layout.layers.get("alpha", {}):
        sym_box = layout.layers["alpha"]["symbols"]
        sx = (sym_box[0] + sym_box[2]) // 2
        sy = (sym_box[1] + sym_box[3]) // 2
        pass_dur = _accepts_duration_ms(tap_fn)
        try:
            if pass_dur:
                tap_fn(sx, sy, w, h, duration_ms=55.0)  # type: ignore[call-arg]
            else:
                tap_fn(sx, sy, w, h)
            sleep(0.45)
            sym_frame = capture_fn()
            sym_hits = detect(sym_frame)
            layout = calibrate_keyboard_from_detections(
                alpha_hits,
                w,
                h,
                model=model,
                ime=ime,
                symbol_detections=sym_hits,
            )
            # Switch back to ABC layer cleanly.
            abc_box = layout.layers["symbols"].get("alpha", sym_box)
            ax, ay = (abc_box[0] + abc_box[2]) // 2, (abc_box[1] + abc_box[3]) // 2
            if pass_dur:
                tap_fn(ax, ay, w, h, duration_ms=55.0)  # type: ignore[call-arg]
            else:
                tap_fn(ax, ay, w, h)
            sleep(0.25)
        except Exception as exc:  # noqa: BLE001 - alpha calibration alone is already usable
            log.debug("keyboard: symbols layer pass skipped (%s)", exc)

    if output_path is not None:
        layout.save(output_path)
    return layout


def set_android_clipboard(phone, text: str) -> bool:
    """Write `text` to Android clipboard without `AdbKeyboard` or `KEYCODE_PASTE`.

    Uses `cmd clipboard set` (Android 12+/13) via base64 decode so newlines, quotes, hashtags, and
    UTF-8 emojis never get mangled by Android's shell.
    """
    if phone is None or not text:
        return False
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    # Android 13 `cmd clipboard set` accepts stdin or arg; use sh + base64 -d safely.
    cmd = (
        f"TXT=$(printf '%s' '{b64}' | base64 -d) && "
        "(cmd clipboard set \"$TXT\" 2>/dev/null || "
        "service call clipboard 2 i32 1 i32 0 s16 \"$TXT\" >/dev/null 2>&1)"
    )
    try:
        phone.shell(cmd, timeout=15)
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("keyboard: clipboard write failed (%s)", exc)
        return False


def get_android_clipboard(phone) -> str | None:
    """Read Android clipboard cleanly via `cmd clipboard get` (zero uiautomator2)."""
    if phone is None:
        return None
    try:
        out = (phone.shell("cmd clipboard get 2>/dev/null", timeout=10) or "").strip()
        if out and not out.lower().startswith("unknown command"):
            return out
    except Exception:  # noqa: BLE001
        pass
    return None


class KeyboardTyper:
    """Humanized stock-keyboard typer routing every press through `mtk-tpd` (`InputDriver.tap`)."""

    def __init__(
        self,
        layout: KeyboardLayout,
        tap_fn: Callable[..., None],
        *,
        human: Humanizer | None = None,
        phone=None,
        clipboard_writer: Callable[[str], bool] | None = None,
        clipboard_threshold: int = 80,
        key_tap_duration_ms: tuple[float, float] = (KEY_TAP_MIN_MS, KEY_TAP_MAX_MS),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.layout = layout
        self.tap_fn = tap_fn
        self.human = human or Humanizer()
        self.phone = phone
        self.clipboard_writer = clipboard_writer
        self.clipboard_threshold = max(16, int(clipboard_threshold))
        lo_ms, hi_ms = float(key_tap_duration_ms[0]), float(key_tap_duration_ms[1])
        self.key_tap_min_ms = max(35.0, min(lo_ms, hi_ms))
        self.key_tap_max_ms = max(self.key_tap_min_ms, max(lo_ms, hi_ms))
        self._tap_accepts_duration = _accepts_duration_ms(tap_fn)
        self.sleep = sleep
        self.current_layer: str = "alpha"

    def can_tap_char(self, ch: str) -> bool:
        if ch in (" ", "\n", "\t", "\b"):
            return True
        low = ch.lower()
        if "a" <= low <= "z":
            return self.layout.key_bounds(low, "alpha") is not None
        if self.layout.key_bounds(ch, "alpha") is not None:
            return True
        if self.layout.key_bounds(ch, "symbols") is not None:
            return True
        return False

    def needs_clipboard_pill(self, text: str, *, prefer_clipboard_pill: bool = False) -> bool:
        if any(not self.can_tap_char(ch) for ch in text):
            return True
        if prefer_clipboard_pill and len(text) > self.clipboard_threshold:
            return True
        return False

    def _draw_key_tap_ms(self) -> float:
        """Draw a short bounded press hold (40-75 ms) so SimejiIME never opens top-row digit popups."""
        return round(self.human.rng.uniform(self.key_tap_min_ms, self.key_tap_max_ms), 2)

    def _tap_bounds(self, bounds: Bounds) -> tuple[int, int]:
        x, y = self.human.tap_point(bounds)
        dur_ms = self._draw_key_tap_ms()
        if self._tap_accepts_duration:
            self.tap_fn(x, y, self.layout.width, self.layout.height, duration_ms=dur_ms)
        else:
            self.tap_fn(x, y, self.layout.width, self.layout.height)
        return x, y

    def _tap_key(self, key: str, layer: str | None = None) -> bool:
        target_layer = layer or self.current_layer
        bounds = self.layout.key_bounds(key, target_layer)
        if bounds is None:
            return False
        self._tap_bounds(bounds)
        return True

    def _ensure_layer(self, layer: str) -> None:
        if self.current_layer == layer:
            return
        if layer == "symbols":
            if self._tap_key("symbols", "alpha"):
                self.current_layer = "symbols"
                self.sleep(self.human.rng.uniform(0.11, 0.21))
        elif layer == "alpha":
            if self._tap_key("alpha", "symbols"):
                self.current_layer = "alpha"
                self.sleep(self.human.rng.uniform(0.11, 0.21))

    def _tap_char(self, ch: str) -> bool:
        if ch == " ":
            return self._tap_key("space", self.current_layer)
        if ch == "\n":
            return self._tap_key("enter", self.current_layer)
        if ch == "\b":
            return self._tap_key("backspace", self.current_layer)
        if "a" <= ch <= "z":
            self._ensure_layer("alpha")
            return self._tap_key(ch, "alpha")
        if "A" <= ch <= "Z":
            self._ensure_layer("alpha")
            self._tap_key("shift", "alpha")
            self.sleep(self.human.rng.uniform(0.07, 0.14))
            return self._tap_key(ch.lower(), "alpha")
        if self.current_layer == "alpha" and self.layout.key_bounds(ch, "alpha") is not None:
            return self._tap_key(ch, "alpha")
        if self.layout.key_bounds(ch, "symbols") is not None:
            self._ensure_layer("symbols")
            return self._tap_key(ch, "symbols")
        return False

    def type_via_clipboard_pill(
        self,
        text: str,
        *,
        ocr_pill_fn: Callable[[], Bounds | None] | None = None,
    ) -> bool:
        """Write clipboard safely and tap the stock keyboard's clipboard suggestion pill via `mtk-tpd`."""
        writer = self.clipboard_writer or (lambda t: set_android_clipboard(self.phone, t))
        if not writer(text):
            return False
        self.sleep(self.human.rng.uniform(0.38, 0.62))
        pill_bounds = ocr_pill_fn() if callable(ocr_pill_fn) else None
        if pill_bounds is None:
            pill_bounds = self.layout.clipboard_pill
        if not pill_bounds or pill_bounds == (0, 0, 0, 0):
            return False
        self._tap_bounds(pill_bounds)
        self.sleep(self.human.rng.uniform(0.22, 0.42))
        return True

    def type_text(
        self,
        text: str,
        *,
        min_ms: int = 40,
        max_ms: int = 110,
        allow_typos: bool = False,
        allow_thinking: bool = False,
        secret: bool = False,
        prefer_clipboard_pill: bool = False,
        ocr_pill_fn: Callable[[], Bounds | None] | None = None,
    ) -> dict[str, object]:
        """Type `text` via stock-keyboard `mtk-tpd` taps (or clipboard suggestion pill for emojis/long captions)."""
        if not text:
            return {"method": "noop", "taps": 0, "chars": 0}

        # Passwords/secrets NEVER touch clipboard and NEVER log text.
        if not secret and self.needs_clipboard_pill(text, prefer_clipboard_pill=prefer_clipboard_pill):
            if self.type_via_clipboard_pill(text, ocr_pill_fn=ocr_pill_fn):
                return {"method": "clipboard_pill", "taps": 1, "chars": len(text)}

        mean_s = ((min_ms + max_ms) / 2.0) / 1000.0
        std_s = max(0.015, (max_ms - min_ms) / 4000.0)
        steps = self.human.plan_keystrokes(
            text,
            mean_s=mean_s,
            std_s=std_s,
            allow_typos=allow_typos and not secret,
            allow_thinking=allow_thinking and not secret,
        )

        self.current_layer = "alpha"
        taps = 0
        skipped = 0
        for step in steps:
            if self._tap_char(step.char):
                taps += 1
            else:
                skipped += 1
            if step.delay_s > 0:
                self.sleep(step.delay_s)

        # Return keyboard cleanly to alpha layer when done.
        if self.current_layer != "alpha":
            self._ensure_layer("alpha")
        return {"method": "key_by_key", "taps": taps, "skipped": skipped, "chars": len(text)}

    def press_backspace(self, count: int = 1) -> int:
        taps = 0
        for _ in range(max(0, int(count))):
            if self._tap_key("backspace", self.current_layer):
                taps += 1
                self.sleep(self.human.rng.uniform(0.055, 0.110))
        return taps

    def press_enter(self) -> bool:
        ok = self._tap_key("enter", self.current_layer)
        if ok:
            self.sleep(self.human.rng.uniform(0.18, 0.36))
        return ok

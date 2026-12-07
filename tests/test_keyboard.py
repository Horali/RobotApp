"""Phase 3.2 unit tests for stock-keyboard RapidOCR calibration and `mtk-tpd` KeyboardTyper."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from robotapp import cli
from robotapp.fake import fake_guard
from robotapp.human import Humanizer
from robotapp.input_driver import InputDriver
from robotapp.keyboard import (
    KEY_TAP_MAX_MS,
    KEY_TAP_MIN_MS,
    KeyboardLayout,
    KeyboardTyper,
    calibrate_keyboard,
    calibrate_keyboard_from_detections,
    default_qwerty_layout,
)
from robotapp.touch_model import TouchStroke, TouchSynthesizer
from robotapp.vision_screen import VisionScreen


def _synthetic_keyboard_image(width: int = 1080, height: int = 2460) -> tuple[np.ndarray, KeyboardLayout]:
    """Render a realistic stock Android QWERTY keyboard at the bottom of a 1080x2460 frame."""
    ref = default_qwerty_layout(width, height, model="Infinix X6815D")
    img = Image.new("RGB", (width, height), (245, 246, 248))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 44)
        small_font = ImageFont.truetype("arial.ttf", 34)
    except OSError:
        font = ImageFont.load_default()
        small_font = font

    # Keyboard background panel
    draw.rectangle([0, ref.keyboard_top_y, width, height], fill=(224, 227, 232))
    alpha = ref.layers["alpha"]
    for ch in "qwertyuiopasdfghjklzxcvbnm":
        x1, y1, x2, y2 = alpha[ch]
        draw.rounded_rectangle([x1, y1, x2, y2], radius=12, fill=(255, 255, 255))
        draw.text(((x1 + x2) // 2 - 14, (y1 + y2) // 2 - 24), ch.upper(), fill=(20, 20, 24), font=font)

    # Special row-3 labels
    for key, label in (("symbols", "?123"), ("space", "English"), ("enter", "Search")):
        x1, y1, x2, y2 = alpha[key]
        draw.rounded_rectangle([x1, y1, x2, y2], radius=12, fill=(195, 200, 210))
        draw.text((x1 + 14, (y1 + y2) // 2 - 18), label, fill=(20, 20, 24), font=small_font)

    rgb = np.array(img)
    return np.ascontiguousarray(rgb[:, :, ::-1]), ref


def test_calibrate_from_partial_detections_interpolates_missing_letters(tmp_path: Path) -> None:
    ref = default_qwerty_layout(1080, 2460, model="Infinix X6815D")
    # Drop thin letters 'i', 'l', 't', 'm' to verify linear row interpolation restores them accurately.
    dropped = {"i", "l", "t", "m"}
    detections = [
        (ch, ref.layers["alpha"][ch])
        for ch in "qwertyuiopasdfghjklzxcvbnm"
        if ch not in dropped
    ]
    detections.append(("?123", ref.layers["alpha"]["symbols"]))
    detections.append(("Search", ref.layers["alpha"]["enter"]))

    cal = calibrate_keyboard_from_detections(detections, 1080, 2460, model="Infinix X6815D", ime="SimejiIME")
    assert cal.calibrated is True
    for ch in "qwertyuiopasdfghjklzxcvbnm":
        got = cal.key_bounds(ch, "alpha")
        exp = ref.key_bounds(ch, "alpha")
        assert got is not None and exp is not None
        gcx, gcy = (got[0] + got[2]) // 2, (got[1] + got[3]) // 2
        ecx, ecy = (exp[0] + exp[2]) // 2, (exp[1] + exp[3]) // 2
        assert abs(gcx - ecx) <= 8 and abs(gcy - ecy) <= 8, f"key {ch}: got {(gcx, gcy)} vs {(ecx, ecy)}"

    # JSON persistence roundtrip
    out = tmp_path / "keyboard_layout_infinix_x6815d.json"
    cal.save(out)
    reloaded = KeyboardLayout.load(out)
    assert reloaded.model == "Infinix X6815D"
    assert reloaded.calibrated is True
    assert reloaded.key_bounds("q", "alpha") == cal.key_bounds("q", "alpha")
    assert reloaded.key_bounds("#", "symbols") is not None


def test_calibrate_keyboard_with_real_rapidocr_on_rendered_keyboard(tmp_path: Path) -> None:
    frame, ref = _synthetic_keyboard_image()
    out = tmp_path / "kb.json"
    cal = calibrate_keyboard(lambda: frame, model="Infinix X6815D", ime="SimejiIME", output_path=out)
    assert out.is_file()
    assert cal.calibrated is True
    # Spot check letters across all 3 rows land near reference centers
    for ch in ("q", "p", "a", "g", "z", "n"):
        got = cal.key_bounds(ch, "alpha")
        exp = ref.key_bounds(ch, "alpha")
        assert got is not None and exp is not None
        gcx, gcy = (got[0] + got[2]) // 2, (got[1] + got[3]) // 2
        ecx, ecy = (exp[0] + exp[2]) // 2, (exp[1] + exp[3]) // 2
        assert abs(gcx - ecx) <= 22 and abs(gcy - ecy) <= 22, f"{ch}: {(gcx, gcy)} vs {(ecx, ecy)}"


def _hit_key(layout: KeyboardLayout, x: int, y: int, layer: str) -> str | None:
    for key, (x1, y1, x2, y2) in layout.layers[layer].items():
        if x1 <= x <= x2 and y1 <= y <= y2:
            return key
    return None


def test_keyboard_typer_handles_case_digits_symbols_and_returns_to_alpha() -> None:
    layout = default_qwerty_layout(1080, 2460, model="Infinix X6815D")
    pressed: list[tuple[str, str]] = []
    cur_layer = ["alpha"]

    def fake_tap(x: int, y: int, w: int, h: int) -> None:
        key = _hit_key(layout, x, y, cur_layer[0])
        assert key is not None, f"tap ({x},{y}) missed every key on layer {cur_layer[0]}"
        pressed.append((cur_layer[0], key))
        if cur_layer[0] == "alpha" and key == "symbols":
            cur_layer[0] = "symbols"
        elif cur_layer[0] == "symbols" and key == "alpha":
            cur_layer[0] = "alpha"

    typer = KeyboardTyper(layout, fake_tap, human=Humanizer(seed=11), sleep=lambda _s: None)
    res = typer.type_text("Hi #24!", allow_typos=False, allow_thinking=False)
    assert res["method"] == "key_by_key"
    assert pressed == [
        ("alpha", "shift"),
        ("alpha", "h"),
        ("alpha", "i"),
        ("alpha", "space"),
        ("alpha", "symbols"),
        ("symbols", "#"),
        ("symbols", "2"),
        ("symbols", "4"),
        ("symbols", "!"),
        ("symbols", "alpha"),
    ]
    assert typer.current_layer == "alpha"


def test_keyboard_typer_uses_clipboard_pill_for_emoji_and_long_captions_never_for_secrets() -> None:
    layout = default_qwerty_layout(1080, 2460, model="Infinix X6815D")
    taps: list[tuple[int, int]] = []
    clips: list[str] = []

    typer = KeyboardTyper(
        layout,
        lambda x, y, w, h: taps.append((x, y)),
        human=Humanizer(seed=5),
        clipboard_writer=lambda t: (clips.append(t) or True),
        clipboard_threshold=30,
        sleep=lambda _s: None,
    )

    # Emoji caption -> clipboard pill path (1 tap inside clipboard_pill box, zero KEYCODE_PASTE)
    r_emoji = typer.type_text("Insane clutch 🔥🔥 #gaming", prefer_clipboard_pill=True)
    assert r_emoji["method"] == "clipboard_pill"
    assert clips == ["Insane clutch 🔥🔥 #gaming"]
    assert len(taps) == 1
    px1, py1, px2, py2 = layout.clipboard_pill
    assert px1 <= taps[0][0] <= px2 and py1 <= taps[0][1] <= py2

    # Secrets NEVER touch clipboard even when longer than clipboard_threshold
    clips.clear()
    taps.clear()
    r_sec = typer.type_text("MySuperLongSecretPassword2026!@#123456", secret=True, prefer_clipboard_pill=True)
    assert r_sec["method"] == "key_by_key"
    assert clips == []
    assert len(taps) > 30


def test_cli_fake_keyboard_calibrate_and_clean_traces(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    out = tmp_path / "fake_kb.json"
    rc1 = cli.main(["--fake", "keyboard-calibrate", "--output", str(out)])
    assert rc1 == 0
    assert out.is_file()
    loaded = KeyboardLayout.load(out)
    assert loaded.calibrated is True

    rc2 = cli.main(["--fake", "clean-traces", "--user", "0"])
    assert rc2 == 0


def test_keyboard_typer_caps_every_key_tap_duration_below_long_press_threshold() -> None:
    layout = default_qwerty_layout(1080, 2460, model="Infinix X6815D")
    durations: list[float | None] = []

    def tap_with_duration(x: int, y: int, w: int, h: int, *, duration_ms: float | None = None) -> None:
        durations.append(duration_ms)

    typer = KeyboardTyper(
        layout,
        tap_with_duration,
        human=Humanizer(seed=2026),
        clipboard_writer=lambda _t: True,
        sleep=lambda _s: None,
    )
    # Top-row letters ('u', 't', 'q', 'p') plus shift, digits, symbols, backspace, enter, and clipboard pill.
    typer.type_text("qwertyuiop TUTU uuttuu #2026!", allow_typos=False, allow_thinking=False)
    typer.press_backspace(3)
    typer.press_enter()
    typer.type_via_clipboard_pill("emoji 🔥")

    assert len(durations) >= 35
    assert all(d is not None for d in durations)
    assert all(KEY_TAP_MIN_MS <= float(d) <= KEY_TAP_MAX_MS for d in durations if d is not None)
    # Well below SimejiIME's top-row digit long-press threshold (~250-400 ms).
    assert max(float(d) for d in durations if d is not None) <= 75.0


def test_vision_screen_typer_bounds_infinix_mtk_strokes_without_changing_normal_taps() -> None:
    """End-to-end check: keyboard taps stay 40-75 ms on real Infinix templates; normal tap_xy stays uncapped."""
    strokes: list[TouchStroke] = []
    passed_durations: list[float | None] = []

    drv = InputDriver(
        Path("adb"),
        "fake-serial",
        guard=fake_guard(),
        synthesizer=TouchSynthesizer(seed=7, hardware_profile="infinix_mtk"),
        uhid_mode="uinput",
    )
    orig_tap = drv.tap

    def spy_tap(
        x: float,
        y: float,
        *,
        width: int | None = None,
        height: int | None = None,
        duration_ms: float | None = None,
    ) -> TouchStroke:
        passed_durations.append(duration_ms)
        return orig_tap(x, y, width=width, height=height, duration_ms=duration_ms)

    drv.execute_stroke = lambda stroke: strokes.append(stroke)  # type: ignore[method-assign]
    drv.tap = spy_tap  # type: ignore[method-assign]

    layout = default_qwerty_layout(1080, 2460, model="Infinix X6815D")
    screen = VisionScreen(
        guard=fake_guard(),
        input_driver=drv,
        human=Humanizer(seed=13),
        keyboard_layout=layout,
    )
    typer = screen.typer()
    typer.sleep = lambda _s: None

    # Type 120 top-row characters to exercise every template in infinix_templates.json.gz (including 250-374 ms ones).
    typer.type_text("qwertyuiop" * 12, allow_typos=False, allow_thinking=False)
    assert len(strokes) == 120
    assert all(d is not None and KEY_TAP_MIN_MS <= d <= KEY_TAP_MAX_MS for d in passed_durations)
    assert all(KEY_TAP_MIN_MS <= s.duration_ms <= KEY_TAP_MAX_MS for s in strokes), (
        f"keystroke hold escaped cap: max={max(s.duration_ms for s in strokes):.1f}ms"
    )

    # Normal non-keyboard tap behavior remains completely unchanged (duration_ms=None).
    passed_durations.clear()
    strokes.clear()
    screen._driver_tap(540, 1200, 1080, 2460)
    assert passed_durations == [None]
    assert len(strokes) == 1

"""Phase 3.1 unit tests for zero-u2 `VisionScreen`, dHash stall breaker, OpenCV templates, RapidOCR, and trace cleanup."""

from __future__ import annotations

import gzip
import io
import json
import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from robotapp import cli, doctor
from robotapp.config import Settings
from robotapp.fake import FakePhone, fake_guard
from robotapp.human import Humanizer
from robotapp.ui import Element
from robotapp.vision_screen import (
    StallDetector,
    TemplateMatcher,
    VisionScreen,
    capture_frame_adb,
    compute_dhash,
    decode_raw_screencap,
    decode_screencap_bytes,
    hamming_distance,
    ocr_frame,
)


def _pack_raw_rgba(bgr: np.ndarray, *, header_bytes: int = 16) -> bytes:
    h, w = bgr.shape[:2]
    rgba = np.empty((h, w, 4), dtype=np.uint8)
    rgba[:, :, 0] = bgr[:, :, 2]
    rgba[:, :, 1] = bgr[:, :, 1]
    rgba[:, :, 2] = bgr[:, :, 0]
    rgba[:, :, 3] = 255
    if header_bytes == 16:
        hdr = struct.pack("<IIII", w, h, 1, 0)
    else:
        hdr = struct.pack("<III", w, h, 1)
    return hdr + rgba.tobytes()


def _make_ui_frame(width: int = 1080, height: int = 2460) -> np.ndarray:
    """Render a crisp synthetic Android UI frame with real text buttons for RapidOCR verification."""
    img = Image.new("RGB", (width, height), (24, 26, 30))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 48)
    except OSError:
        font = ImageFont.load_default()

    buttons = [
        ("Upload Video", (120, 420, 960, 540), (45, 50, 62)),
        ("Next", (680, 2120, 1000, 2240), (220, 40, 80)),
        ("Cancel", (80, 2120, 420, 2240), (65, 70, 80)),
    ]
    for label, (x1, y1, x2, y2), fill in buttons:
        draw.rounded_rectangle([x1, y1, x2, y2], radius=24, fill=fill)
        draw.text((x1 + 48, y1 + 32), label, fill=(255, 255, 255), font=font)

    rgb = np.array(img)
    return np.ascontiguousarray(rgb[:, :, ::-1])


class _FakeDriver:
    def __init__(self) -> None:
        self.taps: list[tuple[int, int]] = []
        self.long_presses: list[tuple[int, int]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.feed_swipes: int = 0
        self.closed: bool = False

    def tap(self, x: int, y: int, *, width: int = 1080, height: int = 2460) -> None:
        self.taps.append((x, y))

    def long_press(self, x: int, y: int, *, width: int = 1080, height: int = 2460) -> None:
        self.long_presses.append((x, y))

    def swipe(self, start, end, *, width: int = 1080, height: int = 2460, duration_s: float = 0.25) -> None:
        self.swipes.append((tuple(start), tuple(end)))

    def feed_swipe(self, *, width: int = 1080, height: int = 2460) -> None:
        self.feed_swipes += 1

    def close(self) -> None:
        self.closed = True


def test_raw_screencap_gzip_16byte_and_12byte_and_png_fallback() -> None:
    bgr = np.zeros((120, 80, 3), dtype=np.uint8)
    bgr[10:40, 20:50] = (12, 180, 240)  # B=12, G=180, R=240

    # 16-byte Android 13 header + gzip -1
    gz16 = gzip.compress(_pack_raw_rgba(bgr, header_bytes=16), compresslevel=1)
    dec16 = decode_screencap_bytes(gz16)
    assert dec16.shape == bgr.shape
    assert np.array_equal(dec16, bgr)

    # 12-byte legacy header
    raw12 = _pack_raw_rgba(bgr, header_bytes=12)
    dec12 = decode_raw_screencap(raw12)
    assert np.array_equal(dec12, bgr)

    # Fallback from failed gzip to screencap -p PNG
    ok, png_buf = cv2.imencode(".png", bgr)
    assert ok
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "gzip" in " ".join(cmd):
            return subprocess.CompletedProcess(cmd, 1, b"", b"gzip missing")
        return subprocess.CompletedProcess(cmd, 0, png_buf.tobytes(), b"")

    img, cap_ms, method = capture_frame_adb(Path("adb"), "192.168.1.52:38763", runner=fake_run)
    assert method == "png"
    assert cap_ms >= 0.0
    assert np.array_equal(img, bgr)
    assert len(calls) == 2


def test_opencv_template_matcher_finds_icon_inside_roi(tmp_path: Path) -> None:
    frame = np.full((600, 400, 3), 20, dtype=np.uint8)
    # Draw a unique bright geometric plus icon at (170, 500, 230, 560)
    cv2.rectangle(frame, (170, 500), (230, 560), (255, 255, 255), -1)
    cv2.line(frame, (200, 512), (200, 548), (10, 10, 10), 6)
    cv2.line(frame, (182, 530), (218, 530), (10, 10, 10), 6)

    plat_dir = tmp_path / "tiktok"
    plat_dir.mkdir(parents=True)
    crop = frame[500:560, 170:230]
    cv2.imwrite(str(plat_dir / "create_plus.png"), crop)
    (plat_dir / "templates.json").write_text(
        json.dumps(
            {
                "create_plus.png": {
                    "text": "",
                    "desc": "Create",
                    "threshold": 0.90,
                    "roi": [0.2, 0.75, 0.8, 1.0],
                    "ref_width": 400,
                    "ref_height": 600,
                }
            }
        ),
        encoding="utf-8",
    )

    matcher = TemplateMatcher(templates_dir=tmp_path, platform="tiktok")
    hits = matcher.match(frame)
    assert len(hits) == 1
    assert hits[0].desc == "Create"
    cx, cy = hits[0].center
    assert abs(cx - 200) <= 2 and abs(cy - 530) <= 2


def test_real_rapidocr_extracts_full_res_boxes_on_synthetic_ui() -> None:
    frame = _make_ui_frame(1080, 2460)
    els, ocr_ms = ocr_frame(frame, scale=0.5, min_score=0.4)
    assert ocr_ms > 0.0
    labels = [e.text.lower() for e in els]
    assert any("next" in lbl for lbl in labels), f"expected Next in {labels}"
    assert any("cancel" in lbl for lbl in labels), f"expected Cancel in {labels}"
    next_el = next(e for e in els if "next" in e.text.lower())
    cx, cy = next_el.center
    # Full-res box must land inside the Next button (680..1000, 2120..2240)
    assert 650 <= cx <= 1020 and 2100 <= cy <= 2260


def test_dhash_stall_detector_catches_frozen_and_oscillating_loops() -> None:
    a = np.zeros((200, 120, 3), dtype=np.uint8)
    cv2.rectangle(a, (10, 10), (110, 90), (255, 255, 255), -1)
    b = np.zeros((200, 120, 3), dtype=np.uint8)
    cv2.rectangle(b, (10, 110), (110, 190), (255, 255, 255), -1)

    ha = compute_dhash(a)
    hb = compute_dhash(b)
    assert hamming_distance(ha, ha) == 0
    assert hamming_distance(ha, hb) > 6

    det = StallDetector(max_repeats=3)
    assert det.observe(ha).stalled is False
    assert det.observe(ha).stalled is False
    st = det.observe(ha)
    assert st.stalled is True and st.kind == "frozen" and st.repeats == 3

    det2 = StallDetector(max_repeats=4)
    assert det2.observe(ha).stalled is False
    assert det2.observe(hb).stalled is False
    assert det2.observe(ha).stalled is False
    osc = det2.observe(hb)
    assert osc.stalled is True and osc.kind == "oscillating_loop"


def test_vision_screen_routes_touches_through_input_driver_and_vlm_fallback() -> None:
    frame = _make_ui_frame(1080, 2460)
    drv = _FakeDriver()
    vlm_called: list[str] = []

    def fake_ocr(_img):
        return ([[[[700, 2140], [920, 2140], [920, 2210], [700, 2210]], "Next", 0.98]], None)

    def fake_vlm(_frame, hint: str) -> list[Element]:
        vlm_called.append(hint)
        return [Element(text="Mystery", desc="Mystery", bounds=(400, 900, 680, 980), clickable=True)]

    screen = VisionScreen(
        guard=fake_guard(),
        input_driver=drv,
        human=Humanizer(seed=7),
        ocr_engine=fake_ocr,
        ocr_scale=1.0,
        capture_fn=lambda: (frame, 110.0, "raw_gzip"),
        vlm_fallback=fake_vlm,
    )

    assert screen.exists_text("Next") is True
    # Identical second frame hits dHash OCR cache (0ms OCR, zero redundant ONNX calls)
    screen.elements()
    assert screen.last_ocr_cached is True and screen.last_ocr_ms == 0.0
    screen.tap_text("Next", refresh=False)
    assert len(drv.taps) == 1
    assert 700 <= drv.taps[0][0] <= 920 and 2140 <= drv.taps[0][1] <= 2210

    # VLM fallback activates when OCR+templates miss
    hit = screen.find_text_box("Mystery", refresh=False, hint="find hidden CTA")
    assert hit is not None and hit.text == "Mystery"
    assert vlm_called == ["find hidden CTA"]

    # System nav bar tap is refused
    nav = Element(desc="Overview", resource_id="com.android.systemui:id/recent_apps", bounds=(0, 2350, 200, 2460))
    screen.tap(nav)
    assert len(drv.taps) == 1

    # Zero-u2 lifecycle
    screen.detach()
    screen.swipe_up()
    assert drv.feed_swipes == 1
    assert 'backend="vision"' in screen.dump_xml()
    screen.close()
    assert drv.closed is True


def test_visual_anchors_synthesize_create_and_sfa_start() -> None:
    from robotapp.vision_screen import _synthesize_visual_anchors

    # TikTok/YouTube bottom bar -> center Create anchor
    yt_bar = [
        Element(text="Home", desc="Home", bounds=(20, 2320, 200, 2410)),
        Element(text="Shorts", desc="Shorts", bounds=(240, 2320, 420, 2410)),
        Element(text="You", desc="You", bounds=(860, 2320, 1040, 2410)),
    ]
    yt_anchors = _synthesize_visual_anchors(yt_bar, 1080, 2460)
    assert any(a.says("Create") and 450 <= a.center[0] <= 630 for a in yt_anchors)

    # SFA Dashboard bottom bar -> bottom-right Start FAB anchor
    sfa_bar = [
        Element(text="Dashboard", desc="Dashboard", bounds=(40, 2290, 240, 2380)),
        Element(text="Logs", desc="Logs", bounds=(300, 2290, 460, 2380)),
        Element(text="Groups", desc="Groups", bounds=(540, 2290, 740, 2380)),
        Element(text="Settings", desc="Settings", bounds=(820, 2290, 1040, 2380)),
    ]
    sfa_anchors = _synthesize_visual_anchors(sfa_bar, 1080, 2460)
    assert any(a.says("Start") and a.center[0] > 850 and a.center[1] > 1800 for a in sfa_anchors)


def test_ocr_normalization_restores_glued_ui_labels() -> None:
    from robotapp.vision_screen import _normalize_ocr_text

    assert _normalize_ocr_text("Instagzam") == "Instagram"
    assert _normalize_ocr_text("Yourstory") == "Your story"
    assert _normalize_ocr_text("Savedraft") == "Save draft"
    assert _normalize_ocr_text("Selectmultiple") == "Select multiple"
    assert _normalize_ocr_text("UploadShort") == "Upload Short"
    assert _normalize_ocr_text("Next →") == "Next"
    assert _normalize_ocr_text("0K") == "OK"
    assert _normalize_ocr_text("No,it'snotmadeforkids") == "No, it's not made for kids"
    assert "Are you sure to import" in _normalize_ocr_text("Areyousuretoimportremoteprofile127.0.0.1?")
    assert "Write a caption" in _normalize_ocr_text("Writeacaptionoraddapoll...")


def test_visual_anchors_cover_ig_yt_play_gallery_and_filled_caption() -> None:
    from robotapp.post import instagram, tiktok
    from robotapp.vision_screen import _annotate_disabled_buttons, _synthesize_visual_anchors

    # 1. Instagram Home (icon-only bottom bar + top-left '+')
    ig_home = [
        Element(text="Instagram", desc="Instagram", bounds=(350, 155, 725, 245)),
        Element(text="Your story", desc="Your story", bounds=(55, 595, 240, 645)),
    ]
    ig_anc = _synthesize_visual_anchors(ig_home, 1080, 2460)
    assert any(a.resource_id == "vision:anchor:ig_create" and a.says("Create") for a in ig_anc)
    assert any(a.resource_id == "vision:anchor:ig_home" and a.says("Home") for a in ig_anc)
    assert any(a.resource_id == "vision:anchor:ig_profile" and a.says("Profile") for a in ig_anc)

    # 2. Instagram filled caption Share screen -> CAPTION still matches
    ig_filled = [
        Element(text="New reel", desc="New reel", bounds=(220, 160, 480, 215)),
        Element(text="Tag people", desc="Tag people", bounds=(160, 860, 400, 920)),
        Element(text="Save draft", desc="Save draft", bounds=(150, 2180, 380, 2245)),
        Element(text="Share", desc="Share", bounds=(735, 2189, 865, 2245)),
    ]
    ig_filled_anc = _synthesize_visual_anchors(ig_filled, 1080, 2460)
    assert instagram.CAPTION.matches(ig_filled + ig_filled_anc)

    # 3. YouTube 4-tab icon-only bottom nav (Home | Shorts | Create@0.625W | You@0.875W)
    yt_home = [
        Element(text="Premium", desc="Premium", bounds=(138, 148, 357, 219)),
        Element(text="Home", desc="Home", bounds=(71, 298, 219, 352)),
        Element(text="Shorts", desc="Shorts", bounds=(40, 438, 271, 526)),
    ]
    yt_anc = _synthesize_visual_anchors(yt_home, 1080, 2460)
    yt_create = next(a for a in yt_anc if a.says("Create"))
    yt_you = next(a for a in yt_anc if a.says("You"))
    assert 620 <= yt_create.center[0] <= 730 and yt_create.bounds[1] > 2100
    assert 890 <= yt_you.center[0] <= 1000 and yt_you.bounds[1] > 2100

    # 4. Google Play additional files sheet -> top-right X dismiss anchor
    play_sheet = [
        Element(text="Google Play", desc="Google Play", bounds=(160, 1285, 404, 1353)),
        Element(text="Download from Play", desc="Download from Play", bounds=(573, 2216, 989, 2271)),
    ]
    play_anc = _synthesize_visual_anchors(play_sheet, 1080, 2460)
    dismiss = tiktok._dismiss_control(play_sheet + play_anc)
    assert dismiss is not None and dismiss.desc == "Dismiss update dialog"
    assert dismiss.center[0] > 920 and 1260 <= dismiss.center[1] <= 1380

    # 5. Gallery tile synthesis around duration badge + disabled Next detection
    gal_els = [
        Element(text="Create from gallery", desc="Create from gallery", bounds=(27, 536, 453, 598)),
        Element(text="0:12", desc="0:12", bounds=(238, 1193, 338, 1240)),
        Element(text="Select multiple", desc="Select multiple", bounds=(115, 2202, 407, 2256)),
        Element(text="Next", desc="Next", bounds=(887, 2204, 995, 2255), enabled=True, clickable=True),
    ]
    gal_anc = _synthesize_visual_anchors(gal_els, 1080, 2460)
    tile = next(a for a in gal_anc if a.resource_id == "vision:anchor:gallery_tile")
    assert tile.area >= int(1080 * 2460 * 0.02)
    assert tile.bounds[0] <= 238 and tile.bounds[2] >= 338 and tile.bounds[3] >= 1240

    dark_frame = np.zeros((2460, 1080, 3), dtype=np.uint8)
    dark_frame[2180:2280, 860:1020] = (84, 84, 84)  # disabled YouTube grey Next pill
    _annotate_disabled_buttons(dark_frame, gal_els)
    assert gal_els[-1].enabled is False

    bright_next = Element(text="Next", desc="Next", bounds=(887, 2204, 995, 2255), enabled=True, clickable=True)
    dark_frame[2180:2280, 860:1020] = (240, 240, 240)  # enabled YouTube white Next pill
    _annotate_disabled_buttons(dark_frame, [*gal_els[:-1], bright_next])
    assert bright_next.enabled is True


def test_vision_screen_refuses_blind_typing_when_keyboard_closed_and_verifies_focused_text() -> None:
    import pytest

    frame = _make_ui_frame(1080, 2460)
    drv = _FakeDriver()

    class _ImePhone(FakePhone):
        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.ime_shown = False

        def shell(self, command: str, timeout: int = 60) -> str:
            if "mInputShown" in command:
                return f"mInputShown={'true' if self.ime_shown else 'false'}"
            return super().shell(command, timeout=timeout)

    phone = _ImePhone()
    ocr_texts = ["Write a caption"]

    def fake_ocr(_img):
        return ([[[[50, 400], [600, 400], [600, 460], [50, 460]], t, 0.98] for t in ocr_texts], None)

    screen = VisionScreen(
        phone=phone,
        guard=fake_guard(),
        input_driver=drv,
        human=Humanizer(seed=3),
        ocr_engine=fake_ocr,
        ocr_scale=1.0,
        capture_fn=lambda: (frame, 50.0, "raw_gzip"),
    )

    # Closed IME: clear_field is a safe no-op (zero blind backspace taps) and set_text refuses.
    screen.clear_field()
    assert drv.taps == []
    with pytest.raises(RuntimeError, match="soft keyboard is not open"):
        screen.set_text("Vision test")
    assert drv.taps == []

    # Open IME: typing works, and focused_text verifies against OCR instead of blindly echoing.
    phone.ime_shown = True
    screen.type_text("hello", min_ms=1, max_ms=2)
    assert len(drv.taps) == 5
    assert screen.focused_text() is None  # OCR still only sees "Write a caption"
    ocr_texts[:] = ["hello"]
    assert screen.focused_text() == "hello"


def test_screen_for_switches_to_vision_without_u2(monkeypatch) -> None:
    monkeypatch.setenv("ROBOTAPP_SCREEN_BACKEND", "vision")
    called: list[str] = []

    def fake_connect(serial, **kwargs):
        called.append(serial)
        return SimpleNamespace(serial=serial, backend="vision")

    monkeypatch.setattr(VisionScreen, "connect", classmethod(lambda cls, serial, **kw: fake_connect(serial, **kw)))
    fake_phone = SimpleNamespace(serial="192.168.1.52:38763", guard=fake_guard(), close_system_dialogs=lambda: [])
    scr = cli.screen_for(fake_phone, Settings())
    assert scr.backend == "vision"
    assert called == ["192.168.1.52:38763"]


def test_clean_automation_traces_kills_u2_and_uninstalls_packages() -> None:
    class _DirtyPhone(FakePhone):
        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.u2_alive = True
            self.accessibility = "1"
            self.installed = {
                "com.zhiliaoapp.musically",
                "com.github.uiautomator",
                "com.github.uiautomator.test",
                "com.android.adbkeyboard",
            }

        def packages(self, user: int) -> list[str]:
            return sorted(self.installed)

        def shell(self, command: str, timeout: int = 60) -> str:
            self.commands.append(command)
            if "pkill -9 -f atx-agent" in command:
                self.u2_alive = False
                self.accessibility = "0"
                return ""
            if command.startswith("pm uninstall"):
                for pkg in list(self.installed):
                    if pkg in command:
                        self.installed.discard(pkg)
                        return "Success"
                return "Failure"
            if "ss -tlnp" in command:
                return "LISTEN 0 128 127.0.0.1:9008\nLISTEN 0 128 127.0.0.1:7912\n" if self.u2_alive else ""
            if "ps -A" in command:
                return "1234 /data/local/tmp/atx-agent server\n" if self.u2_alive else "100 init\n"
            if "accessibility_enabled" in command and command.startswith("settings get"):
                return self.accessibility
            return super().shell(command, timeout=timeout)

    phone = _DirtyPhone()
    before = doctor.inspect_automation_traces(phone, user_id=10)
    assert before["clean_runtime"] is False
    assert before["listening_ports"] == [7912, 9008]
    assert before["accessibility_enabled"] == "1"
    assert len(before["installed_packages"]) == 3

    after = doctor.clean_automation_traces(phone, user_id=10, uninstall_packages=True)
    assert after["ok"] is True
    assert after["listening_ports"] == []
    assert after["processes"] == []
    assert after["accessibility_enabled"] == "0"
    assert after["installed_packages"] == []
    assert set(after["uninstalled_packages"]) == {
        "com.github.uiautomator",
        "com.github.uiautomator.test",
        "com.android.adbkeyboard",
    }

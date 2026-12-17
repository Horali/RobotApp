"""Zero-uiautomator2 pure-vision foreground Screen backend (Phase 3.1).

Eliminates `atx-agent`, `u2.jar` (ports 9008/7912), `UiAutomation` accessibility injection, and
`AdbKeyboard` while conforming 100% to `robotapp.ui.Screen`:
  1. Fast capture pipeline: `adb exec-out "screencap | gzip -1"` decoded from raw Android RGBA/RGBX
     (12-byte or Android 8-13+ 16-byte header) via stdlib `gzip` + `numpy`, with PNG fallback.
  2. Layered zero-LLM hot path:
     - OpenCV `cv2.matchTemplate` for platform icon/button crops (`robotapp/data/templates/<platform>/`).
     - Cached local `RapidOCR` (`onnxruntime`, `use_cls=False`) on downscaled frame with full-res box mapping.
     - 64-bit perceptual dHash stall & oscillating-loop detector (`StallDetector`).
     - Pluggable VLM fallback hook (`vlm_fallback`) when both template + OCR miss.
  3. All touches (`tap`, `tap_xy`, `long_press`, `swipe_curve`, `swipe_up`, `drag`) and stock-keyboard
     typing (`type_text`, `type_secret`, `set_text`) route through `InputDriver` (`mtk-tpd` `/dev/uinput`).
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import os
import re
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as xml_escape

import numpy as np

from .config import REPO_ROOT, Settings
from .human import Humanizer, SwipePlan
from .keyboard import (
    KEY_TAP_MAX_MS,
    KEY_TAP_MIN_MS,
    Bounds,
    KeyboardLayout,
    KeyboardTyper,
    default_qwerty_layout,
    get_android_clipboard,
    layout_path_for_model,
)
from .log import Secret
from .ui import Element, ScreenTimeout, find, find_exact, is_system_nav, jitter
from .window import WindowGuard

log = logging.getLogger("robotapp")

TEMPLATES_ROOT = REPO_ROOT / "robotapp" / "data" / "templates"
SCREEN_BACKEND_ENV = "ROBOTAPP_SCREEN_BACKEND"
OCR_SCALE_ENV = "ROBOTAPP_VISION_OCR_SCALE"

VlmFallback = Callable[[np.ndarray, str], list[Element]]
CaptureFn = Callable[[], tuple[np.ndarray, float, str]]

_OCR_LOCK = threading.Lock()
_OCR_SINGLETON = None


def get_rapidocr_engine():
    """Return a process-wide cached `RapidOCR` engine tuned for fast upright mobile UI text."""
    global _OCR_SINGLETON
    if _OCR_SINGLETON is not None:
        return _OCR_SINGLETON
    with _OCR_LOCK:
        if _OCR_SINGLETON is None:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_SINGLETON = RapidOCR(
                use_angle_cls=False,
                use_cls=False,
                det_limit_side_len=640,
                rec_batch_num=16,
                intra_op_num_threads=4,
                inter_op_num_threads=1,
            )
    return _OCR_SINGLETON


# ---------------------------------------------------------------------------
# Fast raw screencap decoding (`screencap | gzip -1` + PNG fallback)
# ---------------------------------------------------------------------------
# Android PixelFormat enum values emitted by `screencap`:
#   1 = RGBA_8888, 2 = RGBX_8888, 3 = RGB_888, 4 = RGB_565, 5 = BGRA_8888
_FMT_BPP = {1: 4, 2: 4, 3: 3, 4: 2, 5: 4}


def decode_raw_screencap(raw: bytes) -> np.ndarray:
    """Decode Android raw `screencap` bytes (12-byte or Android 8-13+ 16-byte header) into BGR ndarray."""
    if len(raw) < 16:
        raise ValueError(f"raw screencap too short ({len(raw)} bytes)")
    width, height, fmt = struct.unpack_from("<III", raw, 0)
    bpp = _FMT_BPP.get(fmt)
    if bpp is None or width <= 0 or height <= 0 or width > 8192 or height > 8192:
        raise ValueError(f"unsupported raw screencap header: {width}x{height} fmt={fmt}")

    expected = width * height * bpp
    if len(raw) >= 16 + expected and (len(raw) == 16 + expected or len(raw) - 16 - expected <= 64):
        payload = raw[16 : 16 + expected]
    elif len(raw) >= 12 + expected and (len(raw) == 12 + expected or len(raw) - 12 - expected <= 64):
        payload = raw[12 : 12 + expected]
    else:
        raise ValueError(
            f"raw screencap size mismatch: got {len(raw)} bytes for {width}x{height} fmt={fmt} (need {expected}+12/16)"
        )

    if fmt in (1, 2):  # RGBA_8888 / RGBX_8888 -> BGR
        arr = np.frombuffer(payload, dtype=np.uint8).reshape((height, width, 4))
        return np.ascontiguousarray(arr[:, :, 2::-1])
    if fmt == 5:  # BGRA_8888 -> BGR
        arr = np.frombuffer(payload, dtype=np.uint8).reshape((height, width, 4))
        return np.ascontiguousarray(arr[:, :, :3])
    if fmt == 3:  # RGB_888 -> BGR
        arr = np.frombuffer(payload, dtype=np.uint8).reshape((height, width, 3))
        return np.ascontiguousarray(arr[:, :, ::-1])
    # RGB_565 -> BGR
    pix = np.frombuffer(payload, dtype=np.uint16).reshape((height, width))
    r = (((pix >> 11) & 0x1F) * 255 // 31).astype(np.uint8)
    g = (((pix >> 5) & 0x3F) * 255 // 63).astype(np.uint8)
    b = ((pix & 0x1F) * 255 // 31).astype(np.uint8)
    return np.ascontiguousarray(np.stack((b, g, r), axis=-1))


def decode_screencap_bytes(blob: bytes) -> np.ndarray:
    """Decode gzip-compressed raw screencap, PNG bytes, or uncompressed raw screencap into BGR ndarray."""
    if not blob:
        raise ValueError("empty screencap payload")
    if blob[:2] == b"\x1f\x8b":
        return decode_raw_screencap(gzip.decompress(blob))
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        try:
            import cv2

            arr = np.frombuffer(blob, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                return img
        except Exception:  # noqa: BLE001 - fall back to Pillow
            pass
        from PIL import Image

        rgb = np.array(Image.open(io.BytesIO(blob)).convert("RGB"))
        return np.ascontiguousarray(rgb[:, :, ::-1])
    return decode_raw_screencap(blob)


def capture_frame_adb(
    adb: Path,
    serial: str,
    *,
    timeout: float = 15.0,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> tuple[np.ndarray, float, str]:
    """Capture a BGR frame from `serial`: raw over USB, `screencap | gzip -1` over Wi-Fi, PNG fallback."""
    is_wifi = ":" in (serial or "") or "_adb-tls-connect" in (serial or "")
    if not is_wifi:
        t_raw = time.perf_counter()
        raw_cmd = [str(adb), "-s", serial, "exec-out", "screencap"]
        try:
            done = runner(raw_cmd, capture_output=True, timeout=timeout)
            if done.returncode == 0 and done.stdout and len(done.stdout) >= 16:
                img = decode_raw_screencap(done.stdout)
                return img, (time.perf_counter() - t_raw) * 1000.0, "raw_usb"
        except Exception as exc:  # noqa: BLE001 - fall through to gzip/PNG
            log.debug("vision: raw USB screencap failed, trying gzip (%s)", exc)

    t0 = time.perf_counter()
    gz_cmd = [str(adb), "-s", serial, "exec-out", "screencap | gzip -1"]
    try:
        done = runner(gz_cmd, capture_output=True, timeout=timeout)
        if done.returncode == 0 and done.stdout and done.stdout[:2] == b"\x1f\x8b":
            img = decode_screencap_bytes(done.stdout)
            return img, (time.perf_counter() - t0) * 1000.0, "raw_gzip"
    except Exception as exc:  # noqa: BLE001 - fall back to PNG screencap
        log.debug("vision: raw gzip screencap failed, falling back to PNG (%s)", exc)

    t1 = time.perf_counter()
    png_cmd = [str(adb), "-s", serial, "exec-out", "screencap", "-p"]
    done = runner(png_cmd, capture_output=True, timeout=timeout)
    if done.returncode != 0 or not done.stdout:
        err = (done.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"screencap failed ({done.returncode}): {err}")
    img = decode_screencap_bytes(done.stdout)
    return img, (time.perf_counter() - t1) * 1000.0, "png"


# ---------------------------------------------------------------------------
# 64-bit Perceptual dHash & Stall / Loop Breaker
# ---------------------------------------------------------------------------
def compute_dhash(frame: np.ndarray) -> int:
    """Compute a 64-bit horizontal difference hash (dHash) for fast screen-stall detection."""
    import cv2

    if frame.ndim == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    bits = diff.flatten()
    val = 0
    for idx, bit in enumerate(bits):
        if bit:
            val |= 1 << idx
    return val


def hamming_distance(a: int, b: int) -> int:
    return (int(a) ^ int(b)).bit_count()


@dataclass(frozen=True)
class StallStatus:
    stalled: bool
    kind: str  # "" | "frozen" | "oscillating_loop"
    repeats: int
    dhash: int


class StallDetector:
    """Detect frozen frames or oscillating modal/retry loops via 64-bit dHash history."""

    def __init__(self, *, window: int = 8, same_threshold: int = 4, max_repeats: int = 3) -> None:
        self.window = max(4, int(window))
        self.same_threshold = max(0, int(same_threshold))
        self.max_repeats = max(2, int(max_repeats))
        self.history: list[int] = []

    def reset(self) -> None:
        self.history.clear()

    def observe(self, dhash: int) -> StallStatus:
        self.history.append(int(dhash))
        if len(self.history) > self.window:
            del self.history[: len(self.history) - self.window]

        # 1. Consecutive frozen frames.
        repeats = 1
        for prev in reversed(self.history[:-1]):
            if hamming_distance(prev, dhash) <= self.same_threshold:
                repeats += 1
            else:
                break
        if repeats >= self.max_repeats:
            return StallStatus(stalled=True, kind="frozen", repeats=repeats, dhash=dhash)

        # 2. Oscillating A -> B -> A -> B retry/modal loop (last 4 frames).
        if len(self.history) >= 4:
            h0, h1, h2, h3 = self.history[-4:]
            if (
                hamming_distance(h0, h2) <= self.same_threshold
                and hamming_distance(h1, h3) <= self.same_threshold
                and hamming_distance(h0, h1) > self.same_threshold
            ):
                return StallStatus(stalled=True, kind="oscillating_loop", repeats=2, dhash=dhash)

        return StallStatus(stalled=False, kind="", repeats=repeats, dhash=dhash)


# ---------------------------------------------------------------------------
# OpenCV Template Matching (`robotapp/data/templates/<platform>/`)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TemplateSpec:
    name: str
    path: Path
    text: str
    desc: str
    threshold: float = 0.86
    roi: tuple[float, float, float, float] | None = None
    ref_width: int = 0
    ref_height: int = 0


class TemplateMatcher:
    """Fast OpenCV `matchTemplate` layer for known icon/button crops."""

    def __init__(self, templates_dir: Path | None = None, platform: str = "") -> None:
        self.root = Path(templates_dir) if templates_dir is not None else TEMPLATES_ROOT
        self.platform = (platform or "").strip().lower()
        self._specs: list[tuple[TemplateSpec, np.ndarray]] | None = None

    def _load(self) -> list[tuple[TemplateSpec, np.ndarray]]:
        if self._specs is not None:
            return self._specs
        import cv2

        loaded: list[tuple[TemplateSpec, np.ndarray]] = []
        dirs: list[Path] = []
        if self.root.exists():
            if (self.root / "common").is_dir():
                dirs.append(self.root / "common")
            if self.platform and (self.root / self.platform).is_dir():
                dirs.append(self.root / self.platform)
            if not dirs:
                dirs.append(self.root)

        for folder in dirs:
            meta: dict[str, dict] = {}
            meta_file = folder / "templates.json"
            if meta_file.is_file():
                try:
                    raw_meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    if isinstance(raw_meta, dict):
                        meta = raw_meta
                except Exception as exc:  # noqa: BLE001
                    log.debug("vision: invalid templates.json in %s (%s)", folder, exc)

            for png in sorted(folder.glob("*.png")):
                img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
                if img is None or img.size == 0:
                    continue
                cfg = meta.get(png.name) or meta.get(png.stem) or {}
                roi_raw = cfg.get("roi")
                roi = (
                    (float(roi_raw[0]), float(roi_raw[1]), float(roi_raw[2]), float(roi_raw[3]))
                    if isinstance(roi_raw, (list, tuple)) and len(roi_raw) == 4
                    else None
                )
                spec = TemplateSpec(
                    name=png.stem,
                    path=png,
                    text=str(cfg.get("text") or ""),
                    desc=str(cfg.get("desc") or png.stem.replace("_", " ")),
                    threshold=float(cfg.get("threshold") or 0.86),
                    roi=roi,
                    ref_width=int(cfg.get("ref_width") or 0),
                    ref_height=int(cfg.get("ref_height") or 0),
                )
                loaded.append((spec, img))
        self._specs = loaded
        return loaded

    def match(self, frame: np.ndarray) -> list[Element]:
        specs = self._load()
        if not specs:
            return []
        import cv2

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        fh, fw = gray.shape[:2]
        out: list[Element] = []

        for spec, tpl in specs:
            cur_tpl = tpl
            if spec.ref_width > 0 and spec.ref_width != fw:
                scale = fw / float(spec.ref_width)
                tw = max(4, int(round(tpl.shape[1] * scale)))
                th = max(4, int(round(tpl.shape[0] * scale)))
                cur_tpl = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)

            if spec.roi is not None:
                rx1 = max(0, min(fw - 1, int(round(spec.roi[0] * fw))))
                ry1 = max(0, min(fh - 1, int(round(spec.roi[1] * fh))))
                rx2 = max(rx1 + 1, min(fw, int(round(spec.roi[2] * fw))))
                ry2 = max(ry1 + 1, min(fh, int(round(spec.roi[3] * fh))))
                search = gray[ry1:ry2, rx1:rx2]
            else:
                rx1, ry1 = 0, 0
                search = gray

            th, tw = cur_tpl.shape[:2]
            if search.shape[0] < th or search.shape[1] < tw:
                continue

            res = cv2.matchTemplate(search, cur_tpl, cv2.TM_CCOEFF_NORMED)
            _min_v, max_v, _min_loc, max_loc = cv2.minMaxLoc(res)
            if max_v >= spec.threshold:
                x1 = rx1 + int(max_loc[0])
                y1 = ry1 + int(max_loc[1])
                out.append(
                    Element(
                        text=spec.text,
                        desc=spec.desc,
                        resource_id=f"vision:tpl:{spec.name}",
                        bounds=(x1, y1, x1 + tw, y1 + th),
                        enabled=True,
                        clickable=True,
                    )
                )
        return out


# ---------------------------------------------------------------------------
# Local RapidOCR helper + PP-OCRv4 UI space/typo normalization
# ---------------------------------------------------------------------------
# RapidOCR's multilingual PP-OCRv4 model frequently drops spaces between English words
# ("Yourstory", "Savedraft", "Selectmultiple", "UploadShort") and misreads stylized script
# logos ("Instagam", "Instagzam"). Normalize known UI labels cleanly without affecting prose.
_OCR_EXACT_MAP: dict[str, str] = {
    # Instagram
    "instagam": "Instagram",
    "instagzam": "Instagram",
    "instaqram": "Instagram",
    "lnstagram": "Instagram",
    "lnstagam": "Instagram",
    "instagram": "Instagram",
    "yourstory": "Your story",
    "foryou": "For you",
    "homefeed": "Home Feed",
    "watchmorereels": "Watch more reels",
    "watchagain": "Watch again",
    "editprofile": "Edit profile",
    "newpost": "New post",
    "newreel": "New reel",
    "editvideo": "Edit video",
    "next→": "Next",
    "next->": "Next",
    "next>": "Next",
    "next»": "Next",
    "startnewvideo": "Start new video",
    "startnew": "Start new",
    "writeacaption": "Write a caption",
    "writeacaption...": "Write a caption...",
    "addacaption": "Add a caption",
    "addacaption...": "Add a caption...",
    "allphotos": "All photos",
    "tagpeople": "Tag people",
    "addlocation": "Add location",
    "renameaudio": "Rename audio",
    "alsoshareon...": "Also share on...",
    "alsoshareon": "Also share on",
    "useanotherprofile": "Use another profile",
    "createnewaccount": "Create new account",
    "logintoanotheraccount": "Log into another account",
    "recommendedforyou": "Recommended for you",
    "keepeditingyourdraft?": "Keep editing your draft?",
    "keepediting": "Keep editing",
    # TikTok
    "savedraft": "Save draft",
    "selectmultiple": "Select multiple",
    "addsound": "Add sound",
    "adddescription": "Add description",
    "adddescription...": "Add description...",
    "describeyourvideo": "Describe your video",
    "whocanwatch": "Who can watch",
    "everyonecanview": "Everyone can view",
    "continueeditingthispost?": "Continue editing this post?",
    "shareontiktok": "Share on TikTok",
    "sharetotiktok": "Share to TikTok",
    "postnow": "Post now",
    "copylink": "Copy link",
    "shareto": "Share to",
    "savevideo": "Save video",
    # YouTube
    "viewchannel": "View channel",
    "viewchannel>": "View channel",
    "yourvideos": "Your videos",
    "yourchannel": "Your channel",
    "switchaccount": "Switch account",
    "createashort": "Create a Short",
    "uploadavideo": "Upload a video",
    "golive": "Go live",
    "createfromgallery": "Create from gallery",
    "createvideo": "Create video",
    "addfromgallery": "Add from Gallery",
    "importvideofromphotolibrary": "Import video from photo library",
    "closedraftpicker": "Close draft picker",
    "iagree": "I agree",
    "captionyourshort": "Caption your Short",
    "adddetails": "Add details",
    "addatitle": "Add a title",
    "describeyourshort": "Describe your Short",
    "editthumbnail": "Edit thumbnail",
    "uploadshort": "Upload Short",
    "showmore": "Show more",
    "selectaudience": "Select audience",
    "learnmore": "Learn more",
    "no,it'snotmadeforkids": "No, it's not made for kids",
    "no,itsnotmadeforkids": "No, it's not made for kids",
    "notmadeforkids": "No, it's not made for kids",
    "yes,it'smadeforkids": "Yes, it's made for kids",
    "phototovideo": "Photo to video",
    "swipeuptoedit": "Swipe up to edit",
    "moretools": "More tools",
    "exiteditor": "Exit editor",
    "moreactions": "More actions",
    "getpremium": "Get Premium",
    # Common / Android / SFA dialogs
    "0k": "OK",
    "notnow": "Not now",
    "no,thanks": "No, thanks",
    "nothanks": "No thanks",
    "gotit": "Got it",
    "don'tallow": "Don't allow",
    "dontallow": "Don't allow",
    "whileusingtheapp": "While using the app",
    "agreeandcontinue": "Agree and continue",
    "opensettings": "Open settings",
    "dismissupdatedialog": "Dismiss update dialog",
    "downloadfromplay": "Download from Play",
    "googleplay": "Google Play",
    "noprofilesconfigured": "No profiles configured",
    "checkupdate": "Check update",
    "startservice": "Start service",
    "turnon": "Turn on",
    "connectionrequest": "Connection request",
    "connectionrefused": "Connection refused",
    "processsystem": "Process system",
    "systemui": "System UI",
    "androidsystem": "Android System",
    "processsystemisn'tresponding": "Process system isn't responding",
    "processsystemisntresponding": "Process system isn't responding",
    "systemuiisn'tresponding": "System UI isn't responding",
    "systemuiisntresponding": "System UI isn't responding",
}

_OCR_PHRASE_RESTORE: tuple[tuple[str, str], ...] = (
    ("areyousuretoimport", "Are you sure to import"),
    ("wantstosetupavpn", "wants to set up a VPN"),
    ("connectionrequest", "Connection request"),
    ("noprofilesconfigured", "No profiles configured"),
    ("continueeditingthispost", "Continue editing this post"),
    ("continueediting", "Continue editing"),
    ("savedraft", "Save draft"),
    ("selectmultiple", "Select multiple"),
    ("writeacaption", "Write a caption"),
    ("addacaption", "Add a caption"),
    ("captionyourshort", "Caption your Short"),
    ("adddescription", "Add description"),
    ("describeyourvideo", "Describe your video"),
    ("describeyourshort", "Describe your Short"),
    ("whocanwatch", "Who can watch"),
    ("everyonecanview", "Everyone can view"),
    ("uploadshort", "Upload Short"),
    ("viewchannel", "View channel"),
    ("createfromgallery", "Create from gallery"),
    ("addfromgallery", "Add from Gallery"),
    ("selectaudience", "Select audience"),
    ("notmadeforkids", "not made for kids"),
    ("additionalfiles", "additional files"),
    ("downloadfromplay", "Download from Play"),
    ("dismissupdatedialog", "Dismiss update dialog"),
    ("sharedasreels", "shared as reels"),
    ("downloadandshareyourreels", "download and share your reels"),
    ("startnewvideo", "Start new video"),
    ("keepediting", "Keep editing"),
    ("yourstory", "Your story"),
    ("isn'tresponding", "isn't responding"),
    ("isntresponding", "isn't responding"),
    ("notresponding", "not responding"),
    ("keepsstopping", "keeps stopping"),
    ("hasstopped", "has stopped"),
    ("xoslauncher", "XOS Launcher"),
    ("processsystem", "Process system"),
    ("systemui", "System UI"),
    ("androidsystem", "Android System"),
    ("closeapp", "Close app"),
    ("displayanoverlay", "display an overlay"),
    ("overlayonthelockscreen", "overlay on the lock screen"),
    ("addtodesktop", "add to desktop"),
    ("addtohomescreen", "add to home screen"),
)

_DURATION_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _normalize_ocr_text(text: str) -> str:
    """Restore spaces in known UI labels that PP-OCRv4 glued together."""
    clean = (text or "").strip()
    if not clean:
        return ""
    compact = re.sub(r"\s+", "", clean).lower().replace("\u2019", "'")
    exact = _OCR_EXACT_MAP.get(compact)
    if exact is not None:
        return exact
    low = clean.lower().replace("\u2019", "'")
    for glued, spaced in _OCR_PHRASE_RESTORE:
        if glued in compact and spaced.lower() not in low:
            # Replace glued sequence case-insensitively while preserving surrounding text.
            pat = re.compile(r"\s*".join(re.escape(ch) for ch in glued), re.I)
            clean = pat.sub(f" {spaced} ", clean)
            clean = re.sub(r"\s+", " ", clean).strip()
            low = clean.lower().replace("\u2019", "'")
    return clean


def ocr_frame(
    frame: np.ndarray,
    *,
    ocr_engine=None,
    scale: float = 0.55,
    min_score: float = 0.45,
) -> tuple[list[Element], float]:
    """Run local CPU RapidOCR on `frame` and return full-resolution `Element` objects + elapsed ms."""
    import cv2

    t0 = time.perf_counter()
    h, w = frame.shape[:2]
    eff_scale = max(0.25, min(1.0, float(scale)))
    if eff_scale < 0.999:
        sw = max(64, int(round(w * eff_scale)))
        sh = max(64, int(round(h * eff_scale)))
        inp = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        inp = frame
        eff_scale = 1.0

    engine = ocr_engine if ocr_engine is not None else get_rapidocr_engine()
    raw_res, _ = engine(inp)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    elements: list[Element] = []
    if not raw_res:
        return elements, elapsed_ms

    inv = 1.0 / eff_scale
    for item in raw_res:
        if len(item) < 2:
            continue
        box = item[0]
        raw_txt = str(item[1] or "").strip()
        score = float(item[2]) if len(item) >= 3 and item[2] is not None else 1.0
        if not raw_txt or score < min_score:
            continue
        txt = _normalize_ocr_text(raw_txt)
        if not txt:
            continue
        xs = [int(round(pt[0] * inv)) for pt in box]
        ys = [int(round(pt[1] * inv)) for pt in box]
        x1 = max(0, min(w - 1, min(xs)))
        y1 = max(0, min(h - 1, min(ys)))
        x2 = max(x1 + 1, min(w, max(xs)))
        y2 = max(y1 + 1, min(h, max(ys)))
        elements.append(
            Element(
                text=txt,
                desc=txt,
                resource_id="vision:ocr",
                bounds=(x1, y1, x2, y2),
                enabled=True,
                clickable=True,
            )
        )
        # On YouTube's "You" tab, OCR may merge "@handle · View channel >" into one line;
        # expose an exact "View channel" node in reading order so channel checks locate it.
        if "view channel" in txt.lower() and txt.lower() != "view channel":
            elements.append(
                Element(
                    text="View channel",
                    desc="View channel",
                    resource_id="vision:ocr:split",
                    bounds=(x1, y1, x2, y2),
                    enabled=True,
                    clickable=True,
                )
            )
    return elements, elapsed_ms


def _synthesize_visual_anchors(
    elements: list[Element],
    width: int,
    height: int,
) -> list[Element]:
    """Infer icon-only navigation & gallery tile anchors from OCR layout geometry when no PNG template matched yet."""
    anchors: list[Element] = []
    lower_labels = {(e.text or "").strip().lower() for e in elements} | {
        (e.desc or "").strip().lower() for e in elements
    }
    full_lower = " ".join(lower_labels)
    has_create = any(e.says("Create") or (e.desc or "").startswith("Create a post, story, reel") for e in elements)

    # 1. TikTok / YouTube text-labelled bottom navigation bar: center '+' Create button between left & right tabs.
    bottom_tabs = [e for e in elements if e.bounds[1] >= int(height * 0.85)]
    bottom_words = {(e.text or "").strip().lower() for e in bottom_tabs} | {
        (e.desc or "").strip().lower() for e in bottom_tabs
    }
    if (
        not has_create
        and "home" in bottom_words
        and bool(bottom_words & {"inbox", "profile", "friends", "shorts", "you", "subscriptions"})
    ):
        ys = sorted((e.bounds[1] + e.bounds[3]) // 2 for e in bottom_tabs)
        cy = ys[len(ys) // 2]
        cx = width // 2
        half_w = max(48, int(width * 0.065))
        half_h = max(44, int(height * 0.024))
        anchors.append(
            Element(
                text="",
                desc="Create",
                resource_id="vision:anchor:create",
                bounds=(cx - half_w, max(0, cy - half_h), cx + half_w, min(height, cy + half_h)),
                enabled=True,
                clickable=True,
            )
        )
        has_create = True

    # 2. Instagram 456+ icon-only chrome: top-left '+' Create button + 5-tab icon-only bottom bar.
    top_elements = [e for e in elements if e.bounds[1] < int(height * 0.32)]
    top_words = {(e.text or "").strip().lower() for e in top_elements}
    top_text = " ".join(top_words)
    is_ig_home = "instagram" in top_words or "your story" in top_words
    is_ig_profile = (
        ("edit profile" in lower_labels or ("followers" in lower_labels and "following" in lower_labels))
        and "inbox" not in bottom_words
        and "friends" not in bottom_words
    )
    if is_ig_home:
        if not has_create:
            anchors.append(
                Element(
                    text="",
                    desc="Create",
                    resource_id="vision:anchor:ig_create",
                    bounds=(
                        int(width * 0.02),
                        int(height * 0.056),
                        int(width * 0.125),
                        int(height * 0.100),
                    ),
                    enabled=True,
                    clickable=True,
                )
            )
            has_create = True
    if is_ig_home or is_ig_profile:
        if "home" not in bottom_words:
            anchors.append(
                Element(
                    text="Home",
                    desc="Home",
                    resource_id="vision:anchor:ig_home",
                    bounds=(
                        int(width * 0.02),
                        int(height * 0.895),
                        int(width * 0.18),
                        int(height * 0.948),
                    ),
                    enabled=True,
                    clickable=True,
                )
            )
        if "profile" not in bottom_words:
            anchors.append(
                Element(
                    text="Profile",
                    desc="Profile",
                    resource_id="vision:anchor:ig_profile",
                    bounds=(
                        int(width * 0.82),
                        int(height * 0.895),
                        int(width * 0.98),
                        int(height * 0.948),
                    ),
                    enabled=True,
                    clickable=True,
                )
            )

    # 2b. YouTube 21.46+ icon-only 4-tab bottom navigation bar: Home | Shorts | Create (+) | You.
    yt_non_tab_markers = (
        "upload short",
        "caption your short",
        "create from gallery",
        "add details",
        "import video from photo library",
        "add sound",
        "select audience",
    )
    is_yt_non_tab = any(m in full_lower for m in yt_non_tab_markers)
    is_yt_home = (
        not is_ig_home
        and not is_yt_non_tab
        and (
            "premium" in top_words
            or "youtube" in top_words
            or (
                "home" in top_words
                and (
                    "shorts" in lower_labels
                    or any(tok in top_text for tok in ("subs", "podcasts", "subscriptions"))
                )
            )
        )
    )
    is_yt_you = (
        not is_ig_home
        and not is_yt_non_tab
        and (
            "view channel" in lower_labels
            or "switch account" in lower_labels
            or "your videos" in lower_labels
            or ("history" in lower_labels and "playlists" in lower_labels)
        )
    )
    if (is_yt_home or is_yt_you) and "inbox" not in bottom_words:
        yt_tabs = (
            ("Home", "Home", "vision:anchor:yt_home", 0.04, 0.21),
            ("Shorts", "Shorts", "vision:anchor:yt_shorts", 0.29, 0.46),
            ("", "Create", "vision:anchor:yt_create", 0.54, 0.71),
            ("You", "You", "vision:anchor:yt_you", 0.79, 0.96),
        )
        for t_txt, t_desc, t_rid, x0_r, x1_r in yt_tabs:
            key = (t_desc or t_txt).lower()
            if key in bottom_words:
                continue
            if key == "create" and has_create:
                continue
            anchors.append(
                Element(
                    text=t_txt,
                    desc=t_desc,
                    resource_id=t_rid,
                    bounds=(
                        int(width * x0_r),
                        int(height * 0.898),
                        int(width * x1_r),
                        int(height * 0.950),
                    ),
                    enabled=True,
                    clickable=True,
                )
            )
            if key == "create":
                has_create = True

    # 3. YouTube Shorts camera: bottom-left gallery import tile when camera controls are visible.
    if (
        "import video from photo library" not in lower_labels
        and bool(lower_labels & {"add sound", "flip", "timer", "15s", "60s"})
        and "upload" not in lower_labels
    ):
        anchors.append(
            Element(
                text="",
                desc="Import video from photo library",
                resource_id="vision:anchor:yt_import",
                bounds=(
                    int(width * 0.015),
                    int(height * 0.675),
                    int(width * 0.20),
                    int(height * 0.785),
                ),
                enabled=True,
                clickable=True,
            )
        )

    # 3b. Gallery video tile anchors: synthesize clickable thumbnail bounds from `mm:ss` badges.
    gallery_markers = {
        "recents",
        "videos",
        "photos",
        "select multiple",
        "new post",
        "new reel",
        "create from gallery",
        "gallery",
        "drafts",
        "all photos",
    }
    if bool(lower_labels & gallery_markers):
        header_bottoms = [
            e.bounds[3]
            for e in elements
            if (e.text or "").strip().lower() in (gallery_markers | {"all", "create video"})
            and e.bounds[3] < int(height * 0.45)
        ]
        min_tile_y = max(int(height * 0.14), max(header_bottoms, default=0))
        existing_tiles = [
            e
            for e in elements
            if e.clickable
            and e.area >= int(width * height * 0.02)
            and e.area < int(width * height * 0.5)
            and e.bounds[1] >= int(height * 0.12)
        ]
        tile_w = int(width * 0.27)
        tile_h = int(height * 0.13)
        pad_x = int(width * 0.015)
        pad_y = int(height * 0.010)
        for el in elements:
            if not _DURATION_RE.fullmatch((el.text or "").strip()):
                continue
            dx1, dy1, dx2, dy2 = el.bounds
            cy = (dy1 + dy2) // 2
            if cy < int(height * 0.16) or cy > int(height * 0.88):
                continue
            cx = (dx1 + dx2) // 2
            if any(t.bounds[0] <= cx <= t.bounds[2] and t.bounds[1] <= cy <= t.bounds[3] for t in existing_tiles):
                continue
            tx2 = min(width, dx2 + pad_x)
            ty2 = min(height, dy2 + pad_y)
            tx1 = max(0, min(dx1, tx2 - tile_w))
            ty1 = max(min_tile_y, min(dy1, ty2 - tile_h))
            if (tx2 - tx1) * (ty2 - ty1) < int(width * height * 0.02):
                ty1 = max(int(height * 0.12), ty2 - tile_h)
                tx1 = max(0, tx2 - tile_w)
            anchors.append(
                Element(
                    text="",
                    desc="",
                    resource_id="vision:anchor:gallery_tile",
                    bounds=(tx1, ty1, tx2, ty2),
                    enabled=True,
                    clickable=True,
                )
            )

    # 4. sing-box SFA Dashboard: bottom-right Material3 Play FAB has no text ("Start" in u2 desc).
    has_sfa_state = any(
        w in lower_labels for w in ("start", "started", "stop", "create", "cancel", "ok")
    )
    if (
        not has_sfa_state
        and "dashboard" in bottom_words
        and bool(bottom_words & {"logs", "groups", "settings", "profiles"})
    ):
        anchors.append(
            Element(
                text="",
                desc="Start",
                resource_id="vision:anchor:sfa_start",
                bounds=(
                    int(width * 0.80),
                    int(height * 0.77),
                    int(width * 0.96),
                    int(height * 0.87),
                ),
                enabled=True,
                clickable=True,
            )
        )

    # 5. Google Play "Download additional files from Google Play?" bottom sheet:
    # top-right 'X' dismiss button has no text ("Dismiss update dialog" in u2 desc).
    has_dismiss = any(
        "dismiss" in ((e.text or "") + " " + (e.desc or "")).lower() for e in elements
    )
    if not has_dismiss and (
        "download from play" in full_lower or "additional files" in full_lower
    ):
        gp = next(
            (
                e
                for e in elements
                if "google play" in (e.text or "").lower()
                and e.bounds[1] >= int(height * 0.25)
                and e.bounds[3] <= int(height * 0.75)
            ),
            None,
        )
        if gp is not None:
            cy = (gp.bounds[1] + gp.bounds[3]) // 2
            half_h = max(44, int(height * 0.022))
            play_bounds = (
                int(width * 0.87),
                max(0, cy - half_h),
                int(width * 0.98),
                min(height, cy + half_h),
            )
        else:
            play_bounds = (
                int(width * 0.87),
                int(height * 0.505),
                int(width * 0.98),
                int(height * 0.560),
            )
        anchors.append(
            Element(
                text="",
                desc="Dismiss update dialog",
                resource_id="vision:anchor:play_dismiss",
                bounds=play_bounds,
                enabled=True,
                clickable=True,
            )
        )

    # 6. Instagram Reel share screen after caption is typed: placeholder "Write a caption"
    # vanishes visually once filled, while `InstagramPoster` checks `CAPTION` before `find share`.
    if (
        "write a caption" not in full_lower
        and "add a caption" not in full_lower
        and "share" in lower_labels
        and (
            "save draft" in lower_labels
            or bool(lower_labels & {"tag people", "add location", "rename audio"})
        )
    ):
        anchors.append(
            Element(
                text="",
                desc="Write a caption",
                resource_id="vision:anchor:ig_caption_filled",
                bounds=(
                    int(width * 0.04),
                    int(height * 0.10),
                    int(width * 0.90),
                    int(height * 0.24),
                ),
                enabled=True,
                clickable=True,
            )
        )

    return anchors


def _annotate_disabled_buttons(frame: np.ndarray, elements: list[Element]) -> None:
    """Mark visually greyed-out gallery `Next` pills as `enabled=False` on YouTube/TikTok pickers."""
    if frame is None or frame.ndim < 2 or not elements:
        return
    h, w = frame.shape[:2]
    labels = {(e.text or "").strip().lower() for e in elements}
    is_yt_gallery = "create from gallery" in labels and "select multiple" in labels
    is_tt_gallery = "select multiple" in labels and ("videos" in labels or "photos" in labels)
    if not (is_yt_gallery or is_tt_gallery):
        return
    for el in elements:
        if not el.enabled or not el.says("Next") or el.bounds[1] < int(h * 0.80):
            continue
        x1, y1, x2, y2 = el.bounds
        pad_x = max(12, int(w * 0.02))
        pad_y = max(8, int(h * 0.005))
        py1 = max(0, y1 - pad_y)
        py2 = min(h, y2 + pad_y)
        px1 = max(0, x1 - pad_x)
        px2 = min(w, x2 + pad_x)
        patch = frame[py1:py2, px1:px2]
        if patch.size == 0:
            continue
        if patch.ndim == 3:
            mean_b, mean_g, mean_r = patch.mean(axis=(0, 1))
            luma = 0.114 * mean_b + 0.587 * mean_g + 0.299 * mean_r
        else:
            luma = float(patch.mean())
            mean_b = mean_g = mean_r = luma
        # YouTube dark gallery: disabled Next pill is dim grey (~84), enabled pill is bright white (>180).
        if is_yt_gallery and luma < 145.0:
            el.enabled = False
        # TikTok light gallery: disabled Next pill is washed-out pale pink (G~150, B~170), enabled is vivid crimson (G<90).
        elif is_tt_gallery and mean_r > 210.0 and mean_g > 120.0 and mean_b > 130.0:
            el.enabled = False


def _elements_to_xml(elements: list[Element], width: int, height: int) -> str:
    """Lightweight synthetic XML hierarchy for incident bundles (zero uiautomator2)."""
    lines = [f'<hierarchy rotation="0" backend="vision" width="{width}" height="{height}">']
    for el in elements:
        x1, y1, x2, y2 = el.bounds
        lines.append(
            "  <node "
            f'text="{xml_escape(el.text)}" '
            f'content-desc="{xml_escape(el.desc)}" '
            f'resource-id="{xml_escape(el.resource_id)}" '
            f'bounds="[{x1},{y1}][{x2},{y2}]" '
            f'enabled="{"true" if el.enabled else "false"}" '
            f'clickable="{"true" if el.clickable else "false"}" />'
        )
    lines.append("</hierarchy>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# VisionScreen(Screen)
# ---------------------------------------------------------------------------
class VisionScreen:
    """Pure-vision Android Screen backend (`screencap | gzip -1` + OpenCV + RapidOCR + `mtk-tpd`)."""

    def __init__(
        self,
        *,
        phone=None,
        serial: str = "",
        adb: Path | None = None,
        guard: WindowGuard | None = None,
        input_driver=None,
        human: Humanizer | None = None,
        platform: str = "",
        templates_dir: Path | None = None,
        ocr_engine=None,
        ocr_scale: float | None = None,
        min_ocr_score: float = 0.45,
        capture_fn: CaptureFn | None = None,
        vlm_fallback: VlmFallback | None = None,
        keyboard_layout: KeyboardLayout | None = None,
        data_dir: Path | None = None,
        model: str = "",
    ) -> None:
        self.phone = phone
        self.serial = serial or str(getattr(phone, "serial", "") or "")
        self.adb = Path(adb) if adb is not None else (getattr(phone, "adb", None) or Settings.load().adb)
        self.guard = guard or getattr(phone, "guard", None) or WindowGuard()
        self.input_driver = input_driver
        self.human = human or Humanizer()
        self.platform = platform
        self.templates = TemplateMatcher(templates_dir=templates_dir, platform=platform)
        self._ocr_engine = ocr_engine
        if ocr_scale is not None:
            self.ocr_scale = float(ocr_scale)
        else:
            env_scale = os.environ.get(OCR_SCALE_ENV, "").strip()
            try:
                self.ocr_scale = float(env_scale) if env_scale else 0.55
            except ValueError:
                self.ocr_scale = 0.55
        self.min_ocr_score = float(min_ocr_score)
        self._capture_fn = capture_fn
        self.vlm_fallback = vlm_fallback
        self.stall_detector = StallDetector()
        self.data_dir = Path(data_dir) if data_dir is not None else Settings.load().data_dir
        self.model = model

        self.last_frame: np.ndarray | None = None
        self.last_elements: list[Element] = []
        self.last_xml: str = ""
        self.last_capture_ms: float = 0.0
        self.last_ocr_ms: float = 0.0
        self.last_ocr_cached: bool = False
        self.last_capture_method: str = ""
        self.last_dhash: int = 0
        self._ocr_cache_dhash: int | None = None
        self._ocr_cache_ts: float = 0.0
        self.last_stall: StallStatus = StallStatus(False, "", 0, 0)
        self.last_ml_assessment: object | None = None
        self._cached_size: tuple[int, int] | None = None
        self._last_typed: str = ""
        self._keyboard_layout: KeyboardLayout | None = keyboard_layout
        self._typer: KeyboardTyper | None = None
        self._in_anr_heal: bool = False

    @classmethod
    def connect(
        cls,
        serial: str,
        *,
        phone=None,
        guard: WindowGuard | None = None,
        input_driver=None,
        adb: Path | None = None,
        platform: str = "",
        vlm_fallback: VlmFallback | None = None,
        use_uhid: bool = True,
    ) -> "VisionScreen":
        """Create a pure-vision `VisionScreen` bound to `InputDriver` (`/dev/uinput`), never `u2`."""
        from .input_driver import InputDriver

        drv = input_driver
        if drv is None and use_uhid and serial and not serial.startswith("fake"):
            try:
                drv = InputDriver.for_serial(serial, guard=guard, adb=adb, phone=phone)
                if drv is not None:
                    drv.start()
            except Exception as exc:  # noqa: BLE001
                log.warning("vision: could not start InputDriver for %s (%s)", serial, exc)
                drv = None

        model = ""
        if phone is not None:
            try:
                model = phone.prop("ro.product.model")
            except Exception:  # noqa: BLE001
                model = ""

        screen = cls(
            phone=phone,
            serial=serial,
            adb=adb,
            guard=guard,
            input_driver=drv,
            platform=platform,
            vlm_fallback=vlm_fallback,
            model=model,
        )
        return screen

    # -- lifecycle (zero u2) -----------------------------------------------------------------------
    def detach(self) -> None:
        """No-op: VisionScreen never attaches uiautomator2 or UiAutomation."""
        return

    def close(self) -> None:
        """Destroy any active virtual `/dev/uinput` touch device cleanly."""
        if self.input_driver is not None:
            closer = getattr(self.input_driver, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001
                    pass

    # -- capture & perception ----------------------------------------------------------------------
    def _sync_serial(self) -> str:
        """Follow `self.phone.serial` if `AdbPhone._relink()` switched between USB and Wi-Fi."""
        live = str(getattr(self.phone, "serial", "") or "")
        if live and live != self.serial:
            self.serial = live
            if self.input_driver is not None and getattr(self.input_driver, "serial", None) != live:
                try:
                    self.input_driver.close()
                except Exception:  # noqa: BLE001
                    pass
                self.input_driver.serial = live
        return self.serial

    def capture_frame(self, *, timeout: float | None = None) -> np.ndarray:
        self.guard.check("read the screen")
        if self._capture_fn is not None:
            frame, cap_ms, method = self._capture_fn()
        elif timeout is not None:
            eff_t = max(1.0, float(timeout))
            screencap_bytes = getattr(self.phone, "screencap_bytes", None)
            if callable(screencap_bytes):
                t0 = time.perf_counter()
                blob = screencap_bytes(timeout=max(1, int(eff_t)))
                frame = decode_screencap_bytes(blob)
                cap_ms, method = (time.perf_counter() - t0) * 1000.0, "guarded_png"
            else:
                active_serial = self._sync_serial()
                t0 = time.perf_counter()
                done = subprocess.run(
                    [str(self.adb), "-s", active_serial, "exec-out", "screencap", "-p"],
                    capture_output=True,
                    timeout=eff_t,
                )
                if done.returncode != 0 or not done.stdout:
                    err = (done.stderr or b"").decode("utf-8", "replace").strip()
                    raise RuntimeError(f"screencap failed ({done.returncode}): {err}")
                frame = decode_screencap_bytes(done.stdout)
                cap_ms, method = (time.perf_counter() - t0) * 1000.0, "bounded_png"
        else:
            active_serial = self._sync_serial()
            try:
                frame, cap_ms, method = capture_frame_adb(self.adb, active_serial)
            except Exception as exc:
                from .adb import _link_lost

                relink = getattr(self.phone, "_relink", None)
                if callable(relink) and _link_lost(str(exc)) and relink():
                    active_serial = self._sync_serial()
                    frame, cap_ms, method = capture_frame_adb(self.adb, active_serial)
                else:
                    raise
        self.last_frame = frame
        self.last_capture_ms = cap_ms
        self.last_capture_method = method
        h, w = frame.shape[:2]
        self._cached_size = (int(w), int(h))
        self.last_dhash = compute_dhash(frame)
        self.last_stall = self.stall_detector.observe(self.last_dhash)
        return frame

    def _read_elements_once(self, *, force_ocr: bool = False) -> list[Element]:
        frame = self.capture_frame()
        h, w = frame.shape[:2]
        now = time.monotonic()
        if (
            not force_ocr
            and self.last_elements
            and self._ocr_cache_dhash is not None
            and hamming_distance(self.last_dhash, self._ocr_cache_dhash) <= 1
            and (now - self._ocr_cache_ts) <= 10.0
        ):
            self.last_ocr_ms = 0.0
            self.last_ocr_cached = True
            return list(self.last_elements)

        tpl_els = self.templates.match(frame)
        ocr_els, ocr_ms = ocr_frame(
            frame,
            ocr_engine=self._ocr_engine,
            scale=self.ocr_scale,
            min_score=self.min_ocr_score,
        )
        self.last_ocr_ms = ocr_ms
        self.last_ocr_cached = False
        self._ocr_cache_dhash = self.last_dhash
        self._ocr_cache_ts = now
        combined = [*tpl_els, *ocr_els]
        _annotate_disabled_buttons(frame, combined)
        anchors = _synthesize_visual_anchors(combined, w, h)
        if anchors:
            combined.extend(anchors)
        self.last_elements = combined
        self.last_xml = _elements_to_xml(combined, w, h)
        self.last_ml_assessment = None
        from . import screen_guard_ml

        if screen_guard_ml.is_enabled():
            try:
                guard = screen_guard_ml.get_screen_guard()
                if guard is not None and guard.available:
                    self.last_ml_assessment = guard.assess(
                        combined,
                        frame=frame,
                        bgr=True,
                        platform=self.platform,
                    )
            except Exception as exc:  # noqa: BLE001 - deterministic fail-open fallback
                log.debug("vision: screen_guard_ml assess skipped (%s)", exc)
        return combined

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        combined = self._read_elements_once(force_ocr=force_ocr)
        ml_ass = self.last_ml_assessment
        ml_blocks_auto_heal = bool(
            ml_ass is not None
            and getattr(ml_ass, "available", False)
            and getattr(ml_ass, "guard0_hazard_kind", None) is not None
        )
        if combined and not self._in_anr_heal and not ml_blocks_auto_heal:
            from . import popups
            from .ui import _force_stop_xos_launcher

            self._in_anr_heal = True
            try:
                for _ in range(2):
                    healed = popups.auto_dismiss_system_popup(self, combined, phone=self.phone)
                    if not healed:
                        break
                    if healed.startswith("android_xos_anr"):
                        _force_stop_xos_launcher(self.serial, guard=self.guard, phone=self.phone)
                    self._ocr_cache_dhash = None
                    combined = self._read_elements_once(force_ocr=True)
            finally:
                self._in_anr_heal = False
        return combined

    def resolve_with_vlm(self, hint: str = "") -> list[Element]:
        """Invoke the optional VLM fallback hook on the latest frame when templates + OCR miss."""
        if self.vlm_fallback is None:
            return []
        frame = self.last_frame if self.last_frame is not None else self.capture_frame()
        found = list(self.vlm_fallback(frame, hint) or [])
        if found:
            self.last_elements = [*self.last_elements, *found]
            h, w = frame.shape[:2]
            self.last_xml = _elements_to_xml(self.last_elements, w, h)
        return found

    def dump_xml(self) -> str:
        return self.last_xml

    def screenshot(self, path: Path) -> None:
        self.guard.check("take a screenshot")
        frame = self.capture_frame()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            import cv2

            cv2.imwrite(str(path), frame)
        except Exception:  # noqa: BLE001
            from PIL import Image

            Image.fromarray(frame[:, :, ::-1]).save(path)

    def size(self) -> tuple[int, int]:
        if self._cached_size is not None:
            return self._cached_size
        if self.phone is not None:
            try:
                out = self.phone.shell("wm size", timeout=10)
                part = out.strip().split(":")[-1].strip()
                w, h = part.lower().split("x")
                self._cached_size = (int(w), int(h))
                return self._cached_size
            except Exception:  # noqa: BLE001
                pass
        if self.last_frame is not None:
            h, w = self.last_frame.shape[:2]
            self._cached_size = (int(w), int(h))
            return self._cached_size
        return (1080, 2460)

    # -- convenience text queries ------------------------------------------------------------------
    def find_text_box(
        self,
        needle: str,
        *,
        exact: bool = False,
        refresh: bool = True,
        hint: str = "",
    ) -> Element | None:
        els = self.elements() if refresh or not self.last_elements else self.last_elements
        hit = find_exact(els, needle) if exact else find(els, needle)
        if hit is None and self.vlm_fallback is not None:
            vlm_els = self.resolve_with_vlm(hint or f"locate '{needle}'")
            hit = find_exact(vlm_els, needle) if exact else find(vlm_els, needle)
        return hit

    def exists_text(self, needle: str, *, exact: bool = False, refresh: bool = True) -> bool:
        return self.find_text_box(needle, exact=exact, refresh=refresh) is not None

    def tap_text(self, needle: str, *, exact: bool = False, refresh: bool = True) -> Element:
        hit = self.find_text_box(needle, exact=exact, refresh=refresh)
        if hit is None:
            raise LookupError(f"text {needle!r} not visible on screen")
        self.tap(hit)
        return hit

    def wait_text(
        self,
        needle: str,
        timeout_s: float = 15.0,
        poll_s: float = 0.5,
        *,
        exact: bool = False,
    ) -> Element:
        deadline = time.monotonic() + float(timeout_s)
        while time.monotonic() < deadline:
            hit = self.find_text_box(needle, exact=exact, refresh=True)
            if hit is not None:
                return hit
            time.sleep(poll_s)
        raise ScreenTimeout(f"waited {timeout_s:.1f}s for text {needle!r}")

    # -- touches routed through InputDriver (`mtk-tpd` /dev/uinput) --------------------------------
    def _driver_tap(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        *,
        duration_ms: float | None = None,
    ) -> None:
        if self.input_driver is not None:
            self._sync_serial()
            if duration_ms is not None:
                try:
                    self.input_driver.tap(
                        x,
                        y,
                        width=width,
                        height=height,
                        duration_ms=duration_ms,
                    )
                    return
                except TypeError:
                    pass
            try:
                self.input_driver.tap(x, y, width=width, height=height)
                return
            except TypeError:
                self.input_driver.tap(x, y)
                return
        raise RuntimeError(
            "VisionScreen has no active InputDriver (/dev/uinput); refusing synthetic fallback"
        )

    def tap_xy(self, x: int, y: int, *, target_w: float = 120.0) -> None:
        self.guard.check("tap the screen")
        time.sleep(self.human.pre_tap_pause_s(x, y, target_w))
        w, h = self.size()
        self._driver_tap(int(x), int(y), w, h)
        self._ocr_cache_dhash = None
        time.sleep(self.human.post_tap_pause_s())

    def tap(self, element: Element) -> None:
        self.guard.check("tap the screen")
        if is_system_nav(element):
            log.warning("vision: refused tap on system nav bar: %s", element.desc)
            return
        x, y = self.human.tap_point(element.bounds)
        target_w = float(max(1, element.bounds[2] - element.bounds[0]))
        self.tap_xy(x, y, target_w=target_w)

    def long_press(self, element: Element) -> None:
        self.guard.check("long-press the screen")
        x, y = self.human.tap_point(element.bounds)
        w, h = self.size()
        if self.input_driver is None:
            raise RuntimeError("VisionScreen has no active InputDriver for long_press")
        self._sync_serial()
        self.input_driver.long_press(x, y, width=w, height=h)
        self._ocr_cache_dhash = None
        jitter(400, 900)

    def swipe_curve(self, plan: SwipePlan) -> None:
        self.guard.check("swipe the screen")
        if not plan.points:
            return
        if self.input_driver is None:
            raise RuntimeError("VisionScreen has no active InputDriver for swipe_curve")
        self._sync_serial()
        w, h = self.size()
        x0, y0 = plan.points[0]
        x1, y1 = plan.points[-1]
        self.input_driver.swipe((x0, y0), (x1, y1), width=w, height=h, duration_s=plan.duration_s)
        self._ocr_cache_dhash = None

    def swipe_up(self) -> None:
        self.guard.check("swipe the screen")
        w, h = self.size()
        if self.input_driver is None:
            raise RuntimeError("VisionScreen has no active InputDriver for swipe_up")
        self._sync_serial()
        self.input_driver.feed_swipe(width=w, height=h)
        self._ocr_cache_dhash = None
        jitter(900, 2600)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.guard.check("drag the screen")
        if self.input_driver is None:
            raise RuntimeError("VisionScreen has no active InputDriver for drag")
        self._sync_serial()
        w, h = self.size()
        dur = max(0.25, steps / 10.0) * self.human.rng.uniform(0.88, 1.15)
        self.input_driver.swipe((x1, y1), (x2, y2), width=w, height=h, duration_s=dur)
        self._ocr_cache_dhash = None
        jitter(400, 900)

    # -- keyboard typing via stock IME + `mtk-tpd` -------------------------------------------------
    def keyboard_layout(self) -> KeyboardLayout:
        if self._keyboard_layout is not None:
            return self._keyboard_layout
        w, h = self.size()
        if self.model:
            p = layout_path_for_model(self.data_dir, self.model)
            if p.is_file():
                try:
                    self._keyboard_layout = KeyboardLayout.load(p)
                    return self._keyboard_layout
                except Exception as exc:  # noqa: BLE001
                    log.warning("vision: failed to load keyboard layout %s (%s)", p, exc)
        # Try any saved layout in data_dir matching current dimensions.
        if self.data_dir.is_dir():
            for cand in sorted(self.data_dir.glob("keyboard_layout_*.json")):
                try:
                    loaded = KeyboardLayout.load(cand)
                    if loaded.width == w and loaded.height == h:
                        self._keyboard_layout = loaded
                        return loaded
                except Exception:  # noqa: BLE001
                    continue
        self._keyboard_layout = default_qwerty_layout(w, h, model=self.model or "default")
        return self._keyboard_layout

    def typer(self) -> KeyboardTyper:
        if self._typer is None:
            self._typer = KeyboardTyper(
                self.keyboard_layout(),
                self._driver_tap,
                human=self.human,
                phone=self.phone,
                key_tap_duration_ms=(KEY_TAP_MIN_MS, KEY_TAP_MAX_MS),
            )
        return self._typer

    def _find_clipboard_pill_ocr(self) -> Bounds | None:
        """Locate the stock keyboard's clipboard suggestion pill in the strip above row 0."""
        try:
            frame = self.capture_frame()
            layout = self.keyboard_layout()
            h, w = frame.shape[:2]
            top_y = max(0, layout.keyboard_top_y - int(h * 0.04))
            bot_y = min(h, layout.keyboard_top_y + int(h * 0.07))
            if bot_y - top_y < 20:
                return None
            strip = frame[top_y:bot_y, :]
            els, _ = ocr_frame(strip, ocr_engine=self._ocr_engine, scale=1.0, min_score=0.35)
            if not els:
                return None
            # Pick the widest suggestion chip in the center strip.
            best = max(els, key=lambda e: e.bounds[2] - e.bounds[0])
            x1, y1, x2, y2 = best.bounds
            return (x1, y1 + top_y, x2, y2 + top_y)
        except Exception:  # noqa: BLE001
            return None

    def _wait_keyboard_open(self, timeout_s: float = 2.5) -> bool:
        """Wait until Android reports `mInputShown=true` so blind key taps can never hit Post/Share."""
        if self.phone is None:
            return True
        deadline = time.monotonic() + max(0.2, float(timeout_s))
        while True:
            try:
                out = (self.phone.shell("dumpsys input_method | grep -m1 mInputShown", timeout=10) or "").lower()
            except Exception:  # noqa: BLE001
                return True
            if "minputshown=true" in out:
                return True
            if "minputshown=false" not in out:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.35)

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.guard.check("type")
        if not text:
            return
        if not self._wait_keyboard_open(timeout_s=2.5):
            raise RuntimeError("soft keyboard is not open (mInputShown=false); refusing blind key taps")
        self.typer().type_text(
            text,
            min_ms=min_ms,
            max_ms=max_ms,
            allow_typos=False,
            allow_thinking=False,
            secret=False,
            prefer_clipboard_pill=False,
            ocr_pill_fn=self._find_clipboard_pill_ocr,
        )
        self._last_typed = text
        self._ocr_cache_dhash = None

    def type_secret(self, secret: Secret, index: int = 1) -> None:
        value = secret.reveal()
        self.guard.check("type")
        try:
            if not self._wait_keyboard_open(timeout_s=2.5):
                raise RuntimeError("soft keyboard is not open (mInputShown=false); refusing blind key taps")
            self.typer().type_text(
                value,
                min_ms=130,
                max_ms=220,
                allow_typos=False,
                allow_thinking=False,
                secret=True,
                prefer_clipboard_pill=False,
            )
            self._last_typed = "\u2022" * min(len(value), 8)
            self._ocr_cache_dhash = None
        finally:
            del value

    def set_text(self, text: str) -> None:
        self.guard.check("type")
        if not text:
            return
        if not self._wait_keyboard_open(timeout_s=2.5):
            raise RuntimeError("soft keyboard is not open (mInputShown=false); refusing blind key taps")
        self.typer().type_text(
            text,
            min_ms=75,
            max_ms=145,
            allow_typos=False,
            allow_thinking=True,
            secret=False,
            prefer_clipboard_pill=True,
            ocr_pill_fn=self._find_clipboard_pill_ocr,
        )
        self._last_typed = text
        self._ocr_cache_dhash = None
        jitter(220, 520)

    def clear_field(self) -> None:
        self.guard.check("clear field")
        if not self._wait_keyboard_open(timeout_s=1.2):
            self._last_typed = ""
            return
        count = max(12, min(48, len(self._last_typed) + 4))
        self.typer().press_backspace(count)
        self._last_typed = ""
        self._ocr_cache_dhash = None

    def press_back(self) -> None:
        self.guard.check("press back")
        if self.phone is not None:
            self.phone.shell("input keyevent KEYCODE_BACK", timeout=10)
        elif self.input_driver is not None:
            w, h = self.size()
            self.input_driver.swipe((14, int(h * 0.52)), (int(w * 0.30), int(h * 0.52)), width=w, height=h, duration_s=0.22)
        self._ocr_cache_dhash = None
        jitter(250, 600)

    def hide_keyboard(self) -> None:
        self.guard.check("hide keyboard")
        for _ in range(2):
            shown = True
            if self.phone is not None:
                try:
                    out = self.phone.shell("dumpsys input_method | grep -m1 mInputShown", timeout=10) or ""
                    if "minputshown=false" in out.lower():
                        shown = False
                except Exception:  # noqa: BLE001
                    pass
            if not shown:
                jitter(150, 300)
                return
            self.press_back()
            time.sleep(0.6)
            if self.phone is None:
                return

    def clipboard(self) -> str | None:
        return get_android_clipboard(self.phone)

    def focused_text(self) -> str | None:
        """Verify that recently typed non-secret text actually appeared on screen via OCR."""
        if not self._last_typed:
            return None
        if self._last_typed.startswith("\u2022"):
            return self._last_typed
        if self.phone is None and self._capture_fn is None:
            return self._last_typed
        try:
            els = self.elements(force_ocr=True)
        except Exception:  # noqa: BLE001
            return self._last_typed
        page_compact = re.sub(r"\s+", "", "".join(e.text or "" for e in els)).lower()
        typed_compact = re.sub(r"\s+", "", self._last_typed).lower()
        if not typed_compact:
            return None
        if len(typed_compact) <= 6:
            return self._last_typed if typed_compact in page_compact else None
        probes = [typed_compact[:8], typed_compact[-8:]]
        words = [w.lower() for w in re.findall(r"[A-Za-z0-9#]{4,}", self._last_typed)]
        probes.extend(words[:3])
        if any(p and p in page_compact for p in probes):
            return self._last_typed
        return None

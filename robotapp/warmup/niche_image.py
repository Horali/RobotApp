"""Opt-in free local CPU image niche check for VTubers (Option 2, default OFF).

Two-stage local ONNX Runtime CPU cascade (zero paid APIs, zero PyTorch, zero runtime text encoder):
1. Stage 1 (fast pre-gate, ~62 ms on Intel Core Ultra 7 155H): quantized ``CLIP ViT-B/32 INT8``
   image encoder against precomputed prompt embeddings in ``robotapp/data/niche_image_clip_prompts.npz``.
   Rejects ~80-88% of off-niche live-action/lifestyle/sports/pet/game frames before Stage 2 runs.
2. Stage 2 (domain verifier, ~839 ms only on Stage-1 survivors): ``SmilingWolf/wd-vit-tagger-v3``
   checking ``virtual_youtuber``, ``hololive_idol_uniform``, and audited VTuber character tags while
   strictly vetoing ``cosplay``, ``realistic``/``photorealistic``, ``no_humans``, non-VTuber
   anime/game characters (e.g. Genshin Impact, Fate, Blue Archive, Naruto, Precure), and frames
   lacking a humanoid avatar subject.

Hard safety & privacy boundaries:
- Strictly opt-in behind ``ROBOTAPP_NICHE_IMAGE_CHECK=1`` (default OFF).
- Scoped strictly to ``vtubers`` (``a3fbbea9``); never runs on other brands or off-limits brands.
- In-memory only: captures and crops to ``SHORT_CROP_BOX``, never writes full phone screenshots to disk.
- Live captures enforce ``WindowGuard.check()``, bounded ADB timeouts, foreground/user guards,
  and CAPTCHA/challenge/login refusal; never falls back to raw unguarded ``adb`` subprocesses.
- Never silently downloads models during a live run; missing/corrupt weights or missing
  ``onnxruntime`` fail closed before touching ADB.
- Image hits never promote handles into ``learned_creators.json`` (no feedback-loop risk).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import logging
import os
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from PIL import Image, ImageStat, UnidentifiedImageError

from ..adb import SYSTEM_POPUP, AdbError, AdbLinkLostError, AdbPhone
from ..config import REPO_ROOT
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..fake import FakePhone
from ..recovery import CAPTCHA_WORDS, CODE_WORDS, LOGGED_OUT_WORDS, PASSWORD_WORDS, POSTING_WORDS, screen_words
from ..window import WIB, LockHeld, OutsideWindow
from . import brand_files, creators, niche_ml
from .base import SessionCutoff, filter_app_elements
from .plan import OFF_LIMITS_BRANDS
from .seed_steer import is_real_video_player

log = logging.getLogger("robotapp")

IMAGE_CHECK_ENV = "ROBOTAPP_NICHE_IMAGE_CHECK"
IMAGE_MODEL_DIR_ENV = "ROBOTAPP_NICHE_IMAGE_MODEL_DIR"
PROMPTS_NPZ_PATH = REPO_ROOT / "robotapp" / "data" / "niche_image_clip_prompts.npz"
DEFAULT_MODEL_DIR = Path.home() / ".cache" / "robotapp" / "niche_image"

# Privacy-safe central video canvas crop (matches playback_proof.SHORT_CROP_BOX).
SHORT_CROP_BOX: tuple[float, float, float, float] = (0.14, 0.18, 0.78, 0.64)
MIN_LUMA_STD: float = 6.0
MIN_UNIQUE_LUMA_BINS: int = 6
MIN_MODEL_FILE_BYTES: int = 100
MAX_CAPTURE_TIMEOUT_S: int = 8
MIN_CAPTURE_BUDGET_S: float = 2.0
CACHED_FRAME_MAX_AGE_S: float = 3.0

# Tuned cascade thresholds (verified 0/46 FP on full-res negatives & 0/44 FP on 160px + pure anime).
DEFAULT_CLIP_MARGIN_GATE: float = 0.020
DEFAULT_WD_THRESHOLD: float = 0.50
VETO_COSPLAY_THR: float = 0.40
VETO_REALISTIC_THR: float = 0.35
VETO_NO_HUMANS_THR: float = 0.45
VETO_NON_VTUBER_CHAR_THR: float = 0.45
MIN_HUMANOID_SUBJECT_THR: float = 0.25
STRONG_VTUBER_CHAR_OVERRIDE_THR: float = 0.55

# Optimal ONNX Runtime CPU threads measured on Intel Core Ultra 7 155H (6 P-cores + 8 E-cores).
CLIP_INTRA_THREADS: int = 6
WD_INTRA_THREADS: int = 0  # ONNX default auto-threading is ~1.8x faster for FP32 ViT 448x448.

_CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32).reshape(1, 3, 1, 1)
_CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32).reshape(1, 3, 1, 1)

_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})
_VTUBERS_BRAND_KEY = "a3fbbea9"
_REPLAY_SCREEN_CLASSES = frozenset(
    {
        "CapturedScreen",
        "CaptureSessionScreen",
        "XmlReplayScreen",
        "FakeScreen",
        "FakeWarmupScreen",
        "AuditedLegacyScreen",
    }
)
_FATAL_CAPTURE_STOP = (
    SessionCutoff,
    NeedsHuman,
    NonRecoverableStop,
    RobotError,
    OutsideWindow,
    LockHeld,
    AdbLinkLostError,
)
_ALLOWED_PACKAGES_BY_PLATFORM: dict[str, tuple[str, ...]] = {
    "instagram": ("com.instagram.android",),
    "youtube": ("com.google.android.youtube",),
    "tiktok": ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"),
}
_CHALLENGE_WINDOW_TOKENS: tuple[str, ...] = ("challengeactivity", "checkpoint", "captcha")
_BLOCKED_WINDOW_TOKENS: tuple[str, ...] = (
    "loginactivity",
    "signin",
    "authactivity",
    "twofactor",
    "securitycheck",
    "keyguard",
    "bouncer",
    "resolveractivity",
    "chooseractivity",
    "usbdebugging",
    "com.android.systemui",
    "com.android.vending",
    "permissioncontroller",
    "packageinstaller",
    "application not responding",
    "not responding",
    "xoslauncher",
)
_STRONG_CAPTCHA_PHRASES: tuple[str, ...] = tuple(w for w in CAPTCHA_WORDS if w != "puzzle")
_VIDEO_CAPTION_ONLY_IDS: tuple[str, ...] = (
    ":id/clips_caption_text",
    ":id/clips_caption_text_view",
    ":id/caption_text_view",
    ":id/clips_caption_component",
    ":id/reel_main_title",
    ":id/reel_player_title",
    ":id/ptm",
    ":id/psc",
    ":id/vp6",
)
_TT_VIDEO_DESC_IDS: frozenset[str] = frozenset(
    {
        "com.zhiliaoapp.musically:id/desc",
        "com.ss.android.ugc.trill:id/desc",
    }
)
_MODAL_GUARD_IDS: tuple[str, ...] = (
    "android:id/alertTitle",
    "android:id/message",
    ":id/alertTitle",
)
_SYSTEMUI_OVERLAY_TOKENS: tuple[str, ...] = (
    "dialog",
    "usb",
    "keyguard",
    "bouncer",
    "lockscreen",
    "notification_panel",
    "notification_stack",
    "qs_",
    "quick_settings",
    "shade",
    "scrim",
    "recents",
    "task_view",
    "alert",
    "permission",
    "volume",
    "power",
    "shutdown",
    "reboot",
    "fingerprint",
    "biometric",
)
_GUARD_BATCH_CMD: str = (
    "echo '===USR==='; am get-current-user; "
    "echo '===FOC==='; dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'; "
    "echo '===ACT==='; dumpsys activity activities | grep -E 'topResumedActivity|mResumedActivity'; "
    "true"
)
_ACT_USER_PKG_RE = re.compile(r"u(\d+)\s+([\w.]+)/")
_STAGE_RANK: dict[str, int] = {
    "skipped": 0,
    "blank": 1,
    "stage1_clip_reject": 2,
    "m1b_vision_veto": 3,
    "stage2_wd_veto": 3,
    "m1b_vision_reject": 4,
    "stage2_wd_reject": 4,
    "m1b_vision_hit": 5,
    "stage2_wd_hit": 5,
}


@dataclass(frozen=True)
class ModelSpec:
    """Pinned free HuggingFace ONNX artifact specification with immutable revision and SHA-256."""

    repo: str
    revision: str
    remote_path: str
    local_name: str
    sha256: str


MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        repo="Xenova/clip-vit-base-patch32",
        revision="6b7c523703ae26e39be4b03774966f8571c7f523",
        remote_path="onnx/vision_model_int8.onnx",
        local_name="clip_vision_int8.onnx",
        sha256="0ab0c1b3ace708e539633af1744d5a95247fe4e14d3e08ff197ef82a6cb9bd93",
    ),
    ModelSpec(
        repo="SmilingWolf/wd-vit-tagger-v3",
        revision="7f6b584d0bd3f55c4531f14ba3d4761b2bccdc0f",
        remote_path="model.onnx",
        local_name="wd_vit_v3.onnx",
        sha256="35f23693620b668f4d53fd3c62bf65e40af739bc52c7eb0fbc49258b58d065b6",
    ),
    ModelSpec(
        repo="SmilingWolf/wd-vit-tagger-v3",
        revision="7f6b584d0bd3f55c4531f14ba3d4761b2bccdc0f",
        remote_path="selected_tags.csv",
        local_name="wd_vit_v3_tags.csv",
        sha256="298633d94d0031d2081c0893f29c82eab7f0df00b08483ba8f29d1e979441217",
    ),
)

_VT_CHAR_SUFFIXES: tuple[str, ...] = (
    "_(hololive)",
    "_(nijisanji)",
    "_(vshojo)",
    "_(vspo!)",
    "_(phase-connect)",
    "_(indie_virtual_youtuber)",
    "_(virtual_youtuber)",
    "_(vtuber)",
)

_VT_EXACT_FULL_TAGS: frozenset[str] = frozenset(
    {
        "kaf_(kamitsubaki_studio)",
        "siro_(dennou_shoujo_youtuber_siro)",
    }
)

# Audited Danbooru category=4 VTuber base names (full 2,751-tag audit of selected_tags.csv).
_VT_EXTRA_EXACT_BASES: frozenset[str] = frozenset(
    {
        # Hololive (incl. graduated/retired & punctuation-variant Danbooru names)
        "roboco-san",
        "la+_darknesss",
        "ninomae_ina'nis",
        "kobo_kanaeru",
        "vestia_zeta",
        "kaela_kovalskia",
        "ayunda_risu",
        "airani_iofifteen",
        "anya_melfissa",
        "uruha_rushia",
        "tsukumo_sana",
        "yozora_mel",
        # Nijisanji JP & EN
        "tsukino_mito",
        "higuchi_kaede",
        "hoshikawa_sara",
        "hyakumantenbara_salome",
        "lize_helesta",
        "shiina_yuika",
        "inui_toko",
        "ange_katrina",
        "makaino_ririmu",
        "sasaki_saku",
        "suzuhara_lulu",
        "enna_alouette",
        "shizuka_rin",
        "yorumi_rena",
        "sister_claire",
        "sukoya_kana",
        "amamiya_kokoro",
        "petra_gurin",
        "takamiya_rion",
        "rindou_mikoto",
        "lain_paterson",
        "honma_himawari",
        "morinaka_kazaki",
        "nui_sociere",
        # VShojo, 774inc/Nanashi, Kamitsubaki, Indie & classic VTubers
        "ironmouse",
        "dokibird",
        "shylily",
        "filian",
        "kizuna_ai",
        "kaguya_luna",
        "natori_sana",
        "hatoba_tsugu",
        "isekai_joucho",
        "shishio_chris",
        "ryugasaki_rene",
        "nekomiya_hinata",
        "suou_patra",
        "kagura_mea",
        "nyatasha_nyanners",
        "veibae",
        "projekt_melody",
        "kson",
        "henya_the_genius",
    }
)

_VT_NON_CHARACTER_BASES: frozenset[str] = frozenset(
    {
        "hololive_production",
        "hololive_english",
        "hololive_indonesia",
        "hololive_gamers",
        "hololive_dev_is",
        "hololive_regloss",
        "hololive_flow_glow",
        "vtuber_debut",
        "vtuber_clips",
        "phase_connect",
    }
)

# Non-humanoid VTuber mascots: neutral (never bypass no_avatar_subject, never veto real VTuber clips).
_VT_MASCOT_EXACT_TAGS: frozenset[str] = frozenset(
    {
        "subaru_duck",
    }
)

_HUMANOID_TAGS: tuple[str, ...] = (
    "1girl",
    "1boy",
    "2girls",
    "multiple_girls",
    "2boys",
    "multiple_boys",
)


@dataclass(frozen=True)
class ImageCheckResult:
    """Outcome of running the local 2-stage image check on one or more frames."""

    matched: bool
    reason: str = ""
    stage: str = "skipped"  # "skipped" | "blank" | "stage1_clip_reject" | "stage2_wd_veto" | "stage2_wd_reject" | "stage2_wd_hit" | "unavailable"
    clip_margin: float = 0.0
    wd_score: float = 0.0
    top_tag: str = ""
    veto_reason: str = ""
    latency_ms: float = 0.0
    frames_checked: int = 0
    frame_dhash: str = ""


def is_image_check_enabled() -> bool:
    """True only when the opt-in off switch ``ROBOTAPP_NICHE_IMAGE_CHECK`` is explicitly enabled."""
    return os.environ.get(IMAGE_CHECK_ENV, "").strip().lower() in _TRUTHY_ENV


def resolve_model_dir(model_dir: Path | str | None = None) -> Path:
    """Return the local directory storing free downloaded ONNX model files."""
    if model_dir is not None:
        return Path(model_dir)
    env_dir = os.environ.get(IMAGE_MODEL_DIR_ENV, "").strip()
    if env_dir:
        return Path(env_dir)
    return DEFAULT_MODEL_DIR


def _legacy_image_check_enabled(brand: str) -> bool:
    """True when the legacy CLIP+WD classifier is enabled for ``brand``.

    Brand files own ``niche.image_check_enabled``. If no brand doc exists, keep the
    historical VTubers-only fallback.
    """
    raw = (brand or "").strip().lower()
    if not raw:
        return False
    doc = brand_files.find_brand(raw)
    if doc is not None:
        return bool((doc.get("niche") or {}).get("image_check_enabled"))
    if raw.startswith(_VTUBERS_BRAND_KEY) or raw in {"vtubers", "vtubers clips"}:
        return True
    entry = creators._brand_entry(brand)
    return entry is creators.BRANDS.get(_VTUBERS_BRAND_KEY)


def supports_brand(brand: str) -> bool:
    """True for legacy-enabled brands or ready M1 vision support (never off-limits brands)."""
    raw = (brand or "").strip().lower()
    if not raw:
        return False
    if (
        any(off in raw for off in OFF_LIMITS_BRANDS)
        or brand_files.is_off_limits_ref(raw)
        or niche_ml.is_off_limits_brand(raw)
    ):
        return False
    if _legacy_image_check_enabled(brand):
        return True
    if niche_ml.is_ml_niche_enabled() and niche_ml.get_ml_niche_classifier().is_vision_ready():
        return True
    return False


def _onnxruntime_available() -> bool:
    """True when ``onnxruntime`` can be resolved in the active Python environment."""
    try:
        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:  # noqa: BLE001 - fail closed on broken import hook
        return False


def _file_present(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > MIN_MODEL_FILE_BYTES
    except OSError:
        return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _vtuber_exact_bases() -> frozenset[str]:
    entry = creators._brand_entry(_VTUBERS_BRAND_KEY) or {}
    from_creators = {
        kw.lower().replace(" ", "_")
        for kw in entry.get("keywords", ())
        if " " in kw and kw.isascii() and len(kw) >= 7
    }
    return frozenset((from_creators | _VT_EXTRA_EXACT_BASES) - _VT_NON_CHARACTER_BASES)


def is_vtuber_mascot_tag(tag_name: str, exact_bases: frozenset[str] | None = None) -> bool:
    """True for non-humanoid VTuber pet/mascot tags like ``bubba_(watson_amelia)`` or ``subaru_duck``."""
    low = (tag_name or "").strip().lower()
    if not low:
        return False
    if low in _VT_MASCOT_EXACT_TAGS:
        return True
    if "_(" in low and low.endswith(")"):
        bases = exact_bases if exact_bases is not None else _vtuber_exact_bases()
        base = low.split("_(", 1)[0]
        inner = low.rsplit("_(", 1)[1][:-1]
        if base not in bases and inner in bases:
            return True
    return False


def is_vtuber_character_tag(tag_name: str, exact_bases: frozenset[str] | None = None) -> bool:
    """True when a Danbooru character tag belongs to a known humanoid VTuber (never mascots/substrings)."""
    low = (tag_name or "").strip().lower()
    if not low:
        return False
    bases = exact_bases if exact_bases is not None else _vtuber_exact_bases()
    if is_vtuber_mascot_tag(low, bases):
        return False
    if low in _VT_EXACT_FULL_TAGS:
        return True
    if any(low.endswith(suffix) or f"{suffix}_(" in low for suffix in _VT_CHAR_SUFFIXES):
        return True
    base = low.split("_(", 1)[0]
    return base in bases


def to_pil_rgb(frame: Any) -> Image.Image | None:
    """Convert a PIL Image, BGR/RGB numpy array, or image file path into an RGB PIL Image."""
    if frame is None:
        return None
    try:
        if isinstance(frame, Image.Image):
            return frame.convert("RGB")
        if isinstance(frame, (str, Path)):
            p = Path(frame)
            if not p.is_file():
                return None
            with Image.open(p) as im:
                return im.convert("RGB")
        if isinstance(frame, np.ndarray):
            arr = frame
            if arr.size == 0:
                return None
            if arr.ndim == 2:
                return Image.fromarray(arr.astype(np.uint8), mode="L").convert("RGB")
            if arr.ndim == 3 and arr.shape[2] >= 3:
                # OpenCV / VisionScreen frames are BGR; assume BGR for uint8 HxWx3 ndarrays.
                rgb = np.ascontiguousarray(arr[:, :, 2::-1].astype(np.uint8))
                return Image.fromarray(rgb, mode="RGB")
    except (OSError, ValueError, UnidentifiedImageError):
        return None
    return None


def crop_video_canvas(
    image: Image.Image,
    *,
    crop_box: tuple[float, float, float, float] = SHORT_CROP_BOX,
    already_cropped: bool = False,
) -> Image.Image:
    """Crop full portrait phone screenshots to the central video canvas (strips chrome/status/captions)."""
    rgb = image.convert("RGB")
    if already_cropped:
        return rgb
    w, h = rgb.size
    # Already-small square/landscape crops (e.g. 160x160 playback_crops) are kept as-is.
    if w <= 320 and h <= 320:
        return rgb
    if h > int(w * 1.35):
        left = max(0, min(w - 1, int(round(w * crop_box[0]))))
        top = max(0, min(h - 1, int(round(h * crop_box[1]))))
        right = max(left + 1, min(w, int(round(w * crop_box[2]))))
        bottom = max(top + 1, min(h, int(round(h * crop_box[3]))))
        return rgb.crop((left, top, right, bottom))
    return rgb


def frame_has_content(image: Image.Image) -> bool:
    """Reject solid black, blank, or low-variance loading frames before running ONNX."""
    gray = image.convert("L").resize((96, 96), Image.Resampling.BILINEAR)
    luma_std = float(ImageStat.Stat(gray).stddev[0])
    if luma_std < MIN_LUMA_STD:
        return False
    hist = gray.histogram()
    # Count occupied 8-level luminance bins (32 bins total).
    unique_bins = sum(1 for b in range(0, 256, 8) if sum(hist[b : b + 8]) > 0)
    return unique_bins >= MIN_UNIQUE_LUMA_BINS


def _compute_pil_dhash(image: Image.Image) -> str:
    """Compute a fast 64-bit horizontal gradient dHash (16 hex chars) for captionless clip dedupe."""
    small = np.asarray(image.convert("L").resize((9, 8), Image.Resampling.BILINEAR), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).reshape(-1)
    val = 0
    for bit in bits:
        val = (val << 1) | int(bool(bit))
    return f"{val:016x}"


def preprocess_clip_image(image: Image.Image) -> np.ndarray:
    """Resize and normalize an RGB PIL Image for CLIP ViT-B/32 ``[1, 3, 224, 224]`` float32."""
    resized = image.convert("RGB").resize((224, 224), Image.Resampling.BICUBIC)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    chw = np.transpose(arr, (2, 0, 1))[None, ...]
    return np.ascontiguousarray((chw - _CLIP_MEAN) / _CLIP_STD)


def preprocess_wd_image(image: Image.Image, size: int = 448) -> np.ndarray:
    """White-pad to square, resize to ``size x size``, and return BGR NHWC float32 ``0..255``."""
    rgb = image.convert("RGB")
    w, h = rgb.size
    side = max(w, h)
    canvas = Image.new("RGB", (side, side), (255, 255, 255))
    canvas.paste(rgb, ((side - w) // 2, (side - h) // 2))
    canvas = canvas.resize((size, size), Image.Resampling.BICUBIC)
    bgr = np.asarray(canvas, dtype=np.float32)[:, :, ::-1]
    return np.ascontiguousarray(bgr[None, ...])


@dataclass(frozen=True)
class WdTagIndex:
    """Pre-indexed tag positions from ``selected_tags.csv`` for fast O(1) veto & score checks."""

    names: tuple[str, ...]
    vt_idx: int
    holo_uniform_idx: int
    cosplay_idx: int
    realistic_idx: int
    no_humans_idx: int
    humanoid_indices: tuple[int, ...]
    vt_char_indices: tuple[int, ...]
    non_vt_char_indices: tuple[int, ...]
    photorealistic_idx: int = -1


def build_wd_tag_index(tags_csv: Path) -> WdTagIndex:
    """Parse SmilingWolf ``selected_tags.csv`` and pre-index VTuber vs non-VTuber tags."""
    names: list[str] = []
    cats: list[int] = []
    with tags_csv.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            names.append(row["name"].strip())
            cats.append(int(row["category"]))

    name_to_idx = {name: i for i, name in enumerate(names)}
    exact_bases = _vtuber_exact_bases()
    vt_chars: list[int] = []
    non_vt_chars: list[int] = []
    for i, (name, cat) in enumerate(zip(names, cats)):
        if cat != 4:
            continue
        if is_vtuber_character_tag(name, exact_bases):
            vt_chars.append(i)
        elif is_vtuber_mascot_tag(name, exact_bases):
            # VTuber pets/mascots are neutral: neither bypass humanoid gate nor veto real VTuber clips.
            continue
        else:
            non_vt_chars.append(i)

    return WdTagIndex(
        names=tuple(names),
        vt_idx=name_to_idx["virtual_youtuber"],
        holo_uniform_idx=name_to_idx.get("hololive_idol_uniform", -1),
        cosplay_idx=name_to_idx["cosplay"],
        realistic_idx=name_to_idx["realistic"],
        photorealistic_idx=name_to_idx.get("photorealistic", -1),
        no_humans_idx=name_to_idx["no_humans"],
        humanoid_indices=tuple(name_to_idx[t] for t in _HUMANOID_TAGS if t in name_to_idx),
        vt_char_indices=tuple(vt_chars),
        non_vt_char_indices=tuple(non_vt_chars),
    )


def score_wd_probabilities(
    probs: np.ndarray,
    index: WdTagIndex,
    *,
    threshold: float = DEFAULT_WD_THRESHOLD,
) -> tuple[bool, float, str, str]:
    """Evaluate one WD-Tagger probability vector with all five precision-first safety vetoes.

    Returns ``(matched, score, top_tag, veto_reason)``.
    """
    cos_p = float(probs[index.cosplay_idx])
    real_p = float(probs[index.realistic_idx])
    photoreal_p = float(probs[index.photorealistic_idx]) if index.photorealistic_idx >= 0 else 0.0
    nohum_p = float(probs[index.no_humans_idx])

    if cos_p >= VETO_COSPLAY_THR:
        return False, 0.0, "", f"cosplay:{cos_p:.2f}"
    if real_p >= VETO_REALISTIC_THR:
        return False, 0.0, "", f"realistic:{real_p:.2f}"
    if photoreal_p >= VETO_REALISTIC_THR:
        return False, 0.0, "", f"photorealistic:{photoreal_p:.2f}"
    if nohum_p >= VETO_NO_HUMANS_THR:
        return False, 0.0, "", f"no_humans:{nohum_p:.2f}"

    vt_char_arr = probs[list(index.vt_char_indices)] if index.vt_char_indices else np.zeros(1, dtype=np.float32)
    non_vt_arr = probs[list(index.non_vt_char_indices)] if index.non_vt_char_indices else np.zeros(1, dtype=np.float32)

    best_vt_pos = int(np.argmax(vt_char_arr)) if index.vt_char_indices else 0
    max_vt_char = float(vt_char_arr[best_vt_pos]) if index.vt_char_indices else 0.0
    best_non_vt_pos = int(np.argmax(non_vt_arr)) if index.non_vt_char_indices else 0
    max_non_vt_char = float(non_vt_arr[best_non_vt_pos]) if index.non_vt_char_indices else 0.0

    if max_non_vt_char >= VETO_NON_VTUBER_CHAR_THR and max_non_vt_char > max_vt_char:
        non_vt_name = index.names[index.non_vt_char_indices[best_non_vt_pos]]
        return False, 0.0, "", f"non_vtuber_char:{non_vt_name}:{max_non_vt_char:.2f}"

    max_humanoid = float(probs[list(index.humanoid_indices)].max()) if index.humanoid_indices else 0.0
    if max_humanoid < MIN_HUMANOID_SUBJECT_THR and max_vt_char < STRONG_VTUBER_CHAR_OVERRIDE_THR:
        return False, 0.0, "", f"no_avatar_subject:{max_humanoid:.2f}"

    vt_p = float(probs[index.vt_idx])
    holo_u_p = float(probs[index.holo_uniform_idx]) if index.holo_uniform_idx >= 0 else 0.0

    score = vt_p
    top_tag = "virtual_youtuber"
    if max_vt_char >= score and index.vt_char_indices:
        score = max_vt_char
        top_tag = index.names[index.vt_char_indices[best_vt_pos]]
    if holo_u_p > score:
        score = holo_u_p
        top_tag = "hololive_idol_uniform"

    return score >= threshold, score, top_tag, ""


@dataclass(frozen=True)
class _Stage1State:
    sess: Any
    input_name: str
    pos_embeds: np.ndarray
    neg_embeds: np.ndarray


@dataclass(frozen=True)
class _Stage2State:
    sess: Any
    input_name: str
    size: int
    index: WdTagIndex


class LocalImageNicheClassifier:
    """Lazy, thread-safe 2-stage CPU ONNX cascade for opt-in VTuber image niche verification."""

    def __init__(
        self,
        *,
        model_dir: Path | str | None = None,
        prompts_path: Path | str | None = None,
        clip_gate: float = DEFAULT_CLIP_MARGIN_GATE,
        wd_threshold: float = DEFAULT_WD_THRESHOLD,
        clip_threads: int = CLIP_INTRA_THREADS,
        wd_threads: int = WD_INTRA_THREADS,
    ) -> None:
        self.model_dir = resolve_model_dir(model_dir)
        self.prompts_path = Path(prompts_path) if prompts_path is not None else PROMPTS_NPZ_PATH
        self.clip_gate = float(clip_gate)
        self.wd_threshold = float(wd_threshold)
        self.clip_threads = int(clip_threads)
        self.wd_threads = int(wd_threads)

        self._lock = threading.Lock()
        self._stage1: _Stage1State | None = None
        self._stage2: _Stage2State | None = None
        self._clip_sess: Any = None
        self._clip_input_name: str = ""
        self._pos_embeds: np.ndarray | None = None
        self._neg_embeds: np.ndarray | None = None
        self._wd_sess: Any = None
        self._wd_input_name: str = ""
        self._wd_size: int = 448
        self._wd_index: WdTagIndex | None = None
        self._warned_missing = False
        self._load_failed = False

    def model_paths(self) -> dict[str, Path]:
        return {
            "clip_vision": self.model_dir / "clip_vision_int8.onnx",
            "wd_model": self.model_dir / "wd_vit_v3.onnx",
            "wd_tags": self.model_dir / "wd_vit_v3_tags.csv",
            "clip_prompts": self.prompts_path,
        }

    def is_ready(self) -> bool:
        """True when local model files exist, onnxruntime is available, and no prior load failed."""
        if niche_ml.is_ml_niche_enabled() and niche_ml.get_ml_niche_classifier().is_vision_ready():
            return True
        if self._load_failed:
            return False
        if not _onnxruntime_available():
            return False
        return all(_file_present(p) for p in self.model_paths().values())

    def close(self) -> None:
        """Release cached ONNX Runtime sessions and tag indices to free RAM."""
        with self._lock:
            self._stage1 = None
            self._stage2 = None
            self._clip_sess = None
            self._clip_input_name = ""
            self._pos_embeds = None
            self._neg_embeds = None
            self._wd_sess = None
            self._wd_input_name = ""
            self._wd_size = 448
            self._wd_index = None
            self._warned_missing = False
            self._load_failed = False

    def _warn_once_missing(self, detail: str = "") -> None:
        if not self._warned_missing:
            self._warned_missing = True
            if detail:
                log.warning("niche_image: %s; failing closed.", detail)
                return
            if not _onnxruntime_available():
                log.warning("niche_image: onnxruntime is not installed; failing closed.")
                return
            missing = [k for k, p in self.model_paths().items() if not _file_present(p)]
            log.warning(
                "niche_image: local ONNX models missing or empty (%s in %s); failing closed. "
                "Run `python -m robotapp.warmup.niche_image --download` to install free local weights.",
                ", ".join(missing) or "unknown",
                self.model_dir,
            )

    def _get_stage1(self) -> _Stage1State | None:
        st = self._stage1
        if st is not None:
            return st
        if self._load_failed:
            return None
        paths = self.model_paths()
        if not _file_present(paths["clip_vision"]) or not _file_present(paths["clip_prompts"]) or not _onnxruntime_available():
            self._warn_once_missing()
            return None
        with self._lock:
            if self._stage1 is not None:
                return self._stage1
            if self._load_failed:
                return None
            try:
                import onnxruntime as ort

                with np.load(paths["clip_prompts"]) as data:
                    pos_embeds = np.asarray(data["pos_embeds"], dtype=np.float32)
                    neg_embeds = np.asarray(data["neg_embeds"], dtype=np.float32)

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.clip_threads
                opts.inter_op_num_threads = 1
                sess = ort.InferenceSession(
                    str(paths["clip_vision"]),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                input_name = sess.get_inputs()[0].name
                # Populate companion fields before atomic state publication (prevents DCL race).
                self._pos_embeds = pos_embeds
                self._neg_embeds = neg_embeds
                self._clip_input_name = input_name
                self._clip_sess = sess
                st = _Stage1State(
                    sess=sess,
                    input_name=input_name,
                    pos_embeds=pos_embeds,
                    neg_embeds=neg_embeds,
                )
                self._stage1 = st
                return st
            except Exception as exc:  # noqa: BLE001 - corrupt weights or missing runtime must fail closed
                self._load_failed = True
                self._warn_once_missing(f"failed to load stage-1 CLIP ONNX ({type(exc).__name__}: {exc})")
                return None

    def _ensure_stage1(self) -> bool:
        return self._get_stage1() is not None

    def _get_stage2(self) -> _Stage2State | None:
        st = self._stage2
        if st is not None:
            return st
        if self._load_failed:
            return None
        paths = self.model_paths()
        if not _file_present(paths["wd_model"]) or not _file_present(paths["wd_tags"]) or not _onnxruntime_available():
            self._warn_once_missing()
            return None
        with self._lock:
            if self._stage2 is not None:
                return self._stage2
            if self._load_failed:
                return None
            try:
                import onnxruntime as ort

                wd_index = build_wd_tag_index(paths["wd_tags"])
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.wd_threads
                opts.inter_op_num_threads = 1
                sess = ort.InferenceSession(
                    str(paths["wd_model"]),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                inp = sess.get_inputs()[0]
                input_name = inp.name
                wd_size = 448
                if len(inp.shape) >= 2 and isinstance(inp.shape[1], int) and inp.shape[1] > 0:
                    wd_size = int(inp.shape[1])
                # Populate companion fields before atomic state publication (prevents DCL race).
                self._wd_index = wd_index
                self._wd_input_name = input_name
                self._wd_size = wd_size
                self._wd_sess = sess
                st = _Stage2State(
                    sess=sess,
                    input_name=input_name,
                    size=wd_size,
                    index=wd_index,
                )
                self._stage2 = st
                return st
            except Exception as exc:  # noqa: BLE001 - corrupt weights/CSV must fail closed
                self._load_failed = True
                self._warn_once_missing(f"failed to load stage-2 WD ONNX ({type(exc).__name__}: {exc})")
                return None

    def _ensure_stage2(self) -> bool:
        return self._get_stage2() is not None

    def _run_stage1_clip_margin(self, image: Image.Image, *, state: _Stage1State | None = None) -> float:
        st = state if state is not None else self._stage1
        if st is None:
            raise RuntimeError("stage-1 CLIP session is not initialized")
        x = preprocess_clip_image(image)
        outs = st.sess.run(None, {st.input_name: x})
        vec = next(o[0] for o in outs if o.ndim == 2 and o.shape[-1] == 512)
        vec = vec / (float(np.linalg.norm(vec)) + 1e-9)
        pos_sim = float((vec @ st.pos_embeds.T).max())
        neg_sim = float((vec @ st.neg_embeds.T).max())
        return pos_sim - neg_sim

    def _run_stage2_wd_probs(self, image: Image.Image, *, state: _Stage2State | None = None) -> np.ndarray:
        st = state if state is not None else self._stage2
        if st is None:
            raise RuntimeError("stage-2 WD session is not initialized")
        x = preprocess_wd_image(image, size=st.size)
        outs = st.sess.run(None, {st.input_name: x})
        return np.asarray(outs[0][0], dtype=np.float32)

    def classify_frame(
        self,
        frame: Any,
        *,
        brand: str = "vtubers",
        already_cropped: bool = False,
    ) -> ImageCheckResult:
        """Classify one frame (PIL Image, BGR ndarray, or file path) using the 2-stage CPU cascade."""
        t0 = time.perf_counter()
        if not supports_brand(brand):
            return ImageCheckResult(matched=False, stage="skipped")
        rgb = to_pil_rgb(frame)
        if rgb is None:
            return ImageCheckResult(matched=False, stage="skipped")
        cropped = crop_video_canvas(rgb, already_cropped=already_cropped)
        if not frame_has_content(cropped):
            return ImageCheckResult(
                matched=False,
                stage="blank",
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                frames_checked=1,
            )
        frame_dhash = _compute_pil_dhash(cropped)

        # Opt-in fast multi-niche M1b visual ONNX path (< 35 ms CPU, default OFF behind ROBOTAPP_ML_NICHE=1).
        if (
            niche_ml.is_ml_niche_enabled()
            and type(self)._ensure_stage1 is LocalImageNicheClassifier._ensure_stage1
            and "_ensure_stage1" not in self.__dict__
        ):
            try:
                ml_clf = niche_ml.get_ml_niche_classifier()
                if ml_clf.is_vision_ready():
                    ml_v = ml_clf.score_frame(cropped, brand=brand, already_cropped=True)
                    if ml_v.available:
                        if ml_v.veto_reason:
                            return ImageCheckResult(
                                matched=False,
                                stage="m1b_vision_veto",
                                veto_reason=ml_v.veto_reason,
                                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                                frames_checked=1,
                                frame_dhash=frame_dhash,
                            )
                        if ml_v.matched and ml_v.reason:
                            return ImageCheckResult(
                                matched=True,
                                reason=ml_v.reason,
                                stage="m1b_vision_hit",
                                wd_score=ml_v.positive_prob,
                                top_tag=ml_v.top_class,
                                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                                frames_checked=1,
                                frame_dhash=frame_dhash,
                            )
                        return ImageCheckResult(
                            matched=False,
                            stage="m1b_vision_reject",
                            wd_score=ml_v.positive_prob,
                            top_tag=ml_v.top_class,
                            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                            frames_checked=1,
                            frame_dhash=frame_dhash,
                        )
            except Exception:  # noqa: BLE001 - fail open to legacy CLIP+WD cascade
                pass

        # A brand with legacy disabled (e.g. M1-only Timmy/G2G) must never fall through to CLIP+WD.
        if not _legacy_image_check_enabled(brand):
            return ImageCheckResult(
                matched=False,
                stage="unavailable",
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                frames_checked=1,
                frame_dhash=frame_dhash,
            )

        # Preserve monkeypatchability of _ensure_stage1/_ensure_stage2 while snapshotting state against close().
        if type(self)._ensure_stage1 is not LocalImageNicheClassifier._ensure_stage1 or "_ensure_stage1" in self.__dict__:
            if not self._ensure_stage1():
                return ImageCheckResult(
                    matched=False,
                    stage="unavailable",
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    frame_dhash=frame_dhash,
                )
            st1 = self._stage1
        else:
            st1 = self._get_stage1()
            if st1 is None:
                return ImageCheckResult(
                    matched=False,
                    stage="unavailable",
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    frame_dhash=frame_dhash,
                )

        if (
            type(self)._run_stage1_clip_margin is not LocalImageNicheClassifier._run_stage1_clip_margin
            or "_run_stage1_clip_margin" in self.__dict__
        ):
            clip_margin = self._run_stage1_clip_margin(cropped)
        else:
            clip_margin = self._run_stage1_clip_margin(cropped, state=st1)
        if clip_margin < self.clip_gate:
            return ImageCheckResult(
                matched=False,
                stage="stage1_clip_reject",
                clip_margin=round(clip_margin, 4),
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                frames_checked=1,
                frame_dhash=frame_dhash,
            )

        if type(self)._ensure_stage2 is not LocalImageNicheClassifier._ensure_stage2 or "_ensure_stage2" in self.__dict__:
            if not self._ensure_stage2():
                return ImageCheckResult(
                    matched=False,
                    stage="unavailable",
                    clip_margin=round(clip_margin, 4),
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    frames_checked=1,
                    frame_dhash=frame_dhash,
                )
            st2 = self._stage2
        else:
            st2 = self._get_stage2()
            if st2 is None:
                return ImageCheckResult(
                    matched=False,
                    stage="unavailable",
                    clip_margin=round(clip_margin, 4),
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    frames_checked=1,
                    frame_dhash=frame_dhash,
                )

        if (
            type(self)._run_stage2_wd_probs is not LocalImageNicheClassifier._run_stage2_wd_probs
            or "_run_stage2_wd_probs" in self.__dict__
        ):
            probs = self._run_stage2_wd_probs(cropped)
        else:
            probs = self._run_stage2_wd_probs(cropped, state=st2)
        wd_index = st2.index if st2 is not None else self._wd_index
        if wd_index is None:
            return ImageCheckResult(
                matched=False,
                stage="unavailable",
                clip_margin=round(clip_margin, 4),
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                frames_checked=1,
                frame_dhash=frame_dhash,
            )
        matched, wd_score, top_tag, veto = score_wd_probabilities(
            probs,
            wd_index,
            threshold=self.wd_threshold,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        if veto:
            return ImageCheckResult(
                matched=False,
                stage="stage2_wd_veto",
                clip_margin=round(clip_margin, 4),
                wd_score=0.0,
                veto_reason=veto,
                latency_ms=elapsed_ms,
                frames_checked=1,
                frame_dhash=frame_dhash,
            )
        if matched:
            return ImageCheckResult(
                matched=True,
                reason=f"image:{top_tag}:{wd_score:.2f}",
                stage="stage2_wd_hit",
                clip_margin=round(clip_margin, 4),
                wd_score=round(wd_score, 4),
                top_tag=top_tag,
                latency_ms=elapsed_ms,
                frames_checked=1,
                frame_dhash=frame_dhash,
            )
        return ImageCheckResult(
            matched=False,
            stage="stage2_wd_reject",
            clip_margin=round(clip_margin, 4),
            wd_score=round(wd_score, 4),
            top_tag=top_tag,
            latency_ms=elapsed_ms,
            frames_checked=1,
            frame_dhash=frame_dhash,
        )

    def classify_frames(
        self,
        frames: Sequence[Any],
        *,
        brand: str = "vtubers",
        already_cropped: bool = False,
    ) -> ImageCheckResult:
        """Check up to ``len(frames)`` frames with early-exit on the first confident match."""
        t0 = time.perf_counter()
        best: ImageCheckResult | None = None
        checked = 0

        def _rank_key(r: ImageCheckResult) -> tuple[int, float, float]:
            return (_STAGE_RANK.get(r.stage, 0), r.wd_score, r.clip_margin)

        for frame in frames:
            res = self.classify_frame(frame, brand=brand, already_cropped=already_cropped)
            checked += max(1, res.frames_checked) if res.stage != "skipped" else 0
            if res.matched:
                return ImageCheckResult(
                    matched=True,
                    reason=res.reason,
                    stage=res.stage,
                    clip_margin=res.clip_margin,
                    wd_score=res.wd_score,
                    top_tag=res.top_tag,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    frames_checked=checked,
                    frame_dhash=res.frame_dhash,
                )
            if res.stage == "unavailable":
                return res
            if best is None or _rank_key(res) > _rank_key(best):
                best = res
        if best is None:
            return ImageCheckResult(matched=False, stage="skipped")
        return ImageCheckResult(
            matched=False,
            stage=best.stage,
            clip_margin=best.clip_margin,
            wd_score=best.wd_score,
            top_tag=best.top_tag,
            veto_reason=best.veto_reason,
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
            frames_checked=checked,
            frame_dhash=best.frame_dhash,
        )


_SINGLETON_LOCK = threading.Lock()
_CLASSIFIER_SINGLETON: LocalImageNicheClassifier | None = None


def get_image_classifier() -> LocalImageNicheClassifier:
    """Return the process-wide cached ``LocalImageNicheClassifier`` (models still load lazily)."""
    global _CLASSIFIER_SINGLETON
    if _CLASSIFIER_SINGLETON is None:
        with _SINGLETON_LOCK:
            if _CLASSIFIER_SINGLETON is None:
                _CLASSIFIER_SINGLETON = LocalImageNicheClassifier()
    return _CLASSIFIER_SINGLETON


def unload_image_classifier() -> None:
    """Close and clear the process-wide ``LocalImageNicheClassifier`` singleton."""
    global _CLASSIFIER_SINGLETON
    with _SINGLETON_LOCK:
        if _CLASSIFIER_SINGLETON is not None:
            _CLASSIFIER_SINGLETON.close()
            _CLASSIFIER_SINGLETON = None


def _is_replay_screen(screen: Any) -> bool:
    if screen is None:
        return True
    if type(screen).__name__ in _REPLAY_SCREEN_CLASSES:
        return True
    raw = getattr(screen, "raw", None)
    if raw is not None and type(raw).__name__ in _REPLAY_SCREEN_CLASSES:
        return True
    phone = getattr(raw, "phone", None) if raw is not None else None
    phone = phone or getattr(screen, "phone", None)
    if isinstance(phone, FakePhone):
        return True
    return False


def _is_video_caption_only_element(
    el: Any,
    *,
    platform: str,
    caption_boxes: Sequence[tuple[int, int, int, int]],
    screen_h: int,
    screen_w: int,
    has_modal: bool,
) -> bool:
    """True only for unambiguous video-caption/subtitle nodes on an active player (never modals or dialog titles)."""
    if has_modal:
        return False
    rid = str(getattr(el, "resource_id", "") or "")
    if any(rid.endswith(suf) for suf in _VIDEO_CAPTION_ONLY_IDS):
        return True
    bounds = getattr(el, "bounds", None)
    has_bounds = isinstance(bounds, (tuple, list)) and len(bounds) == 4 and bounds[2] > bounds[0] and bounds[3] > bounds[1]
    if rid == "vision:ocr":
        if not has_bounds or screen_h <= 0:
            return True
        return screen_h * 0.08 <= bounds[1] <= screen_h * 0.92
    if platform == "instagram" and caption_boxes and has_bounds:
        for box in caption_boxes:
            if (
                bounds[0] >= box[0] - 4
                and bounds[2] <= box[2] + 4
                and bounds[1] >= box[1] - 4
                and bounds[3] <= box[3] + 4
            ):
                return True
    if (
        platform == "tiktok"
        and rid in _TT_VIDEO_DESC_IDS
        and has_bounds
        and screen_h > 0
        and bounds[1] >= screen_h * 0.55
        and (screen_w <= 0 or bounds[2] <= screen_w * 0.90)
    ):
        return True
    # Real Infinix YouTube Shorts Litho titles/captions use resource_id="" in the lower-left player band.
    if (
        platform == "youtube"
        and not rid
        and has_bounds
        and screen_h > 0
        and bounds[1] >= screen_h * 0.58
        and (screen_w <= 0 or bounds[2] <= screen_w * 0.88)
    ):
        return True
    return False


def _has_blocking_systemui_overlay(raw_elements: Sequence[Any]) -> bool:
    """True when a real SystemUI dialog/shade/lockscreen/recents overlay is present (ignores permanent status & nav bars)."""
    if not raw_elements:
        return False
    screen_h = max(
        (
            int(e.bounds[3])
            for e in raw_elements
            if isinstance(getattr(e, "bounds", None), (tuple, list)) and len(e.bounds) == 4
        ),
        default=0,
    )
    if screen_h <= 0:
        screen_h = 2460
    top_bar_max_y = max(140, int(screen_h * 0.08))
    nav_bar_min_y = int(screen_h * 0.90)

    for el in raw_elements:
        rid = str(getattr(el, "resource_id", "") or "")
        if not rid.startswith("com.android.systemui:"):
            continue
        rid_low = rid.lower()
        txt_low = f"{getattr(el, 'text', '') or ''} {getattr(el, 'desc', '') or ''}".lower()
        if any(tok in rid_low or tok in txt_low for tok in _SYSTEMUI_OVERLAY_TOKENS):
            return True
        bounds = getattr(el, "bounds", None)
        if not isinstance(bounds, (tuple, list)) or len(bounds) != 4:
            return True
        y1, y2 = int(bounds[1]), int(bounds[3])
        if y2 <= y1:
            return True
        in_status_bar = y2 <= top_bar_max_y
        in_nav_bar = y1 >= nav_bar_min_y
        if not (in_status_bar or in_nav_bar):
            return True
    return False


def _has_non_recoverable_elements(
    raw_elements: Sequence[Any],
    *,
    platform: str = "",
) -> tuple[str, str] | None:
    """Detect Guard-0 CAPTCHA/password/2FA/logged-out text while ignoring benign active-player video captions."""
    if not raw_elements:
        return None
    plat = (platform or "").strip().lower()
    els_to_scan = list(raw_elements)
    if plat in _ALLOWED_PACKAGES_BY_PLATFORM:
        try:
            app_els = filter_app_elements(els_to_scan)
            active_player = is_real_video_player(plat, app_els, long_form=False)
        except Exception:  # noqa: BLE001 - fail safe: scan all elements if player check fails
            active_player = False
        if active_player:
            has_modal = any(
                str(getattr(e, "resource_id", "") or "").endswith(_MODAL_GUARD_IDS)
                for e in els_to_scan
            )
            caption_boxes = [
                tuple(e.bounds)
                for e in els_to_scan
                if str(getattr(e, "resource_id", "") or "").endswith(":id/clips_caption_component")
                and isinstance(getattr(e, "bounds", None), (tuple, list))
                and len(e.bounds) == 4
                and e.bounds[2] > e.bounds[0]
                and e.bounds[3] > e.bounds[1]
            ]
            screen_w = max((int(e.bounds[2]) for e in els_to_scan if isinstance(getattr(e, "bounds", None), (tuple, list)) and len(e.bounds) == 4), default=0)
            screen_h = max((int(e.bounds[3]) for e in els_to_scan if isinstance(getattr(e, "bounds", None), (tuple, list)) and len(e.bounds) == 4), default=0)
            els_to_scan = [
                e
                for e in els_to_scan
                if not _is_video_caption_only_element(
                    e,
                    platform=plat,
                    caption_boxes=caption_boxes,
                    screen_h=screen_h,
                    screen_w=screen_w,
                    has_modal=has_modal,
                )
            ]
    if not els_to_scan:
        return None
    words = screen_words(els_to_scan)
    if any(w in words for w in _STRONG_CAPTCHA_PHRASES):
        return "captcha", "a human check (CAPTCHA / verify) is on screen"
    if any(w in words for w in PASSWORD_WORDS):
        return "password", "a password prompt is on screen"
    if any(w in words for w in CODE_WORDS):
        return "2fa", "a verification code is asked for"
    if any(w in words for w in LOGGED_OUT_WORDS) and not any(w in words for w in POSTING_WORDS):
        return "logged_out", "the account is logged out"
    return None


@contextmanager
def _no_relink_rounds(phone: Any):
    """Prevent optional niche_image ADB calls from burning ~27s inside AdbPhone._relink_rounds()."""
    if not isinstance(phone, AdbPhone):
        yield
        return
    had_attr = "RELINK_ROUNDS" in phone.__dict__
    prev = phone.__dict__.get("RELINK_ROUNDS")
    phone.RELINK_ROUNDS = 0
    try:
        yield
    finally:
        if had_attr:
            phone.RELINK_ROUNDS = prev
        else:
            phone.__dict__.pop("RELINK_ROUNDS", None)


def _should_use_batched_guard(phone: Any) -> bool:
    """True on real AdbPhone instances whose guard readers are not individually stubbed."""
    if not isinstance(phone, AdbPhone):
        return False
    cls = type(phone)
    for name in ("focused_window", "current_user", "fore_app"):
        if name in getattr(phone, "__dict__", {}):
            return False
        if getattr(cls, name, None) is not getattr(AdbPhone, name, None):
            return False
    return callable(getattr(phone, "shell", None))


def _parse_batched_guard_output(out: str) -> tuple[tuple[str, ...], int | None, tuple[str, int] | None]:
    """Parse batched `am get-current-user` + `dumpsys window` + `dumpsys activity` output."""
    sections: dict[str, list[str]] = {"USR": [], "FOC": [], "ACT": []}
    current: str | None = None
    for raw_line in (out or "").splitlines():
        line = raw_line.strip()
        if line == "===USR===":
            current = "USR"
            continue
        if line == "===FOC===":
            current = "FOC"
            continue
        if line == "===ACT===":
            current = "ACT"
            continue
        if current is not None and line:
            sections[current].append(line)

    cur_user: int | None = None
    for line in sections["USR"]:
        if line.isdigit():
            cur_user = int(line)
            break

    focus_lines = tuple(line for line in sections["FOC"] if not line.lower().endswith("=null"))

    fore: tuple[str, int] | None = None
    for preferred in (True, False):
        for line in sections["ACT"]:
            low = line.lower()
            if "lastresumedactivity" in low:
                continue
            if preferred and "topresumedactivity" not in low:
                continue
            m = _ACT_USER_PKG_RE.search(line)
            if m:
                fore = (m.group(2), int(m.group(1)))
                break
        if fore is not None:
            break
    if fore is None:
        for line in focus_lines:
            m = _ACT_USER_PKG_RE.search(line)
            if m:
                fore = (m.group(2), int(m.group(1)))
                break
    if fore is None and cur_user is not None:
        fore = ("", cur_user)
    return focus_lines, cur_user, fore


def _validate_focus_lines(
    focus_lines: Sequence[str],
    *,
    allowed_pkgs: tuple[str, ...],
    expected_user: int | None,
    is_adb_phone: bool,
    require_non_empty: bool = False,
) -> bool:
    """Validate every non-null focus line for challenge, ANR/system overlays, user, and expected package."""
    non_empty = [line.strip() for line in focus_lines if (line or "").strip() and not line.strip().lower().endswith("=null")]
    if require_non_empty and allowed_pkgs and not non_empty:
        return False
    for line in non_empty:
        low = line.lower()
        if any(tok in low for tok in _CHALLENGE_WINDOW_TOKENS):
            raise NonRecoverableStop(
                "app challenge/checkpoint screen is in front",
                scope="brand",
                kind="captcha",
            )
        if SYSTEM_POPUP.search(line) or any(tok in low for tok in _BLOCKED_WINDOW_TOKENS):
            return False
        m = _ACT_USER_PKG_RE.search(line)
        if m:
            foc_user = int(m.group(1))
            foc_pkg = m.group(2).strip()
            if expected_user is not None and foc_user != int(expected_user):
                raise SessionCutoff("user_guard", f"focused window user is {foc_user}, expected {expected_user}")
            if expected_user is None and is_adb_phone and foc_user == 0:
                return False
            if allowed_pkgs and foc_pkg not in allowed_pkgs:
                return False
    return True


def _resolve_capture_timeout(
    deadline: datetime | None,
    now: Callable[[], datetime] | None,
    *,
    max_timeout_s: int = MAX_CAPTURE_TIMEOUT_S,
) -> int | None:
    """Return bounded ADB timeout in seconds, or ``None`` if deadline budget is exhausted."""
    if deadline is None:
        return max(1, int(max_timeout_s))
    now_dt = now() if callable(now) else datetime.now(WIB)
    rem_s = (deadline - now_dt).total_seconds()
    if rem_s < MIN_CAPTURE_BUDGET_S:
        return None
    return max(1, min(int(max_timeout_s), int(rem_s - 1.0)))


def _check_live_capture_guards(
    screen: Any,
    phone: Any,
    *,
    platform: str = "",
    expected_user: int | None = None,
    expected_package: str | None = None,
    raw_elements: Sequence[Any] | None = None,
    require_guard: bool = True,
    timeout_s: int = MAX_CAPTURE_TIMEOUT_S,
) -> bool:
    """Enforce WindowGuard, Guard-0 challenge/CAPTCHA/login, Android user, and foreground app checks.

    Raises fatal stops (``OutsideWindow``, ``SessionCutoff``, ``NonRecoverableStop``, ``AdbLinkLostError``)
    and returns ``False`` when capture should be skipped cleanly (wrong app, overlay, systemui).
    """
    raw = getattr(screen, "raw", screen)
    verified = False

    verify = getattr(screen, "verify", None)
    if callable(verify):
        verify()
        verified = True

    guard = (
        getattr(screen, "guard", None)
        or getattr(raw, "guard", None)
        or getattr(phone, "guard", None)
    )
    guard_check = getattr(guard, "check", None)
    if callable(guard_check):
        guard_check("take a screenshot (niche_image)")
        verified = True

    if not verified and (require_guard or isinstance(phone, AdbPhone)):
        raise OutsideWindow("live niche_image capture requires WindowGuard or screen.verify()")

    plat = (platform or "").strip().lower()
    if raw_elements:
        if _has_blocking_systemui_overlay(raw_elements):
            return False
        hit = _has_non_recoverable_elements(raw_elements, platform=plat)
        if hit is not None:
            kind, msg = hit
            raise NonRecoverableStop(msg, scope="brand", kind=kind)

    if phone is not None:
        allowed_pkgs: tuple[str, ...] = (
            (str(expected_package).strip(),)
            if expected_package and str(expected_package).strip()
            else _ALLOWED_PACKAGES_BY_PLATFORM.get(plat, ())
        )
        if _should_use_batched_guard(phone):
            guard_timeout = max(1, min(int(timeout_s), 5))
            try:
                with _no_relink_rounds(phone):
                    batched_out = phone.shell(_GUARD_BATCH_CMD, timeout=guard_timeout)
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired):
                return False
            focus_lines, cur_user, fore = _parse_batched_guard_output(batched_out)
            if not _validate_focus_lines(
                focus_lines,
                allowed_pkgs=allowed_pkgs,
                expected_user=expected_user,
                is_adb_phone=True,
                require_non_empty=True,
            ):
                return False
            if cur_user is None:
                return False
            if expected_user is not None and cur_user != int(expected_user):
                raise SessionCutoff("user_guard", f"Android user is {cur_user}, expected {expected_user}")
            if expected_user is None and cur_user == 0:
                return False
            if allowed_pkgs or expected_user is not None:
                if fore is None:
                    return False
                fore_pkg, fore_user = fore
                if expected_user is not None and int(fore_user) != int(expected_user):
                    raise SessionCutoff("user_guard", f"foreground user is {fore_user}, expected {expected_user}")
                if expected_user is None and int(fore_user) == 0:
                    return False
                if allowed_pkgs and str(fore_pkg or "").strip() not in allowed_pkgs:
                    return False
            return True

        focus_fn = getattr(phone, "focused_window", None)
        if callable(focus_fn):
            try:
                focus_out = str(focus_fn() or "")
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired):
                return False
            if not _validate_focus_lines(
                focus_out.splitlines(),
                allowed_pkgs=allowed_pkgs,
                expected_user=expected_user,
                is_adb_phone=isinstance(phone, AdbPhone),
                require_non_empty=False,
            ):
                return False

        cur_user_fn = getattr(phone, "current_user", None)
        if callable(cur_user_fn):
            try:
                cur_user = int(cur_user_fn())
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired, TypeError, ValueError):
                return False
            if expected_user is not None and cur_user != int(expected_user):
                raise SessionCutoff("user_guard", f"Android user is {cur_user}, expected {expected_user}")
            if expected_user is None and isinstance(phone, AdbPhone) and cur_user == 0:
                return False

        fore_fn = getattr(phone, "fore_app", None)
        if callable(fore_fn) and (allowed_pkgs or expected_user is not None):
            try:
                fore_pkg, fore_user = fore_fn()
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired, TypeError, ValueError):
                return False
            if expected_user is not None and int(fore_user) != int(expected_user):
                raise SessionCutoff("user_guard", f"foreground user is {fore_user}, expected {expected_user}")
            if expected_user is None and isinstance(phone, AdbPhone) and int(fore_user) == 0:
                return False
            if allowed_pkgs and str(fore_pkg or "").strip() not in allowed_pkgs:
                return False

    return True


def _get_fresh_cached_frame(screen: Any, *, max_age_s: float = CACHED_FRAME_MAX_AGE_S) -> Image.Image | None:
    """Reuse a just-captured VisionScreen / U2Screen OCR frame when guaranteed fresh and unmutated."""
    raw = getattr(screen, "raw", screen)
    frame = getattr(raw, "last_frame", None)
    if frame is None:
        return None
    now_mono = time.monotonic()

    # U2Screen caches `_last_frame_ts` + `_last_frame_xml` inside `_ocr_elements()` and clears on next read or UI input.
    u2_ts = float(getattr(raw, "_last_frame_ts", 0.0) or 0.0)
    if u2_ts > 0.0 and (now_mono - u2_ts) <= max_age_s:
        if getattr(raw, "_last_frame_xml", None) == getattr(raw, "last_xml", None):
            return to_pil_rgb(frame)

    # VisionScreen sets `last_frame`, `_ocr_cache_ts`, and clears `_ocr_cache_dhash = None` on every tap/swipe.
    vis_ts = float(getattr(raw, "_ocr_cache_ts", 0.0) or 0.0)
    if vis_ts > 0.0 and (now_mono - vis_ts) <= max_age_s and getattr(raw, "_ocr_cache_dhash", None) is not None:
        return to_pil_rgb(frame)

    return None


def capture_screen_frame_rgb(
    screen: Any,
    *,
    platform: str = "",
    expected_user: int | None = None,
    expected_package: str | None = None,
    raw_elements: Sequence[Any] | None = None,
    deadline: datetime | None = None,
    now: Callable[[], datetime] | None = None,
    reuse_cached_frame: bool = False,
    max_timeout_s: int = MAX_CAPTURE_TIMEOUT_S,
) -> Image.Image | None:
    """Capture one live screen frame strictly in memory with WindowGuard, user, foreground & deadline guards."""
    if _is_replay_screen(screen):
        return None

    cap_timeout = _resolve_capture_timeout(deadline, now, max_timeout_s=max_timeout_s)
    if cap_timeout is None:
        return None

    raw = getattr(screen, "raw", screen)
    phone = getattr(raw, "phone", None) or getattr(screen, "phone", None)
    if not _check_live_capture_guards(
        screen,
        phone,
        platform=platform,
        expected_user=expected_user,
        expected_package=expected_package,
        raw_elements=raw_elements,
        require_guard=True,
        timeout_s=cap_timeout,
    ):
        return None

    # 0. Reuse fresh frame just captured by OCR / VisionScreen (avoids redundant ADB screenshot).
    if reuse_cached_frame or getattr(raw, "_ocr_cache_dhash", None) is not None:
        cached = _get_fresh_cached_frame(screen)
        if cached is not None:
            return cached

    # Re-evaluate remaining deadline budget after guard checks before issuing a live screencap.
    cap_timeout = _resolve_capture_timeout(deadline, now, max_timeout_s=max_timeout_s)
    if cap_timeout is None:
        return None

    # 1. VisionScreen with a live ADB phone must route through bounded `cap_timeout` (never 45-90s capture_frame_adb).
    raw_is_vision = type(raw).__name__ == "VisionScreen"
    if raw_is_vision and getattr(raw, "_capture_fn", None) is None:
        if phone is not None and callable(getattr(phone, "screencap_bytes", None)):
            try:
                with _no_relink_rounds(phone):
                    blob = phone.screencap_bytes(timeout=cap_timeout)
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired):
                return None
            if blob:
                from ..vision_screen import decode_screencap_bytes

                return to_pil_rgb(decode_screencap_bytes(blob))
            return None
        cap = getattr(screen, "capture_frame", None)
        if callable(cap):
            try:
                result = cap(timeout=cap_timeout)
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired):
                return None
            frame = result[0] if isinstance(result, tuple) else result
            return to_pil_rgb(frame)
        return None

    # 2. Custom guarded screen or VisionScreen with `_capture_fn` exposing `capture_frame()`.
    cap = getattr(screen, "capture_frame", None)
    if callable(cap):
        try:
            try:
                result = cap(timeout=cap_timeout)
            except TypeError:
                result = cap()
        except _FATAL_CAPTURE_STOP:
            raise
        except (AdbError, subprocess.TimeoutExpired):
            return None
        frame = result[0] if isinstance(result, tuple) else result
        return to_pil_rgb(frame)

    # 3. Guarded phone `screencap_bytes(timeout=cap_timeout)` only (never raw unguarded capture_frame_adb).
    if phone is not None:
        screencap_bytes = getattr(phone, "screencap_bytes", None)
        if callable(screencap_bytes):
            try:
                with _no_relink_rounds(phone):
                    try:
                        blob = screencap_bytes(timeout=cap_timeout)
                    except TypeError:
                        if isinstance(phone, AdbPhone):
                            raise
                        blob = screencap_bytes()
            except _FATAL_CAPTURE_STOP:
                raise
            except (AdbError, subprocess.TimeoutExpired):
                return None
            if blob:
                from ..vision_screen import decode_screencap_bytes

                return to_pil_rgb(decode_screencap_bytes(blob))
    return None


def check_live_screen_niche(
    screen: Any,
    *,
    brand: str,
    classifier: LocalImageNicheClassifier | None = None,
    frame_provider: Callable[[], Any] | None = None,
    platform: str = "",
    expected_user: int | None = None,
    expected_package: str | None = None,
    raw_elements: Sequence[Any] | None = None,
    deadline: datetime | None = None,
    now: Callable[[], datetime] | None = None,
    reuse_cached_frame: bool = False,
) -> ImageCheckResult:
    """Capture one privacy-safe frame and run the local image check (fail-closed on any missing setup)."""
    if not supports_brand(brand):
        return ImageCheckResult(matched=False, stage="skipped")
    clf = classifier if classifier is not None else get_image_classifier()
    if frame_provider is not None:
        frame = frame_provider()
    else:
        if not clf.is_ready():
            clf._warn_once_missing()
            return ImageCheckResult(matched=False, stage="unavailable")
        frame = capture_screen_frame_rgb(
            screen,
            platform=platform,
            expected_user=expected_user,
            expected_package=expected_package,
            raw_elements=raw_elements,
            deadline=deadline,
            now=now,
            reuse_cached_frame=reuse_cached_frame,
        )
    if frame is None:
        return ImageCheckResult(matched=False, stage="skipped")
    return clf.classify_frame(frame, brand=brand)


def download_models(model_dir: Path | str | None = None) -> dict[str, Path]:
    """Download pinned free HuggingFace ONNX models atomically with SHA-256 verification."""
    import requests

    target_dir = resolve_model_dir(model_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for spec in MODEL_SPECS:
        dst = target_dir / spec.local_name
        out[spec.local_name] = dst
        if _file_present(dst):
            if not spec.sha256 or _sha256_file(dst) == spec.sha256:
                log.info("niche_image: already cached %s (%.1f MB)", dst, dst.stat().st_size / 1e6)
                continue
            log.warning("niche_image: cached %s failed SHA-256 check; re-downloading", dst)
        url = f"https://huggingface.co/{spec.repo}/resolve/{spec.revision}/{spec.remote_path}"
        tmp = dst.with_suffix(dst.suffix + ".part")
        log.info("niche_image: downloading %s -> %s", url, dst)
        hasher = hashlib.sha256()
        try:
            with requests.get(url, stream=True, timeout=60) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as handle:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            handle.write(chunk)
                            hasher.update(chunk)
            digest = hasher.hexdigest()
            if spec.sha256 and digest != spec.sha256:
                raise ValueError(
                    f"SHA-256 mismatch for {spec.local_name}: got {digest}, expected {spec.sha256}"
                )
            tmp.replace(dst)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Free local CPU image niche check (VTubers Option 2).")
    parser.add_argument("--download", action="store_true", help="Download free HuggingFace ONNX weights locally.")
    parser.add_argument("--model-dir", default=None, help="Override local model cache directory.")
    parser.add_argument("--brand", default="vtubers", help="Brand name or id (default: vtubers).")
    parser.add_argument("--cropped", action="store_true", help="Treat input image(s) as already-cropped frames.")
    parser.add_argument("--multi", action="store_true", help="Combine all --check frames with early-exit classify_frames().")
    parser.add_argument("--check", nargs="*", default=(), help="Image file paths to classify.")
    args = parser.parse_args(argv)

    if args.download:
        paths = download_models(args.model_dir)
        for name, p in paths.items():
            print(f"OK {name}: {p} ({p.stat().st_size / 1e6:.1f} MB)")
        if not args.check:
            return 0

    clf = LocalImageNicheClassifier(model_dir=args.model_dir)
    try:
        if args.multi and args.check:
            res = clf.classify_frames([Path(p) for p in args.check], brand=args.brand, already_cropped=args.cropped)
            print(
                f"multi({len(args.check)}): matched={res.matched} stage={res.stage} reason={res.reason or '-'} "
                f"clip={res.clip_margin:+.3f} wd={res.wd_score:.3f} veto={res.veto_reason or '-'} "
                f"frames={res.frames_checked} ms={res.latency_ms:.1f}"
            )
            return 0
        for raw_path in args.check:
            res = clf.classify_frame(Path(raw_path), brand=args.brand, already_cropped=args.cropped)
            print(
                f"{raw_path}: matched={res.matched} stage={res.stage} reason={res.reason or '-'} "
                f"clip={res.clip_margin:+.3f} wd={res.wd_score:.3f} veto={res.veto_reason or '-'} "
                f"ms={res.latency_ms:.1f}"
            )
    finally:
        clf.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

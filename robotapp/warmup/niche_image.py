"""Opt-in free local CPU image niche check for VTubers (Option 2, default OFF).

Two-stage local ONNX Runtime CPU cascade (zero paid APIs, zero PyTorch, zero runtime text encoder):
1. Stage 1 (fast pre-gate, ~62 ms on Intel Core Ultra 7 155H): quantized ``CLIP ViT-B/32 INT8``
   image encoder against precomputed prompt embeddings in ``robotapp/data/niche_image_clip_prompts.npz``.
   Rejects ~80-88% of off-niche live-action/lifestyle/sports/pet/game frames before Stage 2 runs.
2. Stage 2 (domain verifier, ~839 ms only on Stage-1 survivors): ``SmilingWolf/wd-vit-tagger-v3``
   checking ``virtual_youtuber``, ``hololive_idol_uniform``, and audited VTuber character tags while
   strictly vetoing ``cosplay``, ``realistic``, ``no_humans``, non-VTuber anime/game characters
   (e.g. Genshin Impact, Naruto, Precure), and frames lacking a humanoid avatar subject.

Hard safety & privacy boundaries:
- Strictly opt-in behind ``ROBOTAPP_NICHE_IMAGE_CHECK=1`` (default OFF).
- Scoped strictly to ``vtubers`` (``a3fbbea9``); never runs on other brands or off-limits brands.
- In-memory only: captures and crops to ``SHORT_CROP_BOX``, never writes full phone screenshots to disk.
- Never silently downloads models during a live run; missing weights fail closed cleanly.
- Image hits never promote handles into ``learned_creators.json`` (no feedback-loop risk).
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from PIL import Image, ImageStat

from ..config import REPO_ROOT
from . import creators
from .plan import OFF_LIMITS_BRANDS

log = logging.getLogger("robotapp")

IMAGE_CHECK_ENV = "ROBOTAPP_NICHE_IMAGE_CHECK"
IMAGE_MODEL_DIR_ENV = "ROBOTAPP_NICHE_IMAGE_MODEL_DIR"
PROMPTS_NPZ_PATH = REPO_ROOT / "robotapp" / "data" / "niche_image_clip_prompts.npz"
DEFAULT_MODEL_DIR = Path.home() / ".cache" / "robotapp" / "niche_image"

# Privacy-safe central video canvas crop (matches playback_proof.SHORT_CROP_BOX).
SHORT_CROP_BOX: tuple[float, float, float, float] = (0.14, 0.18, 0.78, 0.64)
MIN_LUMA_STD: float = 6.0
MIN_UNIQUE_LUMA_BINS: int = 6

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
_REPLAY_SCREEN_CLASSES = frozenset({"CapturedScreen", "CaptureSessionScreen", "XmlReplayScreen", "FakeScreen"})

MODEL_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "Xenova/clip-vit-base-patch32",
        "onnx/vision_model_int8.onnx",
        "clip_vision_int8.onnx",
    ),
    (
        "SmilingWolf/wd-vit-tagger-v3",
        "model.onnx",
        "wd_vit_v3.onnx",
    ),
    (
        "SmilingWolf/wd-vit-tagger-v3",
        "selected_tags.csv",
        "wd_vit_v3_tags.csv",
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

_VT_EXTRA_EXACT_BASES: frozenset[str] = frozenset(
    {
        "roboco-san",
        "la+_darknesss",
        "ninomae_ina'nis",
        "kobo_kanaeru",
        "vestia_zeta",
        "kaela_kovalskia",
        "ayunda_risu",
        "airani_iofifteen",
        "anya_melfissa",
        "ironmouse",
        "dokibird",
        "shylily",
        "filian",
        "kizuna_ai",
        "tsukino_mito",
        "higuchi_kaede",
        "hoshikawa_sara",
        "hyakumantenbara_salome",
        "suou_patra",
        "kagura_mea",
        "nyatasha_nyanners",
        "veibae",
        "projekt_melody",
        "kson",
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
        "henya_the_genius",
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


def supports_brand(brand: str) -> bool:
    """True only for the ``vtubers`` brand (never other brands or off-limits brands)."""
    raw = (brand or "").strip().lower()
    if not raw:
        return False
    if any(off in raw for off in OFF_LIMITS_BRANDS):
        return False
    if raw.startswith(_VTUBERS_BRAND_KEY) or raw in {"vtubers", "vtubers clips"}:
        return True
    entry = creators._brand_entry(brand)
    return entry is creators.BRANDS.get(_VTUBERS_BRAND_KEY)


def _vtuber_exact_bases() -> frozenset[str]:
    entry = creators.BRANDS.get(_VTUBERS_BRAND_KEY) or {}
    from_creators = {
        kw.lower().replace(" ", "_")
        for kw in entry.get("keywords", ())
        if " " in kw and kw.isascii() and len(kw) >= 7
    }
    return frozenset((from_creators | _VT_EXTRA_EXACT_BASES) - _VT_NON_CHARACTER_BASES)


def is_vtuber_character_tag(tag_name: str, exact_bases: frozenset[str] | None = None) -> bool:
    """True when a Danbooru character tag belongs to a known VTuber (never substring-matched)."""
    low = (tag_name or "").strip().lower()
    if not low:
        return False
    if any(low.endswith(suffix) or f"{suffix}_(" in low for suffix in _VT_CHAR_SUFFIXES):
        return True
    bases = exact_bases if exact_bases is not None else _vtuber_exact_bases()
    base = low.split("_(", 1)[0]
    if base in bases:
        return True
    if "_(" in low and low.endswith(")"):
        inner = low.rsplit("_(", 1)[1][:-1]
        if inner in bases:
            return True
    return False


def to_pil_rgb(frame: Any) -> Image.Image | None:
    """Convert a PIL Image, BGR/RGB numpy array, or image file path into an RGB PIL Image."""
    if frame is None:
        return None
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
        if arr.ndim == 2:
            return Image.fromarray(arr.astype(np.uint8), mode="L").convert("RGB")
        if arr.ndim == 3 and arr.shape[2] >= 3:
            # OpenCV / VisionScreen frames are BGR; assume BGR for uint8 HxWx3 ndarrays.
            rgb = np.ascontiguousarray(arr[:, :, 2::-1].astype(np.uint8))
            return Image.fromarray(rgb, mode="RGB")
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
        else:
            non_vt_chars.append(i)

    return WdTagIndex(
        names=tuple(names),
        vt_idx=name_to_idx["virtual_youtuber"],
        holo_uniform_idx=name_to_idx.get("hololive_idol_uniform", -1),
        cosplay_idx=name_to_idx["cosplay"],
        realistic_idx=name_to_idx["realistic"],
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
    nohum_p = float(probs[index.no_humans_idx])

    if cos_p >= VETO_COSPLAY_THR:
        return False, 0.0, "", f"cosplay:{cos_p:.2f}"
    if real_p >= VETO_REALISTIC_THR:
        return False, 0.0, "", f"realistic:{real_p:.2f}"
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
        self._clip_sess: Any = None
        self._clip_input_name: str = ""
        self._pos_embeds: np.ndarray | None = None
        self._neg_embeds: np.ndarray | None = None
        self._wd_sess: Any = None
        self._wd_input_name: str = ""
        self._wd_size: int = 448
        self._wd_index: WdTagIndex | None = None
        self._warned_missing = False

    def model_paths(self) -> dict[str, Path]:
        return {
            "clip_vision": self.model_dir / "clip_vision_int8.onnx",
            "wd_model": self.model_dir / "wd_vit_v3.onnx",
            "wd_tags": self.model_dir / "wd_vit_v3_tags.csv",
            "clip_prompts": self.prompts_path,
        }

    def is_ready(self) -> bool:
        """True when all local model files and precomputed prompt vectors exist on disk."""
        return all(p.is_file() and p.stat().st_size > 100 for p in self.model_paths().values())

    def _warn_once_missing(self) -> None:
        if not self._warned_missing:
            self._warned_missing = True
            missing = [k for k, p in self.model_paths().items() if not p.is_file()]
            log.warning(
                "niche_image: local ONNX models missing (%s in %s); failing closed. "
                "Run `python -m robotapp.warmup.niche_image --download` to install free local weights.",
                ", ".join(missing),
                self.model_dir,
            )

    def _ensure_stage1(self) -> bool:
        if self._clip_sess is not None and self._pos_embeds is not None:
            return True
        paths = self.model_paths()
        if not paths["clip_vision"].is_file() or not paths["clip_prompts"].is_file():
            self._warn_once_missing()
            return False
        with self._lock:
            if self._clip_sess is not None and self._pos_embeds is not None:
                return True
            import onnxruntime as ort

            data = np.load(paths["clip_prompts"])
            self._pos_embeds = np.asarray(data["pos_embeds"], dtype=np.float32)
            self._neg_embeds = np.asarray(data["neg_embeds"], dtype=np.float32)

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.clip_threads
            opts.inter_op_num_threads = 1
            self._clip_sess = ort.InferenceSession(
                str(paths["clip_vision"]),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._clip_input_name = self._clip_sess.get_inputs()[0].name
        return True

    def _ensure_stage2(self) -> bool:
        if self._wd_sess is not None and self._wd_index is not None:
            return True
        paths = self.model_paths()
        if not paths["wd_model"].is_file() or not paths["wd_tags"].is_file():
            self._warn_once_missing()
            return False
        with self._lock:
            if self._wd_sess is not None and self._wd_index is not None:
                return True
            import onnxruntime as ort

            self._wd_index = build_wd_tag_index(paths["wd_tags"])
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.wd_threads
            opts.inter_op_num_threads = 1
            self._wd_sess = ort.InferenceSession(
                str(paths["wd_model"]),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            inp = self._wd_sess.get_inputs()[0]
            self._wd_input_name = inp.name
            if len(inp.shape) >= 2 and isinstance(inp.shape[1], int) and inp.shape[1] > 0:
                self._wd_size = int(inp.shape[1])
        return True

    def _run_stage1_clip_margin(self, image: Image.Image) -> float:
        x = preprocess_clip_image(image)
        outs = self._clip_sess.run(None, {self._clip_input_name: x})
        vec = next(o[0] for o in outs if o.ndim == 2 and o.shape[-1] == 512)
        vec = vec / (float(np.linalg.norm(vec)) + 1e-9)
        pos_sim = float((vec @ self._pos_embeds.T).max())
        neg_sim = float((vec @ self._neg_embeds.T).max())
        return pos_sim - neg_sim

    def _run_stage2_wd_probs(self, image: Image.Image) -> np.ndarray:
        x = preprocess_wd_image(image, size=self._wd_size)
        outs = self._wd_sess.run(None, {self._wd_input_name: x})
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

        if not self._ensure_stage1():
            return ImageCheckResult(
                matched=False,
                stage="unavailable",
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        clip_margin = self._run_stage1_clip_margin(cropped)
        if clip_margin < self.clip_gate:
            return ImageCheckResult(
                matched=False,
                stage="stage1_clip_reject",
                clip_margin=round(clip_margin, 4),
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                frames_checked=1,
            )

        if not self._ensure_stage2():
            return ImageCheckResult(
                matched=False,
                stage="unavailable",
                clip_margin=round(clip_margin, 4),
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                frames_checked=1,
            )

        probs = self._run_stage2_wd_probs(cropped)
        matched, wd_score, top_tag, veto = score_wd_probabilities(
            probs,
            self._wd_index,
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
            )
        return ImageCheckResult(
            matched=False,
            stage="stage2_wd_reject",
            clip_margin=round(clip_margin, 4),
            wd_score=round(wd_score, 4),
            top_tag=top_tag,
            latency_ms=elapsed_ms,
            frames_checked=1,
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
                )
            if res.stage == "unavailable":
                return res
            if best is None or (res.wd_score, res.clip_margin) > (best.wd_score, best.clip_margin):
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


def _is_replay_screen(screen: Any) -> bool:
    if screen is None:
        return True
    if type(screen).__name__ in _REPLAY_SCREEN_CLASSES:
        return True
    raw = getattr(screen, "raw", None)
    if raw is not None and type(raw).__name__ in _REPLAY_SCREEN_CLASSES:
        return True
    return False


def capture_screen_frame_rgb(screen: Any) -> Image.Image | None:
    """Capture one live screen frame strictly in memory (never writes screenshots to disk)."""
    if _is_replay_screen(screen):
        return None
    verify = getattr(screen, "verify", None)
    if callable(verify):
        verify()

    # 1. VisionScreen or custom screen exposing `capture_frame()`.
    cap = getattr(screen, "capture_frame", None)
    if callable(cap):
        result = cap()
        frame = result[0] if isinstance(result, tuple) else result
        return to_pil_rgb(frame)

    # 2. Live phone `screencap_bytes()` or `capture_frame_adb()` via `screen.phone` / `screen.raw.phone`.
    raw = getattr(screen, "raw", screen)
    phone = getattr(raw, "phone", None) or getattr(screen, "phone", None)
    if phone is not None:
        screencap_bytes = getattr(phone, "screencap_bytes", None)
        if callable(screencap_bytes):
            blob = screencap_bytes()
            if blob:
                from ..vision_screen import decode_screencap_bytes

                return to_pil_rgb(decode_screencap_bytes(blob))
        adb_bin = getattr(phone, "adb", None)
        serial = getattr(phone, "serial", "")
        if adb_bin and serial:
            from ..vision_screen import capture_frame_adb

            frame, _, _ = capture_frame_adb(Path(str(adb_bin)), str(serial), timeout=8.0)
            return to_pil_rgb(frame)
    return None


def check_live_screen_niche(
    screen: Any,
    *,
    brand: str,
    classifier: LocalImageNicheClassifier | None = None,
    frame_provider: Callable[[], Any] | None = None,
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
        frame = capture_screen_frame_rgb(screen)
    if frame is None:
        return ImageCheckResult(matched=False, stage="skipped")
    return clf.classify_frame(frame, brand=brand)


def download_models(model_dir: Path | str | None = None) -> dict[str, Path]:
    """Download the free public HuggingFace ONNX models atomically into ``model_dir``."""
    import requests

    target_dir = resolve_model_dir(model_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for repo, remote_path, local_name in MODEL_SPECS:
        dst = target_dir / local_name
        out[local_name] = dst
        if dst.is_file() and dst.stat().st_size > 100:
            log.info("niche_image: already cached %s (%.1f MB)", dst, dst.stat().st_size / 1e6)
            continue
        url = f"https://huggingface.co/{repo}/resolve/main/{remote_path}"
        tmp = dst.with_suffix(dst.suffix + ".part")
        log.info("niche_image: downloading %s -> %s", url, dst)
        with requests.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as handle:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        handle.write(chunk)
        tmp.replace(dst)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Free local CPU image niche check (VTubers Option 2).")
    parser.add_argument("--download", action="store_true", help="Download free HuggingFace ONNX weights locally.")
    parser.add_argument("--model-dir", default=None, help="Override local model cache directory.")
    parser.add_argument("--brand", default="vtubers", help="Brand name or id (default: vtubers).")
    parser.add_argument("--cropped", action="store_true", help="Treat input image(s) as already-cropped frames.")
    parser.add_argument("--check", nargs="*", default=(), help="Image file paths to classify.")
    args = parser.parse_args(argv)

    if args.download:
        paths = download_models(args.model_dir)
        for name, p in paths.items():
            print(f"OK {name}: {p} ({p.stat().st_size / 1e6:.1f} MB)")
        if not args.check:
            return 0

    clf = LocalImageNicheClassifier(model_dir=args.model_dir)
    for raw_path in args.check:
        res = clf.classify_frame(Path(raw_path), brand=args.brand, already_cropped=args.cropped)
        print(
            f"{raw_path}: matched={res.matched} stage={res.stage} reason={res.reason or '-'} "
            f"clip={res.clip_margin:+.3f} wd={res.wd_score:.3f} veto={res.veto_reason or '-'} "
            f"ms={res.latency_ms:.1f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

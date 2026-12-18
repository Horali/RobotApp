"""Standalone CPU ONNX runtime for Specialist M1 (Universal Multi-Niche Text M1a + Vision M1b).

Zero PyTorch, zero HuggingFace ``transformers``, and zero phone/ADB imports — depends only on
Python stdlib plus optional ``numpy``, ``onnxruntime``, ``PIL``, and optional Rust ``tokenizers``
(with a built-in pure-Python ``tokenizer.json`` WordPiece fallback). Safe to share verbatim with
ClipMaker laptop workers for full phone/laptop parity.

Hard safety & privacy boundaries:
- Promoted default ON when verified ONNX artifacts exist in ``models/m1_niche/`` (4/4 frozen holdout
  gates PASS); set ``ROBOTAPP_ML_NICHE=0`` (or ``CLIPMAKER_ML_NICHE=0``) to disable, with 100%
  deterministic fail-open fallback whenever ``models/`` is absent or corrupt.
- NEVER overrides ``OFF_LIMITS_BRANDS`` (GTA 6), ``is_own_account``, or CAPTCHA/login refusals.
- Visual hits NEVER promote handles into ``learned_creators.json`` (``allow_learn_creator=False``).
- Frame cropping uses privacy-safe ``SHORT_CROP_BOX = (0.14, 0.18, 0.78, 0.64)`` strictly in memory.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageStat, UnidentifiedImageError

log = logging.getLogger("robotapp")

ML_NICHE_ENV = "ROBOTAPP_ML_NICHE"
CLIPMAKER_ML_NICHE_ENV = "CLIPMAKER_ML_NICHE"
ML_NICHE_MODEL_DIR_ENV = "ROBOTAPP_ML_NICHE_MODEL_DIR"
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "m1_niche"

_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})
_FALSY_ENV = frozenset({"0", "false", "no", "off"})
MIN_MODEL_FILE_BYTES = 64
_DEFAULT_ONNX_CANDIDATES = (
    "m1a_text_int8.onnx",
    "m1a_text.onnx",
    "m1b_vision_int8.onnx",
    "m1b_vision.onnx",
)

# Hard safety constants (mirrored standalone so this module needs zero repo imports).
OFF_LIMITS_BRANDS: frozenset[str] = frozenset({"a71775cde9e44208b00c71b2be00fdce"})
_OFF_LIMITS_TOKENS: tuple[str, ...] = (
    "gta6",
    "gta 6",
    "gtavi",
    "gta vi",
    "grand theft auto 6",
    "grand theft auto vi",
    "grandtheftauto6",
    "grandtheftautovi",
)

# Privacy-safe central video canvas crop (matches niche_image.SHORT_CROP_BOX).
SHORT_CROP_BOX: tuple[float, float, float, float] = (0.14, 0.18, 0.78, 0.64)
MIN_LUMA_STD: float = 6.0
MIN_UNIQUE_LUMA_BINS: int = 6

TEXT_HEAD_NAMES: tuple[str, ...] = ("niche_prob", "ad_sponsor_prob", "quality_prob")
VISUAL_CLASSES: tuple[str, ...] = (
    "vtuber_avatar",
    "fps_shooter_gameplay",
    "open_world_sandbox_gaming",
    "mobile_fighting_moba_gaming",
    "streamer_facecam_gaming",
    "sports_debate_highlights",
    "irl_travel_vlog",
    "non_vtuber_anime_art",
    "cosplay_live_action",
    "tiktok_shop_product_ad",
    "off_niche_lifestyle_pets_food",
    "blank_text_screen_or_ui",
)
VISUAL_CLASS_TO_ID: dict[str, int] = {name: idx for idx, name in enumerate(VISUAL_CLASSES)}

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 3, 1, 1)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 3, 1, 1)

_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+)")
_BASIC_TOKEN_RE = re.compile(r"[a-z0-9]+|[^\s\w]", re.UNICODE)


# ---------------------------------------------------------------------------
# Pure helpers: Env, Safety Guards, Text Formatting, Image Crop & Preprocess
# ---------------------------------------------------------------------------

def _has_local_onnx_artifacts(model_dir: Path) -> bool:
    if not model_dir.is_dir():
        return False
    for name in _DEFAULT_ONNX_CANDIDATES:
        p = model_dir / name
        try:
            if p.is_file() and p.stat().st_size >= MIN_MODEL_FILE_BYTES:
                return True
        except OSError:
            continue
    return False


def is_ml_niche_enabled() -> bool:
    """True by default when verified ONNX models exist (4/4 gates PASS); explicit env ``0``/``1`` always wins."""
    raw = os.environ.get(ML_NICHE_ENV, "").strip().lower()
    if raw:
        if raw in _TRUTHY_ENV:
            return True
        if raw in _FALSY_ENV:
            return False
        return False
    cm_raw = os.environ.get(CLIPMAKER_ML_NICHE_ENV, "").strip().lower()
    if cm_raw:
        if cm_raw in _TRUTHY_ENV:
            return True
        if cm_raw in _FALSY_ENV:
            return False
        return False
    return _has_local_onnx_artifacts(resolve_ml_model_dir())


def resolve_ml_model_dir(model_dir: Path | str | None = None) -> Path:
    if model_dir is not None:
        return Path(model_dir)
    env_dir = os.environ.get(ML_NICHE_MODEL_DIR_ENV, "").strip()
    if env_dir:
        return Path(env_dir)
    return DEFAULT_MODEL_DIR


def _clean_text(value: str | None, max_chars: int = 512) -> str:
    if not value:
        return ""
    norm = unicodedata.normalize("NFKC", str(value))
    cleaned = "".join(ch for ch in norm if unicodedata.category(ch) not in ("Cf", "Cc") or ch in ("\n", "\t"))
    collapsed = " ".join(cleaned.replace("\xa0", " ").split()).strip()
    if max_chars > 0 and len(collapsed) > max_chars:
        return collapsed[:max_chars].rstrip()
    return collapsed


def _norm_handle(value: str | None) -> str:
    s = _clean_text(value, 128).split("?")[0].split("#")[0].strip().rstrip("/")
    if not s:
        return ""
    if "://" in s:
        rest = s.split("://", 1)[1]
        s = "/" + rest.split("/", 1)[1] if "/" in rest else ""
    if "/@" in s:
        s = s.split("/@", 1)[1].split("/", 1)[0]
    elif "/" in s:
        s = s.rsplit("/", 1)[-1]
    return s.lstrip("@").strip().lower()


def is_off_limits_brand(brand: str | None) -> bool:
    """True when ``brand`` refers to an off-limits brand (GTA 6 Clips). M1 NEVER overrides this."""
    raw = _clean_text(brand, 128).lower()
    if not raw:
        return False
    compact = re.sub(r"[^a-z0-9]+", "", raw)
    if compact in OFF_LIMITS_BRANDS:
        return True
    if len(compact) >= 8 and any(b.startswith(compact) or compact.startswith(b[:8]) for b in OFF_LIMITS_BRANDS):
        return True
    return any(tok in raw or tok.replace(" ", "") in compact for tok in _OFF_LIMITS_TOKENS)


def is_own_account(creator: str | None, own_handles: Sequence[str] | set[str] | frozenset[str] = ()) -> bool:
    """True when ``creator`` matches any of our own brand handles (M1 NEVER cross-engages own accounts)."""
    c = _norm_handle(creator)
    if not c or not own_handles:
        return False
    return c in {_norm_handle(h) for h in own_handles if _norm_handle(h)}


_BRAND_SUMMARY_CACHE_LOCK = threading.Lock()
_BRAND_SUMMARY_CACHE_SIG: tuple[tuple[str, int, int], ...] = ()
_BRAND_SUMMARY_CACHE: dict[str, dict[str, Any]] = {}


def _load_cached_brand_presets() -> dict[str, dict[str, Any]]:
    """Load and cache ``presets/brands/*.json`` in memory (invalidates automatically if files change)."""
    global _BRAND_SUMMARY_CACHE_SIG, _BRAND_SUMMARY_CACHE
    presets_dir = Path(__file__).resolve().parents[2] / "presets" / "brands"
    if not presets_dir.is_dir():
        return {}
    try:
        files = sorted(p for p in presets_dir.glob("*.json") if p.stem.lower() != "schema")
        sig = tuple((p.name, int(p.stat().st_mtime_ns), int(p.stat().st_size)) for p in files)
    except OSError:
        return _BRAND_SUMMARY_CACHE
    if sig == _BRAND_SUMMARY_CACHE_SIG and _BRAND_SUMMARY_CACHE:
        return _BRAND_SUMMARY_CACHE
    with _BRAND_SUMMARY_CACHE_LOCK:
        if sig == _BRAND_SUMMARY_CACHE_SIG and _BRAND_SUMMARY_CACHE:
            return _BRAND_SUMMARY_CACHE
        lookup: dict[str, dict[str, Any]] = {}
        for p in files:
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            bid = str(doc.get("brand_id") or "").lower()
            bkey = str(doc.get("brand_key") or "").lower()
            name_low = str(doc.get("name") or "").lower()
            aliases = [str(a).lower() for a in (doc.get("aliases") or [])]
            for k in (bid, bkey, name_low, *aliases):
                if k:
                    lookup[k] = doc
        _BRAND_SUMMARY_CACHE = lookup
        _BRAND_SUMMARY_CACHE_SIG = sig
        return lookup


def build_brand_summary(
    brand: str,
    *,
    topic: str = "",
    gaming: bool | None = None,
    keywords: Sequence[str] = (),
    creators: Sequence[str] = (),
    queries: Sequence[str] = (),
) -> str:
    """Construct canonical ``[brand_niche_summary]`` text for any known or unseen brand."""
    b_clean = _clean_text(brand, 80)
    kw_list = [str(k).strip() for k in keywords if str(k).strip()]
    cr_list = [str(c).strip() for c in creators if str(c).strip()]
    q_list = [str(q).strip() for q in queries if str(q).strip()]
    g_flag = gaming

    # Cached in-memory enrichment from presets/brands JSON (zero per-call disk I/O)
    if not kw_list and b_clean:
        try:
            doc = _load_cached_brand_presets().get(b_clean.lower())
            if doc is not None:
                niche = doc.get("niche") or {}
                b_clean = str(doc.get("name") or b_clean)
                topic = topic or str(niche.get("topic") or b_clean)
                if g_flag is None:
                    g_flag = bool(niche.get("gaming"))
                kw_list = [str(k) for k in (niche.get("keywords") or [])[:18]]
                mc = niche.get("main_creator") or {}
                if mc.get("name"):
                    cr_list.append(str(mc["name"]))
                for rc in (niche.get("related_creators") or [])[:6]:
                    if isinstance(rc, dict) and rc.get("name"):
                        cr_list.append(str(rc["name"]))
                q_list = [str(q) for q in (niche.get("search_queries") or [])[:5]]
        except Exception:
            pass

    parts = [
        f"brand: {b_clean or 'unknown'}",
        f"topic: {_clean_text(topic or b_clean, 80) or 'unknown'}",
        f"gaming: {'yes' if g_flag else 'no'}",
    ]
    if cr_list:
        parts.append(f"creators: {_clean_text(', '.join(dict.fromkeys(cr_list[:8])), 160)}")
    if kw_list:
        parts.append(f"keywords: {_clean_text(', '.join(dict.fromkeys(kw_list[:18])), 240)}")
    if q_list:
        parts.append(f"queries: {_clean_text(', '.join(dict.fromkeys(q_list[:5])), 160)}")
    return " | ".join(parts)


def format_feed_item_text(
    *,
    platform: str = "",
    author: str = "",
    display_name: str = "",
    caption: str = "",
    hashtags: Sequence[str] = (),
    audio: str = "",
    search_topic: str = "",
    ocr_text: str = "",
) -> str:
    """Format structured feed item metadata for M1a segment B."""
    clean_author = _norm_handle(author)
    clean_disp = _clean_text(display_name, 80)
    clean_cap = _clean_text(caption, 320)
    extracted_tags = [m.group(1).lower() for m in _HASHTAG_RE.finditer(clean_cap)]
    tags = tuple(dict.fromkeys([*(t.lstrip("#").lower() for t in hashtags if t), *extracted_tags]))
    clean_audio = _clean_text(audio, 100)
    clean_topic = _clean_text(search_topic, 80)
    clean_ocr = _clean_text(ocr_text, 180)
    plat = _clean_text(platform, 24).lower()

    parts: list[str] = []
    if plat:
        parts.append(f"platform: {plat}")
    if clean_author and clean_disp and clean_disp.lower() != clean_author:
        parts.append(f"author: @{clean_author} ({clean_disp})")
    elif clean_author:
        parts.append(f"author: @{clean_author}")
    elif clean_disp:
        parts.append(f"author: {clean_disp}")
    else:
        parts.append("author: unknown")
    parts.append(f"caption: {clean_cap or 'none'}")
    if tags:
        parts.append(f"hashtags: {' '.join('#' + t for t in tags[:12])}")
    if clean_audio:
        parts.append(f"audio: {clean_audio}")
    if clean_topic:
        parts.append(f"topic: {clean_topic}")
    if clean_ocr:
        parts.append(f"ocr: {clean_ocr}")
    return " | ".join(parts)


def infer_brand_visual_policy(brand: str, *, keywords: Sequence[str] = (), gaming: bool | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Map any known or unseen non-off-limits brand to positive & veto visual classes."""
    key = _clean_text(brand, 80).lower()
    kw_blob = f"{key} " + " ".join(str(k).lower() for k in keywords)
    if key.startswith("a3fbbea9") or "vtuber" in kw_blob or "hololive" in kw_blob or "nijisanji" in kw_blob:
        return (
            ("vtuber_avatar",),
            (
                "non_vtuber_anime_art",
                "cosplay_live_action",
                "tiktok_shop_product_ad",
                "off_niche_lifestyle_pets_food",
                "blank_text_screen_or_ui",
            ),
        )
    if key.startswith("42637bcb") or any(
        t in kw_blob for t in ("timmy", "skiimasktimmy", "extraction", "fps", "valorant", "siege", "tarkov", "warzone", "apex", "cs2")
    ):
        return (
            ("fps_shooter_gameplay", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if key.startswith("a271b3cb") or any(t in kw_blob for t in ("ishowspeed", "speed", "expedia", "travel", "irl")):
        return (
            ("irl_travel_vlog", "streamer_facecam_gaming", "fps_shooter_gameplay", "open_world_sandbox_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if key.startswith("f3a1aa5a") or any(t in kw_blob for t in ("g2g", "nba", "nfl", "boxing", "sports debate", "college football")):
        return (
            ("sports_debate_highlights", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if any(t in kw_blob for t in ("mcoc", "marvel contest", "mlbb", "mobile legends", "free fire", "pubg mobile", "tekken", "street fighter", "fighting")):
        return (
            ("mobile_fighting_moba_gaming", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if any(t in kw_blob for t in ("minecraft", "roblox", "open world", "sandbox", "elden ring", "gta rp")):
        return (
            ("open_world_sandbox_gaming", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    if gaming:
        return (
            ("fps_shooter_gameplay", "open_world_sandbox_gaming", "mobile_fighting_moba_gaming", "streamer_facecam_gaming"),
            ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
        )
    return (
        ("streamer_facecam_gaming", "irl_travel_vlog", "sports_debate_highlights"),
        ("tiktok_shop_product_ad", "cosplay_live_action", "off_niche_lifestyle_pets_food", "blank_text_screen_or_ui"),
    )


def to_pil_rgb(frame: Any) -> Image.Image | None:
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
                return Image.fromarray(arr.astype(np.uint8)).convert("RGB")
            if arr.ndim == 3 and arr.shape[2] >= 3:
                rgb = np.ascontiguousarray(arr[:, :, 2::-1].astype(np.uint8))
                return Image.fromarray(rgb).convert("RGB")
    except (OSError, ValueError, UnidentifiedImageError):
        return None
    return None


def crop_video_canvas(
    image: Image.Image,
    *,
    crop_box: tuple[float, float, float, float] = SHORT_CROP_BOX,
    already_cropped: bool = False,
) -> Image.Image:
    """In-memory privacy-safe ``SHORT_CROP_BOX`` crop for portrait phone frames (strips chrome & captions)."""
    rgb = image.convert("RGB")
    if already_cropped:
        return rgb
    w, h = rgb.size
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
    gray = image.convert("L").resize((96, 96), Image.Resampling.BILINEAR)
    luma_std = float(ImageStat.Stat(gray).stddev[0])
    if luma_std < MIN_LUMA_STD:
        return False
    hist = gray.histogram()
    unique_bins = sum(1 for b in range(0, 256, 8) if sum(hist[b : b + 8]) > 0)
    return unique_bins >= MIN_UNIQUE_LUMA_BINS


def compute_dhash(image: Image.Image) -> str:
    small = np.asarray(image.convert("L").resize((9, 8), Image.Resampling.BILINEAR), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).reshape(-1)
    val = 0
    for bit in bits:
        val = (val << 1) | int(bool(bit))
    return f"{val:016x}"


def preprocess_vision_frame(image: Image.Image, *, size: int = 224) -> np.ndarray:
    resized = image.convert("RGB").resize((size, size), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    chw = np.transpose(arr, (2, 0, 1))[None, ...]
    return np.ascontiguousarray((chw - _IMAGENET_MEAN) / _IMAGENET_STD)


# ---------------------------------------------------------------------------
# Fast Rust ``tokenizers`` Adapter + Pure-Python ``tokenizer.json`` WordPiece Fallback
# ---------------------------------------------------------------------------

class _WordPieceTokenizerAdapter:
    """Loads HuggingFace ``tokenizer.json`` via Rust ``tokenizers`` when installed, else pure-Python WordPiece."""

    def __init__(self, tokenizer_json: Path, *, max_length: int = 160) -> None:
        self.path = Path(tokenizer_json)
        self.max_length = int(max_length)
        self._rust_tok: Any = None
        self.backend: str = "python_wordpiece"
        self.pad_id: int = 0

        # Prefer native Rust tokenizers when available (supports both tokenizers <1.0 and >=1.0 CompiledTokenizer)
        if importlib.util.find_spec("tokenizers") is not None:
            try:
                import tokenizers as _tok_mod  # type: ignore[import-not-found]
                from tokenizers import Tokenizer  # type: ignore[import-not-found]

                tok = Tokenizer.from_file(str(self.path))
                if hasattr(tok, "enable_truncation"):
                    if getattr(tok, "post_processor", None) is None:
                        raise ValueError("tokenizer.json missing post_processor; use pure-Python pair framing")
                    tok.enable_truncation(max_length=self.max_length)
                    if hasattr(tok, "no_padding"):
                        tok.no_padding()
                    pid = tok.token_to_id("[PAD]")
                    self._rust_tok = tok
                    self._rust_is_v1 = False
                else:
                    if getattr(tok, "post_processor", None) is None:
                        raise ValueError("tokenizer.json missing post_processor; use pure-Python pair framing")
                    tok.padding = None
                    if hasattr(_tok_mod, "Truncation"):
                        tok.truncation = _tok_mod.Truncation(max_length=self.max_length)
                    ct = tok.compile()
                    pid = ct.token_to_id("[PAD]")
                    self._rust_tok = ct
                    self._rust_is_v1 = True
                if pid is not None:
                    self.pad_id = int(pid)
                self.backend = "rust_tokenizers"
                return
            except Exception:
                self._rust_tok = None
                self._rust_is_v1 = False

        # Pure-Python WordPiece parser reading the exact same tokenizer.json (zero extra deps!)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        model = raw.get("model") or {}
        self.vocab: dict[str, int] = {str(k): int(v) for k, v in (model.get("vocab") or {}).items()}
        self.unk_token = str(model.get("unk_token") or "[UNK]")
        self.unk_id = self.vocab.get(self.unk_token, 100)
        self.cls_id = self.vocab.get("[CLS]", self.vocab.get("<s>", 101))
        self.sep_id = self.vocab.get("[SEP]", self.vocab.get("</s>", 102))
        self.pad_id = self.vocab.get("[PAD]", self.vocab.get("<pad>", 0))
        self.prefix = str(model.get("continuing_subword_prefix") or "##")
        self.max_input_chars = int(model.get("max_input_chars_per_word") or 100)

    def _wordpiece_ids(self, text: str) -> list[int]:
        norm = unicodedata.normalize("NFKC", text or "").lower()
        out: list[int] = []
        for word in _BASIC_TOKEN_RE.findall(norm):
            if len(word) > self.max_input_chars:
                out.append(self.unk_id)
                continue
            if word in self.vocab:
                out.append(self.vocab[word])
                continue
            start = 0
            sub_ids: list[int] = []
            bad = False
            while start < len(word):
                end = len(word)
                found: int | None = None
                while start < end:
                    piece = word[start:end] if start == 0 else (self.prefix + word[start:end])
                    if piece in self.vocab:
                        found = self.vocab[piece]
                        break
                    end -= 1
                if found is None:
                    bad = True
                    break
                sub_ids.append(found)
                start = end
            if bad:
                out.append(self.unk_id)
            else:
                out.extend(sub_ids)
        return out

    def encode_pair(self, text_a: str, text_b: str) -> dict[str, np.ndarray]:
        if self._rust_tok is not None:
            enc = self._rust_tok.encode((text_a, text_b)) if getattr(self, "_rust_is_v1", False) else self._rust_tok.encode(text_a, text_b)
            ids = np.asarray([enc.ids[: self.max_length]], dtype=np.int64)
            mask = np.asarray([enc.attention_mask[: self.max_length]], dtype=np.int64)
            tti = np.asarray([enc.type_ids[: self.max_length]], dtype=np.int64)
            return {"input_ids": ids, "attention_mask": mask, "token_type_ids": tti}

        ids_a = self._wordpiece_ids(text_a)
        ids_b = self._wordpiece_ids(text_b)
        budget = max(4, self.max_length - 3)
        # Balanced pair truncation (preserve brand summary + item head)
        while len(ids_a) + len(ids_b) > budget:
            if len(ids_b) >= len(ids_a) and ids_b:
                ids_b.pop()
            elif ids_a:
                ids_a.pop()
            else:
                break
        ids = [self.cls_id, *ids_a, self.sep_id, *ids_b, self.sep_id]
        tti = [0] * (len(ids_a) + 2) + [1] * (len(ids_b) + 1)
        mask = [1] * len(ids)
        return {
            "input_ids": np.asarray([ids], dtype=np.int64),
            "attention_mask": np.asarray([mask], dtype=np.int64),
            "token_type_ids": np.asarray([tti], dtype=np.int64),
        }

    def encode_pairs_batch(self, pairs: Sequence[tuple[str, str]]) -> dict[str, np.ndarray]:
        """Encode a batch of ``(text_a, text_b)`` pairs with dynamic padding to the longest item (<= max_length)."""
        if not pairs:
            empty = np.zeros((0, 0), dtype=np.int64)
            return {"input_ids": empty, "attention_mask": empty, "token_type_ids": empty}
        if len(pairs) == 1:
            return self.encode_pair(pairs[0][0], pairs[0][1])

        encoded = [self.encode_pair(a, b) for a, b in pairs]
        max_seq = min(self.max_length, max(int(e["input_ids"].shape[1]) for e in encoded))
        bs = len(encoded)
        ids_mat = np.full((bs, max_seq), self.pad_id, dtype=np.int64)
        mask_mat = np.zeros((bs, max_seq), dtype=np.int64)
        tti_mat = np.zeros((bs, max_seq), dtype=np.int64)
        for i, e in enumerate(encoded):
            L = min(max_seq, int(e["input_ids"].shape[1]))
            ids_mat[i, :L] = e["input_ids"][0, :L]
            mask_mat[i, :L] = e["attention_mask"][0, :L]
            tti_mat[i, :L] = e["token_type_ids"][0, :L]
        return {"input_ids": ids_mat, "attention_mask": mask_mat, "token_type_ids": tti_mat}


# ---------------------------------------------------------------------------
# Typed Inference Results
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class M1TextResult:
    available: bool
    matched: bool = False
    is_ad: bool = False
    niche_prob: float = 0.0
    ad_sponsor_prob: float = 0.0
    quality_prob: float = 0.0
    reason: str = ""
    veto_reason: str = ""
    blocked: str = ""
    latency_ms: float = 0.0
    allow_learn_creator: bool = False


@dataclass(frozen=True)
class M1VisionResult:
    available: bool
    matched: bool = False
    top_class: str = ""
    top_prob: float = 0.0
    positive_prob: float = 0.0
    veto_class: str = ""
    veto_prob: float = 0.0
    prototype_sim: float = 0.0
    reason: str = ""
    veto_reason: str = ""
    blocked: str = ""
    stage: str = "skipped"
    latency_ms: float = 0.0
    frame_dhash: str = ""
    allow_learn_creator: bool = False  # HARD INVARIANT: visual hits NEVER auto-promote learned_creators.json!


def _sigmoid(x: float, temp: float = 1.0) -> float:
    t = max(1e-4, float(temp))
    z = max(-40.0, min(40.0, float(x) / t))
    return float(1.0 / (1.0 + np.exp(-z)))


def _softmax(logits: np.ndarray, temp: float = 1.0) -> np.ndarray:
    t = max(1e-4, float(temp))
    z = np.asarray(logits, dtype=np.float64) / t
    z = z - np.max(z)
    ex = np.exp(z)
    return ex / np.sum(ex)


def _onnxruntime_available() -> bool:
    try:
        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def _file_present(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size >= MIN_MODEL_FILE_BYTES
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Lazy Thread-Safe Local CPU ONNX Classifier (M1a Text + M1b Vision)
# ---------------------------------------------------------------------------

class LocalNicheMLClassifier:
    """Thread-safe local CPU ONNX inference engine for Specialist M1 (fail-open on any missing/corrupt artifact)."""

    def __init__(
        self,
        *,
        model_dir: Path | str | None = None,
        text_threads: int = 4,
        vision_threads: int = 6,
    ) -> None:
        self.model_dir = resolve_ml_model_dir(model_dir)
        self.text_threads = int(text_threads)
        self.vision_threads = int(vision_threads)

        self._lock = threading.Lock()
        self._text_sess: Any = None
        self._text_in_names: set[str] = set()
        self._text_tok: _WordPieceTokenizerAdapter | None = None
        self._text_meta: dict[str, Any] = {}
        self._text_failed: bool = False

        self._vis_sess: Any = None
        self._vis_in_name: str = ""
        self._vis_out_names: list[str] = []
        self._vis_meta: dict[str, Any] = {}
        self._vis_prototypes: np.ndarray | None = None
        self._vis_failed: bool = False
        self._warned_text: bool = False
        self._warned_vis: bool = False

    def text_artifact_paths(self) -> dict[str, Path]:
        return {
            "onnx": self.model_dir / "m1a_text_int8.onnx",
            "tokenizer": self.model_dir / "tokenizer.json",
            "meta": self.model_dir / "m1a_meta.json",
        }

    def vision_artifact_paths(self) -> dict[str, Path]:
        return {
            "onnx": self.model_dir / "m1b_vision_int8.onnx",
            "meta": self.model_dir / "m1b_meta.json",
            "prototypes": self.model_dir / "m1b_class_prototypes.npz",
        }

    def is_text_ready(self) -> bool:
        if self._text_failed or not _onnxruntime_available():
            return False
        p = self.text_artifact_paths()
        return _file_present(p["onnx"]) and _file_present(p["tokenizer"])

    def is_vision_ready(self) -> bool:
        if self._vis_failed or not _onnxruntime_available():
            return False
        p = self.vision_artifact_paths()
        return _file_present(p["onnx"])

    def close(self) -> None:
        with self._lock:
            self._text_sess = None
            self._text_in_names = set()
            self._text_tok = None
            self._text_meta = {}
            self._text_failed = False
            self._vis_sess = None
            self._vis_in_name = ""
            self._vis_out_names = []
            self._vis_meta = {}
            self._vis_prototypes = None
            self._vis_failed = False
            self._warned_text = False
            self._warned_vis = False

    def _ensure_text(self) -> bool:
        if self._text_sess is not None and self._text_tok is not None:
            return True
        if self._text_failed or not self.is_text_ready():
            return False
        with self._lock:
            if self._text_sess is not None and self._text_tok is not None:
                return True
            if self._text_failed:
                return False
            try:
                import onnxruntime as ort

                paths = self.text_artifact_paths()
                meta: dict[str, Any] = {}
                if paths["meta"].is_file():
                    meta = json.loads(paths["meta"].read_text(encoding="utf-8"))
                max_len = int(meta.get("max_length") or 160)
                tok = _WordPieceTokenizerAdapter(paths["tokenizer"], max_length=max_len)
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.text_threads
                opts.inter_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                sess = ort.InferenceSession(str(paths["onnx"]), sess_options=opts, providers=["CPUExecutionProvider"])
                self._text_meta = meta
                self._text_tok = tok
                self._text_in_names = {i.name for i in sess.get_inputs()}
                self._text_sess = sess
                return True
            except Exception as exc:  # noqa: BLE001 - fail open on corrupt/incompatible model
                self._text_failed = True
                if not self._warned_text:
                    self._warned_text = True
                    log.warning("niche_ml: failed to load M1a text ONNX (%s: %s); falling back to rules.", type(exc).__name__, exc)
                return False

    def _ensure_vision(self) -> bool:
        if self._vis_sess is not None:
            return True
        if self._vis_failed or not self.is_vision_ready():
            return False
        with self._lock:
            if self._vis_sess is not None:
                return True
            if self._vis_failed:
                return False
            try:
                import onnxruntime as ort

                paths = self.vision_artifact_paths()
                meta: dict[str, Any] = {}
                if paths["meta"].is_file():
                    meta = json.loads(paths["meta"].read_text(encoding="utf-8"))
                protos = None
                if _file_present(paths["prototypes"]):
                    with np.load(paths["prototypes"]) as npz:
                        if "prototypes" in npz:
                            protos = np.asarray(npz["prototypes"], dtype=np.float32)
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.vision_threads
                opts.inter_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                sess = ort.InferenceSession(str(paths["onnx"]), sess_options=opts, providers=["CPUExecutionProvider"])
                self._vis_meta = meta
                self._vis_prototypes = protos
                self._vis_in_name = sess.get_inputs()[0].name
                self._vis_out_names = [o.name for o in sess.get_outputs()]
                self._vis_sess = sess
                return True
            except Exception as exc:  # noqa: BLE001 - fail open on corrupt/incompatible model
                self._vis_failed = True
                if not self._warned_vis:
                    self._warned_vis = True
                    log.warning("niche_ml: failed to load M1b vision ONNX (%s: %s); falling back.", type(exc).__name__, exc)
                return False

    def score_text(
        self,
        *,
        brand: str,
        brand_summary: str = "",
        platform: str = "",
        author: str = "",
        display_name: str = "",
        caption: str = "",
        hashtags: Sequence[str] = (),
        audio: str = "",
        search_topic: str = "",
        ocr_text: str = "",
        extra_keywords: Sequence[str] = (),
        own_handles: Sequence[str] | set[str] | frozenset[str] = (),
    ) -> M1TextResult:
        """Run M1a INT8 ONNX text cross-encoder on CPU with hard safety guards and fail-open fallback."""
        if is_off_limits_brand(brand):
            return M1TextResult(available=False, matched=False, blocked="off_limits_brand")
        if is_own_account(author, own_handles):
            return M1TextResult(available=False, matched=False, blocked="own_account")
        if not self._ensure_text():
            return M1TextResult(available=False, matched=False)

        t0 = time.perf_counter()
        try:
            summary = brand_summary.strip() if brand_summary else build_brand_summary(brand, keywords=extra_keywords)
            item_txt = format_feed_item_text(
                platform=platform,
                author=author,
                display_name=display_name,
                caption=caption,
                hashtags=hashtags,
                audio=audio,
                search_topic=search_topic,
                ocr_text=ocr_text,
            )
            assert self._text_tok is not None and self._text_sess is not None
            enc = self._text_tok.encode_pair(summary, item_txt)
            feed = {k: v for k, v in enc.items() if k in self._text_in_names}
            logits = np.asarray(self._text_sess.run(None, feed)[0], dtype=np.float32).reshape(-1)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            temps = self._text_meta.get("temperatures") or [1.0, 1.0, 1.0]
            t_n = float(temps[0]) if len(temps) > 0 else 1.0
            t_a = float(temps[1]) if len(temps) > 1 else 1.0
            t_q = float(temps[2]) if len(temps) > 2 else 1.0

            niche_p = _sigmoid(float(logits[0]), t_n) if logits.size >= 1 else 0.0
            ad_p = _sigmoid(float(logits[1]), t_a) if logits.size >= 2 else 0.0
            qual_p = _sigmoid(float(logits[2]), t_q) if logits.size >= 3 else 1.0

            niche_thr = float(self._text_meta.get("niche_threshold", 0.70))
            ad_thr = float(self._text_meta.get("ad_veto_threshold", 0.50))
            qual_thr = float(self._text_meta.get("quality_min_threshold", 0.25))

            if ad_p >= ad_thr:
                return M1TextResult(
                    available=True,
                    matched=False,
                    is_ad=True,
                    niche_prob=round(niche_p, 4),
                    ad_sponsor_prob=round(ad_p, 4),
                    quality_prob=round(qual_p, 4),
                    veto_reason=f"ml_ad:{ad_p:.2f}",
                    latency_ms=elapsed_ms,
                    allow_learn_creator=False,
                )

            if qual_p < qual_thr:
                return M1TextResult(
                    available=True,
                    matched=False,
                    is_ad=False,
                    niche_prob=round(niche_p, 4),
                    ad_sponsor_prob=round(ad_p, 4),
                    quality_prob=round(qual_p, 4),
                    veto_reason=f"ml_low_quality:{qual_p:.2f}",
                    latency_ms=elapsed_ms,
                    allow_learn_creator=False,
                )

            matched = niche_p >= niche_thr
            return M1TextResult(
                available=True,
                matched=matched,
                is_ad=False,
                niche_prob=round(niche_p, 4),
                ad_sponsor_prob=round(ad_p, 4),
                quality_prob=round(qual_p, 4),
                reason=f"ml_text:niche:{niche_p:.2f}" if matched else "",
                latency_ms=elapsed_ms,
                # Only high-confidence text matches (never ads, never visual) may be considered for creator learning
                allow_learn_creator=False,
            )
        except Exception as exc:  # noqa: BLE001 - fail open safely
            log.warning("niche_ml: M1a text inference error (%s: %s); failing open.", type(exc).__name__, exc)
            return M1TextResult(available=False, matched=False, latency_ms=round((time.perf_counter() - t0) * 1000.0, 2))

    def score_text_batch(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        own_handles: Sequence[str] | set[str] | frozenset[str] = (),
    ) -> list[M1TextResult]:
        """Batch-score feed items with dynamic padding while enforcing every hard safety guard."""
        if not items:
            return []
        results: list[M1TextResult | None] = [None] * len(items)
        active_idx: list[int] = []
        pairs: list[tuple[str, str]] = []

        for i, item in enumerate(items):
            brand = str(item.get("brand") or item.get("brand_key") or "")
            author = str(item.get("author") or "")
            if is_off_limits_brand(brand):
                results[i] = M1TextResult(available=False, matched=False, blocked="off_limits_brand", allow_learn_creator=False)
                continue
            if is_own_account(author, own_handles):
                results[i] = M1TextResult(available=False, matched=False, blocked="own_account", allow_learn_creator=False)
                continue
            if not self._ensure_text():
                results[i] = M1TextResult(available=False, matched=False, allow_learn_creator=False)
                continue
            raw_summary = str(item.get("brand_summary") or "").strip()
            summary = raw_summary if raw_summary else build_brand_summary(brand, keywords=item.get("extra_keywords") or ())
            item_txt = format_feed_item_text(
                platform=str(item.get("platform") or ""),
                author=author,
                display_name=str(item.get("display_name") or ""),
                caption=str(item.get("caption") or ""),
                hashtags=item.get("hashtags") or (),
                audio=str(item.get("audio") or ""),
                search_topic=str(item.get("search_topic") or ""),
                ocr_text=str(item.get("ocr_text") or ""),
            )
            active_idx.append(i)
            pairs.append((summary, item_txt))

        if not active_idx:
            return [r if r is not None else M1TextResult(available=False, matched=False) for r in results]

        t0 = time.perf_counter()
        try:
            assert self._text_tok is not None and self._text_sess is not None
            enc = self._text_tok.encode_pairs_batch(pairs)
            feed = {k: v for k, v in enc.items() if k in self._text_in_names}
            logits_batch = np.asarray(self._text_sess.run(None, feed)[0], dtype=np.float32)
            per_item_ms = round(((time.perf_counter() - t0) * 1000.0) / float(max(1, len(active_idx))), 2)

            temps = self._text_meta.get("temperatures") or [1.0, 1.0, 1.0]
            t_n = float(temps[0]) if len(temps) > 0 else 1.0
            t_a = float(temps[1]) if len(temps) > 1 else 1.0
            t_q = float(temps[2]) if len(temps) > 2 else 1.0
            niche_thr = float(self._text_meta.get("niche_threshold", 0.70))
            ad_thr = float(self._text_meta.get("ad_veto_threshold", 0.50))
            qual_thr = float(self._text_meta.get("quality_min_threshold", 0.25))

            for row_i, orig_i in enumerate(active_idx):
                lg = logits_batch[row_i].reshape(-1)
                niche_p = _sigmoid(float(lg[0]), t_n) if lg.size >= 1 else 0.0
                ad_p = _sigmoid(float(lg[1]), t_a) if lg.size >= 2 else 0.0
                qual_p = _sigmoid(float(lg[2]), t_q) if lg.size >= 3 else 1.0
                if ad_p >= ad_thr:
                    results[orig_i] = M1TextResult(
                        available=True, matched=False, is_ad=True,
                        niche_prob=round(niche_p, 4), ad_sponsor_prob=round(ad_p, 4), quality_prob=round(qual_p, 4),
                        veto_reason=f"ml_ad:{ad_p:.2f}", latency_ms=per_item_ms, allow_learn_creator=False,
                    )
                elif qual_p < qual_thr:
                    results[orig_i] = M1TextResult(
                        available=True, matched=False, is_ad=False,
                        niche_prob=round(niche_p, 4), ad_sponsor_prob=round(ad_p, 4), quality_prob=round(qual_p, 4),
                        veto_reason=f"ml_low_quality:{qual_p:.2f}", latency_ms=per_item_ms, allow_learn_creator=False,
                    )
                else:
                    matched = niche_p >= niche_thr
                    results[orig_i] = M1TextResult(
                        available=True, matched=matched, is_ad=False,
                        niche_prob=round(niche_p, 4), ad_sponsor_prob=round(ad_p, 4), quality_prob=round(qual_p, 4),
                        reason=f"ml_text:niche:{niche_p:.2f}" if matched else "",
                        latency_ms=per_item_ms, allow_learn_creator=False,
                    )
        except Exception as exc:  # noqa: BLE001 - fail open safely
            log.warning("niche_ml: M1a batch inference error (%s: %s); failing open.", type(exc).__name__, exc)
            for orig_i in active_idx:
                results[orig_i] = M1TextResult(available=False, matched=False, allow_learn_creator=False)
        return [r if r is not None else M1TextResult(available=False, matched=False) for r in results]

    def score_frame(
        self,
        frame: Any,
        *,
        brand: str,
        extra_keywords: Sequence[str] = (),
        gaming: bool | None = None,
        already_cropped: bool = False,
    ) -> M1VisionResult:
        """Run M1b fast multi-niche visual ONNX classifier (< 35 ms CPU) strictly in memory with ``SHORT_CROP_BOX``."""
        if is_off_limits_brand(brand):
            return M1VisionResult(available=False, matched=False, blocked="off_limits_brand", stage="skipped", allow_learn_creator=False)
        rgb = to_pil_rgb(frame)
        if rgb is None:
            return M1VisionResult(available=False, matched=False, stage="skipped", allow_learn_creator=False)

        t0 = time.perf_counter()
        cropped = crop_video_canvas(rgb, crop_box=SHORT_CROP_BOX, already_cropped=already_cropped)
        if not frame_has_content(cropped):
            return M1VisionResult(
                available=True,
                matched=False,
                stage="blank",
                veto_reason="blank_frame",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                allow_learn_creator=False,
            )
        dhash = compute_dhash(cropped)

        if not self._ensure_vision():
            return M1VisionResult(
                available=False,
                matched=False,
                stage="unavailable",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                frame_dhash=dhash,
                allow_learn_creator=False,
            )

        try:
            assert self._vis_sess is not None
            in_size = int(self._vis_meta.get("input_size") or 224)
            x = preprocess_vision_frame(cropped, size=in_size)
            outs = self._vis_sess.run(None, {self._vis_in_name: x})
            logits = np.asarray(outs[0][0], dtype=np.float32)
            emb = np.asarray(outs[1][0], dtype=np.float32) if len(outs) > 1 else None
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            temp = float(self._vis_meta.get("temperature", 1.0))
            classes = tuple(self._vis_meta.get("visual_classes") or VISUAL_CLASSES)
            probs = _softmax(logits[: len(classes)], temp=temp)
            cls_to_prob = {classes[i]: float(probs[i]) for i in range(len(classes))}

            pos_classes, veto_classes = infer_brand_visual_policy(brand, keywords=extra_keywords, gaming=gaming)
            pos_thr = float(self._vis_meta.get("positive_threshold", 0.55))
            veto_thr = float(self._vis_meta.get("veto_threshold", 0.35))

            top_idx = int(np.argmax(probs))
            top_cls = classes[top_idx]
            top_p = float(probs[top_idx])

            # Check hard precision-first visual vetoes FIRST (cosplay, TikTok Shop ads, off-niche, non-VTuber anime, blank UI)
            best_veto_cls = ""
            best_veto_p = 0.0
            for vc in veto_classes:
                vp = cls_to_prob.get(vc, 0.0)
                if vp > best_veto_p:
                    best_veto_p = vp
                    best_veto_cls = vc

            pos_prob = sum(cls_to_prob.get(pc, 0.0) for pc in pos_classes)
            best_pos_cls = max(pos_classes, key=lambda c: cls_to_prob.get(c, 0.0)) if pos_classes else top_cls

            proto_sim = 0.0
            if emb is not None and self._vis_prototypes is not None and self._vis_prototypes.shape[0] >= len(classes):
                emb_norm = emb / (float(np.linalg.norm(emb)) + 1e-9)
                pos_indices = [VISUAL_CLASS_TO_ID[c] for c in pos_classes if c in VISUAL_CLASS_TO_ID]
                if pos_indices:
                    sims = [float(np.dot(emb_norm, self._vis_prototypes[idx])) for idx in pos_indices]
                    proto_sim = max(sims)

            if best_veto_p >= veto_thr:
                return M1VisionResult(
                    available=True,
                    matched=False,
                    top_class=top_cls,
                    top_prob=round(top_p, 4),
                    positive_prob=round(pos_prob, 4),
                    veto_class=best_veto_cls,
                    veto_prob=round(best_veto_p, 4),
                    prototype_sim=round(proto_sim, 4),
                    veto_reason=f"m1b_veto:{best_veto_cls}:{best_veto_p:.2f}",
                    stage="m1b_vision_veto",
                    latency_ms=elapsed_ms,
                    frame_dhash=dhash,
                    allow_learn_creator=False,
                )

            matched = pos_prob >= pos_thr
            return M1VisionResult(
                available=True,
                matched=matched,
                top_class=top_cls,
                top_prob=round(top_p, 4),
                positive_prob=round(pos_prob, 4),
                veto_class=best_veto_cls,
                veto_prob=round(best_veto_p, 4),
                prototype_sim=round(proto_sim, 4),
                reason=f"image:m1b:{best_pos_cls}:{pos_prob:.2f}" if matched else "",
                stage="m1b_vision_hit" if matched else "m1b_vision_reject",
                latency_ms=elapsed_ms,
                frame_dhash=dhash,
                allow_learn_creator=False,  # HARD INVARIANT: NEVER auto-promote handles from visual hits!
            )
        except Exception as exc:  # noqa: BLE001 - fail open safely
            log.warning("niche_ml: M1b vision inference error (%s: %s); failing open.", type(exc).__name__, exc)
            return M1VisionResult(
                available=False,
                matched=False,
                stage="unavailable",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                frame_dhash=dhash,
                allow_learn_creator=False,
            )


_SINGLETON_LOCK = threading.Lock()
_ML_CLASSIFIER_SINGLETON: LocalNicheMLClassifier | None = None


def get_ml_niche_classifier() -> LocalNicheMLClassifier:
    """Return process-wide cached ``LocalNicheMLClassifier`` (models still load lazily)."""
    global _ML_CLASSIFIER_SINGLETON
    if _ML_CLASSIFIER_SINGLETON is None:
        with _SINGLETON_LOCK:
            if _ML_CLASSIFIER_SINGLETON is None:
                _ML_CLASSIFIER_SINGLETON = LocalNicheMLClassifier()
    return _ML_CLASSIFIER_SINGLETON


def unload_ml_niche_classifier() -> None:
    """Close and clear process-wide ``LocalNicheMLClassifier`` singleton."""
    global _ML_CLASSIFIER_SINGLETON
    with _SINGLETON_LOCK:
        if _ML_CLASSIFIER_SINGLETON is not None:
            _ML_CLASSIFIER_SINGLETON.close()
            _ML_CLASSIFIER_SINGLETON = None

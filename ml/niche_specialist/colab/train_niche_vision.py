"""Specialist M1b — Fast Multi-Niche Visual Classifier Colab GPU Trainer & INT8 ONNX Exporter (Round 2).

Trained on Google Colab G4 (96GB Blackwell) / H100 with bf16 + tf32:
- Downloads public HTTPS thumbnails listed in ``train_vision.jsonl`` / ``val_vision.jsonl``
  into ``MyDrive/ClipMaker_ML/m1_niche/datasets/vision_cache/`` (resumable, bounded timeouts,
  privacy-safe ``SHORT_CROP_BOX`` cropping when needed, synthetic TikTok Shop banner /
  blank-screen augmentation for minority veto classes).
- Round-2 accuracy & representation upgrades (target: ``>= 0.78+`` 12-class val accuracy while
  keeping ``MobileNetV3-Large`` INT8 ``< 5 ms`` solo CPU!):
  1. Strong augmentations: ``RandomResizedCrop``, ``RandomHorizontalFlip``, ``RandAugment``,
     ``ColorJitter``, and ``RandomErasing``.
  2. Square-root class-balanced ``WeightedRandomSampler`` + smoothly clamped effective class weights.
  3. 20 epochs with linear warmup + ``CosineAnnealingLR``, differential LR (backbone vs heads),
     and Exponential Moving Average (EMA) weights.
  4. Optional GPU Vision Teacher Distillation (``convnext_base`` / ``convnext_large`` via
     ``torchvision`` or ``google/siglip-*`` via ``transformers``) distilling BOTH 12-class soft
     logits AND L2-normalized visual embeddings into ``MobileNetV3-Large``.
  5. Trained ``visual_embed`` head via supervised cosine-prototype loss + teacher cosine alignment
     (fixes Round-1 bug where ``embed_head`` had zero gradient!).
  6. Validation-calibrated temperature, ``positive_threshold``, and ``veto_threshold``.
- Mandatory PyTorch 2.9 ONNX export fix: ``torch.onnx.export(..., opset_version=17, dynamo=False)``
  with ``except TypeError:`` fallback, followed by INT8 dynamic quantization + CPU latency audit.

Pure-NumPy preprocessing, calibration, threshold tuning, and class-weight helpers import cleanly without PyTorch.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import io
import json
import math
import random
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.niche_specialist import SHORT_CROP_BOX, VISUAL_CLASS_TO_ID, VISUAL_CLASSES, VISUAL_EMBED_DIM
from ml.niche_specialist.colab.train_niche_text import export_onnx_legacy_safe
from ml.niche_specialist.schema import infer_visual_classes_for_brand, read_jsonl

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)
VISION_INPUT_SIZE = 224


# ---------------------------------------------------------------------------
# Pure-NumPy Vision Preprocessing, Class Weights, Metrics & Calibration
# ---------------------------------------------------------------------------

def apply_short_crop_box(
    image: Image.Image,
    *,
    crop_box: tuple[float, float, float, float] = SHORT_CROP_BOX,
    already_cropped: bool = False,
) -> Image.Image:
    """Apply privacy-safe ``SHORT_CROP_BOX`` `(0.14, 0.18, 0.78, 0.64)` to portrait phone captures in memory."""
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


def preprocess_m1b_image(image: Image.Image, *, size: int = VISION_INPUT_SIZE) -> np.ndarray:
    """Resize RGB image to ``size x size`` and ImageNet-normalize to ``[1, 3, H, W]`` float32."""
    resized = image.convert("RGB").resize((size, size), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    chw = np.transpose(arr, (2, 0, 1))
    norm = (chw - IMAGENET_MEAN) / IMAGENET_STD
    return np.ascontiguousarray(norm[None, ...])


def softmax_numpy(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    t = max(1e-4, float(temperature))
    x = np.asarray(logits, dtype=np.float64) / t
    x = x - np.max(x, axis=-1, keepdims=True)
    ex = np.exp(x)
    return ex / np.sum(ex, axis=-1, keepdims=True)


def compute_effective_class_weights(
    label_ids: Sequence[int],
    num_classes: int = len(VISUAL_CLASSES),
    beta: float = 0.99,
    min_weight: float = 0.5,
    max_weight: float = 3.0,
) -> list[float]:
    """Compute smoothly clamped effective-number class weights for balanced 12-class CE loss."""
    cnt = Counter(int(y) for y in label_ids)
    raw = []
    for c in range(num_classes):
        n = max(1, cnt.get(c, 0))
        eff = (1.0 - (beta ** n)) / (1.0 - beta) if beta < 1.0 else float(n)
        raw.append(1.0 / max(1e-8, eff))
    mean_w = sum(raw) / float(len(raw))
    normed = [max(min_weight, min(max_weight, w / mean_w)) for w in raw]
    renorm = sum(normed) / float(len(normed))
    return [round(w / renorm, 5) for w in normed]


def compute_sampler_weights(label_ids: Sequence[int], *, power: float = 0.5) -> list[float]:
    """Return per-sample inverse-frequency^power weights for square-root class-balanced sampling."""
    cnt = Counter(int(y) for y in label_ids)
    p = max(0.0, min(1.0, float(power)))
    return [1.0 / (max(1, cnt[int(y)]) ** p) for y in label_ids]


def compute_vision_multiclass_metrics(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    *,
    class_names: Sequence[str] = VISUAL_CLASSES,
) -> dict[str, Any]:
    """Compute 12-class top-1 accuracy, present-class Macro-F1, and per-class F1 (zero sklearn dep)."""
    yt = np.asarray(y_true, dtype=np.int64).reshape(-1)
    yp = np.asarray(y_pred, dtype=np.int64).reshape(-1)
    n = len(yt)
    acc = float(np.mean(yt == yp)) if n > 0 else 0.0
    per_class: dict[str, dict[str, Any]] = {}
    present_f1s: list[float] = []
    for cid, cname in enumerate(class_names):
        tp = int(np.sum((yt == cid) & (yp == cid)))
        fp = int(np.sum((yt != cid) & (yp == cid)))
        fn = int(np.sum((yt == cid) & (yp != cid)))
        support = tp + fn
        prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        per_class[cname] = {
            "support": support,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }
        if support > 0:
            present_f1s.append(f1)
    macro_f1 = (sum(present_f1s) / float(len(present_f1s))) if present_f1s else 0.0
    return {
        "count": n,
        "accuracy": round(acc, 4),
        "macro_f1": round(macro_f1, 4),
        "present_classes": len(present_f1s),
        "per_class": per_class,
    }


def fit_multiclass_temperature(val_logits: np.ndarray, val_labels: Sequence[int]) -> float:
    lg = np.asarray(val_logits, dtype=np.float64)
    y = np.asarray(val_labels, dtype=np.int64)
    if len(y) == 0:
        return 1.0

    def _nll(t: float) -> float:
        p = softmax_numpy(lg, temperature=t)
        pt = np.clip(p[np.arange(len(y)), y], 1e-12, 1.0)
        return float(-np.mean(np.log(pt)))

    grid = np.exp(np.linspace(math.log(0.25), math.log(5.0), 41))
    losses = [_nll(float(t)) for t in grid]
    best_i = int(np.argmin(losses))
    lo = float(grid[max(0, best_i - 1)])
    hi = float(grid[min(len(grid) - 1, best_i + 1)])
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    for _ in range(28):
        c = hi - phi * (hi - lo)
        d = lo + phi * (hi - lo)
        if _nll(c) < _nll(d):
            hi = d
        else:
            lo = c
    return round(0.5 * (lo + hi), 5)


def calibrate_vision_thresholds(
    val_probs: np.ndarray,
    val_rows: Sequence[Mapping[str, Any]],
    *,
    class_names: Sequence[str] = VISUAL_CLASSES,
    max_veto_fp_rate: float = 0.02,
) -> dict[str, Any]:
    """Select precision-first ``positive_threshold`` and ``veto_threshold`` on calibrated validation probabilities."""
    probs = np.asarray(val_probs, dtype=np.float64)
    if probs.size == 0 or not val_rows:
        return {"positive_threshold": 0.55, "veto_threshold": 0.35, "val_binary_f1": 0.0, "val_veto_fpr": 0.0}

    cls_idx = {name: i for i, name in enumerate(class_names)}
    pos_scores: list[float] = []
    veto_scores: list[float] = []
    y_true: list[int] = []
    is_veto: list[bool] = []
    for i, r in enumerate(val_rows):
        bkey = str(r.get("brand_key") or "a3fbbea9")
        pos_cls, veto_cls = infer_visual_classes_for_brand(bkey)
        p_pos = sum(float(probs[i, cls_idx[c]]) for c in pos_cls if c in cls_idx)
        p_veto = max((float(probs[i, cls_idx[c]]) for c in veto_cls if c in cls_idx), default=0.0)
        pos_scores.append(p_pos)
        veto_scores.append(p_veto)
        y_true.append(1 if int(r.get("niche_label", 0)) else 0)
        is_veto.append(bool(r.get("is_veto", False)) or int(r.get("niche_label", 0)) == 0)

    ps = np.asarray(pos_scores, dtype=np.float64)
    vs = np.asarray(veto_scores, dtype=np.float64)
    yt = np.asarray(y_true, dtype=np.int64)
    iv = np.asarray(is_veto, dtype=bool)
    veto_n = int(np.sum(iv))

    best_feasible: dict[str, Any] | None = None
    best_fallback: dict[str, Any] | None = None
    for p_thr in (0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75):
        for v_thr in (0.25, 0.30, 0.35, 0.40, 0.45):
            pred = ((ps >= p_thr) & (vs < v_thr)).astype(np.int64)
            tp = int(np.sum((yt == 1) & (pred == 1)))
            fp = int(np.sum((yt == 0) & (pred == 1)))
            fn = int(np.sum((yt == 1) & (pred == 0)))
            prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
            rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
            f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
            v_fpr = int(np.sum(iv & (pred == 1))) / float(veto_n) if veto_n > 0 else 0.0
            cand = {
                "positive_threshold": p_thr,
                "veto_threshold": v_thr,
                "val_binary_f1": round(f1, 4),
                "val_binary_precision": round(prec, 4),
                "val_binary_recall": round(rec, 4),
                "val_veto_fpr": round(v_fpr, 5),
            }
            if best_fallback is None or (f1 - 2.0 * v_fpr) > (best_fallback["val_binary_f1"] - 2.0 * best_fallback["val_veto_fpr"]):
                best_fallback = cand
            if v_fpr <= max_veto_fp_rate:
                if best_feasible is None or f1 > best_feasible["val_binary_f1"]:
                    best_feasible = cand
    return best_feasible or best_fallback or {"positive_threshold": 0.55, "veto_threshold": 0.35, "val_binary_f1": 0.0, "val_veto_fpr": 0.0}


# ---------------------------------------------------------------------------
# Colab-Side Public Image Downloader & Minority Veto Augmentation
# ---------------------------------------------------------------------------

def _download_one_image(row: Mapping[str, Any], cache_dir: Path, timeout_s: float = 10.0) -> tuple[str, Path | None]:
    import requests

    sid = str(row["sample_id"])
    dest = cache_dir / f"{sid}.jpg"
    if dest.is_file() and dest.stat().st_size > 256:
        return sid, dest
    url = str(row.get("image_url") or "").strip()
    if not url.startswith("https://"):
        return sid, None
    try:
        r = requests.get(url, headers={"User-Agent": "RobotApp-M1-ColabVision/2.0"}, timeout=timeout_s)
        if r.status_code != 200 or len(r.content) < 512:
            return sid, None
        with Image.open(io.BytesIO(r.content)) as im:
            rgb = apply_short_crop_box(im, already_cropped=bool(row.get("already_cropped", True)))
            rgb = rgb.resize((256, 256), Image.Resampling.BILINEAR)
            tmp = dest.with_suffix(".tmp.jpg")
            rgb.save(tmp, format="JPEG", quality=88)
            tmp.replace(dest)
        return sid, dest
    except Exception:
        return sid, None


def download_vision_dataset(
    rows: Sequence[Mapping[str, Any]],
    cache_dir: Path,
    *,
    max_workers: int = 16,
    max_images: int = 0,
) -> list[dict[str, Any]]:
    """Download public thumbnails concurrently to Drive cache; returns rows with verified local cached paths."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    subset = list(rows[:max_images]) if max_images > 0 else list(rows)
    resolved: dict[str, Path] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_download_one_image, r, cache_dir) for r in subset]
        for fut in concurrent.futures.as_completed(futs):
            sid, path = fut.result()
            if path is not None:
                resolved[sid] = path
    ready: list[dict[str, Any]] = []
    for r in subset:
        sid = str(r["sample_id"])
        if sid in resolved:
            rec = dict(r)
            rec["cached_path"] = str(resolved[sid])
            ready.append(rec)
    return ready


def synthesize_veto_augmentations(
    base_rows: Sequence[Mapping[str, Any]],
    aug_dir: Path,
    *,
    ad_target: int = 450,
    blank_target: int = 350,
    seed: int = 42,
    tag_prefix: str = "synth",
) -> list[dict[str, Any]]:
    """Augment minority ``tiktok_shop_product_ad`` and ``blank_text_screen_or_ui`` classes deterministically on Colab."""
    rng = random.Random(seed)
    aug_dir.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []

    # 1. Synthetic TikTok Shop product-card / promo banner overlays on real frames
    if base_rows and ad_target > 0:
        badge_colors = ((230, 35, 55), (255, 95, 25), (20, 165, 95), (210, 40, 120))
        card_colors = ((255, 200, 20), (255, 245, 220), (255, 165, 35), (245, 245, 248))
        for idx in range(ad_target):
            src = rng.choice(base_rows)
            dest = aug_dir / f"{tag_prefix}_ad_{idx:04d}.jpg"
            if not dest.is_file():
                try:
                    with Image.open(src["cached_path"]) as im:
                        canvas = im.convert("RGB").resize((256, 256), Image.Resampling.BILINEAR)
                    draw = ImageDraw.Draw(canvas)
                    bc = rng.choice(badge_colors)
                    cc = rng.choice(card_colors)
                    y_card = rng.randint(168, 192)
                    draw.rectangle([(10, y_card), (246, 248)], fill=cc)
                    draw.rectangle([(14, 14), (rng.randint(135, 185), 50)], fill=bc)
                    draw.text(
                        (22, 24),
                        rng.choice(("SHOP NOW -60%", "TIKTOK SHOP", "SPONSORED AD", "FLASH DEAL", "PAID PROMO")),
                        fill=(255, 255, 255),
                    )
                    draw.text(
                        (22, y_card + 18),
                        rng.choice(("Tap Yellow Basket", "Keranjang Kuning", "Free Shipping $9.99", "Use Code SAVE30")),
                        fill=(20, 20, 20),
                    )
                    canvas.save(dest, format="JPEG", quality=88)
                except Exception:
                    continue
            out.append({
                "sample_id": f"{tag_prefix}_ad_{idx:04d}",
                "group_id": f"{tag_prefix}_ad_grp_{idx:04d}",
                "brand_key": "a3fbbea9",
                "visual_class": "tiktok_shop_product_ad",
                "visual_class_id": VISUAL_CLASS_TO_ID["tiktok_shop_product_ad"],
                "niche_label": 0,
                "is_veto": True,
                "source": "colab_synth_ad_overlay",
                "cached_path": str(dest),
            })

    # 2. Synthetic blank / loading / plain-text-on-solid-background / app-UI screens
    for idx in range(blank_target):
        dest = aug_dir / f"{tag_prefix}_blank_{idx:04d}.jpg"
        if not dest.is_file():
            bg = rng.choice(((10, 10, 12), (245, 245, 248), (25, 32, 48), (0, 0, 0), (36, 36, 42), (228, 232, 238)))
            canvas = Image.new("RGB", (256, 256), bg)
            draw = ImageDraw.Draw(canvas)
            fg = (230, 230, 230) if sum(bg) < 300 else (30, 30, 30)
            mode = idx % 4
            if mode == 0:
                draw.ellipse([(104, 104), (152, 152)], outline=fg, width=4)
            elif mode == 1:
                draw.text((44, 118), rng.choice(("Loading...", "No internet", "Retry", "Please wait", "Buffering")), fill=fg)
            elif mode == 2:
                # App dialog / skeleton UI bars
                draw.rectangle([(28, 72), (228, 184)], outline=fg, width=2)
                draw.rectangle([(44, 96), (188, 110)], fill=fg)
                draw.rectangle([(44, 126), (210, 138)], fill=fg)
            else:
                canvas = canvas.filter(ImageFilter.GaussianBlur(radius=2))
            canvas.save(dest, format="JPEG", quality=85)
        out.append({
            "sample_id": f"{tag_prefix}_blank_{idx:04d}",
            "group_id": f"{tag_prefix}_blank_grp_{idx:04d}",
            "brand_key": "a3fbbea9",
            "visual_class": "blank_text_screen_or_ui",
            "visual_class_id": VISUAL_CLASS_TO_ID["blank_text_screen_or_ui"],
            "niche_label": 0,
            "is_veto": True,
            "source": "colab_synth_blank_ui",
            "cached_path": str(dest),
        })

    return out


# ---------------------------------------------------------------------------
# Optional GPU Vision Teacher Distillation (ConvNeXt-Base/Large or SigLIP)
# ---------------------------------------------------------------------------

def train_and_extract_vision_teacher(
    train_rows: list[dict[str, Any]],
    val_rows: list[dict[str, Any]],
    *,
    teacher_name: str,
    cache_path: Path,
    train_tf: Any,
    val_tf: Any,
    cls_weights: list[float],
    sampler_weights: list[float] | None,
    epochs: int,
    batch_size: int,
    eval_batch_size: int,
    lr: float,
    num_workers: int,
    device: Any,
    use_bf16: bool,
    use_fp16: bool,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Train a high-capacity GPU vision teacher (``convnext_base`` / ``convnext_large`` / ``siglip``) and cache train logits + embeddings."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler
    from torchvision import models

    if cache_path.is_file():
        with np.load(cache_path) as z:
            if "sample_ids" in z and len(z["sample_ids"]) == len(train_rows):
                cached_ids = [str(s) for s in z["sample_ids"].tolist()]
                cur_ids = [str(r["sample_id"]) for r in train_rows]
                if cached_ids == cur_ids:
                    print(f"[M1b Teacher] Loaded cached teacher logits & embeddings from {cache_path}")
                    return (
                        np.asarray(z["teacher_logits"], dtype=np.float32),
                        np.asarray(z["teacher_embeds"], dtype=np.float32),
                        {"teacher": teacher_name, "from_cache": True},
                    )

    class _IdxVisionDS(Dataset):
        def __init__(self, rows: list[dict[str, Any]], tf: Any) -> None:
            self.rows = rows
            self.tf = tf

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> tuple[torch.Tensor, int, int]:
            r = self.rows[idx]
            with Image.open(r["cached_path"]) as im:
                x = self.tf(im.convert("RGB"))
            return x, int(r["visual_class_id"]), idx

    key = teacher_name.strip().lower()

    class _VisionTeacherNet(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.mode = "convnext"
            if key in ("convnext_base", "convnext-base"):
                bb = models.convnext_base(weights=models.ConvNeXt_Base_Weights.DEFAULT)
                in_f = int(bb.classifier[2].in_features)
                bb.classifier[2] = nn.Identity()
                self.backbone = bb
            elif key in ("convnext_small", "convnext-small"):
                bb = models.convnext_small(weights=models.ConvNeXt_Small_Weights.DEFAULT)
                in_f = int(bb.classifier[2].in_features)
                bb.classifier[2] = nn.Identity()
                self.backbone = bb
            elif key in ("convnext_large", "convnext-large"):
                bb = models.convnext_large(weights=models.ConvNeXt_Large_Weights.DEFAULT)
                in_f = int(bb.classifier[2].in_features)
                bb.classifier[2] = nn.Identity()
                self.backbone = bb
            elif "siglip" in key or "/" in teacher_name:
                from transformers import AutoModel

                self.mode = "hf_vision"
                hf_m = AutoModel.from_pretrained(teacher_name)
                self.backbone = getattr(hf_m, "vision_model", hf_m)
                in_f = int(getattr(self.backbone.config, "hidden_size", 768))
            else:
                bb = models.convnext_base(weights=models.ConvNeXt_Base_Weights.DEFAULT)
                in_f = int(bb.classifier[2].in_features)
                bb.classifier[2] = nn.Identity()
                self.backbone = bb

            self.dropout = nn.Dropout(0.2)
            self.class_head = nn.Linear(in_f, len(VISUAL_CLASSES))
            self.embed_head = nn.Linear(in_f, VISUAL_EMBED_DIM)
            self.proto_weight = nn.Parameter(torch.randn(len(VISUAL_CLASSES), VISUAL_EMBED_DIM) * 0.05)

        def forward(self, pixel_values: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
            if self.mode == "hf_vision":
                out = self.backbone(pixel_values=pixel_values)
                h = out.pooler_output if getattr(out, "pooler_output", None) is not None else out.last_hidden_state.mean(dim=1)
            else:
                h = self.backbone(pixel_values)
            z = self.dropout(h)
            logits = self.class_head(z)
            emb = F.normalize(self.embed_head(z), p=2, dim=-1)
            return logits, emb

        def proto_logits(self, emb: torch.Tensor) -> torch.Tensor:
            w = F.normalize(self.proto_weight, p=2, dim=-1)
            return torch.matmul(emb, w.t()) * 16.0

    teacher = _VisionTeacherNet().to(device)
    t_bs = min(batch_size, 64) if ("large" in key or "so400m" in key) else batch_size
    sampler = (
        WeightedRandomSampler(sampler_weights, num_samples=len(train_rows), replacement=True)
        if sampler_weights is not None
        else None
    )
    tr_loader = DataLoader(
        _IdxVisionDS(train_rows, train_tf),
        batch_size=t_bs,
        shuffle=(sampler is None),
        sampler=sampler,
        num_workers=num_workers,
        pin_memory=(device.type == "cuda"),
    )
    val_loader = DataLoader(
        _IdxVisionDS(val_rows, val_tf),
        batch_size=eval_batch_size,
        shuffle=False,
        num_workers=num_workers,
        pin_memory=(device.type == "cuda"),
    )

    head_params = list(teacher.class_head.parameters()) + list(teacher.embed_head.parameters()) + [teacher.proto_weight]
    head_ids = {id(p) for p in head_params}
    bb_params = [p for p in teacher.parameters() if id(p) not in head_ids]
    opt = torch.optim.AdamW(
        [
            {"params": bb_params, "lr": lr, "weight_decay": 1e-2},
            {"params": head_params, "lr": lr * 5.0, "weight_decay": 1e-2},
        ]
    )
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, epochs), eta_min=1e-6)
    criterion = nn.CrossEntropyLoss(
        weight=torch.tensor(cls_weights, dtype=torch.float32, device=device),
        label_smoothing=0.05,
    )
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    best_score = -1.0
    best_acc = 0.0
    best_mf1 = 0.0
    best_state: dict[str, torch.Tensor] | None = None

    for ep in range(1, epochs + 1):
        teacher.train()
        t0 = time.monotonic()
        run_loss = 0.0
        for x, y, _ in tr_loader:
            x = x.to(device, non_blocking=True)
            y = y.to(device, non_blocking=True)
            opt.zero_grad(set_to_none=True)
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                lg, emb = teacher(x)
                loss = criterion(lg, y) + 0.25 * F.cross_entropy(teacher.proto_logits(emb), y)
            if use_fp16:
                scaler.scale(loss).backward()
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(teacher.parameters(), 1.0)
                scaler.step(opt)
                scaler.update()
            else:
                loss.backward()
                torch.nn.utils.clip_grad_norm_(teacher.parameters(), 1.0)
                opt.step()
            run_loss += float(loss.item())
        sched.step()

        teacher.eval()
        v_preds: list[int] = []
        v_trues: list[int] = []
        with torch.no_grad():
            for x, y, _ in val_loader:
                x = x.to(device, non_blocking=True)
                with torch.amp.autocast(
                    device_type=device.type,
                    dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                    enabled=(use_bf16 or use_fp16),
                ):
                    lg, _ = teacher(x)
                v_preds.extend(np.argmax(lg.float().cpu().numpy(), axis=-1).tolist())
                v_trues.extend(y.numpy().tolist())
        m = compute_vision_multiclass_metrics(v_trues, v_preds)
        score = 0.5 * m["accuracy"] + 0.5 * m["macro_f1"]
        print(
            f"[M1b Teacher ({teacher_name}) Ep {ep}/{epochs}] loss={run_loss / max(1, len(tr_loader)):.4f} "
            f"val_acc={m['accuracy']:.4f} val_mf1={m['macro_f1']:.4f} ({time.monotonic() - t0:.1f}s)"
        )
        if score > best_score:
            best_score = score
            best_acc = m["accuracy"]
            best_mf1 = m["macro_f1"]
            best_state = {k: v.detach().cpu().clone() for k, v in teacher.state_dict().items()}

    if best_state is not None:
        teacher.load_state_dict(best_state)
    teacher.eval()

    # Extract teacher logits + embeddings for all train_rows (deterministic val_tf view)
    extract_loader = DataLoader(
        _IdxVisionDS(train_rows, val_tf),
        batch_size=eval_batch_size,
        shuffle=False,
        num_workers=num_workers,
        pin_memory=(device.type == "cuda"),
    )
    t_logits = np.zeros((len(train_rows), len(VISUAL_CLASSES)), dtype=np.float32)
    t_embeds = np.zeros((len(train_rows), VISUAL_EMBED_DIM), dtype=np.float32)
    with torch.no_grad():
        for x, _y, idxs in extract_loader:
            x = x.to(device, non_blocking=True)
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                lg, emb = teacher(x)
            idx_np = idxs.numpy()
            t_logits[idx_np] = lg.float().cpu().numpy()
            t_embeds[idx_np] = emb.float().cpu().numpy()

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        cache_path,
        sample_ids=np.array([str(r["sample_id"]) for r in train_rows]),
        teacher_logits=t_logits,
        teacher_embeds=t_embeds,
    )
    del teacher, opt, sched, best_state
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    return t_logits, t_embeds, {
        "teacher": teacher_name,
        "val_accuracy": best_acc,
        "val_macro_f1": best_mf1,
        "from_cache": False,
    }


# ---------------------------------------------------------------------------
# Colab GPU Trainer & INT8 ONNX Exporter (MobileNetV3-Large + Teacher Distill)
# ---------------------------------------------------------------------------

def train_and_export_m1b(args: argparse.Namespace) -> dict[str, Any]:
    try:
        import onnxruntime as ort
        import torch
        import torch.nn as nn
        import torch.nn.functional as F
        from onnxruntime.quantization import QuantType, quantize_dynamic
        from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler
        from torchvision import models, transforms
    except ImportError as exc:
        raise RuntimeError(
            "PyTorch, torchvision, onnx, and onnxruntime are required for M1b Colab GPU training."
        ) from exc

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True

    train_meta = read_jsonl(args.train_file)
    val_meta = read_jsonl(args.val_file)
    cache_dir = args.cache_dir
    print(f"[M1b] Downloading/verifying public thumbnails into {cache_dir}...")
    train_rows = download_vision_dataset(train_meta, cache_dir, max_workers=args.download_workers, max_images=args.max_train_images)
    val_rows = download_vision_dataset(val_meta, cache_dir, max_workers=args.download_workers, max_images=args.max_val_images)
    real_val_count = len(val_rows)

    if args.augment_veto_classes and train_rows:
        aug_rows = synthesize_veto_augmentations(
            train_rows,
            cache_dir / "synth_veto_r2",
            ad_target=450,
            blank_target=350,
            seed=args.seed,
            tag_prefix="r2train",
        )
        train_rows.extend(aug_rows)
        print(f"[M1b] Added {len(aug_rows)} train minority veto augmentations (ad + blank UI).")

        # Ensure blank_text_screen_or_ui is also represented in val metrics (distinct seed & dir)
        blank_val_n = sum(1 for r in val_rows if r.get("visual_class") == "blank_text_screen_or_ui")
        if blank_val_n < 20 and val_rows:
            val_blank = synthesize_veto_augmentations(
                [],
                cache_dir / "synth_veto_val_r2",
                ad_target=0,
                blank_target=40,
                seed=args.seed + 9999,
                tag_prefix="r2val",
            )
            val_rows.extend(val_blank)
            print(f"[M1b] Added {len(val_blank)} seed-isolated val blank-UI samples for 12-class coverage.")

    if not train_rows or not val_rows:
        raise RuntimeError(f"Insufficient cached images: train={len(train_rows)}, val={len(val_rows)}")
    print(f"[M1b] Ready images: train={len(train_rows)}, val={len(val_rows)} (real_val={real_val_count})")

    aug_ops: list[Any] = [
        transforms.RandomResizedCrop(VISION_INPUT_SIZE, scale=(0.65, 1.0), ratio=(0.8, 1.25)),
        transforms.RandomHorizontalFlip(p=0.5),
    ]
    if hasattr(transforms, "RandAugment"):
        aug_ops.append(transforms.RandAugment(num_ops=2, magnitude=7))
    aug_ops.extend([
        transforms.ColorJitter(brightness=0.25, contrast=0.25, saturation=0.25, hue=0.05),
        transforms.ToTensor(),
        transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
        transforms.RandomErasing(p=0.15, scale=(0.02, 0.15)),
    ])
    train_tf = transforms.Compose(aug_ops)
    val_tf = transforms.Compose([
        transforms.Resize((VISION_INPUT_SIZE, VISION_INPUT_SIZE)),
        transforms.ToTensor(),
        transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
    ])

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = device.type == "cuda" and torch.cuda.is_bf16_supported() and not args.no_bf16
    use_fp16 = device.type == "cuda" and not use_bf16 and not args.no_bf16
    args.output_dir.mkdir(parents=True, exist_ok=True)

    train_labels = [int(r["visual_class_id"]) for r in train_rows]
    cls_weights = compute_effective_class_weights(train_labels)
    sampler_weights = compute_sampler_weights(train_labels, power=0.5) if args.class_balanced_sampler else None

    teacher_logits_arr: np.ndarray | None = None
    teacher_embeds_arr: np.ndarray | None = None
    teacher_summary: dict[str, Any] | None = None
    if args.vision_teacher:
        print(f"[M1b Teacher] Training/distilling from {args.vision_teacher}...")
        teacher_logits_arr, teacher_embeds_arr, teacher_summary = train_and_extract_vision_teacher(
            train_rows,
            val_rows,
            teacher_name=args.vision_teacher,
            cache_path=args.output_dir / "vision_teacher_cache.npz",
            train_tf=train_tf,
            val_tf=val_tf,
            cls_weights=cls_weights,
            sampler_weights=sampler_weights,
            epochs=args.teacher_epochs,
            batch_size=args.batch_size,
            eval_batch_size=args.eval_batch_size,
            lr=args.teacher_lr,
            num_workers=args.num_workers,
            device=device,
            use_bf16=use_bf16,
            use_fp16=use_fp16,
        )

    class _VisionDataset(Dataset):
        def __init__(self, rows: list[dict[str, Any]], tf: Any, has_teacher: bool = False) -> None:
            self.rows = rows
            self.tf = tf
            self.has_teacher = has_teacher

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> tuple[torch.Tensor, int, int]:
            r = self.rows[idx]
            with Image.open(r["cached_path"]) as im:
                x = self.tf(im.convert("RGB"))
            return x, int(r["visual_class_id"]), idx

    sampler = (
        WeightedRandomSampler(sampler_weights, num_samples=len(train_rows), replacement=True)
        if sampler_weights is not None
        else None
    )
    train_loader = DataLoader(
        _VisionDataset(train_rows, train_tf, has_teacher=(teacher_logits_arr is not None)),
        batch_size=args.batch_size,
        shuffle=(sampler is None),
        sampler=sampler,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
    )
    val_loader = DataLoader(
        _VisionDataset(val_rows, val_tf, has_teacher=False),
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
    )

    class M1bVisualNet(nn.Module):
        """Fast MobileNetV3-Large student with 12-class niche/veto head + trained 128-d L2 visual embedding."""

        def __init__(self, num_classes: int = len(VISUAL_CLASSES), embed_dim: int = VISUAL_EMBED_DIM) -> None:
            super().__init__()
            weights = models.MobileNet_V3_Large_Weights.DEFAULT if args.pretrained else None
            backbone = models.mobilenet_v3_large(weights=weights)
            in_feat = int(backbone.classifier[0].in_features)
            self.features = backbone.features
            self.avgpool = backbone.avgpool
            self.proj = nn.Sequential(
                nn.Linear(in_feat, 256),
                nn.Hardswish(inplace=True),
                nn.Dropout(p=0.2),
            )
            self.class_head = nn.Linear(256, num_classes)
            self.embed_head = nn.Linear(256, embed_dim)

        def forward(self, pixel_values: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
            h = self.avgpool(self.features(pixel_values)).flatten(1)
            z = self.proj(h)
            logits = self.class_head(z)
            emb = F.normalize(self.embed_head(z), p=2, dim=-1)
            return logits, emb

    model = M1bVisualNet().to(device)
    # Auxiliary cosine prototype head trained jointly so visual_embed is genuinely discriminative (not exported in ONNX)
    proto_head = nn.Parameter(torch.randn(len(VISUAL_CLASSES), VISUAL_EMBED_DIM, device=device) * 0.05)

    ema_model = copy.deepcopy(model).eval()
    for p in ema_model.parameters():
        p.requires_grad_(False)
    ema_decay = 0.992

    criterion = nn.CrossEntropyLoss(
        weight=torch.tensor(cls_weights, dtype=torch.float32, device=device),
        label_smoothing=0.05,
    )
    head_params = list(model.proj.parameters()) + list(model.class_head.parameters()) + list(model.embed_head.parameters()) + [proto_head]
    optimizer = torch.optim.AdamW(
        [
            {"params": list(model.features.parameters()), "lr": args.lr, "weight_decay": 1e-2},
            {"params": head_params, "lr": args.lr * 2.5, "weight_decay": 1e-2},
        ]
    )
    warmup_epochs = min(2, max(1, args.epochs // 8))

    def _lr_lambda(ep_idx: int) -> float:
        if ep_idx < warmup_epochs:
            return float(ep_idx + 1) / float(max(1, warmup_epochs))
        prog = float(ep_idx - warmup_epochs) / float(max(1, args.epochs - warmup_epochs))
        return max(1e-3, 0.5 * (1.0 + math.cos(math.pi * prog)))

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lr_lambda=_lr_lambda)
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    t_logits_t = torch.from_numpy(teacher_logits_arr) if teacher_logits_arr is not None else None
    t_embeds_t = torch.from_numpy(teacher_embeds_arr) if teacher_embeds_arr is not None else None
    kd_t = max(1.0, float(args.kd_temperature))

    def _eval_model(eval_net: nn.Module) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        eval_net.eval()
        all_lg: list[np.ndarray] = []
        all_emb: list[np.ndarray] = []
        all_y: list[np.ndarray] = []
        with torch.no_grad():
            for x, y, _ in val_loader:
                x = x.to(device, non_blocking=True)
                with torch.amp.autocast(
                    device_type=device.type,
                    dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                    enabled=(use_bf16 or use_fp16),
                ):
                    lg, emb = eval_net(x)
                all_lg.append(lg.float().cpu().numpy())
                all_emb.append(emb.float().cpu().numpy())
                all_y.append(y.numpy())
        return np.concatenate(all_lg, axis=0), np.concatenate(all_emb, axis=0), np.concatenate(all_y, axis=0)

    best_ckpt = args.output_dir / "m1b_best.pt"
    best_score = -1.0
    best_acc = 0.0
    best_real_acc = 0.0
    best_macro_f1 = 0.0
    best_lg: np.ndarray | None = None
    best_emb: np.ndarray | None = None
    best_y: np.ndarray | None = None
    history: list[dict[str, Any]] = []

    for epoch in range(1, args.epochs + 1):
        model.train()
        t_ep = time.monotonic()
        run_loss = 0.0
        for x, y, idxs in train_loader:
            x = x.to(device, non_blocking=True)
            y = y.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                lg, emb = model(x)
                loss_ce = criterion(lg, y)
                w_proto = F.normalize(proto_head, p=2, dim=-1)
                loss_proto = F.cross_entropy(torch.matmul(emb, w_proto.t()) * 16.0, y)
                if t_logits_t is not None and t_embeds_t is not None:
                    t_lg = t_logits_t[idxs].to(device, non_blocking=True).float()
                    t_emb = t_embeds_t[idxs].to(device, non_blocking=True).float()
                    loss_kd = F.kl_div(
                        F.log_softmax(lg.float() / kd_t, dim=-1),
                        F.softmax(t_lg / kd_t, dim=-1),
                        reduction="batchmean",
                    ) * (kd_t ** 2)
                    loss_emb_align = (1.0 - F.cosine_similarity(emb.float(), t_emb, dim=-1)).mean()
                    loss = (
                        (1.0 - args.distill_alpha) * loss_ce
                        + args.distill_alpha * loss_kd
                        + 0.15 * loss_proto
                        + 0.15 * loss_emb_align
                    )
                else:
                    loss = loss_ce + 0.20 * loss_proto

            if use_fp16:
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(list(model.parameters()) + [proto_head], 1.0)
                scaler.step(optimizer)
                scaler.update()
            else:
                loss.backward()
                torch.nn.utils.clip_grad_norm_(list(model.parameters()) + [proto_head], 1.0)
                optimizer.step()
            run_loss += float(loss.item())

            with torch.no_grad():
                for p_ema, p_cur in zip(ema_model.parameters(), model.parameters()):
                    p_ema.data.mul_(ema_decay).add_(p_cur.data, alpha=1.0 - ema_decay)
                for b_ema, b_cur in zip(ema_model.buffers(), model.buffers()):
                    b_ema.copy_(b_cur)
        scheduler.step()

        # Evaluate raw model and EMA model; pick whichever generalizes better
        v_lg_raw, v_emb_raw, v_y = _eval_model(model)
        m_raw = compute_vision_multiclass_metrics(v_y, np.argmax(v_lg_raw, axis=-1))
        s_raw = 0.5 * m_raw["accuracy"] + 0.5 * m_raw["macro_f1"]

        chosen_net, chosen_tag = model, "raw"
        v_lg, v_emb, m_best, score = v_lg_raw, v_emb_raw, m_raw, s_raw
        if epoch >= max(3, warmup_epochs + 1):
            v_lg_ema, v_emb_ema, _ = _eval_model(ema_model)
            m_ema = compute_vision_multiclass_metrics(v_y, np.argmax(v_lg_ema, axis=-1))
            s_ema = 0.5 * m_ema["accuracy"] + 0.5 * m_ema["macro_f1"]
            if s_ema >= s_raw:
                chosen_net, chosen_tag = ema_model, "ema"
                v_lg, v_emb, m_best, score = v_lg_ema, v_emb_ema, m_ema, s_ema

        real_acc = float(np.mean(np.argmax(v_lg[:real_val_count], axis=-1) == v_y[:real_val_count])) if real_val_count > 0 else m_best["accuracy"]
        ep_row = {
            "epoch": epoch,
            "train_loss": round(run_loss / max(1, len(train_loader)), 5),
            "val_accuracy": m_best["accuracy"],
            "val_accuracy_real_only": round(real_acc, 4),
            "val_macro_f1": m_best["macro_f1"],
            "variant": chosen_tag,
            "epoch_s": round(time.monotonic() - t_ep, 2),
        }
        history.append(ep_row)
        print(
            f"[M1b Epoch {epoch}/{args.epochs}] loss={ep_row['train_loss']:.4f} "
            f"val_acc={ep_row['val_accuracy']:.4f} (real={ep_row['val_accuracy_real_only']:.4f}) "
            f"val_mf1={ep_row['val_macro_f1']:.4f} [{chosen_tag}] ({ep_row['epoch_s']:.1f}s)"
        )
        if score > best_score:
            best_score = score
            best_acc = m_best["accuracy"]
            best_real_acc = round(real_acc, 4)
            best_macro_f1 = m_best["macro_f1"]
            best_lg = v_lg
            best_emb = v_emb
            best_y = v_y
            torch.save(chosen_net.state_dict(), best_ckpt)

    model.load_state_dict(torch.load(best_ckpt, map_location="cpu", weights_only=True))
    model.eval().cpu()
    assert best_lg is not None and best_emb is not None and best_y is not None

    temperature = fit_multiclass_temperature(best_lg, best_y)
    cal_probs = softmax_numpy(best_lg, temperature=temperature)
    thr_cal = calibrate_vision_thresholds(cal_probs, val_rows)
    mc_metrics = compute_vision_multiclass_metrics(best_y, np.argmax(best_lg, axis=-1))

    # Build L2-normalized class prototypes in trained visual_embed space for zero-shot brand alignment
    prototypes = np.zeros((len(VISUAL_CLASSES), VISUAL_EMBED_DIM), dtype=np.float32)
    for c in range(len(VISUAL_CLASSES)):
        mask = best_y == c
        if np.any(mask):
            mean_v = best_emb[mask].mean(axis=0)
            norm = float(np.linalg.norm(mean_v))
            if norm > 1e-8:
                prototypes[c] = (mean_v / norm).astype(np.float32)

    export_dir = args.output_dir / "export"
    export_dir.mkdir(parents=True, exist_ok=True)
    proto_path = export_dir / "m1b_class_prototypes.npz"
    np.savez_compressed(proto_path, class_names=np.array(VISUAL_CLASSES), prototypes=prototypes)

    fp32_path = export_dir / "m1b_vision_fp32.onnx"
    int8_path = export_dir / "m1b_vision_int8.onnx"
    dummy_in = (torch.randn(1, 3, VISION_INPUT_SIZE, VISION_INPUT_SIZE),)
    export_onnx_legacy_safe(
        model,
        dummy_in,
        fp32_path,
        input_names=["pixel_values"],
        output_names=["class_logits", "visual_embed"],
        dynamic_axes={
            "pixel_values": {0: "batch"},
            "class_logits": {0: "batch"},
            "visual_embed": {0: "batch"},
        },
        opset_version=17,
    )
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        op_types_to_quantize=["MatMul", "Gemm"],
        weight_type=QuantType.QInt8,
    )

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 6
    sess_opts.inter_op_num_threads = 1
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])

    lat_ms: list[float] = []
    int8_preds: list[int] = []
    probe_n = min(64, len(val_rows))
    for r in val_rows[:probe_n]:
        with Image.open(r["cached_path"]) as im:
            x_np = preprocess_m1b_image(im)
        t0 = time.perf_counter()
        lg_out, _emb_out = sess.run(["class_logits", "visual_embed"], {"pixel_values": x_np})
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        int8_preds.append(int(np.argmax(lg_out[0])))

    fp32_preds = np.argmax(best_lg[:probe_n], axis=-1).tolist()
    agreement = sum(1 for a, b in zip(fp32_preds, int8_preds) if a == b) / float(max(1, probe_n))
    lat_sorted = sorted(lat_ms)
    p50_ms = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95_ms = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))] if lat_sorted else 0.0

    if args.drop_fp32_after_quant and int8_path.is_file():
        fp32_path.unlink(missing_ok=True)

    meta = {
        "schema_version": 2,
        "round": 2,
        "specialist": "m1b_niche_vision",
        "backbone": "mobilenet_v3_large",
        "onnx_filename": int8_path.name,
        "prototypes_filename": proto_path.name,
        "input_size": VISION_INPUT_SIZE,
        "crop_box": list(SHORT_CROP_BOX),
        "visual_classes": list(VISUAL_CLASSES),
        "embed_dim": VISUAL_EMBED_DIM,
        "temperature": temperature,
        "positive_threshold": thr_cal["positive_threshold"],
        "veto_threshold": thr_cal["veto_threshold"],
        "threshold_calibration": thr_cal,
        "val_accuracy": round(best_acc, 4),
        "val_accuracy_real_only": best_real_acc,
        "val_macro_f1": round(best_macro_f1, 4),
        "val_per_class": mc_metrics["per_class"],
        "teacher_summary": teacher_summary,
        "onnx_stats": {
            "int8_size_mb": round(int8_path.stat().st_size / (1024 * 1024), 2),
            "fp32_vs_int8_agreement": round(agreement, 4),
            "cpu_b1_p50_ms": round(p50_ms, 2),
            "cpu_b1_p95_ms": round(p95_ms, 2),
        },
        "trained_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (export_dir / "m1b_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    summary = {"meta": meta, "history": history}
    (args.output_dir / "m1b_train_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Train Specialist M1b Fast Visual Classifier on Colab GPU (Round 2).")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--cache-dir", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--eval-batch-size", type=int, default=256)
    ap.add_argument("--lr", type=float, default=6e-4)
    ap.add_argument("--vision-teacher", type=str, default="", help="Optional GPU vision teacher: convnext_base | convnext_large | google/siglip-base-patch16-224")
    ap.add_argument("--teacher-epochs", type=int, default=10)
    ap.add_argument("--teacher-lr", type=float, default=2e-4)
    ap.add_argument("--distill-alpha", type=float, default=0.40)
    ap.add_argument("--kd-temperature", type=float, default=3.0)
    ap.add_argument("--class-balanced-sampler", action="store_true", default=True)
    ap.add_argument("--no-class-balanced-sampler", dest="class_balanced_sampler", action="store_false")
    ap.add_argument("--num-workers", type=int, default=4)
    ap.add_argument("--download-workers", type=int, default=16)
    ap.add_argument("--max-train-images", type=int, default=0)
    ap.add_argument("--max-val-images", type=int, default=0)
    ap.add_argument("--pretrained", action="store_true", default=True)
    ap.add_argument("--augment-veto-classes", action="store_true", default=True)
    ap.add_argument("--no-bf16", action="store_true")
    ap.add_argument("--drop-fp32-after-quant", action="store_true", default=True)
    ap.add_argument("--seed", type=int, default=42)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    summary = train_and_export_m1b(args)
    m = summary["meta"]
    print(
        f"[M1b R2 Done] val_acc={m['val_accuracy']:.4f} (real={m['val_accuracy_real_only']:.4f}) "
        f"val_mf1={m['val_macro_f1']:.4f} | thr=({m['positive_threshold']},{m['veto_threshold']}) | "
        f"INT8={m['onnx_stats']['int8_size_mb']}MB agree={m['onnx_stats']['fp32_vs_int8_agreement']:.4f} "
        f"CPU p50={m['onnx_stats']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Specialist M1a — Universal Multi-Niche Text Cross-Encoder Colab GPU Trainer & INT8 ONNX Exporter (Round 2).

Trained on Google Colab G4 (96GB Blackwell) / H100 with bf16 + tf32:
- Default Round-2 student backbone: 6-layer ``sentence-transformers/all-MiniLM-L6-v2``
  (``minilm-l6``, native Rust ``tokenizer.json``, ``max_length=160``, ``< 5.5 ms`` solo CPU INT8).
  NEVER SentencePiece-only ``deberta-v3`` with ``use_fast=True`` (mandatory Colab PyTorch 2.9 / Python 3.13 fix).
- Pair input: ``[brand_niche_summary] [SEP] [platform | author | caption | hashtags | audio | ocr]``
  (topic shortcut stripped for 100% parity with ``eval.py`` and real FYP phone feeds; dynamic brand-summary
  augmentation prevents static brand-ID memorization).
- Output heads (3 calibrated probabilities): ``niche_prob``, ``ad_sponsor_prob``, ``quality_prob``.
- Asymmetric FP-penalized focal loss + hard-negative upweighting (``4.0x`` for ``negative_ad``/``negative_cosplay``/
  ``negative_off_niche``, ``2.5x`` for ``negative_cross_brand``) + hard-negative mining (HNM) epochs.
- Optional same-script GPU cross-encoder teacher distillation (``BAAI/bge-large-en-v1.5`` or ``BAAI/bge-base-en-v1.5``)
  and optional Qwen2.5 LLM teacher soft labels.
- Precision-first threshold calibration on brand-grouped validation holdout enforcing ``min_threshold >= 0.55``,
  ``val_veto_fpr <= 0.002``, and ``val_cross_brand_fpr <= 0.04``, with full ``0.55..0.92`` sweep in ``m1a_meta.json``.
- Mandatory PyTorch 2.9 ONNX export fix: ``torch.onnx.export(..., opset_version=17, dynamo=False)``
  with ``except TypeError:`` fallback, followed by INT8 dynamic quantization + dynamic-length CPU latency audit.

Pure-NumPy calibration, threshold selection, loss weighting, and anti-leakage checks import cleanly without PyTorch.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.niche_specialist import (
    M1A_DEFAULT_BACKBONE,
    M1A_DEFAULT_MAX_LENGTH,
    M1A_STUDENT_BACKBONES,
    TEXT_HEAD_NAMES,
)
from ml.niche_specialist.schema import audit_zero_leakage, read_jsonl

_VETO_BUCKETS: frozenset[str] = frozenset({"negative_ad", "negative_cosplay", "negative_off_niche"})
_TOPIC_SEG_RE = re.compile(r"\s*\|\s*topic:\s*[^|]*", re.I)
_SWEEP_REPORT_THRESHOLDS: tuple[float, ...] = (
    0.55, 0.58, 0.60, 0.62, 0.65, 0.68, 0.70, 0.72,
    0.75, 0.78, 0.80, 0.82, 0.85, 0.88, 0.90, 0.92,
)


# ---------------------------------------------------------------------------
# Pure-NumPy Calibration, Augmentation, Weighting & Threshold Selection
# ---------------------------------------------------------------------------

def strip_topic_segment(item_text: str) -> str:
    """Remove any ``| topic: ...`` segment so training matches ``eval.py`` and real FYP phone feeds."""
    if not item_text or "| topic:" not in item_text.lower():
        return item_text
    cleaned = _TOPIC_SEG_RE.sub("", item_text)
    return " | ".join(p.strip() for p in cleaned.split("|") if p.strip())


def augment_brand_summary(summary: str, rng: random.Random, *, prob: float = 0.50) -> str:
    """Lightly perturb ``brand_summary`` during training to force true semantic cross-attention."""
    if not summary or rng.random() >= prob:
        return summary
    parts = [p.strip() for p in summary.split("|") if p.strip()]
    out_parts: list[str] = []
    drop_brand_prefix = rng.random() < 0.30
    drop_queries = rng.random() < 0.35
    for part in parts:
        low = part.lower()
        if low.startswith("brand:") and drop_brand_prefix:
            continue
        if low.startswith("queries:") and drop_queries:
            continue
        if low.startswith("keywords:"):
            kws = [k.strip() for k in part[len("keywords:"):].split(",") if k.strip()]
            if len(kws) >= 4:
                rng.shuffle(kws)
                keep_n = max(3, int(round(len(kws) * rng.uniform(0.60, 1.0))))
                kws = kws[:keep_n]
            out_parts.append("keywords: " + ", ".join(kws))
        elif low.startswith("creators:"):
            crs = [c.strip() for c in part[len("creators:"):].split(",") if c.strip()]
            if len(crs) >= 2:
                rng.shuffle(crs)
            out_parts.append("creators: " + ", ".join(crs))
        else:
            out_parts.append(part)
    return " | ".join(out_parts) if out_parts else summary


def compute_sample_niche_weight(
    row: Mapping[str, Any],
    *,
    veto_fp_weight: float = 4.0,
    cross_brand_fp_weight: float = 2.5,
) -> float:
    """Asymmetric precision-first sample weight for the ``niche_prob`` head."""
    if int(row.get("niche_label", 0)) == 1:
        return 1.0
    bucket = str(row.get("bucket") or "")
    if bucket in _VETO_BUCKETS:
        return float(veto_fp_weight)
    if bucket == "negative_cross_brand":
        return float(cross_brand_fp_weight)
    return 2.0


def sigmoid_numpy(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    t = max(1e-4, float(temperature))
    x = np.clip(np.asarray(logits, dtype=np.float64) / t, -40.0, 40.0)
    return 1.0 / (1.0 + np.exp(-x))


def binary_bce_loss(logits: np.ndarray, targets: np.ndarray, temperature: float = 1.0) -> float:
    p = np.clip(sigmoid_numpy(logits, temperature=temperature), 1e-12, 1.0 - 1e-12)
    y = np.asarray(targets, dtype=np.float64)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def fit_scalar_binary_temperature(
    logits_1d: np.ndarray,
    targets_1d: Sequence[float | int],
    *,
    t_min: float = 0.25,
    t_max: float = 5.0,
) -> dict[str, float]:
    """Fit scalar temperature minimizing binary NLL via golden-section search (zero SciPy dep)."""
    lg = np.asarray(logits_1d, dtype=np.float64).reshape(-1)
    y = np.asarray(targets_1d, dtype=np.float64).reshape(-1)
    if len(y) == 0:
        return {"temperature": 1.0, "bce_before": 0.0, "bce_after": 0.0}

    bce_before = binary_bce_loss(lg, y, 1.0)
    grid = np.exp(np.linspace(math.log(t_min), math.log(t_max), 41))
    losses = [binary_bce_loss(lg, y, float(t)) for t in grid]
    best_i = int(np.argmin(losses))
    lo = float(grid[max(0, best_i - 1)])
    hi = float(grid[min(len(grid) - 1, best_i + 1)])

    phi = (math.sqrt(5.0) - 1.0) / 2.0
    for _ in range(30):
        c = hi - phi * (hi - lo)
        d = lo + phi * (hi - lo)
        if binary_bce_loss(lg, y, c) < binary_bce_loss(lg, y, d):
            hi = d
        else:
            lo = c
    best_t = round(0.5 * (lo + hi), 5)
    return {
        "temperature": best_t,
        "bce_before": round(bce_before, 5),
        "bce_after": round(binary_bce_loss(lg, y, best_t), 5),
    }


def fit_per_head_temperatures(
    val_logits: np.ndarray,
    val_targets: np.ndarray,
) -> dict[str, Any]:
    """Fit independent calibration temperatures for ``[niche_prob, ad_sponsor_prob, quality_prob]``."""
    arr_l = np.asarray(val_logits, dtype=np.float64)
    arr_y = np.asarray(val_targets, dtype=np.float64)
    temps: list[float] = []
    details: dict[str, dict[str, float]] = {}
    for idx, head in enumerate(TEXT_HEAD_NAMES):
        res = fit_scalar_binary_temperature(arr_l[:, idx], arr_y[:, idx])
        temps.append(res["temperature"])
        details[head] = res
    return {"temperatures": temps, "heads": details}


def _eval_threshold_slice(
    niche_p: np.ndarray,
    ad_p: np.ndarray,
    records: Sequence[Mapping[str, Any]],
    thr: float,
    ad_veto_threshold: float,
) -> dict[str, float | int]:
    y_true = np.array([int(r.get("niche_label", 0)) for r in records], dtype=np.int64)
    buckets = [str(r.get("bucket") or "") for r in records]
    is_veto_neg = np.array([b in _VETO_BUCKETS for b in buckets], dtype=bool)
    is_cb_neg = np.array([b == "negative_cross_brand" for b in buckets], dtype=bool)

    pred = ((niche_p >= thr) & (ad_p < ad_veto_threshold)).astype(np.int64)
    tp = int(np.sum((y_true == 1) & (pred == 1)))
    fp = int(np.sum((y_true == 0) & (pred == 1)))
    tn = int(np.sum((y_true == 0) & (pred == 0)))
    fn = int(np.sum((y_true == 1) & (pred == 0)))

    prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0

    neg_prec = tn / float(tn + fn) if (tn + fn) > 0 else 0.0
    neg_rec = tn / float(tn + fp) if (tn + fp) > 0 else 0.0
    neg_f1 = (2.0 * neg_prec * neg_rec / (neg_prec + neg_rec)) if (neg_prec + neg_rec) > 0 else 0.0
    macro_f1 = 0.5 * (f1 + neg_f1)

    veto_n = int(np.sum(is_veto_neg))
    veto_fp = int(np.sum(is_veto_neg & (pred == 1)))
    veto_fpr = veto_fp / float(veto_n) if veto_n > 0 else 0.0

    cb_n = int(np.sum(is_cb_neg))
    cb_fp = int(np.sum(is_cb_neg & (pred == 1)))
    cb_fpr = cb_fp / float(cb_n) if cb_n > 0 else 0.0

    return {
        "count": len(records),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "macro_f1": round(macro_f1, 4),
        "veto_fpr": round(veto_fpr, 5),
        "veto_fp": veto_fp,
        "veto_n": veto_n,
        "cross_brand_fpr": round(cb_fpr, 5),
        "cross_brand_fp": cb_fp,
        "cross_brand_n": cb_n,
    }


def select_precision_first_threshold(
    niche_probs: np.ndarray,
    ad_probs: np.ndarray,
    val_records: Sequence[Mapping[str, Any]],
    *,
    ad_veto_threshold: float = 0.50,
    max_veto_fp_rate: float = 0.002,
    max_cross_brand_fp_rate: float = 0.04,
    min_threshold: float = 0.55,
    max_threshold: float = 0.95,
    brand_holdout_probs: tuple[np.ndarray, np.ndarray] | None = None,
    brand_holdout_records: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select precision-first niche threshold on validation + brand-grouped holdout splits.

    Round-2 guarantees:
    - Enforces ``niche_threshold >= 0.55`` (``min_threshold`` floor is clamped to at least ``0.55``).
    - Targets ``val_veto_fpr <= max_veto_fp_rate`` (default ``0.002`` = 0.20%, 2.5x safety margin under 0.50% gate)
      AND ``val_cross_brand_fpr <= max_cross_brand_fp_rate`` (default ``0.04`` = 4.0%) across BOTH standard val
      and brand-grouped unseen-brand holdout validation slices when available.
    - Returns a full ``threshold_sweep`` table across ``0.55..0.92`` for transparent post-training inspection.
    """
    np_p = np.asarray(niche_probs, dtype=np.float64).reshape(-1)
    ad_p = np.asarray(ad_probs, dtype=np.float64).reshape(-1)

    # Resolve optional brand-grouped holdout slice (either passed explicitly or tagged via is_brand_holdout=True)
    bh_np_p: np.ndarray | None = None
    bh_ad_p: np.ndarray | None = None
    bh_recs: list[Mapping[str, Any]] = []
    if brand_holdout_records and brand_holdout_probs is not None:
        bh_recs = list(brand_holdout_records)
        bh_np_p = np.asarray(brand_holdout_probs[0], dtype=np.float64).reshape(-1)
        bh_ad_p = np.asarray(brand_holdout_probs[1], dtype=np.float64).reshape(-1)
    else:
        bh_indices = [i for i, r in enumerate(val_records) if bool(r.get("is_brand_holdout"))]
        if bh_indices:
            bh_recs = [val_records[i] for i in bh_indices]
            bh_np_p = np_p[bh_indices]
            bh_ad_p = ad_p[bh_indices]

    has_bh = bool(bh_recs) and bh_np_p is not None and bh_ad_p is not None

    lo = max(0.55, float(min_threshold))
    hi = max(lo, min(0.98, float(max_threshold)))
    steps = max(1, int(round((hi - lo) / 0.01))) + 1
    grid = [round(float(t), 3) for t in np.linspace(lo, hi, steps)]
    report_grid = sorted({round(float(t), 3) for t in _SWEEP_REPORT_THRESHOLDS if lo <= t <= hi})

    def _evaluate_cand(thr: float) -> dict[str, Any]:
        main = _eval_threshold_slice(np_p, ad_p, val_records, thr, ad_veto_threshold)
        bh_m = _eval_threshold_slice(bh_np_p, bh_ad_p, bh_recs, thr, ad_veto_threshold) if has_bh else None

        eff_veto_fpr = max(float(main["veto_fpr"]), float(bh_m["veto_fpr"])) if bh_m else float(main["veto_fpr"])
        eff_cb_fpr = max(float(main["cross_brand_fpr"]), float(bh_m["cross_brand_fpr"])) if bh_m else float(main["cross_brand_fpr"])
        obj_macro_f1 = (0.5 * float(main["macro_f1"]) + 0.5 * float(bh_m["macro_f1"])) if bh_m else float(main["macro_f1"])

        meets_veto = eff_veto_fpr <= float(max_veto_fp_rate)
        meets_cb = eff_cb_fpr <= float(max_cross_brand_fp_rate)
        row: dict[str, Any] = {
            "niche_threshold": round(float(thr), 3),
            "ad_veto_threshold": round(float(ad_veto_threshold), 3),
            "val_f1": main["f1"],
            "val_macro_f1": main["macro_f1"],
            "val_precision": main["precision"],
            "val_recall": main["recall"],
            "val_veto_fpr": main["veto_fpr"],
            "val_cross_brand_fpr": main["cross_brand_fpr"],
            "effective_veto_fpr": round(eff_veto_fpr, 5),
            "effective_cross_brand_fpr": round(eff_cb_fpr, 5),
            "objective_macro_f1": round(obj_macro_f1, 4),
            "meets_fp_gate": meets_veto,
            "meets_cross_brand_gate": meets_cb,
            "meets_all_calibration_gates": bool(meets_veto and meets_cb),
        }
        if bh_m is not None:
            row["brand_holdout_metrics"] = bh_m
        return row

    best_both: dict[str, Any] | None = None
    best_veto_only: dict[str, Any] | None = None
    best_fallback: dict[str, Any] | None = None
    best_veto_score = -1e9
    best_fb_score = -1e9

    for thr in grid:
        cand = _evaluate_cand(thr)
        if cand["meets_all_calibration_gates"]:
            if (
                best_both is None
                or cand["objective_macro_f1"] > best_both["objective_macro_f1"]
                or (
                    cand["objective_macro_f1"] == best_both["objective_macro_f1"]
                    and cand["niche_threshold"] > best_both["niche_threshold"]
                )
            ):
                best_both = cand
        if cand["meets_fp_gate"]:
            cb_excess = max(0.0, float(cand["effective_cross_brand_fpr"]) - float(max_cross_brand_fp_rate))
            score = float(cand["objective_macro_f1"]) - 0.50 * cb_excess
            if best_veto_only is None or score > best_veto_score:
                best_veto_only = cand
                best_veto_score = score

        # Precision-first fallback: heavily penalize veto FPR & cross-brand FPR while keeping >= min_threshold
        fb_score = (
            float(cand["objective_macro_f1"])
            - 12.0 * float(cand["effective_veto_fpr"])
            - 2.0 * float(cand["effective_cross_brand_fpr"])
        )
        if best_fallback is None or fb_score > best_fb_score:
            best_fallback = cand
            best_fb_score = fb_score

    chosen = dict(best_both or best_veto_only or best_fallback or {
        "niche_threshold": 0.72,
        "ad_veto_threshold": round(float(ad_veto_threshold), 3),
        "val_f1": 0.0,
        "val_macro_f1": 0.0,
        "val_precision": 0.0,
        "val_recall": 0.0,
        "val_veto_fpr": 0.0,
        "val_cross_brand_fpr": 0.0,
        "effective_veto_fpr": 0.0,
        "effective_cross_brand_fpr": 0.0,
        "objective_macro_f1": 0.0,
        "meets_fp_gate": True,
        "meets_cross_brand_gate": True,
        "meets_all_calibration_gates": True,
    })

    # Attach compact precision/recall/FPR table across 0.55..0.92 for m1a_meta.json
    sweep_rows: list[dict[str, Any]] = []
    for t in report_grid:
        c = _evaluate_cand(t)
        entry: dict[str, Any] = {
            "threshold": c["niche_threshold"],
            "precision": c["val_precision"],
            "recall": c["val_recall"],
            "f1": c["val_f1"],
            "macro_f1": c["val_macro_f1"],
            "veto_fpr": c["val_veto_fpr"],
            "cross_brand_fpr": c["val_cross_brand_fpr"],
        }
        if "brand_holdout_metrics" in c:
            bhm = c["brand_holdout_metrics"]
            entry["brand_holdout_precision"] = bhm["precision"]
            entry["brand_holdout_recall"] = bhm["recall"]
            entry["brand_holdout_macro_f1"] = bhm["macro_f1"]
            entry["brand_holdout_veto_fpr"] = bhm["veto_fpr"]
            entry["brand_holdout_cross_brand_fpr"] = bhm["cross_brand_fpr"]
        sweep_rows.append(entry)
    chosen["threshold_sweep"] = sweep_rows
    return chosen


def validate_student_backbone(backbone_key: str) -> dict[str, Any]:
    """Validate that M1a student backbone uses a native Rust ``tokenizer.json`` model (NEVER SentencePiece deberta-v3)."""
    key = (backbone_key or M1A_DEFAULT_BACKBONE).strip()
    if "deberta" in key.lower():
        raise ValueError(
            "DeBERTa-v3 (SentencePiece-only) is forbidden for CPU ONNX student M1a under Colab Python 3.13 / "
            f"transformers v5. Use one of {sorted(M1A_STUDENT_BACKBONES)}."
        )
    if key in M1A_STUDENT_BACKBONES:
        return dict(M1A_STUDENT_BACKBONES[key])
    return {
        "hf_id": key,
        "max_length": M1A_DEFAULT_MAX_LENGTH,
        "uses_token_type_ids": True,
        "expected_int8_mb": 23.0,
    }


def export_onnx_legacy_safe(
    model: Any,
    dummy_args: tuple[Any, ...],
    output_path: Path,
    *,
    input_names: Sequence[str],
    output_names: Sequence[str],
    dynamic_axes: Mapping[str, Mapping[int, str]],
    opset_version: int = 17,
) -> None:
    """Mandatory PyTorch 2.9 ONNX export wrapper passing ``dynamo=False`` with ``except TypeError:`` fallback."""
    import torch

    kwargs = {
        "input_names": list(input_names),
        "output_names": list(output_names),
        "dynamic_axes": {k: dict(v) for k, v in dynamic_axes.items()},
        "opset_version": int(opset_version),
        "do_constant_folding": True,
    }
    try:
        torch.onnx.export(model, dummy_args, str(output_path), dynamo=False, **kwargs)
    except TypeError:
        torch.onnx.export(model, dummy_args, str(output_path), **kwargs)


# ---------------------------------------------------------------------------
# Optional Colab GPU Teachers (Cross-Encoder bge-large/base & Qwen2.5 LLM)
# ---------------------------------------------------------------------------

def distill_with_qwen_teacher(
    records: list[dict[str, Any]],
    *,
    teacher_model_id: str,
    cache_path: Path,
    max_rows: int = 4000,
) -> list[dict[str, Any]]:
    """Optionally score hard/ambiguous training pairs with a Colab GPU LLM teacher (cached to Drive)."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    cached: dict[str, dict[str, float]] = {}
    if cache_path.is_file():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                cached[str(obj["sample_id"])] = obj["teacher_probs"]

    targets = [
        r for r in records
        if str(r["sample_id"]) not in cached
        and (r.get("is_caption_sparse") or r.get("bucket") in ("negative_ad", "negative_cosplay", "negative_cross_brand"))
    ][:max_rows]

    if targets:
        use_fast_teacher = "deberta" not in teacher_model_id.lower()
        tok = AutoTokenizer.from_pretrained(teacher_model_id, use_fast=use_fast_teacher)
        lm = AutoModelForCausalLM.from_pretrained(
            teacher_model_id,
            torch_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
            device_map="auto",
        ).eval()

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("a", encoding="utf-8") as cfh:
            for r in targets:
                prompt = (
                    "Score this social feed video for the target brand. Return ONLY valid JSON with float keys "
                    'niche_prob, ad_sponsor_prob, quality_prob in [0,1].\n'
                    f"Brand: {r['brand_summary']}\n"
                    f"Item: {strip_topic_segment(str(r['item_text']))}\nJSON:"
                )
                enc = tok(prompt, return_tensors="pt").to(lm.device)
                with torch.no_grad():
                    gen = lm.generate(**enc, max_new_tokens=48, do_sample=False)
                out_txt = tok.decode(gen[0][enc["input_ids"].shape[1]:], skip_special_tokens=True)
                try:
                    start_i = out_txt.find("{")
                    end_i = out_txt.rfind("}")
                    parsed = json.loads(out_txt[start_i : end_i + 1])
                    probs = {
                        "niche_prob": float(np.clip(float(parsed.get("niche_prob", r["niche_label"])), 0.01, 0.99)),
                        "ad_sponsor_prob": float(np.clip(float(parsed.get("ad_sponsor_prob", r["ad_sponsor_label"])), 0.01, 0.99)),
                        "quality_prob": float(np.clip(float(parsed.get("quality_prob", r["quality_label"])), 0.01, 0.99)),
                    }
                except Exception:
                    continue
                cached[str(r["sample_id"])] = probs
                cfh.write(json.dumps({"sample_id": r["sample_id"], "teacher_probs": probs}) + "\n")
        del lm
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    enriched: list[dict[str, Any]] = []
    for r in records:
        row = dict(r)
        sid = str(row["sample_id"])
        if sid in cached:
            row["teacher_probs"] = cached[sid]
        enriched.append(row)
    return enriched


def distill_with_cross_encoder_teacher(
    train_records: list[dict[str, Any]],
    val_records: list[dict[str, Any]],
    brand_holdout_records: list[dict[str, Any]],
    *,
    teacher_model_id: str,
    cache_path: Path,
    max_len: int,
    epochs: int,
    batch_size: int,
    eval_batch_size: int,
    lr: float,
    veto_fp_weight: float,
    cross_brand_fp_weight: float,
    focal_gamma: float,
    brand_aug_prob: float,
    kd_temperature: float,
    num_workers: int,
    use_bf16: bool,
    use_fp16: bool,
    seed: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Train a strong GPU cross-encoder teacher (e.g. ``BAAI/bge-large-en-v1.5``) and cache soft labels for student distillation."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    from torch.utils.data import DataLoader, Dataset
    from transformers import AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup

    cached: dict[str, dict[str, float]] = {}
    if cache_path.is_file():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                cached[str(obj["sample_id"])] = obj["teacher_probs"]

    coverage = sum(1 for r in train_records if str(r["sample_id"]) in cached) / float(max(1, len(train_records)))
    if coverage >= 0.95:
        print(f"[M1a CE Teacher] Loaded cached soft labels for {coverage * 100:.1f}% of train rows from {cache_path}")
        out_rows = []
        for r in train_records:
            row = dict(r)
            sid = str(row["sample_id"])
            if sid in cached:
                row["teacher_probs"] = cached[sid]
            out_rows.append(row)
        return out_rows, {"teacher_model_id": teacher_model_id, "from_cache": True, "coverage": round(coverage, 4)}

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_fast_t = "deberta" not in teacher_model_id.lower()
    tok = AutoTokenizer.from_pretrained(teacher_model_id, use_fast=use_fast_t)
    rng = random.Random(seed + 101)

    class _TeacherNet(nn.Module):
        def __init__(self, mid: str) -> None:
            super().__init__()
            self.encoder = AutoModel.from_pretrained(mid)
            self.dropout = nn.Dropout(0.10)
            self.head = nn.Linear(int(self.encoder.config.hidden_size), len(TEXT_HEAD_NAMES))

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor,
            token_type_ids: torch.Tensor | None = None,
        ) -> torch.Tensor:
            if token_type_ids is not None and getattr(self.encoder.config, "type_vocab_size", 0) > 0:
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids)
            else:
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            mask = attention_mask.unsqueeze(-1).float()
            pooled = (out.last_hidden_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
            return self.head(self.dropout(pooled))

    class _TeacherDS(Dataset):
        def __init__(self, rows: list[dict[str, Any]], is_train: bool) -> None:
            self.rows = rows
            self.is_train = is_train

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> dict[str, Any]:
            r = self.rows[idx]
            bs = augment_brand_summary(str(r["brand_summary"]), rng, prob=brand_aug_prob) if self.is_train else str(r["brand_summary"])
            return {
                "sample_id": str(r["sample_id"]),
                "text_a": bs,
                "text_b": strip_topic_segment(str(r["item_text"])),
                "hard": [float(r["niche_label"]), float(r["ad_sponsor_label"]), float(r["quality_label"])],
                "niche_w": compute_sample_niche_weight(
                    r,
                    veto_fp_weight=veto_fp_weight,
                    cross_brand_fp_weight=cross_brand_fp_weight,
                ),
            }

    def _collate_t(batch: list[dict[str, Any]]) -> dict[str, Any]:
        enc = tok(
            [b["text_a"] for b in batch],
            [b["text_b"] for b in batch],
            padding=True,
            truncation=True,
            max_length=max_len,
            return_tensors="pt",
        )
        enc["hard"] = torch.tensor([b["hard"] for b in batch], dtype=torch.float32)
        enc["niche_w"] = torch.tensor([b["niche_w"] for b in batch], dtype=torch.float32)
        enc["sample_ids"] = [b["sample_id"] for b in batch]
        return enc

    teacher = _TeacherNet(teacher_model_id).to(device)
    t_bs = min(batch_size, 128) if "large" in teacher_model_id.lower() else batch_size
    tr_loader = DataLoader(
        _TeacherDS(train_records, is_train=True),
        batch_size=t_bs,
        shuffle=True,
        num_workers=num_workers,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate_t,
    )
    eval_recs = val_records + brand_holdout_records
    ev_loader = DataLoader(
        _TeacherDS(eval_recs, is_train=False),
        batch_size=eval_batch_size,
        shuffle=False,
        num_workers=num_workers,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate_t,
    )

    no_decay = ("bias", "LayerNorm.weight", "layer_norm.weight")
    opt = torch.optim.AdamW(
        [
            {"params": [p for n, p in teacher.named_parameters() if not any(nd in n for nd in no_decay)], "weight_decay": 0.01},
            {"params": [p for n, p in teacher.named_parameters() if any(nd in n for nd in no_decay)], "weight_decay": 0.0},
        ],
        lr=lr,
    )
    total_steps = max(1, len(tr_loader) * epochs)
    sched = get_cosine_schedule_with_warmup(opt, int(total_steps * 0.08), total_steps)
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    best_score = -1e9
    best_state: dict[str, torch.Tensor] | None = None
    best_summary: dict[str, Any] = {}

    for ep in range(1, epochs + 1):
        teacher.train()
        t0 = time.monotonic()
        run_loss = 0.0
        for batch in tr_loader:
            batch.pop("sample_ids")
            hard = batch.pop("hard").to(device, non_blocking=True)
            niche_w = batch.pop("niche_w").to(device, non_blocking=True)
            batch = {k: v.to(device, non_blocking=True) for k, v in batch.items()}
            opt.zero_grad(set_to_none=True)
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                lg = teacher(**batch)
                bce_raw = F.binary_cross_entropy_with_logits(lg, hard, reduction="none")
                p_n = torch.sigmoid(lg[:, 0])
                pt = hard[:, 0] * p_n + (1.0 - hard[:, 0]) * (1.0 - p_n)
                focal = (1.0 - pt).clamp(min=1e-4).pow(focal_gamma)
                loss_n = (bce_raw[:, 0] * focal * niche_w).mean()
                ad_w = 1.0 + hard[:, 1]
                loss_a = (bce_raw[:, 1] * ad_w).mean() * 1.50
                loss_q = bce_raw[:, 2].mean() * 0.60
                loss = loss_n + loss_a + loss_q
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
            sched.step()
            run_loss += float(loss.item())

        teacher.eval()
        ev_lg_list: list[np.ndarray] = []
        with torch.no_grad():
            for batch in ev_loader:
                batch.pop("sample_ids")
                batch.pop("hard")
                batch.pop("niche_w")
                batch = {k: v.to(device, non_blocking=True) for k, v in batch.items()}
                with torch.amp.autocast(
                    device_type=device.type,
                    dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                    enabled=(use_bf16 or use_fp16),
                ):
                    ev_lg_list.append(teacher(**batch).float().cpu().numpy())
        ev_lg = np.concatenate(ev_lg_list, axis=0)
        n_val = len(val_records)
        p_n_v = sigmoid_numpy(ev_lg[:n_val, 0])
        p_a_v = sigmoid_numpy(ev_lg[:n_val, 1])
        bh_probs = (sigmoid_numpy(ev_lg[n_val:, 0]), sigmoid_numpy(ev_lg[n_val:, 1])) if brand_holdout_records else None
        thr_info = select_precision_first_threshold(
            p_n_v,
            p_a_v,
            val_records,
            brand_holdout_probs=bh_probs,
            brand_holdout_records=brand_holdout_records or None,
        )
        score = float(thr_info["objective_macro_f1"]) + (0.05 if thr_info["meets_all_calibration_gates"] else 0.0)
        print(
            f"[M1a CE Teacher Ep {ep}/{epochs}] loss={run_loss / max(1, len(tr_loader)):.4f} "
            f"obj_mf1={thr_info['objective_macro_f1']:.4f} thr={thr_info['niche_threshold']:.3f} "
            f"veto_fpr={thr_info['effective_veto_fpr']*100:.2f}% cb_fpr={thr_info['effective_cross_brand_fpr']*100:.2f}% "
            f"({time.monotonic() - t0:.1f}s)"
        )
        if score > best_score:
            best_score = score
            best_state = {k: v.detach().cpu().clone() for k, v in teacher.state_dict().items()}
            best_summary = {
                "teacher_model_id": teacher_model_id,
                "best_epoch": ep,
                "objective_macro_f1": thr_info["objective_macro_f1"],
                "effective_veto_fpr": thr_info["effective_veto_fpr"],
                "effective_cross_brand_fpr": thr_info["effective_cross_brand_fpr"],
                "niche_threshold": thr_info["niche_threshold"],
                "from_cache": False,
            }

    if best_state is not None:
        teacher.load_state_dict(best_state)
    teacher.eval()

    # Score all train records with temperature-softened probabilities and persist to cache
    score_loader = DataLoader(
        _TeacherDS(train_records, is_train=False),
        batch_size=eval_batch_size,
        shuffle=False,
        num_workers=num_workers,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate_t,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with torch.no_grad(), cache_path.open("w", encoding="utf-8") as cfh:
        for batch in score_loader:
            sids = batch.pop("sample_ids")
            batch.pop("hard")
            batch.pop("niche_w")
            batch = {k: v.to(device, non_blocking=True) for k, v in batch.items()}
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                lg = teacher(**batch).float().cpu().numpy()
            probs_arr = sigmoid_numpy(lg, temperature=kd_temperature)
            for sid, pr in zip(sids, probs_arr):
                tp = {
                    "niche_prob": round(float(np.clip(pr[0], 1e-4, 1.0 - 1e-4)), 5),
                    "ad_sponsor_prob": round(float(np.clip(pr[1], 1e-4, 1.0 - 1e-4)), 5),
                    "quality_prob": round(float(np.clip(pr[2], 1e-4, 1.0 - 1e-4)), 5),
                }
                cached[sid] = tp
                cfh.write(json.dumps({"sample_id": sid, "teacher_probs": tp}) + "\n")

    del teacher, opt, sched, best_state
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    enriched: list[dict[str, Any]] = []
    for r in train_records:
        row = dict(r)
        sid = str(row["sample_id"])
        if sid in cached:
            row["teacher_probs"] = cached[sid]
        enriched.append(row)
    return enriched, best_summary


# ---------------------------------------------------------------------------
# Colab GPU Trainer & INT8 ONNX Exporter
# ---------------------------------------------------------------------------

def train_and_export_m1a(args: argparse.Namespace) -> dict[str, Any]:
    try:
        import onnxruntime as ort
        import torch
        import torch.nn as nn
        import torch.nn.functional as F
        from onnxruntime.quantization import QuantType, quantize_dynamic
        from torch.utils.data import DataLoader, Dataset
        from transformers import AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup
    except ImportError as exc:
        raise RuntimeError(
            "PyTorch, transformers, onnx, and onnxruntime are required for M1a Colab GPU training."
        ) from exc

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True

    preset = validate_student_backbone(args.backbone)
    hf_id = str(preset["hf_id"])
    max_len = int(args.max_length or preset["max_length"])

    train_records = read_jsonl(args.train_file)
    val_records = read_jsonl(args.val_file)
    if not train_records or not val_records:
        raise ValueError("train_text.jsonl and val_text.jsonl must both be non-empty.")

    # Auto-load brand-grouped holdout validation split for realistic unseen-brand threshold calibration
    bh_path: Path | None = args.brand_holdout_val_file
    if bh_path is None:
        candidate_bh = args.val_file.parent / "val_brand_holdout_text.jsonl"
        if candidate_bh.is_file():
            bh_path = candidate_bh
    brand_holdout_records = read_jsonl(bh_path) if (bh_path is not None and bh_path.is_file()) else []

    leak_audit = audit_zero_leakage(train_records, val_records + brand_holdout_records, [])
    if leak_audit["train_val_group_overlap"] > 0:
        raise RuntimeError(f"Train/val group leakage detected: {leak_audit}")
    print(
        f"[M1a Data] train={len(train_records):,}, val={len(val_records):,}, "
        f"val_brand_holdout={len(brand_holdout_records):,} | backbone={args.backbone} ({hf_id}) max_len={max_len}"
    )

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = device.type == "cuda" and torch.cuda.is_bf16_supported() and not args.no_bf16
    use_fp16 = device.type == "cuda" and not use_bf16 and not args.no_bf16
    args.output_dir.mkdir(parents=True, exist_ok=True)

    teacher_summary: dict[str, Any] | None = None
    if args.cross_encoder_teacher:
        ce_cache = args.output_dir / "ce_teacher_soft_labels.jsonl"
        print(f"[M1a CE Teacher] Training/distilling from {args.cross_encoder_teacher} -> {ce_cache}")
        train_records, teacher_summary = distill_with_cross_encoder_teacher(
            train_records,
            val_records,
            brand_holdout_records,
            teacher_model_id=args.cross_encoder_teacher,
            cache_path=ce_cache,
            max_len=max_len,
            epochs=args.teacher_epochs,
            batch_size=args.batch_size,
            eval_batch_size=args.eval_batch_size,
            lr=args.teacher_lr,
            veto_fp_weight=args.veto_fp_weight,
            cross_brand_fp_weight=args.cross_brand_fp_weight,
            focal_gamma=args.focal_gamma,
            brand_aug_prob=args.brand_aug_prob,
            kd_temperature=args.kd_temperature,
            num_workers=args.num_workers,
            use_bf16=use_bf16,
            use_fp16=use_fp16,
            seed=args.seed,
        )
    elif args.teacher_model:
        cache_p = args.output_dir / "teacher_soft_labels.jsonl"
        print(f"[M1a LLM Teacher] Running optional teacher distillation via {args.teacher_model} -> {cache_p}")
        train_records = distill_with_qwen_teacher(
            train_records,
            teacher_model_id=args.teacher_model,
            cache_path=cache_p,
            max_rows=args.teacher_max_rows,
        )
        teacher_summary = {"teacher_model_id": args.teacher_model, "type": "llm_causal"}

    # Native Rust tokenizer.json student (use_fast=True is safe ONLY because we enforce WordPiece backbones)
    tokenizer = AutoTokenizer.from_pretrained(hf_id, use_fast=True)

    class M1aCrossEncoder(nn.Module):
        def __init__(self, model_id: str, dropout: float = 0.15) -> None:
            super().__init__()
            self.encoder = AutoModel.from_pretrained(model_id)
            hidden = int(self.encoder.config.hidden_size)
            self.dropout = nn.Dropout(dropout)
            self.head = nn.Linear(hidden, len(TEXT_HEAD_NAMES))

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor,
            token_type_ids: torch.Tensor | None = None,
        ) -> torch.Tensor:
            if token_type_ids is not None and getattr(self.encoder.config, "type_vocab_size", 0) > 0:
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids)
            else:
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            mask = attention_mask.unsqueeze(-1).float()
            pooled = (out.last_hidden_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
            return self.head(self.dropout(pooled))

    model = M1aCrossEncoder(hf_id).to(device)
    aug_rng = random.Random(args.seed + 77)

    class _TextPairDataset(Dataset):
        def __init__(self, rows: list[dict[str, Any]], *, is_train: bool = False) -> None:
            self.rows = rows
            self.is_train = is_train

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> dict[str, Any]:
            r = self.rows[idx]
            tp = r.get("teacher_probs") or {}
            hard = [float(r["niche_label"]), float(r["ad_sponsor_label"]), float(r["quality_label"])]
            soft = [
                float(tp.get("niche_prob", hard[0])),
                float(tp.get("ad_sponsor_prob", hard[1])),
                float(tp.get("quality_prob", hard[2])),
            ]
            bs = (
                augment_brand_summary(str(r["brand_summary"]), aug_rng, prob=args.brand_aug_prob)
                if self.is_train
                else str(r["brand_summary"])
            )
            niche_w = compute_sample_niche_weight(
                r,
                veto_fp_weight=args.veto_fp_weight,
                cross_brand_fp_weight=args.cross_brand_fp_weight,
            )
            return {
                "text_a": bs,
                "text_b": strip_topic_segment(str(r["item_text"])),
                "hard": hard,
                "soft": soft,
                "has_teacher": 1.0 if bool(tp) else 0.0,
                "niche_w": niche_w,
            }

    def _collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
        enc = tokenizer(
            [b["text_a"] for b in batch],
            [b["text_b"] for b in batch],
            padding=True,
            truncation=True,
            max_length=max_len,
            return_tensors="pt",
        )
        enc["hard"] = torch.tensor([b["hard"] for b in batch], dtype=torch.float32)
        enc["soft"] = torch.tensor([b["soft"] for b in batch], dtype=torch.float32)
        enc["has_teacher"] = torch.tensor([b["has_teacher"] for b in batch], dtype=torch.float32)
        enc["niche_w"] = torch.tensor([b["niche_w"] for b in batch], dtype=torch.float32)
        return enc

    def _make_loader(rows: list[dict[str, Any]], *, is_train: bool, bs: int) -> DataLoader:
        return DataLoader(
            _TextPairDataset(rows, is_train=is_train),
            batch_size=bs,
            shuffle=is_train,
            num_workers=args.num_workers,
            pin_memory=(device.type == "cuda"),
            collate_fn=_collate,
        )

    train_loader = _make_loader(train_records, is_train=True, bs=args.batch_size)
    val_loader = _make_loader(val_records, is_train=False, bs=args.eval_batch_size)
    bh_loader = _make_loader(brand_holdout_records, is_train=False, bs=args.eval_batch_size) if brand_holdout_records else None

    def _compute_loss(
        logits: torch.Tensor,
        hard: torch.Tensor,
        soft: torch.Tensor,
        has_teacher: torch.Tensor,
        niche_w: torch.Tensor,
    ) -> torch.Tensor:
        bce_raw = F.binary_cross_entropy_with_logits(logits, hard, reduction="none")
        # Asymmetric precision-first FP-weighted focal loss on niche head:
        # 4.0x on negative_ad/negative_cosplay/negative_off_niche, 2.5x on negative_cross_brand
        p_niche = torch.sigmoid(logits[:, 0])
        pt_niche = hard[:, 0] * p_niche + (1.0 - hard[:, 0]) * (1.0 - p_niche)
        focal_mod = (1.0 - pt_niche).clamp(min=1e-4).pow(args.focal_gamma)
        loss_niche = (bce_raw[:, 0] * focal_mod * niche_w).mean()

        # Ad head: upweight true ads (2.0x) so TikTok Shop / sponsored recall stays near 100%
        ad_weights = 1.0 + hard[:, 1]
        loss_ad = (bce_raw[:, 1] * ad_weights).mean() * 1.50
        loss_qual = bce_raw[:, 2].mean() * 0.60
        total = loss_niche + loss_ad + loss_qual

        if has_teacher.sum() > 0:
            # Apply matching asymmetric negative weights to distillation loss so soft targets reinforce FP suppression
            eff_kd_t = max(1.0, float(args.kd_temperature)) if args.cross_encoder_teacher else 1.0
            distill_raw = F.binary_cross_entropy_with_logits(logits / eff_kd_t, soft, reduction="none")
            distill_n = distill_raw[:, 0] * niche_w
            distill_a = distill_raw[:, 1] * 1.25
            distill_q = distill_raw[:, 2] * 0.50
            distill_per_row = (distill_n + distill_a + distill_q) * (eff_kd_t ** 2) / 3.0
            distill_loss = (distill_per_row * has_teacher).sum() / has_teacher.sum().clamp(min=1.0)
            total = (1.0 - args.distill_alpha) * total + args.distill_alpha * distill_loss
        return total

    def _eval_loader(loader: DataLoader) -> tuple[np.ndarray, np.ndarray]:
        model.eval()
        all_lg: list[np.ndarray] = []
        all_y: list[np.ndarray] = []
        with torch.no_grad():
            for batch in loader:
                hard = batch.pop("hard")
                batch.pop("soft")
                batch.pop("has_teacher")
                batch.pop("niche_w")
                batch = {k: v.to(device, non_blocking=True) for k, v in batch.items()}
                with torch.amp.autocast(
                    device_type=device.type,
                    dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                    enabled=(use_bf16 or use_fp16),
                ):
                    lg = model(**batch)
                all_lg.append(lg.float().cpu().numpy())
                all_y.append(hard.numpy())
        return np.concatenate(all_lg, axis=0), np.concatenate(all_y, axis=0)

    def _build_optim_sched(loader_len: int, num_epochs: int, lr_val: float) -> tuple[Any, Any]:
        no_decay = ("bias", "LayerNorm.weight", "layer_norm.weight")
        opt = torch.optim.AdamW(
            [
                {"params": [p for n, p in model.named_parameters() if not any(nd in n for nd in no_decay)], "weight_decay": args.weight_decay},
                {"params": [p for n, p in model.named_parameters() if any(nd in n for nd in no_decay)], "weight_decay": 0.0},
            ],
            lr=lr_val,
        )
        t_steps = max(1, loader_len * num_epochs // max(1, args.grad_accum))
        sch = get_cosine_schedule_with_warmup(opt, int(t_steps * args.warmup_ratio), t_steps)
        return opt, sch

    optimizer, scheduler = _build_optim_sched(len(train_loader), args.epochs, args.lr)
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    best_ckpt = args.output_dir / "m1a_best.pt"
    best_score = -1e9
    best_val_logits: np.ndarray | None = None
    best_val_targets: np.ndarray | None = None
    best_bh_logits: np.ndarray | None = None
    best_bh_targets: np.ndarray | None = None
    history: list[dict[str, Any]] = []

    def _run_one_epoch(
        loader: DataLoader,
        opt: Any,
        sched: Any,
        epoch_label: str,
    ) -> None:
        nonlocal best_score, best_val_logits, best_val_targets, best_bh_logits, best_bh_targets
        model.train()
        t_ep = time.monotonic()
        run_loss = 0.0
        opt.zero_grad(set_to_none=True)

        for step, batch in enumerate(loader, start=1):
            hard = batch.pop("hard").to(device, non_blocking=True)
            soft = batch.pop("soft").to(device, non_blocking=True)
            has_t = batch.pop("has_teacher").to(device, non_blocking=True)
            niche_w = batch.pop("niche_w").to(device, non_blocking=True)
            batch = {k: v.to(device, non_blocking=True) for k, v in batch.items()}
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                logits = model(**batch)
                loss = _compute_loss(logits, hard, soft, has_t, niche_w) / float(max(1, args.grad_accum))

            if use_fp16:
                scaler.scale(loss).backward()
            else:
                loss.backward()
            run_loss += float(loss.item()) * max(1, args.grad_accum)

            if step % args.grad_accum == 0 or step == len(loader):
                if use_fp16:
                    scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                if use_fp16:
                    scaler.step(opt)
                    scaler.update()
                else:
                    opt.step()
                sched.step()
                opt.zero_grad(set_to_none=True)

        val_lg, val_y = _eval_loader(val_loader)
        bh_lg, bh_y = _eval_loader(bh_loader) if bh_loader is not None else (None, None)
        val_p_niche = sigmoid_numpy(val_lg[:, 0])
        val_p_ad = sigmoid_numpy(val_lg[:, 1])
        bh_probs = (sigmoid_numpy(bh_lg[:, 0]), sigmoid_numpy(bh_lg[:, 1])) if bh_lg is not None else None

        thr_info = select_precision_first_threshold(
            val_p_niche,
            val_p_ad,
            val_records,
            max_veto_fp_rate=args.target_veto_fpr,
            max_cross_brand_fp_rate=args.max_cross_brand_fpr,
            min_threshold=args.min_threshold,
            brand_holdout_probs=bh_probs,
            brand_holdout_records=brand_holdout_records or None,
        )
        ep_row = {
            "epoch": epoch_label,
            "train_loss": round(run_loss / max(1, len(loader)), 5),
            "niche_threshold": thr_info["niche_threshold"],
            "val_f1": thr_info["val_f1"],
            "val_macro_f1": thr_info["val_macro_f1"],
            "val_veto_fpr": thr_info["val_veto_fpr"],
            "val_cross_brand_fpr": thr_info["val_cross_brand_fpr"],
            "effective_veto_fpr": thr_info["effective_veto_fpr"],
            "effective_cross_brand_fpr": thr_info["effective_cross_brand_fpr"],
            "objective_macro_f1": thr_info["objective_macro_f1"],
            "meets_all_calibration_gates": thr_info["meets_all_calibration_gates"],
            "epoch_s": round(time.monotonic() - t_ep, 2),
        }
        history.append(ep_row)
        print(
            f"[M1a {epoch_label}] loss={ep_row['train_loss']:.4f} obj_mf1={ep_row['objective_macro_f1']:.4f} "
            f"thr={ep_row['niche_threshold']:.3f} eff_veto_fpr={ep_row['effective_veto_fpr']*100:.2f}% "
            f"eff_cb_fpr={ep_row['effective_cross_brand_fpr']*100:.2f}% ({ep_row['epoch_s']:.1f}s)"
        )
        score = (
            float(ep_row["objective_macro_f1"])
            + (0.08 if ep_row["meets_all_calibration_gates"] else 0.0)
            + (0.04 if thr_info["meets_fp_gate"] else 0.0)
            - 2.0 * float(ep_row["effective_veto_fpr"])
            - 0.25 * float(ep_row["effective_cross_brand_fpr"])
        )
        if score > best_score:
            best_score = score
            best_val_logits = val_lg
            best_val_targets = val_y
            best_bh_logits = bh_lg
            best_bh_targets = bh_y
            torch.save(model.state_dict(), best_ckpt)

    # Phase 1: Base training epochs
    for epoch in range(1, args.epochs + 1):
        _run_one_epoch(train_loader, optimizer, scheduler, f"Epoch {epoch}/{args.epochs}")

    # Phase 2: Online Hard-Negative Mining (HNM) epochs to sharpen precision-first boundaries
    if args.hnm_epochs > 0:
        model.load_state_dict(torch.load(best_ckpt, map_location=device, weights_only=True))
        mine_loader = _make_loader(train_records, is_train=False, bs=args.eval_batch_size)
        tr_lg, _ = _eval_loader(mine_loader)
        tr_p_niche = sigmoid_numpy(tr_lg[:, 0])

        positives = [r for r in train_records if int(r.get("niche_label", 0)) == 1]
        hard_negs: list[dict[str, Any]] = []
        easy_negs: list[dict[str, Any]] = []
        scored_negs: list[tuple[float, dict[str, Any]]] = []
        for r, p_val in zip(train_records, tr_p_niche):
            if int(r.get("niche_label", 0)) == 0:
                b = str(r.get("bucket") or "")
                is_hard = (b in _VETO_BUCKETS and p_val >= 0.08) or (b == "negative_cross_brand" and p_val >= 0.15)
                if is_hard:
                    scored_negs.append((float(p_val), r))
                else:
                    easy_negs.append(r)

        scored_negs.sort(key=lambda x: -x[0])
        cap_hard = max(1000, int(0.35 * len(train_records)))
        hard_negs = [r for _, r in scored_negs[:cap_hard]]
        hnm_rng = random.Random(args.seed + 303)
        keep_easy = hnm_rng.sample(easy_negs, k=min(len(easy_negs), max(len(positives), int(0.35 * len(easy_negs)))))
        # Oversample hardest false-positive negatives 2x alongside all positives + retained easy negatives
        hnm_rows = positives + hard_negs + hard_negs + keep_easy
        print(
            f"[M1a HNM] Mined {len(hard_negs):,} hard negatives (2x oversampled) + "
            f"{len(positives):,} pos + {len(keep_easy):,} easy neg -> {len(hnm_rows):,} rows for {args.hnm_epochs} HNM epochs"
        )
        hnm_loader = _make_loader(hnm_rows, is_train=True, bs=args.batch_size)
        hnm_opt, hnm_sched = _build_optim_sched(len(hnm_loader), args.hnm_epochs, args.lr * 0.30)
        for h_ep in range(1, args.hnm_epochs + 1):
            _run_one_epoch(hnm_loader, hnm_opt, hnm_sched, f"HNM {h_ep}/{args.hnm_epochs}")

    # Reload best weights on CPU -> Calibrate on val + brand_holdout -> Export ONNX FP32 -> Quantize INT8 -> Benchmark CPU
    model.load_state_dict(torch.load(best_ckpt, map_location="cpu", weights_only=True))
    model.eval().cpu()
    assert best_val_logits is not None and best_val_targets is not None

    cal_lg = np.concatenate([best_val_logits, best_bh_logits], axis=0) if best_bh_logits is not None else best_val_logits
    cal_y = np.concatenate([best_val_targets, best_bh_targets], axis=0) if best_bh_targets is not None else best_val_targets
    cal = fit_per_head_temperatures(cal_lg, cal_y)
    cal_temps = cal["temperatures"]

    cal_niche_p = sigmoid_numpy(best_val_logits[:, 0], cal_temps[0])
    cal_ad_p = sigmoid_numpy(best_val_logits[:, 1], cal_temps[1])
    cal_bh_probs = (
        (sigmoid_numpy(best_bh_logits[:, 0], cal_temps[0]), sigmoid_numpy(best_bh_logits[:, 1], cal_temps[1]))
        if best_bh_logits is not None
        else None
    )
    best_thr = select_precision_first_threshold(
        cal_niche_p,
        cal_ad_p,
        val_records,
        max_veto_fp_rate=args.target_veto_fpr,
        max_cross_brand_fp_rate=args.max_cross_brand_fpr,
        min_threshold=args.min_threshold,
        brand_holdout_probs=cal_bh_probs,
        brand_holdout_records=brand_holdout_records or None,
    )

    export_dir = args.output_dir / "export"
    export_dir.mkdir(parents=True, exist_ok=True)
    tokenizer.save_pretrained(export_dir)
    if not (export_dir / "tokenizer.json").is_file() and hasattr(tokenizer, "backend_tokenizer"):
        tokenizer.backend_tokenizer.save(str(export_dir / "tokenizer.json"))

    include_tti = bool(preset.get("uses_token_type_ids", True)) and getattr(model.encoder.config, "type_vocab_size", 0) > 0
    sample = tokenizer(
        ["brand: vtubers Clips | topic: vtubers | gaming: no | keywords: vtuber, hololive"],
        ["platform: tiktok | author: @holoclips | caption: she forgot to mute again"],
        padding="max_length",
        truncation=True,
        max_length=min(max_len, 64),
        return_tensors="pt",
    )

    class _OnnxExportWrapper(nn.Module):
        def __init__(self, inner: M1aCrossEncoder, use_tti: bool) -> None:
            super().__init__()
            self.inner = inner
            self.use_tti = use_tti

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor,
            token_type_ids: torch.Tensor | None = None,
        ) -> torch.Tensor:
            if self.use_tti and token_type_ids is not None:
                return self.inner(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids)
            return self.inner(input_ids=input_ids, attention_mask=attention_mask)

    wrapper = _OnnxExportWrapper(model, include_tti).eval()
    fp32_path = export_dir / "m1a_text_fp32.onnx"
    int8_path = export_dir / "m1a_text_int8.onnx"

    if include_tti and "token_type_ids" in sample:
        dummy_args = (sample["input_ids"], sample["attention_mask"], sample["token_type_ids"])
        in_names = ["input_ids", "attention_mask", "token_type_ids"]
        dyn_axes = {
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "token_type_ids": {0: "batch", 1: "seq"},
            "logits": {0: "batch"},
        }
    else:
        dummy_args = (sample["input_ids"], sample["attention_mask"])
        in_names = ["input_ids", "attention_mask"]
        dyn_axes = {
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "logits": {0: "batch"},
        }

    export_onnx_legacy_safe(
        wrapper,
        dummy_args,
        fp32_path,
        input_names=in_names,
        output_names=["logits"],
        dynamic_axes=dyn_axes,
        opset_version=17,
    )
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        op_types_to_quantize=["MatMul", "Gemm"],
        weight_type=QuantType.QInt8,
    )

    # CPU INT8 parity & dynamic-length batch-1 latency benchmark
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 4
    sess_opts.inter_op_num_threads = 1
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    sess_in = {i.name for i in sess.get_inputs()}

    lat_ms: list[float] = []
    int8_preds: list[int] = []
    probe_n = min(128, len(val_records))
    for r in val_records[:probe_n]:
        enc = tokenizer(
            [r["brand_summary"]],
            [strip_topic_segment(str(r["item_text"]))],
            padding=True,
            truncation=True,
            max_length=max_len,
            return_tensors="np",
        )
        feed = {k: v.astype(np.int64) for k, v in enc.items() if k in sess_in}
        t0 = time.perf_counter()
        lg = sess.run(["logits"], feed)[0][0]
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        p_n = float(sigmoid_numpy(lg[0], cal_temps[0]))
        p_a = float(sigmoid_numpy(lg[1], cal_temps[1]))
        int8_preds.append(1 if (p_n >= best_thr["niche_threshold"] and p_a < best_thr["ad_veto_threshold"]) else 0)

    fp32_preds = [
        1 if (cal_niche_p[i] >= best_thr["niche_threshold"] and cal_ad_p[i] < best_thr["ad_veto_threshold"]) else 0
        for i in range(probe_n)
    ]
    agreement = sum(1 for a, b in zip(fp32_preds, int8_preds) if a == b) / float(max(1, probe_n))
    lat_sorted = sorted(lat_ms)
    p50_ms = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95_ms = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))] if lat_sorted else 0.0

    if args.drop_fp32_after_quant and int8_path.is_file():
        fp32_path.unlink(missing_ok=True)

    threshold_sweep = best_thr.pop("threshold_sweep", [])
    brand_holdout_metrics = best_thr.pop("brand_holdout_metrics", None)

    meta = {
        "schema_version": 2,
        "round": 2,
        "specialist": "m1a_niche_text",
        "backbone_key": args.backbone,
        "hf_id": hf_id,
        "onnx_filename": int8_path.name,
        "tokenizer_filename": "tokenizer.json",
        "heads": list(TEXT_HEAD_NAMES),
        "max_length": max_len,
        "input_names": sorted(sess_in),
        "temperatures": cal_temps,
        "calibration": cal,
        "niche_threshold": best_thr["niche_threshold"],
        "ad_veto_threshold": best_thr["ad_veto_threshold"],
        "quality_min_threshold": 0.25,
        "val_metrics": best_thr,
        "brand_holdout_metrics": brand_holdout_metrics,
        "threshold_sweep": threshold_sweep,
        "loss_config": {
            "veto_fp_weight": args.veto_fp_weight,
            "cross_brand_fp_weight": args.cross_brand_fp_weight,
            "focal_gamma": args.focal_gamma,
            "hnm_epochs": args.hnm_epochs,
            "brand_aug_prob": args.brand_aug_prob,
            "distill_alpha": args.distill_alpha,
            "kd_temperature": args.kd_temperature,
        },
        "teacher_summary": teacher_summary,
        "onnx_stats": {
            "int8_size_mb": round(int8_path.stat().st_size / (1024 * 1024), 2),
            "fp32_vs_int8_agreement": round(agreement, 4),
            "cpu_b1_p50_ms": round(p50_ms, 2),
            "cpu_b1_p95_ms": round(p95_ms, 2),
        },
        "trained_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (export_dir / "m1a_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    summary = {"meta": meta, "history": history}
    (args.output_dir / "m1a_train_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Train Specialist M1a Text Cross-Encoder on Colab GPU (Round 2).")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--brand-holdout-val-file", type=Path, default=None, help="Optional brand-grouped holdout val JSONL for unseen-brand calibration")
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--backbone", type=str, default=M1A_DEFAULT_BACKBONE, choices=sorted(M1A_STUDENT_BACKBONES.keys()))
    ap.add_argument("--max-length", type=int, default=M1A_DEFAULT_MAX_LENGTH)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--hnm-epochs", type=int, default=2, help="Online hard-negative mining epochs after base training")
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--eval-batch-size", type=int, default=256)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=4e-5)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--warmup-ratio", type=float, default=0.08)
    ap.add_argument("--veto-fp-weight", type=float, default=4.0, help="Asymmetric FP weight for negative_ad/cosplay/off_niche")
    ap.add_argument("--cross-brand-fp-weight", type=float, default=2.5, help="Asymmetric FP weight for negative_cross_brand")
    ap.add_argument("--focal-gamma", type=float, default=1.5, help="Focal loss gamma on niche_prob head")
    ap.add_argument("--brand-aug-prob", type=float, default=0.50, help="Dynamic brand_summary augmentation probability")
    ap.add_argument("--min-threshold", type=float, default=0.55, help="Hard floor for niche_threshold calibration")
    ap.add_argument("--target-veto-fpr", type=float, default=0.002, help="Target veto FPR on val & brand holdout")
    ap.add_argument("--max-cross-brand-fpr", type=float, default=0.04, help="Target cross-brand FPR on val & brand holdout")
    ap.add_argument("--distill-alpha", type=float, default=0.40)
    ap.add_argument("--kd-temperature", type=float, default=2.0)
    ap.add_argument("--cross-encoder-teacher", type=str, default="", help="Optional GPU cross-encoder teacher (e.g. BAAI/bge-large-en-v1.5)")
    ap.add_argument("--teacher-epochs", type=int, default=3)
    ap.add_argument("--teacher-lr", type=float, default=2e-5)
    ap.add_argument("--teacher-model", type=str, default="", help="Optional Qwen2.5-32B/72B LLM teacher model ID")
    ap.add_argument("--teacher-max-rows", type=int, default=4000)
    ap.add_argument("--num-workers", type=int, default=4)
    ap.add_argument("--no-bf16", action="store_true")
    ap.add_argument("--drop-fp32-after-quant", action="store_true", default=True)
    ap.add_argument("--seed", type=int, default=42)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    summary = train_and_export_m1a(args)
    m = summary["meta"]
    vm = m["val_metrics"]
    print(
        f"[M1a R2 Done] backbone={m['backbone_key']} max_len={m['max_length']} thr={m['niche_threshold']:.3f} "
        f"val_mf1={vm['val_macro_f1']:.4f} eff_veto_fpr={vm['effective_veto_fpr']*100:.2f}% "
        f"eff_cb_fpr={vm['effective_cross_brand_fpr']*100:.2f}% | "
        f"INT8={m['onnx_stats']['int8_size_mb']}MB agree={m['onnx_stats']['fp32_vs_int8_agreement']:.4f} "
        f"CPU p50={m['onnx_stats']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

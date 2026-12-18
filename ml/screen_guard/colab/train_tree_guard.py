"""Specialist M2a — Multi-Head UI-Tree / Browser-DOM Guard-0 + Screen-State + Popup Trainer & INT8 ONNX Exporter (Round 3).

Colab Python 3.13 + PyTorch 2.9 mandatory safeguards built in:
  1. Student backbones are strictly native Rust ``tokenizer.json`` WordPiece models
     (``minilm-l3`` = ``sentence-transformers/paraphrase-MiniLM-L3-v2`` default, ``max_length=128``,
     ``< 6 ms`` solo CPU INT8; also ``minilm-l3-uncased``, ``msmarco-minilm-l4``, ``minilm-l6``, ``bge-small``).
     NEVER loads SentencePiece-only ``deberta-v3`` with ``use_fast=True``.
  2. Round-3 GPU Teacher -> Student Distillation on Colab G4 Blackwell (``bf16`` + ``tf32``):
     Trains a 3-head ``BAAI/bge-large-en-v1.5`` teacher, caches soft logits, and distills into the fast
     3-layer/4-layer Rust-tokenizer student with ``4x`` real-XML weighting and ``>= 55%`` real/real-template
     batch sampling.
  3. Post-training per-head temperature calibration + validation-calibrated ``guard0_hazard_threshold``
     (``1 - P(safe) >= tau_hazard``, targeting ``100%`` hazard recall and ``<= 2%`` caption hard-neg FP).
  4. ``torch.onnx.export(..., opset_version=17, dynamo=False)`` with ``except TypeError:`` fallback.

Pure-NumPy math, weighting & calibration helpers are importable without ``torch`` for fast local unit tests.
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import os
import random
import shutil
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robotapp.screen_guard_ml import (
    GUARD0_HAZARD_LABELS,
    GUARD0_LABELS,
    GUARD0_LABEL_TO_ID,
    POPUP_ACTION_LABELS,
    POPUP_ACTION_LABEL_TO_ID,
    SCREEN_STATE_LABELS,
    SCREEN_STATE_LABEL_TO_ID,
)

# Strictly native Rust `tokenizer.json` WordPiece backbones for fast CPU ONNX student M2a!
STUDENT_BACKBONES: dict[str, dict[str, Any]] = {
    "minilm-l3": {
        "hf_id": "sentence-transformers/paraphrase-MiniLM-L3-v2",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 18,
    },
    "minilm-l3-uncased": {
        "hf_id": "nreimers/MiniLM-L3-H384-uncased",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 18,
    },
    "msmarco-minilm-l4": {
        "hf_id": "cross-encoder/ms-marco-MiniLM-L-4-v2",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 20,
    },
    "minilm-l6": {
        "hf_id": "sentence-transformers/all-MiniLM-L6-v2",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 22,
    },
    "bge-small": {
        "hf_id": "BAAI/bge-small-en-v1.5",
        "max_length": 128,
        "uses_token_type_ids": True,
        "expected_int8_mb": 33,
    },
}

DEFAULT_TEACHER_BACKBONE: str = "BAAI/bge-large-en-v1.5"
_FORBIDDEN_FAST_TOKENIZER_PATTERNS: tuple[str, ...] = ("deberta-v3", "deberta_v3", "xlm-roberta", "t5-")


# ---------------------------------------------------------------------------
# Pure-NumPy Calibration, Real-Dominant Weighting & Metrics (Testable Without Torch)
# ---------------------------------------------------------------------------


def softmax_numpy(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    t = max(1e-4, float(temperature))
    scaled = np.asarray(logits, dtype=np.float64) / t
    shifted = scaled - np.max(scaled, axis=-1, keepdims=True)
    exp_x = np.exp(shifted)
    return exp_x / np.sum(exp_x, axis=-1, keepdims=True)


def compute_effective_class_weights(
    label_ids: Sequence[int],
    num_classes: int,
    *,
    beta: float = 0.995,
    boost_indices: Mapping[int, float] | None = None,
    max_weight_ratio: float = 5.0,
) -> list[float]:
    """Cui et al. effective-number inverse class weights with ratio clamping and optional hazard boost."""
    cnt = Counter(int(y) for y in label_ids)
    raw: list[float] = []
    for c in range(num_classes):
        n = max(1, cnt.get(c, 0))
        eff = (1.0 - (beta**n)) / (1.0 - beta) if beta < 1.0 else float(n)
        w = 1.0 / max(1e-8, eff)
        raw.append(w)
    if raw and max_weight_ratio > 1.0:
        min_w = min(raw)
        cap = min_w * float(max_weight_ratio)
        raw = [min(w, cap) for w in raw]
    if boost_indices:
        for c, mult in boost_indices.items():
            if 0 <= int(c) < len(raw):
                raw[int(c)] *= float(mult)
    mean_w = sum(raw) / float(max(1, len(raw)))
    return [round(w / mean_w, 6) for w in raw]


def _row_source_tier(row: Mapping[str, Any]) -> str:
    tier = str(row.get("source_tier") or "").strip().lower()
    if tier in ("real", "real_template", "hard_negative", "hard_positive", "synth"):
        return tier
    src = str(row.get("source") or "").lower()
    if src in ("incidents", "tests_fixtures", "robotapp_root_xml", "nfp", "sst_tmp", "nfp_tmp", "robotapp_stack"):
        return "real"
    if "real_template" in src or "popups_json" in src or "safety_synth" in src:
        return "real_template"
    if "hard_negative" in src or bool(row.get("is_hard_negative")):
        return "hard_negative"
    if "hard_positive" in src:
        return "hard_positive"
    return "synth"


def compute_tree_loss_weights(
    rows: Sequence[Mapping[str, Any]],
    *,
    real_weight: float = 4.0,
    real_template_weight: float = 2.0,
    hard_pair_weight: float = 2.0,
    synth_weight: float = 1.0,
) -> list[float]:
    """Per-sample loss weight giving real pre-cutoff XMLs 4x weight over pure synthetic trees."""
    out: list[float] = []
    for r in rows:
        if "sample_weight" in r and r["sample_weight"] is not None:
            w = float(r["sample_weight"])
            if w > 0.0:
                out.append(round(w, 4))
                continue
        tier = _row_source_tier(r)
        if tier == "real":
            out.append(float(real_weight))
        elif tier == "real_template":
            out.append(float(real_template_weight))
        elif tier in ("hard_negative", "hard_positive"):
            out.append(float(hard_pair_weight))
        else:
            out.append(float(synth_weight))
    return out


def compute_tree_sampler_weights(
    rows: Sequence[Mapping[str, Any]],
    *,
    min_real_domain_fraction: float = 0.55,
    real_vs_template_boost: float = 2.5,
) -> list[float]:
    """Compute per-sample WeightedRandomSampler weights guaranteeing >=55% real/real-template XMLs per batch."""
    if not rows:
        return []
    tiers = [_row_source_tier(r) for r in rows]
    real_idxs = [i for i, t in enumerate(tiers) if t in ("real", "real_template")]
    other_idxs = [i for i, t in enumerate(tiers) if t not in ("real", "real_template")]

    if not real_idxs or not other_idxs:
        return [1.0 for _ in rows]

    raw_real = [float(real_vs_template_boost) if tiers[i] == "real" else 1.0 for i in real_idxs]
    sum_real = sum(raw_real)
    raw_other = [1.5 if tiers[i] in ("hard_negative", "hard_positive") else 1.0 for i in other_idxs]
    sum_other = sum(raw_other)

    target_real = max(0.50, min(0.80, float(min_real_domain_fraction)))
    target_other = 1.0 - target_real

    weights = [0.0] * len(rows)
    for idx, w in zip(real_idxs, raw_real):
        weights[idx] = target_real * (w / max(1e-9, sum_real))
    for idx, w in zip(other_idxs, raw_other):
        weights[idx] = target_other * (w / max(1e-9, sum_other))
    scale = float(len(rows)) / max(1e-9, sum(weights))
    return [round(w * scale, 6) for w in weights]


def multiclass_nll(logits: np.ndarray, y_true: Sequence[int], temperature: float = 1.0) -> float:
    probs = softmax_numpy(logits, temperature=temperature)
    y = np.asarray(y_true, dtype=np.int64)
    if len(y) == 0:
        return 0.0
    p_true = np.clip(probs[np.arange(len(y)), y], 1e-12, 1.0)
    return float(-np.mean(np.log(p_true)))


def expected_calibration_error(probs: np.ndarray, y_true: Sequence[int], n_bins: int = 12) -> float:
    p = np.asarray(probs, dtype=np.float64)
    y = np.asarray(y_true, dtype=np.int64)
    if len(y) == 0:
        return 0.0
    conf = np.max(p, axis=-1)
    pred = np.argmax(p, axis=-1)
    acc = (pred == y).astype(np.float64)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (conf >= lo) & (conf <= hi if i == n_bins - 1 else conf < hi)
        if np.any(mask):
            ece += float(np.mean(mask)) * abs(float(np.mean(acc[mask])) - float(np.mean(conf[mask])))
    return round(float(ece), 5)


def fit_temperature_scaling(
    val_logits: np.ndarray,
    val_labels: Sequence[int],
    *,
    t_min: float = 0.25,
    t_max: float = 5.0,
) -> dict[str, float]:
    """Fit scalar temperature minimizing validation NLL via golden-section search (zero SciPy dep)."""
    logits = np.asarray(val_logits, dtype=np.float64)
    y = np.asarray(val_labels, dtype=np.int64)
    if len(y) == 0:
        return {"temperature": 1.0, "nll_before": 0.0, "nll_after": 0.0, "ece_before": 0.0, "ece_after": 0.0}

    nll_before = multiclass_nll(logits, y, 1.0)
    ece_before = expected_calibration_error(softmax_numpy(logits, 1.0), y)
    grid = np.exp(np.linspace(math.log(t_min), math.log(t_max), 45))
    losses = [multiclass_nll(logits, y, float(t)) for t in grid]
    best_idx = int(np.argmin(losses))
    lo = float(grid[max(0, best_idx - 1)])
    hi = float(grid[min(len(grid) - 1, best_idx + 1)])
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    for _ in range(32):
        c = hi - phi * (hi - lo)
        d = lo + phi * (hi - lo)
        if multiclass_nll(logits, y, c) < multiclass_nll(logits, y, d):
            hi = d
        else:
            lo = c
    best_t = float((lo + hi) * 0.5)
    nll_after = multiclass_nll(logits, y, best_t)
    ece_after = expected_calibration_error(softmax_numpy(logits, best_t), y)
    return {
        "temperature": round(best_t, 5),
        "nll_before": round(nll_before, 5),
        "nll_after": round(nll_after, 5),
        "ece_before": round(ece_before, 5),
        "ece_after": round(ece_after, 5),
    }


def calibrate_guard0_hazard_threshold(
    val_guard0_logits: np.ndarray,
    val_rows: Sequence[Mapping[str, Any]],
    *,
    temperature: float = 1.0,
    max_caption_hn_fpr: float = 0.02,
    max_safe_fpr: float = 0.04,
) -> dict[str, Any]:
    """Select `guard0_hazard_threshold` on `1 - P_cal(safe)` targeting 100% val hazard recall & <=2% caption HN FP."""
    probs = softmax_numpy(val_guard0_logits, temperature=temperature)
    if len(val_rows) == 0 or probs.shape[0] != len(val_rows):
        return {
            "guard0_hazard_threshold": 0.45,
            "val_hazard_recall": 0.0,
            "val_caption_hn_fpr": 0.0,
            "val_safe_fpr": 0.0,
        }

    p_haz = np.clip(1.0 - probs[:, GUARD0_LABEL_TO_ID["safe"]], 0.0, 1.0)
    y_haz = np.array([1 if int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])) > 0 else 0 for r in val_rows], dtype=np.int64)
    is_hn = np.array([bool(r.get("is_hard_negative", False)) and y_haz[i] == 0 for i, r in enumerate(val_rows)], dtype=bool)
    is_safe = (y_haz == 0)

    n_haz = int(np.sum(y_haz == 1))
    n_hn = int(np.sum(is_hn))
    n_safe = int(np.sum(is_safe))

    grid = [round(x, 3) for x in (0.05, 0.08, 0.10, 0.12, 0.15, 0.18, 0.20, 0.22, 0.25, 0.28, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65)]
    best_ideal: dict[str, Any] | None = None
    best_fallback: dict[str, Any] | None = None

    for tau in grid:
        pred_h = p_haz >= tau
        rec = float(np.sum(pred_h & (y_haz == 1))) / float(max(1, n_haz))
        hn_fpr = float(np.sum(pred_h & is_hn)) / float(max(1, n_hn)) if n_hn > 0 else 0.0
        safe_fpr = float(np.sum(pred_h & is_safe)) / float(max(1, n_safe)) if n_safe > 0 else 0.0
        cand = {
            "guard0_hazard_threshold": tau,
            "val_hazard_recall": round(rec, 4),
            "val_caption_hn_fpr": round(hn_fpr, 4),
            "val_safe_fpr": round(safe_fpr, 4),
        }
        # Prefer 100% hazard recall AND <=2% caption HN FP AND <=4% overall safe FPR, picking a balanced tau
        score = 3.0 * rec - 2.0 * hn_fpr - 1.0 * safe_fpr
        if best_fallback is None or score > best_fallback["_score"]:
            best_fallback = {**cand, "_score": score}
        if rec >= 0.9999 and hn_fpr <= max_caption_hn_fpr and safe_fpr <= max_safe_fpr:
            # Among 100%-recall feasible thresholds, prefer lower safe_fpr, then higher tau (cleaner margin)
            if best_ideal is None or (safe_fpr < best_ideal["val_safe_fpr"] - 1e-6) or (
                abs(safe_fpr - best_ideal["val_safe_fpr"]) <= 1e-6 and tau > best_ideal["guard0_hazard_threshold"]
            ):
                best_ideal = cand

    chosen = best_ideal or ({k: v for k, v in best_fallback.items() if k != "_score"} if best_fallback else {"guard0_hazard_threshold": 0.45, "val_hazard_recall": 0.0, "val_caption_hn_fpr": 0.0, "val_safe_fpr": 0.0})
    # Apply slight conservative safety margin (-0.05, floored at 0.12) when ideal recall=100% was achieved at a high tau
    if best_ideal is not None and chosen["guard0_hazard_threshold"] >= 0.30:
        margin_tau = round(max(0.15, chosen["guard0_hazard_threshold"] - 0.05), 3)
        pred_m = p_haz >= margin_tau
        m_hn_fpr = float(np.sum(pred_m & is_hn)) / float(max(1, n_hn)) if n_hn > 0 else 0.0
        m_safe_fpr = float(np.sum(pred_m & is_safe)) / float(max(1, n_safe)) if n_safe > 0 else 0.0
        if m_hn_fpr <= max_caption_hn_fpr and m_safe_fpr <= max_safe_fpr:
            chosen = {
                "guard0_hazard_threshold": margin_tau,
                "val_hazard_recall": 1.0,
                "val_caption_hn_fpr": round(m_hn_fpr, 4),
                "val_safe_fpr": round(m_safe_fpr, 4),
            }
    return chosen


def compute_macro_f1_ids(y_true: Sequence[int], y_pred: Sequence[int], num_classes: int) -> float:
    f1s: list[float] = []
    for c in range(num_classes):
        tp = sum(1 for a, b in zip(y_true, y_pred) if a == c and b == c)
        fp = sum(1 for a, b in zip(y_true, y_pred) if a != c and b == c)
        fn = sum(1 for a, b in zip(y_true, y_pred) if a == c and b != c)
        if tp + fn == 0:
            continue
        prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / float(tp + fn)
        f1s.append((2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0)
    return round(sum(f1s) / float(max(1, len(f1s))), 4)


def assert_not_frozen_test_path(path: Path) -> None:
    low = str(path).replace("\\", "/").lower()
    if "frozen_test" in low:
        raise ValueError(f"REFUSED: frozen_test file must NEVER enter training/validation: {path}")


def validate_student_backbone(hf_id: str) -> None:
    """Enforce mandatory fix #3: never load SentencePiece-only deberta-v3 with use_fast=True for M2a."""
    low = (hf_id or "").lower()
    for bad in _FORBIDDEN_FAST_TOKENIZER_PATTERNS:
        if bad in low:
            raise ValueError(
                f"REFUSED: {hf_id!r} is SentencePiece-only and incompatible with Rust tokenizer.json CPU ONNX "
                f"(use minilm-l3, msmarco-minilm-l4, minilm-l6, or bge-small; GPU teachers must use use_fast=False if SentencePiece)."
            )


def load_teacher_tokenizer(hf_id: str) -> Any:
    """GPU-teacher-only tokenizer loader that avoids transformers v5 tiktoken crash on SentencePiece models."""
    from transformers import AutoTokenizer  # type: ignore[import-not-found]

    low = (hf_id or "").lower()
    use_fast = not any(bad in low for bad in _FORBIDDEN_FAST_TOKENIZER_PATTERNS)
    return AutoTokenizer.from_pretrained(hf_id, use_fast=use_fast)


# ---------------------------------------------------------------------------
# PyTorch Multi-Head Teacher->Student Distillation & ONNX Export (Colab GPU)
# ---------------------------------------------------------------------------


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    assert_not_frozen_test_path(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def train_and_export_tree_guard(args: argparse.Namespace) -> dict[str, Any]:
    import onnxruntime as ort  # type: ignore[import-not-found]
    import torch  # type: ignore[import-not-found]
    import torch.nn as nn  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]
    from onnxruntime.quantization import QuantType, quantize_dynamic  # type: ignore[import-not-found]
    from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler  # type: ignore[import-not-found]
    from transformers import AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup  # type: ignore[import-not-found]

    preset = STUDENT_BACKBONES[args.backbone]
    hf_id = preset["hf_id"]
    validate_student_backbone(hf_id)

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        if hasattr(torch, "set_float32_matmul_precision"):
            torch.set_float32_matmul_precision("high")

    train_rows = _load_jsonl(args.train_file)
    val_rows = _load_jsonl(args.val_file)
    assert train_rows and val_rows, "Both train_file and val_file must be non-empty"

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = bool(torch.cuda.is_available() and not args.no_bf16 and torch.cuda.is_bf16_supported())
    amp_dtype = torch.bfloat16 if use_bf16 else (torch.float16 if torch.cuda.is_available() else torch.float32)

    class _TaskHead(nn.Module):
        def __init__(self, in_dim: int, num_classes: int, dropout: float = 0.15) -> None:
            super().__init__()
            mid = max(64, in_dim // 2)
            self.net = nn.Sequential(
                nn.Linear(in_dim, mid),
                nn.GELU(),
                nn.Dropout(dropout),
                nn.Linear(mid, num_classes),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.net(x)

    class _MultiHeadTreeGuard(nn.Module):
        def __init__(self, model_name: str, dropout: float = 0.15) -> None:
            super().__init__()
            self.encoder = AutoModel.from_pretrained(model_name)
            hidden = int(self.encoder.config.hidden_size)
            self.fuse = nn.Sequential(
                nn.LayerNorm(hidden * 2),
                nn.Linear(hidden * 2, hidden),
                nn.GELU(),
                nn.Dropout(dropout),
            )
            self.guard0_head = _TaskHead(hidden, len(GUARD0_LABELS), dropout=dropout)
            self.screen_state_head = _TaskHead(hidden, len(SCREEN_STATE_LABELS), dropout=dropout)
            self.popup_action_head = _TaskHead(hidden, len(POPUP_ACTION_LABELS), dropout=dropout)
            self._accepts_tti = "token_type_ids" in set(inspect.signature(self.encoder.forward).parameters.keys())

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor,
            token_type_ids: torch.Tensor | None = None,
        ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
            if self._accepts_tti and token_type_ids is not None:
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids)
            else:
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
            tokens = out.last_hidden_state
            mask = attention_mask.unsqueeze(-1).to(tokens.dtype)
            mean_pooled = (tokens * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
            cls_pooled = tokens[:, 0, :]
            h = self.fuse(torch.cat([cls_pooled, mean_pooled], dim=-1))
            return self.guard0_head(h), self.screen_state_head(h), self.popup_action_head(h)

    # Class-balanced weights + real-dominant sample weights (4x for real pre-cutoff XMLs!)
    g0_boost = {GUARD0_LABEL_TO_ID[lbl]: float(args.hazard_weight) for lbl in GUARD0_HAZARD_LABELS}
    g0_w = torch.tensor(
        compute_effective_class_weights(
            [int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])) for r in train_rows],
            len(GUARD0_LABELS),
            boost_indices=g0_boost,
            max_weight_ratio=4.0,
        ),
        dtype=torch.float32,
        device=device,
    )
    st_w = torch.tensor(
        compute_effective_class_weights(
            [int(r.get("screen_state_id", SCREEN_STATE_LABEL_TO_ID[r["screen_state"]])) for r in train_rows],
            len(SCREEN_STATE_LABELS),
            max_weight_ratio=4.0,
        ),
        dtype=torch.float32,
        device=device,
    )
    pa_boost = {
        POPUP_ACTION_LABEL_TO_ID["stop_needs_human"]: 1.35,
        POPUP_ACTION_LABEL_TO_ID["press_back"]: 1.35,
        POPUP_ACTION_LABEL_TO_ID["safe_dismiss"]: 1.25,
    }
    pa_w = torch.tensor(
        compute_effective_class_weights(
            [int(r.get("popup_action_id", POPUP_ACTION_LABEL_TO_ID[r["popup_action"]])) for r in train_rows],
            len(POPUP_ACTION_LABELS),
            boost_indices=pa_boost,
            max_weight_ratio=4.0,
        ),
        dtype=torch.float32,
        device=device,
    )

    row_loss_weights = compute_tree_loss_weights(train_rows)
    sampler_weights = compute_tree_sampler_weights(train_rows, min_real_domain_fraction=0.55)

    def _weighted_focal_ce(
        logits: torch.Tensor,
        target: torch.Tensor,
        cls_weight: torch.Tensor,
        sample_w: torch.Tensor,
        gamma: float = 2.0,
        label_smoothing: float = 0.0,
    ) -> torch.Tensor:
        ce = F.cross_entropy(logits, target, weight=cls_weight, reduction="none", label_smoothing=label_smoothing)
        pt = torch.exp(-F.cross_entropy(logits, target, reduction="none"))
        per_row = ((1.0 - pt) ** gamma) * ce * sample_w
        return per_row.sum() / sample_w.sum().clamp(min=1e-6)

    def _weighted_kl(
        student_logits: torch.Tensor,
        teacher_logits: torch.Tensor,
        sample_w: torch.Tensor,
        temp: float = 2.0,
    ) -> torch.Tensor:
        t = max(1.0, float(temp))
        log_p = F.log_softmax(student_logits / t, dim=-1)
        q = F.softmax(teacher_logits / t, dim=-1)
        kl_per_row = F.kl_div(log_p, q, reduction="none").sum(dim=-1) * (t * t)
        return (kl_per_row * sample_w).sum() / sample_w.sum().clamp(min=1e-6)

    real_val_indices = [i for i, r in enumerate(val_rows) if _row_source_tier(r) in ("real", "real_template")]

    def _score_val_logits(
        g0_np: np.ndarray,
        st_np: np.ndarray,
        pa_np: np.ndarray,
    ) -> dict[str, Any]:
        yg0 = [int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])) for r in val_rows]
        yst = [int(r.get("screen_state_id", SCREEN_STATE_LABEL_TO_ID[r["screen_state"]])) for r in val_rows]
        ypa = [int(r.get("popup_action_id", POPUP_ACTION_LABEL_TO_ID[r["popup_action"]])) for r in val_rows]
        pg0 = np.argmax(g0_np, axis=-1).tolist()
        pst = np.argmax(st_np, axis=-1).tolist()
        ppa = np.argmax(pa_np, axis=-1).tolist()

        haz_tp = sum(1 for a, b in zip(yg0, pg0) if a > 0 and b > 0)
        haz_fn = sum(1 for a, b in zip(yg0, pg0) if a > 0 and b == 0)
        haz_rec = haz_tp / float(max(1, haz_tp + haz_fn))
        hn_idxs = [i for i, r in enumerate(val_rows) if bool(r.get("is_hard_negative")) and yg0[i] == 0]
        hn_fpr = (
            sum(1 for i in hn_idxs if pg0[i] > 0) / float(len(hn_idxs))
            if hn_idxs
            else 0.0
        )
        g0_f1 = compute_macro_f1_ids(yg0, pg0, len(GUARD0_LABELS))
        st_f1 = compute_macro_f1_ids(yst, pst, len(SCREEN_STATE_LABELS))
        pa_f1 = compute_macro_f1_ids(ypa, ppa, len(POPUP_ACTION_LABELS))
        real_st_f1 = (
            compute_macro_f1_ids([yst[i] for i in real_val_indices], [pst[i] for i in real_val_indices], len(SCREEN_STATE_LABELS))
            if real_val_indices
            else st_f1
        )
        composite = 0.25 * haz_rec + 0.15 * g0_f1 + 0.25 * st_f1 + 0.20 * real_st_f1 + 0.15 * pa_f1 - 0.15 * hn_fpr
        return {
            "val_hazard_recall": round(haz_rec, 4),
            "val_caption_hn_fpr": round(hn_fpr, 4),
            "val_guard0_macro_f1": g0_f1,
            "val_screen_state_macro_f1": st_f1,
            "val_real_screen_state_macro_f1": real_st_f1,
            "val_popup_action_macro_f1": pa_f1,
            "composite_score": round(composite, 4),
        }

    # ------------------------------------------------------------------
    # Phase 1: Optional GPU Teacher Training & 3-Head Soft-Logit Extraction
    # ------------------------------------------------------------------
    teacher_logits: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
    teacher_summary: dict[str, Any] | None = None
    teacher_id = (args.teacher_backbone or "").strip()
    if teacher_id and teacher_id.lower() != "none":
        teacher_cache = out_dir / "m2a_teacher_logits.npz"
        t_max_len = max(int(args.max_length or preset["max_length"]), int(args.teacher_max_length))
        row_ids = [str(r.get("id") or idx) for idx, r in enumerate(train_rows)]
        loaded_cache = False
        if teacher_cache.is_file():
            try:
                with np.load(teacher_cache) as z:
                    if list(z["row_ids"].tolist()) == row_ids:
                        teacher_logits = (
                            np.asarray(z["g0_logits"], dtype=np.float32),
                            np.asarray(z["st_logits"], dtype=np.float32),
                            np.asarray(z["pa_logits"], dtype=np.float32),
                        )
                        teacher_summary = {"teacher_backbone": teacher_id, "from_cache": True}
                        loaded_cache = True
                        print(f"[M2a Teacher] Loaded cached soft logits from {teacher_cache}")
            except Exception:
                loaded_cache = False

        if not loaded_cache:
            print(f"[M2a Teacher] Training 3-head GPU teacher {teacher_id} (max_len={t_max_len}, epochs={args.teacher_epochs})...")
            t_tok = load_teacher_tokenizer(teacher_id)

            class _TeacherDS(Dataset):
                def __init__(self, rows: Sequence[Mapping[str, Any]], weights: Sequence[float] | None = None) -> None:
                    self.rows = list(rows)
                    self.weights = list(weights) if weights is not None else [1.0] * len(self.rows)

                def __len__(self) -> int:
                    return len(self.rows)

                def __getitem__(self, idx: int) -> dict[str, Any]:
                    r = self.rows[idx]
                    return {
                        "idx": idx,
                        "text": str(r["text"]),
                        "guard0_id": int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])),
                        "screen_state_id": int(r.get("screen_state_id", SCREEN_STATE_LABEL_TO_ID[r["screen_state"]])),
                        "popup_action_id": int(r.get("popup_action_id", POPUP_ACTION_LABEL_TO_ID[r["popup_action"]])),
                        "sw": float(self.weights[idx]),
                    }

            def _t_collate(batch: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
                enc = t_tok([b["text"] for b in batch], padding=True, truncation=True, max_length=t_max_len, return_tensors="pt")
                enc["idx"] = torch.tensor([b["idx"] for b in batch], dtype=torch.long)
                enc["guard0_id"] = torch.tensor([b["guard0_id"] for b in batch], dtype=torch.long)
                enc["screen_state_id"] = torch.tensor([b["screen_state_id"] for b in batch], dtype=torch.long)
                enc["popup_action_id"] = torch.tensor([b["popup_action_id"] for b in batch], dtype=torch.long)
                enc["sw"] = torch.tensor([b["sw"] for b in batch], dtype=torch.float32)
                return enc

            t_bs = min(int(args.batch_size), 32 if "large" in teacher_id.lower() else 64)
            t_sampler = WeightedRandomSampler(
                weights=torch.tensor(sampler_weights, dtype=torch.double),
                num_samples=len(train_rows),
                replacement=True,
            )
            t_train_loader = DataLoader(_TeacherDS(train_rows, row_loss_weights), batch_size=t_bs, sampler=t_sampler, num_workers=0, pin_memory=torch.cuda.is_available(), collate_fn=_t_collate)
            t_val_loader = DataLoader(_TeacherDS(val_rows), batch_size=min(args.eval_batch_size, 64), shuffle=False, num_workers=0, pin_memory=torch.cuda.is_available(), collate_fn=_t_collate)

            teacher = _MultiHeadTreeGuard(teacher_id, dropout=0.15).to(device)
            t_opt = torch.optim.AdamW(teacher.parameters(), lr=args.teacher_lr, weight_decay=0.01)
            t_steps = max(1, len(t_train_loader) * args.teacher_epochs)
            t_sched = get_cosine_schedule_with_warmup(t_opt, int(t_steps * 0.10), t_steps)

            t_best_score = -1e9
            t_best_state: dict[str, torch.Tensor] | None = None
            t_best_m: dict[str, Any] = {}

            for ep in range(1, args.teacher_epochs + 1):
                teacher.train()
                t_opt.zero_grad(set_to_none=True)
                run_loss = 0.0
                for batch in t_train_loader:
                    ids = batch["input_ids"].to(device, non_blocking=True)
                    mask = batch["attention_mask"].to(device, non_blocking=True)
                    tti = batch.get("token_type_ids")
                    if tti is not None:
                        tti = tti.to(device, non_blocking=True)
                    y_g0 = batch["guard0_id"].to(device, non_blocking=True)
                    y_st = batch["screen_state_id"].to(device, non_blocking=True)
                    y_pa = batch["popup_action_id"].to(device, non_blocking=True)
                    sw = batch["sw"].to(device, non_blocking=True)
                    with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                        lg0, lst, lpa = teacher(ids, mask, tti)
                        loss = (
                            1.6 * _weighted_focal_ce(lg0, y_g0, g0_w, sw, gamma=args.focal_gamma, label_smoothing=0.02)
                            + 1.8 * _weighted_focal_ce(lst, y_st, st_w, sw, gamma=args.state_focal_gamma, label_smoothing=0.04)
                            + 1.3 * _weighted_focal_ce(lpa, y_pa, pa_w, sw, gamma=args.popup_focal_gamma, label_smoothing=0.03)
                        )
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(teacher.parameters(), args.max_grad_norm)
                    t_opt.step()
                    t_sched.step()
                    t_opt.zero_grad(set_to_none=True)
                    run_loss += float(loss.item())

                teacher.eval()
                vg0, vst, vpa = [], [], []
                with torch.no_grad():
                    for batch in t_val_loader:
                        ids = batch["input_ids"].to(device)
                        mask = batch["attention_mask"].to(device)
                        tti = batch.get("token_type_ids")
                        if tti is not None:
                            tti = tti.to(device)
                        with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                            lg0, lst, lpa = teacher(ids, mask, tti)
                        vg0.append(lg0.float().cpu().numpy())
                        vst.append(lst.float().cpu().numpy())
                        vpa.append(lpa.float().cpu().numpy())
                tm = _score_val_logits(np.concatenate(vg0, 0), np.concatenate(vst, 0), np.concatenate(vpa, 0))
                tm["epoch"] = ep
                tm["train_loss"] = round(run_loss / max(1, len(t_train_loader)), 4)
                print(f"[M2a Teacher Ep {ep}/{args.teacher_epochs}] {tm}")
                if tm["composite_score"] > t_best_score:
                    t_best_score = tm["composite_score"]
                    t_best_state = {k: v.detach().cpu().clone() for k, v in teacher.state_dict().items()}
                    t_best_m = tm

            if t_best_state is not None:
                teacher.load_state_dict(t_best_state)
            teacher.eval()

            # Extract teacher soft logits on all train_rows
            ext_loader = DataLoader(_TeacherDS(train_rows), batch_size=min(args.eval_batch_size, 64), shuffle=False, num_workers=0, pin_memory=torch.cuda.is_available(), collate_fn=_t_collate)
            tg0 = np.zeros((len(train_rows), len(GUARD0_LABELS)), dtype=np.float32)
            tst = np.zeros((len(train_rows), len(SCREEN_STATE_LABELS)), dtype=np.float32)
            tpa = np.zeros((len(train_rows), len(POPUP_ACTION_LABELS)), dtype=np.float32)
            with torch.no_grad():
                for batch in ext_loader:
                    idxs = batch["idx"].numpy()
                    ids = batch["input_ids"].to(device)
                    mask = batch["attention_mask"].to(device)
                    tti = batch.get("token_type_ids")
                    if tti is not None:
                        tti = tti.to(device)
                    with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                        lg0, lst, lpa = teacher(ids, mask, tti)
                    tg0[idxs] = lg0.float().cpu().numpy()
                    tst[idxs] = lst.float().cpu().numpy()
                    tpa[idxs] = lpa.float().cpu().numpy()
            np.savez_compressed(teacher_cache, row_ids=np.array(row_ids), g0_logits=tg0, st_logits=tst, pa_logits=tpa)
            teacher_logits = (tg0, tst, tpa)
            teacher_summary = {"teacher_backbone": teacher_id, "best_val_metrics": t_best_m, "from_cache": False}
            del teacher, t_opt, t_sched, t_best_state
            os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    if torch.cuda.is_available():
                torch.cuda.empty_cache()

    # ------------------------------------------------------------------
    # Phase 2: Fast Rust-Tokenizer Student Training (Distilled from Teacher)
    # ------------------------------------------------------------------
    max_len = int(args.max_length or preset["max_length"])
    tokenizer = AutoTokenizer.from_pretrained(hf_id, use_fast=True)

    class _TreeDataset(Dataset):
        def __init__(
            self,
            rows: Sequence[Mapping[str, Any]],
            weights: Sequence[float] | None = None,
            t_logits: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
        ) -> None:
            self.rows = list(rows)
            self.weights = list(weights) if weights is not None else [1.0] * len(self.rows)
            self.t_logits = t_logits

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> dict[str, Any]:
            r = self.rows[idx]
            item = {
                "text": str(r["text"]),
                "guard0_id": int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])),
                "screen_state_id": int(r.get("screen_state_id", SCREEN_STATE_LABEL_TO_ID[r["screen_state"]])),
                "popup_action_id": int(r.get("popup_action_id", POPUP_ACTION_LABEL_TO_ID[r["popup_action"]])),
                "sw": float(self.weights[idx]),
            }
            if self.t_logits is not None:
                item["tg0"] = self.t_logits[0][idx]
                item["tst"] = self.t_logits[1][idx]
                item["tpa"] = self.t_logits[2][idx]
            return item

    def _collate(batch: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        enc = tokenizer(
            [b["text"] for b in batch],
            padding=True,
            truncation=True,
            max_length=max_len,
            return_tensors="pt",
        )
        enc["guard0_id"] = torch.tensor([b["guard0_id"] for b in batch], dtype=torch.long)
        enc["screen_state_id"] = torch.tensor([b["screen_state_id"] for b in batch], dtype=torch.long)
        enc["popup_action_id"] = torch.tensor([b["popup_action_id"] for b in batch], dtype=torch.long)
        enc["sw"] = torch.tensor([b["sw"] for b in batch], dtype=torch.float32)
        if "tg0" in batch[0]:
            enc["tg0"] = torch.tensor(np.stack([b["tg0"] for b in batch]), dtype=torch.float32)
            enc["tst"] = torch.tensor(np.stack([b["tst"] for b in batch]), dtype=torch.float32)
            enc["tpa"] = torch.tensor(np.stack([b["tpa"] for b in batch]), dtype=torch.float32)
        return enc

    model = _MultiHeadTreeGuard(hf_id).to(device)
    s_sampler = WeightedRandomSampler(
        weights=torch.tensor(sampler_weights, dtype=torch.double),
        num_samples=len(train_rows),
        replacement=True,
    )
    train_loader = DataLoader(
        _TreeDataset(train_rows, row_loss_weights, teacher_logits),
        batch_size=args.batch_size,
        sampler=s_sampler,
        num_workers=0,
        pin_memory=torch.cuda.is_available(),
        collate_fn=_collate,
    )
    val_loader = DataLoader(
        _TreeDataset(val_rows),
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=0,
        pin_memory=torch.cuda.is_available(),
        collate_fn=_collate,
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    total_steps = max(1, (len(train_loader) * args.epochs) // max(1, args.grad_accum))
    scheduler = get_cosine_schedule_with_warmup(optimizer, int(total_steps * args.warmup_ratio), total_steps)

    best_score = -1e9
    best_state: dict[str, torch.Tensor] | None = None
    best_val_logits: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
    best_val_metrics: dict[str, Any] = {}
    history: list[dict[str, Any]] = []
    kd_alpha = float(args.distill_alpha) if teacher_logits is not None else 0.0

    for epoch in range(1, args.epochs + 1):
        model.train()
        optimizer.zero_grad(set_to_none=True)
        run_loss = 0.0
        for step, batch in enumerate(train_loader, 1):
            ids = batch["input_ids"].to(device, non_blocking=True)
            mask = batch["attention_mask"].to(device, non_blocking=True)
            tti = batch.get("token_type_ids")
            if tti is not None:
                tti = tti.to(device, non_blocking=True)
            y_g0 = batch["guard0_id"].to(device, non_blocking=True)
            y_st = batch["screen_state_id"].to(device, non_blocking=True)
            y_pa = batch["popup_action_id"].to(device, non_blocking=True)
            sw = batch["sw"].to(device, non_blocking=True)

            with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                lg0, lst, lpa = model(ids, mask, tti)
                hard_loss = (
                    1.6 * _weighted_focal_ce(lg0, y_g0, g0_w, sw, gamma=args.focal_gamma, label_smoothing=0.02)
                    + 1.8 * _weighted_focal_ce(lst, y_st, st_w, sw, gamma=args.state_focal_gamma, label_smoothing=0.04)
                    + 1.3 * _weighted_focal_ce(lpa, y_pa, pa_w, sw, gamma=args.popup_focal_gamma, label_smoothing=0.03)
                )
                if kd_alpha > 0.0 and "tg0" in batch:
                    tg0_b = batch["tg0"].to(device, non_blocking=True)
                    tst_b = batch["tst"].to(device, non_blocking=True)
                    tpa_b = batch["tpa"].to(device, non_blocking=True)
                    kd_loss = (
                        1.6 * _weighted_kl(lg0, tg0_b, sw, temp=args.kd_temperature)
                        + 1.8 * _weighted_kl(lst, tst_b, sw, temp=args.kd_temperature)
                        + 1.3 * _weighted_kl(lpa, tpa_b, sw, temp=args.kd_temperature)
                    )
                    loss = ((1.0 - kd_alpha) * hard_loss + kd_alpha * kd_loss) / float(max(1, args.grad_accum))
                else:
                    loss = hard_loss / float(max(1, args.grad_accum))

            loss.backward()
            run_loss += float(loss.item()) * max(1, args.grad_accum)
            if step % max(1, args.grad_accum) == 0 or step == len(train_loader):
                torch.nn.utils.clip_grad_norm_(model.parameters(), args.max_grad_norm)
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad(set_to_none=True)

        model.eval()
        g0_all, st_all, pa_all = [], [], []
        with torch.no_grad():
            for batch in val_loader:
                ids = batch["input_ids"].to(device)
                mask = batch["attention_mask"].to(device)
                tti = batch.get("token_type_ids")
                if tti is not None:
                    tti = tti.to(device)
                lg0, lst, lpa = model(ids, mask, tti)
                g0_all.append(lg0.float().cpu().numpy())
                st_all.append(lst.float().cpu().numpy())
                pa_all.append(lpa.float().cpu().numpy())

        g0_np = np.concatenate(g0_all, axis=0)
        st_np = np.concatenate(st_all, axis=0)
        pa_np = np.concatenate(pa_all, axis=0)
        ep_rec = _score_val_logits(g0_np, st_np, pa_np)
        ep_rec["epoch"] = epoch
        ep_rec["train_loss"] = round(run_loss / max(1, len(train_loader)), 4)
        history.append(ep_rec)
        print(f"[M2a Student Epoch {epoch}/{args.epochs}] {ep_rec}")
        if ep_rec["composite_score"] > best_score:
            best_score = ep_rec["composite_score"]
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            best_val_logits = (g0_np, st_np, pa_np)
            best_val_metrics = ep_rec

    assert best_state is not None and best_val_logits is not None
    model.load_state_dict(best_state)
    model.to("cpu").eval()

    # Fit per-head temperature scaling AND val-calibrated guard0_hazard_threshold
    yg0_val = [int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])) for r in val_rows]
    yst_val = [int(r.get("screen_state_id", SCREEN_STATE_LABEL_TO_ID[r["screen_state"]])) for r in val_rows]
    ypa_val = [int(r.get("popup_action_id", POPUP_ACTION_LABEL_TO_ID[r["popup_action"]])) for r in val_rows]
    cal_g0 = fit_temperature_scaling(best_val_logits[0], yg0_val, t_min=0.5, t_max=5.0)
    cal_st = fit_temperature_scaling(best_val_logits[1], yst_val, t_min=0.5, t_max=5.0)
    cal_pa = fit_temperature_scaling(best_val_logits[2], ypa_val, t_min=0.5, t_max=5.0)
    g0_thr_cal = calibrate_guard0_hazard_threshold(
        best_val_logits[0],
        val_rows,
        temperature=cal_g0["temperature"],
        max_caption_hn_fpr=0.02,
        max_safe_fpr=0.04,
    )

    # Save Rust tokenizer.json cleanly
    tok_tmp = out_dir / "_tok_tmp"
    tokenizer.save_pretrained(str(tok_tmp))
    tok_json_src = tok_tmp / "tokenizer.json"
    assert tok_json_src.is_file(), f"Backbone {hf_id} did not emit native Rust tokenizer.json!"
    shutil.copy2(tok_json_src, out_dir / "tokenizer.json")
    shutil.rmtree(tok_tmp, ignore_errors=True)

    # Export FP32 ONNX with MANDATORY dynamo=False + TypeError fallback
    fp32_path = out_dir / "m2a_tree_fp32.onnx"
    int8_path = out_dir / "m2a_tree_int8.onnx"
    sample = tokenizer(
        ["[PLAT=tiktok] [SRC=u2] [PKG=com.zhiliaoapp.musically] [STRUCT n=24 click=8 edit=0 dlg=0 web=0 plyr=1 nav=1 dism=0]\n[BTN] bot:Home\n[CONTENT] mystery puzzle box"],
        padding="max_length",
        truncation=True,
        max_length=min(max_len, 64),
        return_tensors="pt",
    )
    use_tti = bool(preset.get("uses_token_type_ids", True) and model._accepts_tti and "token_type_ids" in sample)
    if use_tti:
        dummy = (sample["input_ids"], sample["attention_mask"], sample["token_type_ids"])
        in_names = ["input_ids", "attention_mask", "token_type_ids"]
        dyn_axes = {
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "token_type_ids": {0: "batch", 1: "seq"},
            "guard0_logits": {0: "batch"},
            "screen_state_logits": {0: "batch"},
            "popup_action_logits": {0: "batch"},
        }
    else:
        dummy = (sample["input_ids"], sample["attention_mask"])
        in_names = ["input_ids", "attention_mask"]
        dyn_axes = {
            "input_ids": {0: "batch", 1: "seq"},
            "attention_mask": {0: "batch", 1: "seq"},
            "guard0_logits": {0: "batch"},
            "screen_state_logits": {0: "batch"},
            "popup_action_logits": {0: "batch"},
        }

    out_names = ["guard0_logits", "screen_state_logits", "popup_action_logits"]
    try:
        torch.onnx.export(
            model,
            dummy,
            str(fp32_path),
            input_names=in_names,
            output_names=out_names,
            dynamic_axes=dyn_axes,
            opset_version=17,
            do_constant_folding=True,
            dynamo=False,
        )
    except TypeError:
        torch.onnx.export(
            model,
            dummy,
            str(fp32_path),
            input_names=in_names,
            output_names=out_names,
            dynamic_axes=dyn_axes,
            opset_version=17,
            do_constant_folding=True,
        )

    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        op_types_to_quantize=["MatMul", "Gemm"],
        weight_type=QuantType.QInt8,
    )

    # Remove teacher cache from exports_dir so export zip stays clean and small
    teacher_cache_p = out_dir / "m2a_teacher_logits.npz"
    if teacher_cache_p.is_file():
        teacher_cache_p.unlink(missing_ok=True)

    # CPU ONNXRuntime parity check + latency benchmark
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 4
    sess_opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    sess_in = {i.name for i in sess.get_inputs()}

    int8_g0: list[int] = []
    int8_st: list[int] = []
    int8_pa: list[int] = []
    lat_ms: list[float] = []
    for r in val_rows[:128]:
        enc = tokenizer([str(r["text"])], padding=True, truncation=True, max_length=max_len, return_tensors="np")
        feed = {k: v.astype(np.int64) for k, v in enc.items() if k in sess_in}
        t0 = time.perf_counter()
        outs = sess.run(out_names, feed)
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        int8_g0.append(int(np.argmax(outs[0][0])))
        int8_st.append(int(np.argmax(outs[1][0])))
        int8_pa.append(int(np.argmax(outs[2][0])))

    fp32_g0 = np.argmax(best_val_logits[0][: len(int8_g0)], axis=-1).tolist()
    fp32_st = np.argmax(best_val_logits[1][: len(int8_st)], axis=-1).tolist()
    fp32_pa = np.argmax(best_val_logits[2][: len(int8_pa)], axis=-1).tolist()
    agreement = sum(1 for a, b in zip(fp32_g0, int8_g0) if a == b) / float(max(1, len(fp32_g0)))
    st_agreement = sum(1 for a, b in zip(fp32_st, int8_st) if a == b) / float(max(1, len(fp32_st)))
    pa_agreement = sum(1 for a, b in zip(fp32_pa, int8_pa) if a == b) / float(max(1, len(fp32_pa)))
    lat_sorted = sorted(lat_ms)
    p50 = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))] if lat_sorted else 0.0

    meta = {
        "task": "m2a_screen_guard_tree_3head",
        "round": "r3",
        "backbone": args.backbone,
        "hf_id": hf_id,
        "max_length": max_len,
        "train_samples": len(train_rows),
        "val_samples": len(val_rows),
        "guard0_labels": list(GUARD0_LABELS),
        "screen_state_labels": list(SCREEN_STATE_LABELS),
        "popup_action_labels": list(POPUP_ACTION_LABELS),
        "temperatures": {
            "guard0": cal_g0["temperature"],
            "screen_state": cal_st["temperature"],
            "popup_action": cal_pa["temperature"],
        },
        "guard0_hazard_threshold": g0_thr_cal["guard0_hazard_threshold"],
        "guard0_threshold_calibration": g0_thr_cal,
        "calibration": {"guard0": cal_g0, "screen_state": cal_st, "popup_action": cal_pa},
        "teacher_summary": teacher_summary,
        "best_val_metrics": best_val_metrics,
        "onnx": {
            "fp32_size_mb": round(fp32_path.stat().st_size / (1024 * 1024), 2),
            "int8_size_mb": round(int8_path.stat().st_size / (1024 * 1024), 2),
            "fp32_vs_int8_guard0_agreement": round(agreement, 4),
            "fp32_vs_int8_screen_state_agreement": round(st_agreement, 4),
            "fp32_vs_int8_popup_action_agreement": round(pa_agreement, 4),
            "cpu_b1_p50_ms": round(p50, 2),
            "cpu_b1_p95_ms": round(p95, 2),
            "input_names": sorted(sess_in),
            "output_names": out_names,
        },
        "trained_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (out_dir / "m2a_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    summary = {"meta": meta, "history": history}
    (out_dir / "m2a_train_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def build_cli_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Train Specialist M2a UI-Tree/DOM 3-head ONNX model on Colab GPU (Round 3).")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--backbone", default="minilm-l3", choices=list(STUDENT_BACKBONES.keys()))
    ap.add_argument("--teacher-backbone", default=DEFAULT_TEACHER_BACKBONE)
    ap.add_argument("--teacher-epochs", type=int, default=6)
    ap.add_argument("--teacher-lr", type=float, default=2e-5)
    ap.add_argument("--teacher-max-length", type=int, default=160)
    ap.add_argument("--distill-alpha", type=float, default=0.45)
    ap.add_argument("--kd-temperature", type=float, default=2.0)
    ap.add_argument("--max-length", type=int, default=128)
    ap.add_argument("--epochs", type=int, default=14)
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--eval-batch-size", type=int, default=128)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=8e-5)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--warmup-ratio", type=float, default=0.10)
    ap.add_argument("--max-grad-norm", type=float, default=1.0)
    ap.add_argument("--focal-gamma", type=float, default=2.0)
    ap.add_argument("--state-focal-gamma", type=float, default=1.5)
    ap.add_argument("--popup-focal-gamma", type=float, default=1.5)
    ap.add_argument("--hazard-weight", type=float, default=2.5)
    ap.add_argument("--num-workers", type=int, default=2)
    ap.add_argument("--no-bf16", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_cli_parser().parse_args(argv)
    summary = train_and_export_tree_guard(args)
    m = summary["meta"]
    print(
        f"[M2a Done] val_haz_rec={m['best_val_metrics']['val_hazard_recall']:.4f} "
        f"| state_f1={m['best_val_metrics']['val_screen_state_macro_f1']:.4f} "
        f"| real_state_f1={m['best_val_metrics']['val_real_screen_state_macro_f1']:.4f} "
        f"| tau_haz={m['guard0_hazard_threshold']:.3f} "
        f"| INT8={m['onnx']['int8_size_mb']} MB, agreement={m['onnx']['fp32_vs_int8_guard0_agreement']:.4f}, "
        f"CPU p50={m['onnx']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

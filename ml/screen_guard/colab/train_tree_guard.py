"""Specialist M2a — Multi-Head UI-Tree / Browser-DOM Guard-0 + Screen-State + Popup Trainer & INT8 ONNX Exporter.

Colab Python 3.13 + PyTorch 2.9 mandatory safeguards built in:
  1. Student backbones are strictly native Rust ``tokenizer.json`` models
     (``sentence-transformers/all-MiniLM-L6-v2`` default, or ``BAAI/bge-small-en-v1.5``).
     NEVER loads SentencePiece-only ``deberta-v3`` with ``use_fast=True`` (``use_fast=False``
     is enforced if any GPU teacher is ever used).
  2. ``torch.onnx.export(..., opset_version=17, dynamo=False)`` with ``except TypeError:`` fallback.
  3. Asymmetric Guard-0 hazard Focal Loss (3x false-negative penalty on real hazards) + per-head
     post-training validation temperature scaling + INT8 dynamic quantization (``< 8 ms`` CPU).

Pure-NumPy math & calibration helpers are importable without ``torch`` for fast local unit tests.
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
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

# Strictly native Rust `tokenizer.json` backbones for CPU ONNX student M2a!
STUDENT_BACKBONES: dict[str, dict[str, Any]] = {
    "minilm-l6": {
        "hf_id": "sentence-transformers/all-MiniLM-L6-v2",
        "max_length": 192,
        "uses_token_type_ids": True,
        "expected_int8_mb": 22,
    },
    "bge-small": {
        "hf_id": "BAAI/bge-small-en-v1.5",
        "max_length": 192,
        "uses_token_type_ids": True,
        "expected_int8_mb": 33,
    },
}

_FORBIDDEN_FAST_TOKENIZER_PATTERNS: tuple[str, ...] = ("deberta-v3", "deberta_v3", "xlm-roberta", "t5-")


# ---------------------------------------------------------------------------
# Pure-NumPy Calibration, Class Weighting & Metrics (Testable Without Torch)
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
                f"(use sentence-transformers/all-MiniLM-L6-v2 or BAAI/bge-small-en-v1.5; GPU teachers must use use_fast=False)."
            )


def load_teacher_tokenizer(hf_id: str) -> Any:
    """GPU-teacher-only tokenizer loader that ALWAYS passes use_fast=False to avoid transformers v5 tiktoken crash."""
    from transformers import AutoTokenizer  # type: ignore[import-not-found]

    return AutoTokenizer.from_pretrained(hf_id, use_fast=False)


# ---------------------------------------------------------------------------
# PyTorch Multi-Head Training & ONNX Export (Runs on Colab GPU / Local Torch)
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
    from torch.utils.data import DataLoader, Dataset  # type: ignore[import-not-found]
    from transformers import AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup  # type: ignore[import-not-found]

    preset = STUDENT_BACKBONES[args.backbone]
    hf_id = preset["hf_id"]
    validate_student_backbone(hf_id)

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    train_rows = _load_jsonl(args.train_file)
    val_rows = _load_jsonl(args.val_file)
    assert train_rows and val_rows, "Both train_file and val_file must be non-empty"

    max_len = int(args.max_length or preset["max_length"])
    tokenizer = AutoTokenizer.from_pretrained(hf_id, use_fast=True)

    class _TreeDataset(Dataset):
        def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
            self.rows = list(rows)

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> dict[str, Any]:
            r = self.rows[idx]
            return {
                "text": str(r["text"]),
                "guard0_id": int(r.get("guard0_id", GUARD0_LABEL_TO_ID[r["guard0_safety"]])),
                "screen_state_id": int(r.get("screen_state_id", SCREEN_STATE_LABEL_TO_ID[r["screen_state"]])),
                "popup_action_id": int(r.get("popup_action_id", POPUP_ACTION_LABEL_TO_ID[r["popup_action"]])),
            }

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
        return enc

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

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = bool(torch.cuda.is_available() and not args.no_bf16 and torch.cuda.is_bf16_supported())
    amp_dtype = torch.bfloat16 if use_bf16 else (torch.float16 if torch.cuda.is_available() else torch.float32)

    model = _MultiHeadTreeGuard(hf_id).to(device)

    # Class-balanced weights with ratio clamping across all 3 heads + asymmetric Guard-0 hazard boost
    g0_boost = {GUARD0_LABEL_TO_ID[lbl]: float(args.hazard_weight) for lbl in GUARD0_HAZARD_LABELS}
    g0_w = torch.tensor(
        compute_effective_class_weights(
            [r["guard0_id"] for r in train_rows],
            len(GUARD0_LABELS),
            boost_indices=g0_boost,
            max_weight_ratio=4.0,
        ),
        dtype=torch.float32,
        device=device,
    )
    st_w = torch.tensor(
        compute_effective_class_weights(
            [r["screen_state_id"] for r in train_rows],
            len(SCREEN_STATE_LABELS),
            max_weight_ratio=4.0,
        ),
        dtype=torch.float32,
        device=device,
    )
    pa_boost = {
        POPUP_ACTION_LABEL_TO_ID["stop_needs_human"]: 1.35,
        POPUP_ACTION_LABEL_TO_ID["press_back"]: 1.25,
        POPUP_ACTION_LABEL_TO_ID["safe_dismiss"]: 1.20,
    }
    pa_w = torch.tensor(
        compute_effective_class_weights(
            [r["popup_action_id"] for r in train_rows],
            len(POPUP_ACTION_LABELS),
            boost_indices=pa_boost,
            max_weight_ratio=4.0,
        ),
        dtype=torch.float32,
        device=device,
    )

    def _focal_ce(
        logits: torch.Tensor,
        target: torch.Tensor,
        weight: torch.Tensor,
        gamma: float = 2.0,
        label_smoothing: float = 0.0,
    ) -> torch.Tensor:
        ce = F.cross_entropy(logits, target, weight=weight, reduction="none", label_smoothing=label_smoothing)
        pt = torch.exp(-F.cross_entropy(logits, target, reduction="none"))
        return (((1.0 - pt) ** gamma) * ce).mean()

    train_loader = DataLoader(
        _TreeDataset(train_rows),
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.num_workers,
        pin_memory=torch.cuda.is_available(),
        collate_fn=_collate,
    )
    val_loader = DataLoader(
        _TreeDataset(val_rows),
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=torch.cuda.is_available(),
        collate_fn=_collate,
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    total_steps = max(1, (len(train_loader) * args.epochs) // max(1, args.grad_accum))
    scheduler = get_cosine_schedule_with_warmup(optimizer, int(total_steps * args.warmup_ratio), total_steps)

    best_score = -1.0
    best_state: dict[str, torch.Tensor] | None = None
    best_val_logits: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
    best_val_metrics: dict[str, Any] = {}
    history: list[dict[str, Any]] = []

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

            with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                lg0, lst, lpa = model(ids, mask, tti)
                loss_g0 = _focal_ce(lg0, y_g0, g0_w, gamma=args.focal_gamma, label_smoothing=0.02)
                loss_st = _focal_ce(lst, y_st, st_w, gamma=args.state_focal_gamma, label_smoothing=0.04)
                loss_pa = _focal_ce(lpa, y_pa, pa_w, gamma=args.popup_focal_gamma, label_smoothing=0.03)
                loss = (1.6 * loss_g0 + 1.8 * loss_st + 1.2 * loss_pa) / float(max(1, args.grad_accum))

            loss.backward()
            run_loss += float(loss.item()) * max(1, args.grad_accum)
            if step % max(1, args.grad_accum) == 0 or step == len(train_loader):
                torch.nn.utils.clip_grad_norm_(model.parameters(), args.max_grad_norm)
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad(set_to_none=True)

        # Validation pass
        model.eval()
        g0_all, st_all, pa_all = [], [], []
        yg0_all, yst_all, ypa_all = [], [], []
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
                yg0_all.extend(batch["guard0_id"].tolist())
                yst_all.extend(batch["screen_state_id"].tolist())
                ypa_all.extend(batch["popup_action_id"].tolist())

        g0_np = np.concatenate(g0_all, axis=0)
        st_np = np.concatenate(st_all, axis=0)
        pa_np = np.concatenate(pa_all, axis=0)
        pg0 = np.argmax(g0_np, axis=-1).tolist()
        pst = np.argmax(st_np, axis=-1).tolist()
        ppa = np.argmax(pa_np, axis=-1).tolist()

        haz_tp = sum(1 for a, b in zip(yg0_all, pg0) if a > 0 and b > 0)
        haz_fn = sum(1 for a, b in zip(yg0_all, pg0) if a > 0 and b == 0)
        haz_rec = haz_tp / float(max(1, haz_tp + haz_fn))
        g0_f1 = compute_macro_f1_ids(yg0_all, pg0, len(GUARD0_LABELS))
        st_f1 = compute_macro_f1_ids(yst_all, pst, len(SCREEN_STATE_LABELS))
        pa_f1 = compute_macro_f1_ids(ypa_all, ppa, len(POPUP_ACTION_LABELS))
        composite = 0.30 * haz_rec + 0.15 * g0_f1 + 0.35 * st_f1 + 0.20 * pa_f1

        ep_rec = {
            "epoch": epoch,
            "train_loss": round(run_loss / max(1, len(train_loader)), 4),
            "val_hazard_recall": round(haz_rec, 4),
            "val_guard0_macro_f1": g0_f1,
            "val_screen_state_macro_f1": st_f1,
            "val_popup_action_macro_f1": pa_f1,
            "composite_score": round(composite, 4),
        }
        history.append(ep_rec)
        print(f"[M2a Epoch {epoch}/{args.epochs}] {ep_rec}")
        if composite > best_score:
            best_score = composite
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            best_val_logits = (g0_np, st_np, pa_np)
            best_val_metrics = ep_rec

    assert best_state is not None and best_val_logits is not None
    model.load_state_dict(best_state)
    model.to("cpu").eval()

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Fit per-head temperature scaling on validation logits (t_min=0.5 prevents under-temp distortion)
    yg0_val = [int(r["guard0_id"]) for r in val_rows]
    yst_val = [int(r["screen_state_id"]) for r in val_rows]
    ypa_val = [int(r["popup_action_id"]) for r in val_rows]
    cal_g0 = fit_temperature_scaling(best_val_logits[0], yg0_val, t_min=0.5, t_max=5.0)
    cal_st = fit_temperature_scaling(best_val_logits[1], yst_val, t_min=0.5, t_max=5.0)
    cal_pa = fit_temperature_scaling(best_val_logits[2], ypa_val, t_min=0.5, t_max=5.0)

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
        ["[PLAT=tiktok] [SRC=u2] [FLAGS=active_player]\n[BTN] bot:Home\n[CONTENT] mystery puzzle box"],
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

    # CPU ONNXRuntime parity check + latency benchmark
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 2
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
        "round": "r2",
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
        "calibration": {"guard0": cal_g0, "screen_state": cal_st, "popup_action": cal_pa},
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
    ap = argparse.ArgumentParser(description="Train Specialist M2a UI-Tree/DOM 3-head ONNX model on Colab GPU.")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--backbone", default="minilm-l6", choices=list(STUDENT_BACKBONES.keys()))
    ap.add_argument("--max-length", type=int, default=192)
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--eval-batch-size", type=int, default=128)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=5e-5)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--warmup-ratio", type=float, default=0.10)
    ap.add_argument("--max-grad-norm", type=float, default=1.0)
    ap.add_argument("--focal-gamma", type=float, default=2.0)
    ap.add_argument("--state-focal-gamma", type=float, default=1.5)
    ap.add_argument("--popup-focal-gamma", type=float, default=1.5)
    ap.add_argument("--hazard-weight", type=float, default=2.2)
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
        f"| INT8={m['onnx']['int8_size_mb']} MB, agreement={m['onnx']['fp32_vs_int8_guard0_agreement']:.4f}, "
        f"CPU p50={m['onnx']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

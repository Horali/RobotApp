"""Specialist M1a — Universal Multi-Niche Text Cross-Encoder Colab GPU Trainer & INT8 ONNX Exporter.

Trained on Google Colab G4 (96GB Blackwell) / H100 with bf16 + tf32:
- Student backbones: native Rust ``tokenizer.json`` WordPiece encoders ONLY
  (``BAAI/bge-small-en-v1.5``, ``sentence-transformers/all-MiniLM-L6-v2``,
  ``cross-encoder/ms-marco-MiniLM-L-6-v2``). NEVER SentencePiece-only ``deberta-v3``
  with ``use_fast=True`` (mandatory Colab PyTorch 2.9 / Python 3.13 fix).
- Pair input: ``[brand_niche_summary] [SEP] [author | caption | hashtags | audio | ocr]``
- Output heads (3 calibrated probabilities): ``niche_prob``, ``ad_sponsor_prob``, ``quality_prob``.
- Asymmetric false-positive weighting for off-niche / cosplay / TikTok Shop ad vetoes.
- Optional Colab GPU teacher distillation (``Qwen2.5-32B/72B`` soft labels; ``use_fast=False`` if SentencePiece).
- Mandatory PyTorch 2.9 ONNX export fix: ``torch.onnx.export(..., opset_version=17, dynamo=False)``
  with ``except TypeError:`` fallback, followed by INT8 dynamic quantization + CPU latency audit.

Pure-NumPy calibration, threshold tuning, and anti-leakage checks import cleanly without PyTorch.
"""

from __future__ import annotations

import argparse
import json
import math
import random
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

from ml.niche_specialist import M1A_STUDENT_BACKBONES, PROMOTION_GATES, TEXT_HEAD_NAMES
from ml.niche_specialist.schema import audit_zero_leakage, read_jsonl


# ---------------------------------------------------------------------------
# Pure-NumPy Calibration, Threshold Selection & Anti-Leakage (No Torch Required)
# ---------------------------------------------------------------------------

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


def select_precision_first_threshold(
    niche_probs: np.ndarray,
    ad_probs: np.ndarray,
    val_records: Sequence[Mapping[str, Any]],
    *,
    ad_veto_threshold: float = 0.50,
    max_veto_fp_rate: float = PROMOTION_GATES["max_off_niche_ad_cosplay_fp_rate"],
) -> dict[str, Any]:
    """Select niche probability threshold maximizing F1 subject to ``off_niche/ad/cosplay FPR <= max_veto_fp_rate``."""
    np_p = np.asarray(niche_probs, dtype=np.float64).reshape(-1)
    ad_p = np.asarray(ad_probs, dtype=np.float64).reshape(-1)
    y_true = np.array([int(r.get("niche_label", 0)) for r in val_records], dtype=np.int64)
    is_veto_neg = np.array(
        [str(r.get("bucket") or "") in ("negative_off_niche", "negative_cosplay", "negative_ad") for r in val_records],
        dtype=bool,
    )

    best_feasible: dict[str, Any] | None = None
    best_fallback: dict[str, Any] | None = None
    for thr in np.linspace(0.35, 0.95, 61):
        pred = ((np_p >= thr) & (ad_p < ad_veto_threshold)).astype(np.int64)
        tp = int(np.sum((y_true == 1) & (pred == 1)))
        fp = int(np.sum((y_true == 0) & (pred == 1)))
        fn = int(np.sum((y_true == 1) & (pred == 0)))
        prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0

        veto_n = int(np.sum(is_veto_neg))
        veto_fp = int(np.sum(is_veto_neg & (pred == 1)))
        veto_fpr = veto_fp / float(veto_n) if veto_n > 0 else 0.0

        cand = {
            "niche_threshold": round(float(thr), 3),
            "ad_veto_threshold": round(float(ad_veto_threshold), 3),
            "val_f1": round(f1, 4),
            "val_precision": round(prec, 4),
            "val_recall": round(rec, 4),
            "val_veto_fpr": round(veto_fpr, 5),
            "meets_fp_gate": veto_fpr <= max_veto_fp_rate,
        }
        if best_fallback is None or cand["val_f1"] > best_fallback["val_f1"]:
            best_fallback = cand
        if cand["meets_fp_gate"]:
            if best_feasible is None or cand["val_f1"] > best_feasible["val_f1"]:
                best_feasible = cand

    return best_feasible or best_fallback or {
        "niche_threshold": 0.65,
        "ad_veto_threshold": ad_veto_threshold,
        "val_f1": 0.0,
        "val_precision": 0.0,
        "val_recall": 0.0,
        "val_veto_fpr": 0.0,
        "meets_fp_gate": True,
    }


def validate_student_backbone(backbone_key: str) -> dict[str, Any]:
    """Validate that M1a student backbone uses a native Rust ``tokenizer.json`` model (NEVER SentencePiece deberta-v3)."""
    key = (backbone_key or "bge-small").strip()
    if "deberta" in key.lower():
        raise ValueError(
            "DeBERTa-v3 (SentencePiece-only) is forbidden for CPU ONNX student M1a under Colab Python 3.13 / "
            f"transformers v5. Use one of {sorted(M1A_STUDENT_BACKBONES)}."
        )
    if key in M1A_STUDENT_BACKBONES:
        return dict(M1A_STUDENT_BACKBONES[key])
    return {
        "hf_id": key,
        "max_length": 192,
        "uses_token_type_ids": True,
        "expected_int8_mb": 34.0,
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
# Optional Colab GPU Teacher Distillation (Qwen2.5-32B/72B Soft Labels)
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

    # Prioritize caption-sparse and ad/cosplay boundary items for teacher soft labels
    targets = [
        r for r in records
        if str(r["sample_id"]) not in cached
        and (r.get("is_caption_sparse") or r.get("bucket") in ("negative_ad", "negative_cosplay", "negative_cross_brand"))
    ][:max_rows]

    if targets:
        # Use use_fast=False for SentencePiece-based teachers if needed; safe for Qwen2.5 as well.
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
                    f"Item: {r['item_text']}\nJSON:"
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

    leak_audit = audit_zero_leakage(train_records, val_records, [])
    if leak_audit["train_val_group_overlap"] > 0:
        raise RuntimeError(f"Train/val group leakage detected: {leak_audit}")

    if args.teacher_model:
        cache_p = args.output_dir / "teacher_soft_labels.jsonl"
        print(f"[M1a Teacher] Running optional teacher distillation via {args.teacher_model} -> {cache_p}")
        train_records = distill_with_qwen_teacher(
            train_records,
            teacher_model_id=args.teacher_model,
            cache_path=cache_p,
            max_rows=args.teacher_max_rows,
        )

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
            # Mean pooling over valid tokens (matches BGE/MiniLM representations cleanly)
            mask = attention_mask.unsqueeze(-1).float()
            pooled = (out.last_hidden_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
            return self.head(self.dropout(pooled))

    model = M1aCrossEncoder(hf_id)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = device.type == "cuda" and torch.cuda.is_bf16_supported() and not args.no_bf16
    use_fp16 = device.type == "cuda" and not use_bf16 and not args.no_bf16
    model.to(device)

    class _TextPairDataset(Dataset):
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self.rows = rows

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
            is_hard_veto = 1.0 if str(r.get("bucket") or "") in ("negative_ad", "negative_cosplay", "negative_off_niche") else 0.0
            return {
                "text_a": str(r["brand_summary"]),
                "text_b": str(r["item_text"]),
                "hard": hard,
                "soft": soft,
                "has_teacher": 1.0 if bool(tp) else 0.0,
                "is_hard_veto": is_hard_veto,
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
        enc["is_hard_veto"] = torch.tensor([b["is_hard_veto"] for b in batch], dtype=torch.float32)
        return enc

    train_loader = DataLoader(
        _TextPairDataset(train_records),
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate,
    )
    val_loader = DataLoader(
        _TextPairDataset(val_records),
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate,
    )

    no_decay = ("bias", "LayerNorm.weight", "layer_norm.weight")
    optimizer = torch.optim.AdamW(
        [
            {"params": [p for n, p in model.named_parameters() if not any(nd in n for nd in no_decay)], "weight_decay": args.weight_decay},
            {"params": [p for n, p in model.named_parameters() if any(nd in n for nd in no_decay)], "weight_decay": 0.0},
        ],
        lr=args.lr,
    )
    total_steps = max(1, len(train_loader) * args.epochs // max(1, args.grad_accum))
    scheduler = get_cosine_schedule_with_warmup(optimizer, int(total_steps * args.warmup_ratio), total_steps)
    scaler = torch.amp.GradScaler("cuda", enabled=use_fp16)

    def _compute_loss(
        logits: torch.Tensor,
        hard: torch.Tensor,
        soft: torch.Tensor,
        has_teacher: torch.Tensor,
        is_hard_veto: torch.Tensor,
    ) -> torch.Tensor:
        bce_raw = F.binary_cross_entropy_with_logits(logits, hard, reduction="none")
        # Asymmetric precision-first FP penalty on niche head for off-niche / cosplay / ad items
        niche_weights = 1.0 + (args.fp_penalty - 1.0) * is_hard_veto * (1.0 - hard[:, 0])
        loss_niche = (bce_raw[:, 0] * niche_weights).mean()
        loss_ad = bce_raw[:, 1].mean() * 1.25
        loss_qual = bce_raw[:, 2].mean() * 0.60
        total = loss_niche + loss_ad + loss_qual

        if has_teacher.sum() > 0:
            distill = F.binary_cross_entropy_with_logits(logits, soft, reduction="none").mean(dim=-1)
            distill_loss = (distill * has_teacher).sum() / has_teacher.sum().clamp(min=1.0)
            total = (1.0 - args.distill_alpha) * total + args.distill_alpha * distill_loss
        return total

    def _eval_val() -> tuple[np.ndarray, np.ndarray]:
        model.eval()
        all_lg: list[np.ndarray] = []
        all_y: list[np.ndarray] = []
        with torch.no_grad():
            for batch in val_loader:
                hard = batch.pop("hard")
                batch.pop("soft")
                batch.pop("has_teacher")
                batch.pop("is_hard_veto")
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

    args.output_dir.mkdir(parents=True, exist_ok=True)
    best_ckpt = args.output_dir / "m1a_best.pt"
    best_score = -1.0
    best_val_logits: np.ndarray | None = None
    best_val_targets: np.ndarray | None = None
    history: list[dict[str, Any]] = []

    for epoch in range(1, args.epochs + 1):
        model.train()
        t_ep = time.monotonic()
        run_loss = 0.0
        optimizer.zero_grad(set_to_none=True)

        for step, batch in enumerate(train_loader, start=1):
            hard = batch.pop("hard").to(device, non_blocking=True)
            soft = batch.pop("soft").to(device, non_blocking=True)
            has_t = batch.pop("has_teacher").to(device, non_blocking=True)
            is_veto = batch.pop("is_hard_veto").to(device, non_blocking=True)
            batch = {k: v.to(device, non_blocking=True) for k, v in batch.items()}
            with torch.amp.autocast(
                device_type=device.type,
                dtype=(torch.bfloat16 if use_bf16 else torch.float16),
                enabled=(use_bf16 or use_fp16),
            ):
                logits = model(**batch)
                loss = _compute_loss(logits, hard, soft, has_t, is_veto) / float(max(1, args.grad_accum))

            if use_fp16:
                scaler.scale(loss).backward()
            else:
                loss.backward()
            run_loss += float(loss.item()) * max(1, args.grad_accum)

            if step % args.grad_accum == 0 or step == len(train_loader):
                if use_fp16:
                    scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                if use_fp16:
                    scaler.step(optimizer)
                    scaler.update()
                else:
                    optimizer.step()
                scheduler.step()
                optimizer.zero_grad(set_to_none=True)

        val_lg, val_y = _eval_val()
        val_p_niche = sigmoid_numpy(val_lg[:, 0])
        val_p_ad = sigmoid_numpy(val_lg[:, 1])
        thr_info = select_precision_first_threshold(val_p_niche, val_p_ad, val_records)
        ep_row = {
            "epoch": epoch,
            "train_loss": round(run_loss / max(1, len(train_loader)), 5),
            **thr_info,
            "epoch_s": round(time.monotonic() - t_ep, 2),
        }
        history.append(ep_row)
        print(
            f"[M1a Epoch {epoch}/{args.epochs}] loss={ep_row['train_loss']:.4f} "
            f"val_f1={ep_row['val_f1']:.4f} thr={ep_row['niche_threshold']:.3f} "
            f"veto_fpr={ep_row['val_veto_fpr']*100:.2f}% ({ep_row['epoch_s']:.1f}s)"
        )
        score = ep_row["val_f1"] + (0.05 if ep_row["meets_fp_gate"] else 0.0)
        if score > best_score:
            best_score = score
            best_val_logits = val_lg
            best_val_targets = val_y
            torch.save(model.state_dict(), best_ckpt)

    # Reload best weights on CPU -> Calibrate -> Export ONNX FP32 -> Quantize INT8 -> Benchmark CPU
    model.load_state_dict(torch.load(best_ckpt, map_location="cpu", weights_only=True))
    model.eval().cpu()
    assert best_val_logits is not None and best_val_targets is not None
    cal = fit_per_head_temperatures(best_val_logits, best_val_targets)
    cal_temps = cal["temperatures"]
    cal_niche_p = sigmoid_numpy(best_val_logits[:, 0], cal_temps[0])
    cal_ad_p = sigmoid_numpy(best_val_logits[:, 1], cal_temps[1])
    best_thr = select_precision_first_threshold(cal_niche_p, cal_ad_p, val_records)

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

    # CPU INT8 parity & latency benchmark
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 4
    sess_opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    sess_in = {i.name for i in sess.get_inputs()}

    lat_ms: list[float] = []
    int8_preds: list[int] = []
    probe_n = min(128, len(val_records))
    for r in val_records[:probe_n]:
        enc = tokenizer([r["brand_summary"]], [r["item_text"]], padding=True, truncation=True, max_length=max_len, return_tensors="np")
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

    # Remove bulky fp32 ONNX after verifying INT8 so export zip stays compact (~23-35 MB)
    if args.drop_fp32_after_quant and int8_path.is_file():
        fp32_path.unlink(missing_ok=True)

    meta = {
        "schema_version": 1,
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
    ap = argparse.ArgumentParser(description="Train Specialist M1a Text Cross-Encoder on Colab GPU.")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--backbone", type=str, default="bge-small", choices=sorted(M1A_STUDENT_BACKBONES.keys()))
    ap.add_argument("--max-length", type=int, default=192)
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--eval-batch-size", type=int, default=256)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--warmup-ratio", type=float, default=0.08)
    ap.add_argument("--fp-penalty", type=float, default=2.5)
    ap.add_argument("--distill-alpha", type=float, default=0.35)
    ap.add_argument("--teacher-model", type=str, default="", help="Optional Qwen2.5-32B/72B teacher model ID")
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
    print(
        f"[M1a Done] backbone={m['backbone_key']} val_f1={m['val_metrics']['val_f1']:.4f} "
        f"veto_fpr={m['val_metrics']['val_veto_fpr']*100:.2f}% | "
        f"INT8={m['onnx_stats']['int8_size_mb']}MB agree={m['onnx_stats']['fp32_vs_int8_agreement']:.4f} "
        f"CPU p50={m['onnx_stats']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

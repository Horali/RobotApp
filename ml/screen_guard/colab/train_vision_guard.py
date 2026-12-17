"""Specialist M2b — Fast 224x224 Visual Screen Guard (MobileNetV3-Small / EfficientNet-Lite0) Trainer & ONNX Exporter.

Classes (5):
  0: normal_app_ui
  1: captcha_slider_or_grid
  2: checkpoint_or_login_wall
  3: system_anr_or_shade
  4: blank_or_loading

Mandatory Colab Python 3.13 + PyTorch 2.9 safeguards:
  - Uses ``torch.onnx.export(..., opset_version=17, dynamo=False)`` with ``except TypeError:`` fallback.
  - Mixes local harvested RobotApp/ClipMaker train/val screenshots + optional public HuggingFace
    mobile UI & CAPTCHA subsets + synthetic overlay augmentations (NEVER touches frozen_test!).
  - Exports FP32 + INT8 quantized ONNX verified on CPUExecutionProvider (target ``< 10 ms`` CPU).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.screen_guard.colab.public_datasets import (
    apply_visual_domain_randomization,
    fetch_public_hf_visual_subsets,
    generate_synthetic_visual_augmentations,
)
from ml.screen_guard.colab.train_tree_guard import (
    assert_not_frozen_test_path,
    compute_effective_class_weights,
    compute_macro_f1_ids,
    fit_temperature_scaling,
)
from robotapp.screen_guard_ml import (
    VISUAL_HAZARD_LABELS,
    VISUAL_STATE_LABELS,
    VISUAL_STATE_LABEL_TO_ID,
)

VISION_BACKBONES: tuple[str, ...] = ("mobilenet_v3_small", "efficientnet_lite0")

_IMAGENET_MEAN = np.asarray([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
_IMAGENET_STD = np.asarray([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    assert_not_frozen_test_path(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _resolve_img_path(raw: str, dataset_root: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (dataset_root / p)


def _pil_to_chw_tensor(img: Image.Image, image_size: int, *, augment: bool = False) -> np.ndarray:
    rgb = img.convert("RGB")
    if augment:
        rgb = apply_visual_domain_randomization(rgb, random.Random(random.randrange(1 << 30)))
    if rgb.size != (image_size, image_size):
        rgb = rgb.resize((image_size, image_size), getattr(Image, "Resampling", Image).BILINEAR)
    x = np.asarray(rgb, dtype=np.float32) / 255.0
    chw = np.transpose(x, (2, 0, 1))
    return ((chw - _IMAGENET_MEAN) / _IMAGENET_STD).astype(np.float32)


def compute_balanced_sample_weights(label_ids: Sequence[int]) -> list[float]:
    """Compute per-sample inverse-frequency weights for balanced batch sampling (testable without torch)."""
    cnt = Counter(int(y) for y in label_ids)
    total = float(max(1, len(label_ids)))
    n_cls = float(max(1, len(cnt)))
    return [round(total / (n_cls * float(max(1, cnt[int(y)]))), 6) for y in label_ids]


def _build_vision_backbone(backbone: str, num_classes: int) -> Any:
    import torch.nn as nn  # type: ignore[import-not-found]

    if backbone == "efficientnet_lite0":
        try:
            import timm  # type: ignore[import-not-found]

            return timm.create_model("tf_efficientnet_lite0", pretrained=True, num_classes=num_classes)
        except Exception as exc:  # noqa: BLE001
            print(f"[M2b] timm efficientnet_lite0 unavailable ({exc}); falling back to torchvision mobilenet_v3_small.")

    from torchvision import models  # type: ignore[import-not-found]

    weights = getattr(models, "MobileNet_V3_Small_Weights", None)
    net = models.mobilenet_v3_small(weights=weights.DEFAULT if weights is not None else None)
    in_features = net.classifier[-1].in_features
    net.classifier[-1] = nn.Linear(in_features, num_classes)
    return net


def train_and_export_vision_guard(args: argparse.Namespace) -> dict[str, Any]:
    import onnxruntime as ort  # type: ignore[import-not-found]
    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]
    from onnxruntime.quantization import QuantType, quantize_dynamic  # type: ignore[import-not-found]
    from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler  # type: ignore[import-not-found]

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    dataset_root = Path(args.train_file).resolve().parent
    train_rows = _load_jsonl(args.train_file)
    val_rows = _load_jsonl(args.val_file)

    work_aug_dir = Path(args.work_dir).resolve() / "m2b_aug"
    work_aug_dir.mkdir(parents=True, exist_ok=True)

    # 1. Generate synthetic visual overlays strictly from train/val base frames (NEVER frozen_test)
    if args.synth_per_class_train > 0:
        train_rows.extend(
            generate_synthetic_visual_augmentations(
                train_rows,
                dataset_root=dataset_root,
                output_dir=work_aug_dir,
                split="train",
                target_per_class=args.synth_per_class_train,
                image_size=args.image_size,
                seed=args.seed,
            )
        )
    if args.synth_per_class_val > 0:
        val_rows.extend(
            generate_synthetic_visual_augmentations(
                val_rows,
                dataset_root=dataset_root,
                output_dir=work_aug_dir,
                split="val",
                target_per_class=args.synth_per_class_val,
                image_size=args.image_size,
                seed=args.seed + 101,
            )
        )

    # 2. Optional Colab public HuggingFace mobile UI + CAPTCHA subsets (train only)
    if args.fetch_public_hf:
        pub_rows = fetch_public_hf_visual_subsets(
            work_aug_dir / "hf_public",
            image_size=args.image_size,
            max_per_source=args.public_max_per_source,
        )
        train_rows.extend(pub_rows)

    # Keep only existing decodable paths
    train_rows = [r for r in train_rows if _resolve_img_path(str(r["image_path"]), dataset_root).is_file()]
    val_rows = [r for r in val_rows if _resolve_img_path(str(r["image_path"]), dataset_root).is_file()]
    assert train_rows and val_rows, f"Empty vision dataset after path resolution (train={len(train_rows)}, val={len(val_rows)})"

    class _VisionDataset(Dataset):
        def __init__(self, rows: Sequence[Mapping[str, Any]], *, augment: bool) -> None:
            self.rows = list(rows)
            self.augment = augment

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> tuple[torch.Tensor, int]:
            r = self.rows[idx]
            p = _resolve_img_path(str(r["image_path"]), dataset_root)
            with Image.open(p) as im:
                arr = _pil_to_chw_tensor(im, args.image_size, augment=self.augment)
            y = int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]]))
            return torch.from_numpy(arr), y

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = bool(torch.cuda.is_available() and not args.no_bf16 and torch.cuda.is_bf16_supported())
    amp_dtype = torch.bfloat16 if use_bf16 else (torch.float16 if torch.cuda.is_available() else torch.float32)

    model = _build_vision_backbone(args.backbone, len(VISUAL_STATE_LABELS)).to(device)

    haz_boost = {VISUAL_STATE_LABEL_TO_ID[lbl]: float(args.hazard_weight) for lbl in VISUAL_HAZARD_LABELS}
    train_y_ids = [int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]])) for r in train_rows]
    cls_w = torch.tensor(
        compute_effective_class_weights(train_y_ids, len(VISUAL_STATE_LABELS), boost_indices=haz_boost, max_weight_ratio=4.0),
        dtype=torch.float32,
        device=device,
    )

    sample_weights = torch.tensor(compute_balanced_sample_weights(train_y_ids), dtype=torch.double)
    sampler = WeightedRandomSampler(weights=sample_weights, num_samples=len(train_y_ids), replacement=True)

    train_loader = DataLoader(
        _VisionDataset(train_rows, augment=True),
        batch_size=args.batch_size,
        sampler=sampler,
        num_workers=args.num_workers,
        pin_memory=torch.cuda.is_available(),
    )
    val_loader = DataLoader(
        _VisionDataset(val_rows, augment=False),
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=torch.cuda.is_available(),
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    warmup_epochs = min(2, max(1, args.epochs // 6))

    def _lr_lambda(ep_idx: int) -> float:
        if ep_idx < warmup_epochs:
            return float(ep_idx + 1) / float(max(1, warmup_epochs))
        prog = float(ep_idx - warmup_epochs) / float(max(1, args.epochs - warmup_epochs))
        return max(0.05, 0.5 * (1.0 + float(np.cos(np.pi * prog))))

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lr_lambda=_lr_lambda)

    def _focal_ce(logits: torch.Tensor, target: torch.Tensor, gamma: float = 1.5) -> torch.Tensor:
        ce = F.cross_entropy(logits, target, weight=cls_w, reduction="none", label_smoothing=0.04)
        pt = torch.exp(-F.cross_entropy(logits, target, reduction="none"))
        return (((1.0 - pt) ** gamma) * ce).mean()

    best_score = -1.0
    best_state: dict[str, torch.Tensor] | None = None
    best_val_logits: np.ndarray | None = None
    best_metrics: dict[str, Any] = {}
    history: list[dict[str, Any]] = []

    haz_ids = {VISUAL_STATE_LABEL_TO_ID[lbl] for lbl in VISUAL_HAZARD_LABELS}
    real_val_indices = [i for i, r in enumerate(val_rows) if str(r.get("source") or "") != "synthetic_overlay"]

    for epoch in range(1, args.epochs + 1):
        model.train()
        run_loss = 0.0
        for x, y in train_loader:
            x = x.to(device, non_blocking=True)
            y = y.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                logits = model(x)
                loss = _focal_ce(logits, y, gamma=args.focal_gamma)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            run_loss += float(loss.item())
        scheduler.step()

        model.eval()
        all_logits, all_y = [], []
        with torch.no_grad():
            for x, y in val_loader:
                logits = model(x.to(device))
                all_logits.append(logits.float().cpu().numpy())
                all_y.extend(y.tolist())
        val_np = np.concatenate(all_logits, axis=0)
        preds = np.argmax(val_np, axis=-1).tolist()
        macro_f1 = compute_macro_f1_ids(all_y, preds, len(VISUAL_STATE_LABELS))
        haz_tp = sum(1 for a, b in zip(all_y, preds) if a in haz_ids and b in haz_ids)
        haz_fn = sum(1 for a, b in zip(all_y, preds) if a in haz_ids and b not in haz_ids)
        haz_rec = haz_tp / float(max(1, haz_tp + haz_fn))
        real_f1 = (
            compute_macro_f1_ids([all_y[i] for i in real_val_indices], [preds[i] for i in real_val_indices], len(VISUAL_STATE_LABELS))
            if real_val_indices
            else macro_f1
        )
        score = 0.40 * haz_rec + 0.35 * macro_f1 + 0.25 * real_f1
        ep = {
            "epoch": epoch,
            "train_loss": round(run_loss / max(1, len(train_loader)), 4),
            "val_visual_hazard_recall": round(haz_rec, 4),
            "val_macro_f1": macro_f1,
            "val_real_macro_f1": real_f1,
            "score": round(score, 4),
        }
        history.append(ep)
        print(f"[M2b Epoch {epoch}/{args.epochs}] {ep}")
        if score > best_score:
            best_score = score
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            best_val_logits = val_np
            best_metrics = ep

    assert best_state is not None and best_val_logits is not None
    model.load_state_dict(best_state)
    model.to("cpu").eval()

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    y_val = [int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]])) for r in val_rows]
    cal = fit_temperature_scaling(best_val_logits, y_val, t_min=0.5, t_max=5.0)

    # Export FP32 ONNX with MANDATORY dynamo=False + TypeError fallback
    fp32_path = out_dir / "m2b_vision_fp32.onnx"
    int8_path = out_dir / "m2b_vision_int8.onnx"
    dummy = torch.randn(1, 3, args.image_size, args.image_size, dtype=torch.float32)
    try:
        torch.onnx.export(
            model,
            dummy,
            str(fp32_path),
            input_names=["pixel_values"],
            output_names=["logits"],
            dynamic_axes={"pixel_values": {0: "batch"}, "logits": {0: "batch"}},
            opset_version=17,
            do_constant_folding=True,
            dynamo=False,
        )
    except TypeError:
        torch.onnx.export(
            model,
            dummy,
            str(fp32_path),
            input_names=["pixel_values"],
            output_names=["logits"],
            dynamic_axes={"pixel_values": {0: "batch"}, "logits": {0: "batch"}},
            opset_version=17,
            do_constant_folding=True,
        )

    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        op_types_to_quantize=["MatMul", "Gemm"],
        weight_type=QuantType.QInt8,
    )

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 2
    sess = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    int8_preds: list[int] = []
    lat_ms: list[float] = []
    for r in val_rows[:128]:
        p = _resolve_img_path(str(r["image_path"]), dataset_root)
        with Image.open(p) as im:
            arr = _pil_to_chw_tensor(im, args.image_size, augment=False)[np.newaxis, :, :, :]
        t0 = time.perf_counter()
        out = sess.run(["logits"], {"pixel_values": arr})[0]
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        int8_preds.append(int(np.argmax(out[0])))

    fp32_preds = np.argmax(best_val_logits[: len(int8_preds)], axis=-1).tolist()
    agreement = sum(1 for a, b in zip(fp32_preds, int8_preds) if a == b) / float(max(1, len(fp32_preds)))
    lat_sorted = sorted(lat_ms)
    p50 = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))] if lat_sorted else 0.0

    meta = {
        "task": "m2b_screen_guard_vision_5class",
        "backbone": args.backbone,
        "image_size": args.image_size,
        "labels": list(VISUAL_STATE_LABELS),
        "temperature": cal["temperature"],
        "calibration": cal,
        "best_val_metrics": best_metrics,
        "train_samples": len(train_rows),
        "val_samples": len(val_rows),
        "onnx": {
            "fp32_size_mb": round(fp32_path.stat().st_size / (1024 * 1024), 2),
            "int8_size_mb": round(int8_path.stat().st_size / (1024 * 1024), 2),
            "fp32_vs_int8_agreement": round(agreement, 4),
            "cpu_b1_p50_ms": round(p50, 2),
            "cpu_b1_p95_ms": round(p95, 2),
            "input_name": "pixel_values",
            "output_name": "logits",
        },
        "trained_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (out_dir / "m2b_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    summary = {"meta": meta, "history": history}
    (out_dir / "m2b_train_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def build_cli_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Train Specialist M2b Visual Screen Guard ONNX model on Colab GPU.")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, default=Path("/content/m2_work_aug"))
    ap.add_argument("--backbone", default="mobilenet_v3_small", choices=list(VISION_BACKBONES))
    ap.add_argument("--image-size", type=int, default=224)
    ap.add_argument("--epochs", type=int, default=18)
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--eval-batch-size", type=int, default=128)
    ap.add_argument("--lr", type=float, default=4e-4)
    ap.add_argument("--weight-decay", type=float, default=1e-4)
    ap.add_argument("--focal-gamma", type=float, default=1.5)
    ap.add_argument("--hazard-weight", type=float, default=2.0)
    ap.add_argument("--synth-per-class-train", type=int, default=180)
    ap.add_argument("--synth-per-class-val", type=int, default=0)
    ap.add_argument("--fetch-public-hf", action="store_true")
    ap.add_argument("--public-max-per-source", type=int, default=800)
    ap.add_argument("--num-workers", type=int, default=2)
    ap.add_argument("--no-bf16", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_cli_parser().parse_args(argv)
    summary = train_and_export_vision_guard(args)
    m = summary["meta"]
    print(
        f"[M2b Done] val_haz_rec={m['best_val_metrics']['val_visual_hazard_recall']:.4f} "
        f"| macro_f1={m['best_val_metrics']['val_macro_f1']:.4f} "
        f"| INT8={m['onnx']['int8_size_mb']} MB, CPU p50={m['onnx']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

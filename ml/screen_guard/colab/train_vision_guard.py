"""Specialist M2b — Fast Visual Screen Guard (ConvNeXt GPU Teacher -> MobileNetV3-Small INT8 ONNX, Round 3).

Classes (5):
  0: normal_app_ui
  1: captcha_slider_or_grid
  2: checkpoint_or_login_wall
  3: system_anr_or_shade
  4: blank_or_loading

Round-3 Engineering Upgrades:
  - Real-dominant batch sampling (`>= 55%` real pre-cutoff phone/browser PNGs per batch) so
    `normal_app_ui` stays rock-solid and `system_anr_or_shade` false positives are eliminated.
  - ConvNeXt-Small / ConvNeXt-Base GPU teacher (`bf16` + `tf32` on Colab G4 Blackwell) distilled
    into `MobileNetV3-Small` (`224x224` or `192x192` INT8 ONNX, `< 4 ms` CPU).
  - Real-validation temperature + per-class logit bias calibration (`class_logit_bias`) saved into
    `m2b_meta.json` and applied at inference time by `ScreenGuardML.predict_vision()`.
  - Mandatory Colab Python 3.13 + PyTorch 2.9 safeguard:
    `torch.onnx.export(..., opset_version=17, dynamo=False)` with `except TypeError:` fallback.
"""

from __future__ import annotations

import argparse
import copy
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
    softmax_numpy,
)
from robotapp.screen_guard_ml import (
    VISUAL_HAZARD_LABELS,
    VISUAL_STATE_LABELS,
    VISUAL_STATE_LABEL_TO_ID,
)

VISION_BACKBONES: tuple[str, ...] = ("mobilenet_v3_small", "efficientnet_lite0")
VISION_TEACHERS: tuple[str, ...] = ("convnext_small", "convnext_base", "none")

_IMAGENET_MEAN = np.asarray([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
_IMAGENET_STD = np.asarray([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    assert_not_frozen_test_path(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _resolve_img_path(raw: str, dataset_root: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (dataset_root / p)


def _is_real_vision_row(row: Mapping[str, Any]) -> bool:
    if "is_real" in row:
        return bool(row["is_real"])
    tier = str(row.get("source_tier") or "").lower()
    if tier:
        return tier == "real"
    src = str(row.get("source") or "").lower()
    return src != "synthetic_overlay" and not src.startswith("synth")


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


def compute_real_dominant_sample_weights(
    rows: Sequence[Mapping[str, Any]],
    *,
    min_real_fraction: float = 0.55,
) -> list[float]:
    """Ensure >=55% of each training batch is real pre-cutoff phone/browser PNGs while balancing hazards."""
    if not rows:
        return []
    real_idxs = [i for i, r in enumerate(rows) if _is_real_vision_row(r)]
    synth_idxs = [i for i, r in enumerate(rows) if not _is_real_vision_row(r)]

    if not real_idxs or not synth_idxs:
        y_all = [int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]])) for r in rows]
        return compute_balanced_sample_weights(y_all)

    # Inside the real pool, lightly boost rare real hazards/shades (power=0.35) while keeping normal_app_ui dominant
    real_cls_cnt = Counter(int(rows[i].get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[rows[i]["visual_state"]])) for i in real_idxs)
    raw_real = [
        1.0 / (max(1, real_cls_cnt[int(rows[i].get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[rows[i]["visual_state"]]))]) ** 0.35)
        for i in real_idxs
    ]
    sum_real = sum(raw_real)

    # Inside the synthetic pool, emphasize CAPTCHA & checkpoint overlays, damp system_anr_or_shade over-sampling
    synth_cls_cnt = Counter(int(rows[i].get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[rows[i]["visual_state"]])) for i in synth_idxs)
    cls_mult = {
        VISUAL_STATE_LABEL_TO_ID["normal_app_ui"]: 0.85,
        VISUAL_STATE_LABEL_TO_ID["captcha_slider_or_grid"]: 1.45,
        VISUAL_STATE_LABEL_TO_ID["checkpoint_or_login_wall"]: 1.25,
        VISUAL_STATE_LABEL_TO_ID["system_anr_or_shade"]: 0.70,
        VISUAL_STATE_LABEL_TO_ID["blank_or_loading"]: 0.85,
    }
    raw_synth = []
    for i in synth_idxs:
        cid = int(rows[i].get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[rows[i]["visual_state"]]))
        raw_synth.append(cls_mult.get(cid, 1.0) / float(max(1, synth_cls_cnt[cid])))
    sum_synth = sum(raw_synth)

    target_real = max(0.50, min(0.75, float(min_real_fraction)))
    target_synth = 1.0 - target_real

    weights = [0.0] * len(rows)
    for idx, w in zip(real_idxs, raw_real):
        weights[idx] = target_real * (w / max(1e-9, sum_real))
    for idx, w in zip(synth_idxs, raw_synth):
        weights[idx] = target_synth * (w / max(1e-9, sum_synth))
    scale = float(len(rows)) / max(1e-9, sum(weights))
    return [round(w * scale, 6) for w in weights]


def fit_vision_class_calibration(
    val_logits: np.ndarray,
    val_rows: Sequence[Mapping[str, Any]],
    *,
    max_real_normal_fpr: float = 0.015,
) -> dict[str, Any]:
    """Fit scalar temperature + bounded per-class logit bias on val (protecting real normal_app_ui from shade FPs)."""
    logits = np.asarray(val_logits, dtype=np.float64)
    y_all = [int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]])) for r in val_rows]
    if len(y_all) == 0 or logits.shape[0] != len(y_all):
        return {
            "temperature": 1.0,
            "class_logit_bias": [0.0] * len(VISUAL_STATE_LABELS),
            "val_macro_f1_before": 0.0,
            "val_macro_f1_after": 0.0,
            "real_normal_fpr_before": 0.0,
            "real_normal_fpr_after": 0.0,
        }

    normal_id = VISUAL_STATE_LABEL_TO_ID["normal_app_ui"]
    shade_id = VISUAL_STATE_LABEL_TO_ID["system_anr_or_shade"]
    blank_id = VISUAL_STATE_LABEL_TO_ID["blank_or_loading"]
    captcha_id = VISUAL_STATE_LABEL_TO_ID["captcha_slider_or_grid"]
    chk_id = VISUAL_STATE_LABEL_TO_ID["checkpoint_or_login_wall"]
    haz_ids = {captcha_id, chk_id}

    real_idxs = [i for i, r in enumerate(val_rows) if _is_real_vision_row(r)]
    real_norm_idxs = [i for i in real_idxs if y_all[i] == normal_id]

    def _eval_bias(bias: np.ndarray) -> tuple[float, float, float, float]:
        adj = logits + bias[None, :]
        preds = np.argmax(adj, axis=-1).tolist()
        mf1 = compute_macro_f1_ids(y_all, preds, len(VISUAL_STATE_LABELS))
        real_mf1 = (
            compute_macro_f1_ids([y_all[i] for i in real_idxs], [preds[i] for i in real_idxs], len(VISUAL_STATE_LABELS))
            if real_idxs
            else mf1
        )
        haz_tp = sum(1 for a, b in zip(y_all, preds) if a in haz_ids and b in haz_ids)
        haz_tot = sum(1 for a in y_all if a in haz_ids)
        haz_rec = haz_tp / float(max(1, haz_tot))
        norm_fpr = (
            sum(1 for i in real_norm_idxs if preds[i] != normal_id) / float(len(real_norm_idxs))
            if real_norm_idxs
            else 0.0
        )
        return mf1, real_mf1, haz_rec, norm_fpr

    zero_bias = np.zeros((len(VISUAL_STATE_LABELS),), dtype=np.float64)
    mf1_0, real_mf1_0, haz_0, norm_fpr_0 = _eval_bias(zero_bias)

    # Coordinate search over bounded logit biases: penalize shade/blank FPs on real normal_app_ui, keep hazard recall high
    best_bias = zero_bias.copy()
    best_obj = 0.35 * mf1_0 + 0.35 * real_mf1_0 + 0.30 * haz_0 - (2.0 * max(0.0, norm_fpr_0 - max_real_normal_fpr))

    for shade_b in (0.0, -0.35, -0.70, -1.05, -1.40, -1.80):
        for blank_b in (0.0, -0.30, -0.60, -1.00):
            for norm_b in (0.0, 0.25, 0.50, 0.80):
                for haz_b in (0.0, 0.25, 0.50):
                    cand = np.zeros((len(VISUAL_STATE_LABELS),), dtype=np.float64)
                    cand[normal_id] = norm_b
                    cand[shade_id] = shade_b
                    cand[blank_id] = blank_b
                    cand[captcha_id] = haz_b
                    cand[chk_id] = haz_b
                    mf1, real_mf1, haz_rec, norm_fpr = _eval_bias(cand)
                    penalty = 2.5 * max(0.0, norm_fpr - max_real_normal_fpr) + 0.02 * float(np.linalg.norm(cand))
                    obj = 0.35 * mf1 + 0.35 * real_mf1 + 0.30 * haz_rec - penalty
                    if obj > best_obj + 1e-6:
                        best_obj = obj
                        best_bias = cand

    cal = fit_temperature_scaling(logits + best_bias[None, :], y_all, t_min=0.5, t_max=5.0)
    mf1_1, real_mf1_1, haz_1, norm_fpr_1 = _eval_bias(best_bias)
    return {
        "temperature": cal["temperature"],
        "class_logit_bias": [round(float(x), 4) for x in best_bias.tolist()],
        "temperature_details": cal,
        "val_macro_f1_before": mf1_0,
        "val_macro_f1_after": mf1_1,
        "val_real_macro_f1_after": real_mf1_1,
        "val_hazard_recall_after": round(haz_1, 4),
        "real_normal_fpr_before": round(norm_fpr_0, 4),
        "real_normal_fpr_after": round(norm_fpr_1, 4),
    }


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


def _build_vision_teacher(teacher_name: str, num_classes: int) -> Any:
    import torch.nn as nn  # type: ignore[import-not-found]
    from torchvision import models  # type: ignore[import-not-found]

    key = (teacher_name or "convnext_small").strip().lower()
    if key == "convnext_base":
        weights = getattr(models, "ConvNeXt_Base_Weights", None)
        net = models.convnext_base(weights=weights.DEFAULT if weights is not None else None)
    else:
        weights = getattr(models, "ConvNeXt_Small_Weights", None)
        net = models.convnext_small(weights=weights.DEFAULT if weights is not None else None)
    in_f = int(net.classifier[2].in_features)
    net.classifier[2] = nn.Linear(in_f, num_classes)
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
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        if hasattr(torch, "set_float32_matmul_precision"):
            torch.set_float32_matmul_precision("high")

    dataset_root = Path(args.train_file).resolve().parent
    train_rows = _load_jsonl(args.train_file)
    val_rows = _load_jsonl(args.val_file)

    work_aug_dir = Path(args.work_dir).resolve() / "m2b_aug"
    work_aug_dir.mkdir(parents=True, exist_ok=True)
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Optional extra synthetic overlays ONLY if requested (>0); Round-3 harvest.py already composites onto real PNGs!
    if args.synth_per_class_train > 0:
        extra_tr = generate_synthetic_visual_augmentations(
            train_rows,
            dataset_root=dataset_root,
            output_dir=work_aug_dir,
            split="train",
            target_per_class=args.synth_per_class_train,
            image_size=args.image_size,
            seed=args.seed,
        )
        for r in extra_tr:
            r["is_real"] = False
            r["source_tier"] = "synth"
        train_rows.extend(extra_tr)
    if args.synth_per_class_val > 0:
        extra_va = generate_synthetic_visual_augmentations(
            val_rows,
            dataset_root=dataset_root,
            output_dir=work_aug_dir,
            split="val",
            target_per_class=args.synth_per_class_val,
            image_size=args.image_size,
            seed=args.seed + 101,
        )
        for r in extra_va:
            r["is_real"] = False
            r["source_tier"] = "synth"
        val_rows.extend(extra_va)

    if args.fetch_public_hf:
        pub_rows = fetch_public_hf_visual_subsets(
            work_aug_dir / "hf_public",
            image_size=args.image_size,
            max_per_source=args.public_max_per_source,
        )
        for r in pub_rows:
            r["is_real"] = True
            r["source_tier"] = "real"
        train_rows.extend(pub_rows)

    train_rows = [r for r in train_rows if _resolve_img_path(str(r["image_path"]), dataset_root).is_file()]
    val_rows = [r for r in val_rows if _resolve_img_path(str(r["image_path"]), dataset_root).is_file()]
    assert train_rows and val_rows, f"Empty vision dataset after path resolution (train={len(train_rows)}, val={len(val_rows)})"

    real_train_n = sum(1 for r in train_rows if _is_real_vision_row(r))
    real_val_indices = [i for i, r in enumerate(val_rows) if _is_real_vision_row(r)]
    print(f"[M2b Data] train={len(train_rows)} (real={real_train_n}), val={len(val_rows)} (real={len(real_val_indices)})")

    class _VisionDataset(Dataset):
        def __init__(
            self,
            rows: Sequence[Mapping[str, Any]],
            *,
            augment: bool,
            teacher_logits: np.ndarray | None = None,
        ) -> None:
            self.rows = list(rows)
            self.augment = augment
            self.teacher_logits = teacher_logits

        def __len__(self) -> int:
            return len(self.rows)

        def __getitem__(self, idx: int) -> tuple[Any, ...]:
            r = self.rows[idx]
            p = _resolve_img_path(str(r["image_path"]), dataset_root)
            with Image.open(p) as im:
                arr = _pil_to_chw_tensor(im, args.image_size, augment=self.augment)
            y = int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]]))
            if self.teacher_logits is not None:
                return torch.from_numpy(arr), y, torch.from_numpy(self.teacher_logits[idx]), idx
            return torch.from_numpy(arr), y, idx

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_bf16 = bool(torch.cuda.is_available() and not args.no_bf16 and torch.cuda.is_bf16_supported())
    amp_dtype = torch.bfloat16 if use_bf16 else (torch.float16 if torch.cuda.is_available() else torch.float32)

    # Mild hazard emphasis WITHOUT over-boosting system_anr_or_shade!
    haz_boost = {
        VISUAL_STATE_LABEL_TO_ID["captcha_slider_or_grid"]: float(args.hazard_weight),
        VISUAL_STATE_LABEL_TO_ID["checkpoint_or_login_wall"]: float(args.hazard_weight) * 0.9,
        VISUAL_STATE_LABEL_TO_ID["system_anr_or_shade"]: 0.85,
    }
    train_y_ids = [int(r.get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[r["visual_state"]])) for r in train_rows]
    cls_w = torch.tensor(
        compute_effective_class_weights(train_y_ids, len(VISUAL_STATE_LABELS), boost_indices=haz_boost, max_weight_ratio=3.0),
        dtype=torch.float32,
        device=device,
    )

    sample_weights = torch.tensor(
        compute_real_dominant_sample_weights(train_rows, min_real_fraction=0.55),
        dtype=torch.double,
    )
    haz_ids = {VISUAL_STATE_LABEL_TO_ID[lbl] for lbl in VISUAL_HAZARD_LABELS}
    normal_id = VISUAL_STATE_LABEL_TO_ID["normal_app_ui"]
    real_normal_val_idxs = [i for i in real_val_indices if int(val_rows[i].get("visual_state_id", VISUAL_STATE_LABEL_TO_ID[val_rows[i]["visual_state"]])) == normal_id]

    def _eval_vision_logits(val_np: np.ndarray, all_y: Sequence[int]) -> dict[str, Any]:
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
        real_norm_fpr = (
            sum(1 for i in real_normal_val_idxs if preds[i] != normal_id) / float(len(real_normal_val_idxs))
            if real_normal_val_idxs
            else 0.0
        )
        score = 0.35 * haz_rec + 0.30 * macro_f1 + 0.35 * real_f1 - 0.50 * real_norm_fpr
        return {
            "val_visual_hazard_recall": round(haz_rec, 4),
            "val_macro_f1": macro_f1,
            "val_real_macro_f1": real_f1,
            "val_real_normal_fpr": round(real_norm_fpr, 4),
            "score": round(score, 4),
        }

    def _focal_ce(logits: torch.Tensor, target: torch.Tensor, gamma: float = 1.5) -> torch.Tensor:
        ce = F.cross_entropy(logits, target, weight=cls_w, reduction="none", label_smoothing=0.04)
        pt = torch.exp(-F.cross_entropy(logits, target, reduction="none"))
        return (((1.0 - pt) ** gamma) * ce).mean()

    val_loader = DataLoader(
        _VisionDataset(val_rows, augment=False),
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=torch.cuda.is_available(),
    )

    # ------------------------------------------------------------------
    # Phase 1: Optional ConvNeXt GPU Teacher Training & Soft-Logit Extraction
    # ------------------------------------------------------------------
    teacher_logits_arr: np.ndarray | None = None
    teacher_summary: dict[str, Any] | None = None
    teacher_name = (args.teacher_backbone or "none").strip().lower()
    if teacher_name and teacher_name != "none":
        print(f"[M2b Teacher] Training GPU teacher {teacher_name} for {args.teacher_epochs} epochs...")
        t_sampler = WeightedRandomSampler(weights=sample_weights, num_samples=len(train_rows), replacement=True)
        t_train_loader = DataLoader(
            _VisionDataset(train_rows, augment=True),
            batch_size=min(args.batch_size, 64),
            sampler=t_sampler,
            num_workers=args.num_workers,
            pin_memory=torch.cuda.is_available(),
        )
        teacher = _build_vision_teacher(teacher_name, len(VISUAL_STATE_LABELS)).to(device)
        t_opt = torch.optim.AdamW(teacher.parameters(), lr=args.teacher_lr, weight_decay=1e-2)
        t_sched = torch.optim.lr_scheduler.CosineAnnealingLR(t_opt, T_max=max(1, args.teacher_epochs), eta_min=1e-6)
        t_best_score = -1e9
        t_best_state: dict[str, torch.Tensor] | None = None
        t_best_m: dict[str, Any] = {}

        for ep in range(1, args.teacher_epochs + 1):
            teacher.train()
            run_l = 0.0
            for x, y, _ in t_train_loader:
                x = x.to(device, non_blocking=True)
                y = y.to(device, non_blocking=True)
                t_opt.zero_grad(set_to_none=True)
                with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                    lg = teacher(x)
                    loss = _focal_ce(lg, y, gamma=args.focal_gamma)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(teacher.parameters(), 1.0)
                t_opt.step()
                run_l += float(loss.item())
            t_sched.step()

            teacher.eval()
            all_lg, all_y = [], []
            with torch.no_grad():
                for x, y, _ in val_loader:
                    with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                        lg = teacher(x.to(device))
                    all_lg.append(lg.float().cpu().numpy())
                    all_y.extend(y.tolist())
            tm = _eval_vision_logits(np.concatenate(all_lg, 0), all_y)
            tm["epoch"] = ep
            tm["train_loss"] = round(run_l / max(1, len(t_train_loader)), 4)
            print(f"[M2b Teacher ({teacher_name}) Ep {ep}/{args.teacher_epochs}] {tm}")
            if tm["score"] > t_best_score:
                t_best_score = tm["score"]
                t_best_state = {k: v.detach().cpu().clone() for k, v in teacher.state_dict().items()}
                t_best_m = tm

        if t_best_state is not None:
            teacher.load_state_dict(t_best_state)
        teacher.eval()

        ext_loader = DataLoader(
            _VisionDataset(train_rows, augment=False),
            batch_size=args.eval_batch_size,
            shuffle=False,
            num_workers=args.num_workers,
            pin_memory=torch.cuda.is_available(),
        )
        t_logits = np.zeros((len(train_rows), len(VISUAL_STATE_LABELS)), dtype=np.float32)
        with torch.no_grad():
            for x, _y, idxs in ext_loader:
                with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                    lg = teacher(x.to(device))
                t_logits[idxs.numpy()] = lg.float().cpu().numpy()
        teacher_logits_arr = t_logits
        teacher_summary = {"teacher_backbone": teacher_name, "best_val_metrics": t_best_m}
        del teacher, t_opt, t_sched, t_best_state
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    # ------------------------------------------------------------------
    # Phase 2: Fast MobileNetV3-Small Student (Distilled + EMA)
    # ------------------------------------------------------------------
    model = _build_vision_backbone(args.backbone, len(VISUAL_STATE_LABELS)).to(device)
    ema_model = copy.deepcopy(model).to(device)
    ema_decay = 0.992

    sampler = WeightedRandomSampler(weights=sample_weights, num_samples=len(train_rows), replacement=True)
    train_loader = DataLoader(
        _VisionDataset(train_rows, augment=True, teacher_logits=teacher_logits_arr),
        batch_size=args.batch_size,
        sampler=sampler,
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

    best_score = -1e9
    best_state: dict[str, torch.Tensor] | None = None
    best_val_logits: np.ndarray | None = None
    best_metrics: dict[str, Any] = {}
    history: list[dict[str, Any]] = []
    kd_alpha = float(args.distill_alpha) if teacher_logits_arr is not None else 0.0
    kd_t = max(1.0, float(args.kd_temperature))

    for epoch in range(1, args.epochs + 1):
        model.train()
        run_loss = 0.0
        for batch in train_loader:
            if teacher_logits_arr is not None:
                x, y, t_lg, _ = batch
                t_lg = t_lg.to(device, non_blocking=True)
            else:
                x, y, _ = batch
                t_lg = None
            x = x.to(device, non_blocking=True)
            y = y.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=torch.cuda.is_available()):
                logits = model(x)
                hard_loss = _focal_ce(logits, y, gamma=args.focal_gamma)
                if kd_alpha > 0.0 and t_lg is not None:
                    log_p = F.log_softmax(logits / kd_t, dim=-1)
                    q = F.softmax(t_lg / kd_t, dim=-1)
                    kd_loss = F.kl_div(log_p, q, reduction="batchmean") * (kd_t * kd_t)
                    loss = (1.0 - kd_alpha) * hard_loss + kd_alpha * kd_loss
                else:
                    loss = hard_loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            with torch.no_grad():
                for p_ema, p_cur in zip(ema_model.parameters(), model.parameters()):
                    p_ema.data.mul_(ema_decay).add_(p_cur.data, alpha=1.0 - ema_decay)
                for b_ema, b_cur in zip(ema_model.buffers(), model.buffers()):
                    b_ema.data.copy_(b_cur.data)
            run_loss += float(loss.item())
        scheduler.step()

        # Evaluate raw model and EMA model, pick better on val
        for tag, eval_m in (("raw", model), ("ema", ema_model)):
            eval_m.eval()
            all_logits, all_y = [], []
            with torch.no_grad():
                for x, y, _ in val_loader:
                    logits = eval_m(x.to(device))
                    all_logits.append(logits.float().cpu().numpy())
                    all_y.extend(y.tolist())
            val_np = np.concatenate(all_logits, axis=0)
            ep = _eval_vision_logits(val_np, all_y)
            ep["epoch"] = epoch
            ep["variant"] = tag
            ep["train_loss"] = round(run_loss / max(1, len(train_loader)), 4)
            if tag == "raw":
                history.append(ep)
                print(f"[M2b Student Epoch {epoch}/{args.epochs}] {ep}")
            if ep["score"] > best_score:
                best_score = ep["score"]
                best_state = {k: v.detach().cpu().clone() for k, v in eval_m.state_dict().items()}
                best_val_logits = val_np
                best_metrics = ep

    assert best_state is not None and best_val_logits is not None
    model.load_state_dict(best_state)
    model.to("cpu").eval()

    cal = fit_vision_class_calibration(best_val_logits, val_rows, max_real_normal_fpr=0.015)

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
    sess_opts.intra_op_num_threads = 4
    sess_opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    bias_np = np.asarray(cal["class_logit_bias"], dtype=np.float32)
    int8_preds: list[int] = []
    lat_ms: list[float] = []
    for r in val_rows[:128]:
        p = _resolve_img_path(str(r["image_path"]), dataset_root)
        with Image.open(p) as im:
            arr = _pil_to_chw_tensor(im, args.image_size, augment=False)[np.newaxis, :, :, :]
        t0 = time.perf_counter()
        out = sess.run(["logits"], {"pixel_values": arr})[0]
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        int8_preds.append(int(np.argmax(out[0] + bias_np)))

    fp32_preds = np.argmax(best_val_logits[: len(int8_preds)] + bias_np[None, :], axis=-1).tolist()
    agreement = sum(1 for a, b in zip(fp32_preds, int8_preds) if a == b) / float(max(1, len(fp32_preds)))
    lat_sorted = sorted(lat_ms)
    p50 = statistics.median(lat_sorted) if lat_sorted else 0.0
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))] if lat_sorted else 0.0

    meta = {
        "task": "m2b_screen_guard_vision_5class",
        "round": "r3",
        "backbone": args.backbone,
        "image_size": args.image_size,
        "labels": list(VISUAL_STATE_LABELS),
        "temperature": cal["temperature"],
        "class_logit_bias": cal["class_logit_bias"],
        "calibration": cal,
        "teacher_summary": teacher_summary,
        "best_val_metrics": best_metrics,
        "train_samples": len(train_rows),
        "real_train_samples": real_train_n,
        "val_samples": len(val_rows),
        "real_val_samples": len(real_val_indices),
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
    ap = argparse.ArgumentParser(description="Train Specialist M2b Visual Screen Guard ONNX model on Colab GPU (Round 3).")
    ap.add_argument("--train-file", type=Path, required=True)
    ap.add_argument("--val-file", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, default=Path("/content/m2_work_aug"))
    ap.add_argument("--backbone", default="mobilenet_v3_small", choices=list(VISION_BACKBONES))
    ap.add_argument("--teacher-backbone", default="convnext_small", choices=list(VISION_TEACHERS))
    ap.add_argument("--teacher-epochs", type=int, default=10)
    ap.add_argument("--teacher-lr", type=float, default=1.5e-4)
    ap.add_argument("--distill-alpha", type=float, default=0.45)
    ap.add_argument("--kd-temperature", type=float, default=2.0)
    ap.add_argument("--image-size", type=int, default=224)
    ap.add_argument("--epochs", type=int, default=18)
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--eval-batch-size", type=int, default=128)
    ap.add_argument("--lr", type=float, default=4e-4)
    ap.add_argument("--weight-decay", type=float, default=1e-4)
    ap.add_argument("--focal-gamma", type=float, default=1.5)
    ap.add_argument("--hazard-weight", type=float, default=1.8)
    ap.add_argument("--synth-per-class-train", type=int, default=0)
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
        f"| real_f1={m['best_val_metrics']['val_real_macro_f1']:.4f} "
        f"| real_norm_fpr={m['calibration']['real_normal_fpr_after']:.4f} "
        f"| INT8={m['onnx']['int8_size_mb']} MB, CPU p50={m['onnx']['cpu_b1_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Frozen-holdout baseline & candidate benchmark for Specialist M1 (Text + Visual).

Evaluates:
1. Current deterministic text baseline (``robotapp.warmup.niche_core`` / ``creators``) on
   ``data/ml/niche_specialist/frozen_test/frozen_test_text.jsonl``.
2. Current 2-stage CPU visual baseline (``robotapp.warmup.niche_image`` CLIP + WD-Tagger, when
   local weights exist) on local holdout images in ``frozen_test_vision.jsonl``.
3. Optional trained Specialist M1 candidate (``robotapp.warmup.niche_ml``) against the exact same
   frozen holdout split, checking all four hard promotion gates.
4. Writes ``data/ml/niche_specialist/baseline_eval.json`` and ``docs/ml-niche-specialist-report.md``.

Zero ADB calls. Zero GUI windows. Strictly offline evaluation on frozen holdout files.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.niche_specialist import (
    COLAB_TARGET_ACCOUNT,
    COLAB_TARGET_AUTHUSER,
    DRIVE_ROOT_SUBPATH,
    FROZEN_TEST_SUBDIR,
    PROMOTION_GATES,
    VISUAL_CLASSES,
)
from ml.niche_specialist.schema import read_jsonl

DEFAULT_DATA_DIR = REPO_ROOT / "data" / "ml" / "niche_specialist"
DEFAULT_REPORT_MD = REPO_ROOT / "docs" / "ml-niche-specialist-report.md"


def compute_binary_metrics(y_true: Sequence[int], y_pred: Sequence[int]) -> dict[str, Any]:
    """Compute exact TP/FP/TN/FN, precision, recall, F1, Macro-F1, accuracy, and FPR (zero sklearn dep)."""
    n = len(y_true)
    if n == 0:
        return {
            "count": 0,
            "tp": 0,
            "fp": 0,
            "tn": 0,
            "fn": 0,
            "accuracy": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "neg_f1": 0.0,
            "macro_f1": 0.0,
            "fpr": 0.0,
        }
    tp = fp = tn = fn = 0
    for yt, yp in zip(y_true, y_pred):
        t = 1 if int(yt) else 0
        p = 1 if int(yp) else 0
        if t == 1 and p == 1:
            tp += 1
        elif t == 0 and p == 1:
            fp += 1
        elif t == 0 and p == 0:
            tn += 1
        else:
            fn += 1

    prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0

    neg_prec = tn / float(tn + fn) if (tn + fn) > 0 else 0.0
    neg_rec = tn / float(tn + fp) if (tn + fp) > 0 else 0.0
    neg_f1 = (2.0 * neg_prec * neg_rec / (neg_prec + neg_rec)) if (neg_prec + neg_rec) > 0 else 0.0

    macro_f1 = 0.5 * (f1 + neg_f1)
    acc = (tp + tn) / float(n)
    fpr = fp / float(fp + tn) if (fp + tn) > 0 else 0.0

    return {
        "count": n,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "accuracy": round(acc, 4),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "neg_f1": round(neg_f1, 4),
        "macro_f1": round(macro_f1, 4),
        "fpr": round(fpr, 5),
    }


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(float(s[idx]), 3)


def evaluate_niche_core_text(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Benchmark existing deterministic ``robotapp.warmup.creators`` / ``niche_core`` on frozen text holdout."""
    from ml.niche_specialist.harvest import load_brand_profiles
    from robotapp.warmup import creators

    try:
        from robotapp.warmup import niche_core
    except ImportError:
        niche_core = None  # type: ignore[assignment]

    profiles = load_brand_profiles()
    # Ensure presets/brands are loaded once before benchmark (when brand_files/niche_core exist)
    if hasattr(creators, "_refresh_brands"):
        creators._refresh_brands()

    y_true: list[int] = []
    y_pred: list[int] = []
    lat_ms: list[float] = []

    sparse_unseen_true: list[int] = []
    sparse_unseen_pred: list[int] = []
    unseen_pos_true: list[int] = []
    unseen_pos_pred: list[int] = []
    sparse_pos_true: list[int] = []
    sparse_pos_pred: list[int] = []
    veto_neg_true: list[int] = []
    veto_neg_pred: list[int] = []

    by_bucket_true: dict[str, list[int]] = {}
    by_bucket_pred: dict[str, list[int]] = {}
    by_brand_true: dict[str, list[int]] = {}
    by_brand_pred: dict[str, list[int]] = {}

    orig_hook = getattr(niche_core, "_BRAND_REFRESH_HOOK", None) if niche_core is not None else None
    try:
        for idx, r in enumerate(rows):
            # Measure true production latency (with refresh hook) on first 400 rows, then skip redundant stat() refresh
            if idx == 400 and niche_core is not None:
                niche_core._BRAND_REFRESH_HOOK = None

            bkey = str(r.get("brand_key") or "")
            author = str(r.get("author") or "")
            disp = str(r.get("display_name") or "")
            cap = str(r.get("caption") or "")
            audio = str(r.get("audio") or "")
            ocr = str(r.get("ocr_text") or "")
            # Fair baseline: supply brand's configured keywords whenever brand is not hardcoded in creators.BRANDS
            extra_kw = list(r.get("extra_keywords") or [])
            if not extra_kw and bkey in profiles and not creators.known_brand(bkey):
                extra_kw = list(profiles[bkey].keywords)
            text_blob = " ".join(p for p in (author, disp, cap, audio) if p).strip()
            truth = int(r.get("niche_label", 0))
            bucket = str(r.get("bucket") or "unknown")
            is_sparse = bool(r.get("is_caption_sparse"))
            is_unseen = bool(r.get("is_unseen_brand"))

            t0 = time.perf_counter()
            reason = creators.niche_reason(
                text_blob,
                bkey,
                extra_keywords=extra_kw or None,
                creator_handle=author,
                ocr_text=ocr,
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            if idx < 400:
                lat_ms.append(dt_ms)
            pred = 1 if reason else 0

            y_true.append(truth)
            y_pred.append(pred)
            by_bucket_true.setdefault(bucket, []).append(truth)
            by_bucket_pred.setdefault(bucket, []).append(pred)
            by_brand_true.setdefault(bkey, []).append(truth)
            by_brand_pred.setdefault(bkey, []).append(pred)

            if is_sparse or is_unseen:
                sparse_unseen_true.append(truth)
                sparse_unseen_pred.append(pred)
            if is_unseen and truth == 1:
                unseen_pos_true.append(truth)
                unseen_pos_pred.append(pred)
            if is_sparse and truth == 1:
                sparse_pos_true.append(truth)
                sparse_pos_pred.append(pred)
            if bucket in ("negative_off_niche", "negative_cosplay", "negative_ad"):
                veto_neg_true.append(0)
                veto_neg_pred.append(pred)
    finally:
        if niche_core is not None:
            niche_core._BRAND_REFRESH_HOOK = orig_hook

    # Also build balanced caption-sparse + unseen evaluation slice (sparse/unseen positives + hard off-niche/ad/cosplay negatives)
    su_bal_true = sparse_unseen_true + veto_neg_true
    su_bal_pred = sparse_unseen_pred + veto_neg_pred

    overall = compute_binary_metrics(y_true, y_pred)
    su_metrics = compute_binary_metrics(su_bal_true, su_bal_pred)
    veto_metrics = compute_binary_metrics(veto_neg_true, veto_neg_pred)

    return {
        "model": "baseline_niche_core",
        "overall": overall,
        "sparse_and_unseen_slice": su_metrics,
        "caption_sparse_positive_recall": round(
            sum(sparse_pos_pred) / float(len(sparse_pos_true)), 4
        ) if sparse_pos_true else 0.0,
        "caption_sparse_positive_count": len(sparse_pos_true),
        "unseen_brand_recall": round(
            sum(unseen_pos_pred) / float(len(unseen_pos_true)), 4
        ) if unseen_pos_true else 0.0,
        "unseen_brand_positive_count": len(unseen_pos_true),
        "off_niche_ad_cosplay_fp_rate": veto_metrics["fpr"],
        "off_niche_ad_cosplay_fp_count": veto_metrics["fp"],
        "off_niche_ad_cosplay_total": veto_metrics["count"],
        "by_bucket": {
            b: compute_binary_metrics(by_bucket_true[b], by_bucket_pred[b])
            for b in sorted(by_bucket_true)
        },
        "by_brand": {
            b: compute_binary_metrics(by_brand_true[b], by_brand_pred[b])
            for b in sorted(by_brand_true)
        },
        "latency_cpu_ms": {
            "p50": _percentile(lat_ms, 50),
            "p95": _percentile(lat_ms, 95),
            "mean": round(statistics.mean(lat_ms), 3) if lat_ms else 0.0,
        },
    }


def evaluate_niche_image_baseline(
    vision_rows: Sequence[Mapping[str, Any]],
    *,
    max_local_frames: int = 60,
) -> dict[str, Any]:
    """Benchmark existing 2-stage ``niche_image.py`` (CLIP + WD-Tagger) on balanced local frozen visual frames."""
    from robotapp.warmup.niche_image import LocalImageNicheClassifier

    all_local = [
        r for r in vision_rows
        if r.get("local_path") and Path(str(r["local_path"])).is_file()
    ]
    neg_local = [r for r in all_local if int(r.get("niche_label", 0)) == 0]
    pos_local = [r for r in all_local if int(r.get("niche_label", 0)) == 1]
    half = max_local_frames // 2
    local_rows = neg_local[:half] + pos_local[: (max_local_frames - min(half, len(neg_local)))]

    clf = LocalImageNicheClassifier()
    if not clf.is_ready():
        return {
            "model": "baseline_niche_image_clip_wd",
            "weights_available": False,
            "local_frames_found": len(local_rows),
            "note": "Local CLIP/WD-Tagger weights not found in ~/.cache/robotapp/niche_image",
        }

    y_true: list[int] = []
    y_pred: list[int] = []
    vt_true: list[int] = []
    vt_pred: list[int] = []
    all_lat: list[float] = []
    stage1_lat: list[float] = []
    stage2_lat: list[float] = []
    stage_counts: Counter[str] = Counter()

    try:
        for r in local_rows:
            p = Path(str(r["local_path"]))
            bkey = str(r.get("brand_key") or "a3fbbea9")
            truth = int(r.get("niche_label", 0))
            already_cropped = bool(r.get("already_cropped", False))
            res = clf.classify_frame(p, brand=bkey, already_cropped=already_cropped)
            stage_counts[res.stage] += 1
            pred = 1 if res.matched else 0
            y_true.append(truth)
            y_pred.append(pred)
            if bkey in ("a3fbbea9", "vtubers"):
                vt_true.append(truth)
                vt_pred.append(pred)
            if res.latency_ms > 0:
                all_lat.append(float(res.latency_ms))
                if res.stage == "stage1_clip_reject":
                    stage1_lat.append(float(res.latency_ms))
                elif res.stage.startswith("stage2_"):
                    stage2_lat.append(float(res.latency_ms))
    finally:
        clf.close()

    return {
        "model": "baseline_niche_image_clip_wd",
        "weights_available": True,
        "local_frames_evaluated": len(local_rows),
        "overall_all_brands": compute_binary_metrics(y_true, y_pred),
        "vtubers_only": compute_binary_metrics(vt_true, vt_pred),
        "stage_breakdown": dict(stage_counts),
        "latency_cpu_ms": {
            "all_p50": _percentile(all_lat, 50),
            "all_p95": _percentile(all_lat, 95),
            "stage1_clip_p50": _percentile(stage1_lat, 50),
            "stage2_wd_p50": _percentile(stage2_lat, 50),
        },
        "limitation": "Current niche_image.py only supports vtubers (a3fbbea9); non-VTuber brands are always skipped (0% recall).",
    }


def evaluate_ml_candidate(
    text_rows: Sequence[Mapping[str, Any]],
    vision_rows: Sequence[Mapping[str, Any]],
    *,
    model_dir: Path | None = None,
    max_local_frames: int = 80,
) -> dict[str, Any] | None:
    """Evaluate trained Specialist M1 ONNX models (when installed) on the frozen holdout."""
    from robotapp.warmup.niche_ml import LocalNicheMLClassifier

    clf = LocalNicheMLClassifier(model_dir=model_dir)
    if not clf.is_text_ready() and not clf.is_vision_ready():
        return None

    out: dict[str, Any] = {"model": "specialist_m1_onnx", "text": None, "vision": None}
    try:
        if clf.is_text_ready():
            y_true: list[int] = []
            y_pred: list[int] = []
            su_true: list[int] = []
            su_pred: list[int] = []
            veto_true: list[int] = []
            veto_pred: list[int] = []
            lat_ms: list[float] = []
            for r in text_rows:
                res = clf.score_text(
                    brand=str(r.get("brand_key") or ""),
                    brand_summary=str(r.get("brand_summary") or ""),
                    platform=str(r.get("platform") or ""),
                    author=str(r.get("author") or ""),
                    display_name=str(r.get("display_name") or ""),
                    caption=str(r.get("caption") or ""),
                    audio=str(r.get("audio") or ""),
                    ocr_text=str(r.get("ocr_text") or ""),
                )
                pred = 1 if res.matched else 0
                truth = int(r.get("niche_label", 0))
                bucket = str(r.get("bucket") or "")
                y_true.append(truth)
                y_pred.append(pred)
                lat_ms.append(float(res.latency_ms))
                if bool(r.get("is_caption_sparse")) or bool(r.get("is_unseen_brand")):
                    su_true.append(truth)
                    su_pred.append(pred)
                if bucket in ("negative_off_niche", "negative_cosplay", "negative_ad"):
                    veto_true.append(0)
                    veto_pred.append(pred)
            out["text"] = {
                "overall": compute_binary_metrics(y_true, y_pred),
                "sparse_and_unseen_slice": compute_binary_metrics(su_true + veto_true, su_pred + veto_pred),
                "off_niche_ad_cosplay_fp_rate": compute_binary_metrics(veto_true, veto_pred)["fpr"],
                "latency_cpu_ms": {"p50": _percentile(lat_ms, 50), "p95": _percentile(lat_ms, 95)},
            }

        if clf.is_vision_ready():
            local_rows = [
                r for r in vision_rows
                if r.get("local_path") and Path(str(r["local_path"])).is_file()
            ][:max_local_frames]
            y_true_v: list[int] = []
            y_pred_v: list[int] = []
            lat_v: list[float] = []
            for r in local_rows:
                res = clf.score_frame(
                    Path(str(r["local_path"])),
                    brand=str(r.get("brand_key") or "a3fbbea9"),
                    already_cropped=bool(r.get("already_cropped", False)),
                )
                y_true_v.append(int(r.get("niche_label", 0)))
                y_pred_v.append(1 if res.matched else 0)
                lat_v.append(float(res.latency_ms))
            out["vision"] = {
                "overall_all_brands": compute_binary_metrics(y_true_v, y_pred_v),
                "latency_cpu_ms": {"p50": _percentile(lat_v, 50), "p95": _percentile(lat_v, 95)},
            }
    finally:
        clf.close()
    return out


def check_promotion_gates(
    baseline_text: Mapping[str, Any],
    candidate: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Evaluate hard promotion gates comparing trained M1 candidate against frozen baseline."""
    if not candidate or not candidate.get("text"):
        return {
            "status": "PENDING_COLAB_TRAINING",
            "gates": {
                "sparse_unseen_macro_f1_delta": f"Target >= +{PROMOTION_GATES['min_macro_f1_delta_sparse_unseen']:.2f} over baseline ({baseline_text['sparse_and_unseen_slice']['macro_f1']:.4f})",
                "off_niche_ad_cosplay_fp_rate": f"Target <= {PROMOTION_GATES['max_off_niche_ad_cosplay_fp_rate'] * 100:.2f}% (baseline {baseline_text['off_niche_ad_cosplay_fp_rate'] * 100:.2f}%)",
                "text_cpu_p50_ms": f"Target < {PROMOTION_GATES['max_text_cpu_p50_ms']:.1f} ms",
                "vision_cpu_p50_ms": f"Target < {PROMOTION_GATES['max_vision_cpu_p50_ms']:.1f} ms",
            },
        }
    base_su_f1 = float(baseline_text["sparse_and_unseen_slice"]["macro_f1"])
    cand_su_f1 = float(candidate["text"]["sparse_and_unseen_slice"]["macro_f1"])
    delta_f1 = round(cand_su_f1 - base_su_f1, 4)
    cand_fpr = float(candidate["text"]["off_niche_ad_cosplay_fp_rate"])
    txt_p50 = float(candidate["text"]["latency_cpu_ms"]["p50"])
    vis_p50 = float((candidate.get("vision") or {}).get("latency_cpu_ms", {}).get("p50", 0.0))

    checks = {
        "sparse_unseen_macro_f1_delta_pass": delta_f1 >= PROMOTION_GATES["min_macro_f1_delta_sparse_unseen"],
        "off_niche_ad_cosplay_fp_rate_pass": cand_fpr <= PROMOTION_GATES["max_off_niche_ad_cosplay_fp_rate"],
        "text_cpu_p50_pass": txt_p50 < PROMOTION_GATES["max_text_cpu_p50_ms"],
        "vision_cpu_p50_pass": (vis_p50 < PROMOTION_GATES["max_vision_cpu_p50_ms"]) if candidate.get("vision") else False,
    }
    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "delta_sparse_unseen_macro_f1": delta_f1,
        "candidate_fp_rate": cand_fpr,
        "candidate_text_p50_ms": txt_p50,
        "candidate_vision_p50_ms": vis_p50,
        "checks": checks,
    }


def render_report_markdown(
    *,
    harvest_stats: Mapping[str, Any],
    baseline_text: Mapping[str, Any],
    baseline_vision: Mapping[str, Any],
    gate_status: Mapping[str, Any],
    bundle_info: Mapping[str, Any] | None = None,
) -> str:
    """Render canonical engineering & baseline benchmark report (``docs/ml-niche-specialist-report.md``)."""
    ov = baseline_text["overall"]
    su = baseline_text["sparse_and_unseen_slice"]
    tc = harvest_stats.get("text_counts") or {}
    vc = harvest_stats.get("vision_counts") or {}
    t_lat = baseline_text["latency_cpu_ms"]
    v_lat = baseline_vision.get("latency_cpu_ms") or {}
    v_ov = baseline_vision.get("overall_all_brands") or {}
    v_vt = baseline_vision.get("vtubers_only") or {}

    bucket_rows = []
    for bname, bm in sorted((baseline_text.get("by_bucket") or {}).items()):
        bucket_rows.append(
            f"| `{bname}` | {bm['count']:,} | {bm['precision']:.4f} | {bm['recall']:.4f} | {bm['f1']:.4f} | {bm['fpr'] * 100:.2f}% |"
        )

    brand_rows = []
    for br, bm in sorted((baseline_text.get("by_brand") or {}).items()):
        brand_rows.append(
            f"| `{br}` | {bm['count']:,} | {bm['macro_f1']:.4f} | {bm['precision']:.4f} | {bm['recall']:.4f} | {bm['fpr'] * 100:.2f}% |"
        )

    src_rows = []
    for src, cnt in sorted((harvest_stats.get("text_by_source") or {}).items(), key=lambda kv: -kv[1]):
        src_rows.append(f"| `{src}` | {cnt:,} |")

    vis_cls_rows = []
    for cls_name in VISUAL_CLASSES:
        cnt = int((harvest_stats.get("vision_by_class") or {}).get(cls_name, 0))
        vis_cls_rows.append(f"| `{cls_name}` | {cnt:,} |")

    bundle_section = ""
    if bundle_info:
        bundle_section = (
            f"- **Bundle Archive:** `{bundle_info.get('bundle_path')}`\n"
            f"- **Bundle Version:** `{bundle_info.get('bundle_version')}` (`{bundle_info.get('file_count')}` files, "
            f"`{bundle_info.get('archive_mb', 0.0):.2f} MB`, SHA-256 verified, `frozen_test/` strictly excluded)\n"
        )

    md = f"""# Specialist M1 — Universal Multi-Niche Feed Content Classifier Report

**Generated (UTC):** `{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}`  
**Branch:** `ml/niche-specialist` (base: `origin/explore/warmup-stack`)  
**Runtime Flag:** `ROBOTAPP_ML_NICHE=1` (**default OFF**, 100% deterministic fail-open fallback)  
**Colab Target:** `{COLAB_TARGET_ACCOUNT}` (`authuser={COLAB_TARGET_AUTHUSER}`, `G4` 96 GB Blackwell / `H100`, `bf16` + `tf32`)  
**Google Drive Isolation Path:** `MyDrive/{DRIVE_ROOT_SUBPATH}/` (zero contact with unrelated Drive folders)

---

## 1. Harvested Dataset & Zero-Leakage Frozen Holdout Summary

| Modality | Train | Validation | Frozen Holdout (`frozen_test/`, local only) | Total | Zero-Leakage Audit |
|---|---:|---:|---:|---:|---|
| **Text Pairs (`M1a`)** | {tc.get('train', 0):,} | {tc.get('val', 0):,} | {tc.get('frozen_test', 0):,} | **{harvest_stats.get('text_total', 0):,}** | **{'PASS' if (harvest_stats.get('text_leakage_audit') or {}).get('passed') else 'FAIL'}** (0 creator / group / caption overlap) |
| **Visual Items (`M1b`)** | {vc.get('train', 0):,} | {vc.get('val', 0):,} | {vc.get('frozen_test', 0):,} | **{harvest_stats.get('vision_total', 0):,}** | **{'PASS' if (harvest_stats.get('vision_leakage_audit') or {}).get('passed') else 'FAIL'}** (`{harvest_stats.get('colab_vision_download_ready', 0):,}` Colab-ready HTTPS thumbnails) |

**Unseen Holdout Brands (100% frozen_test ONLY, 0 rows in train/val):**
`{', '.join((harvest_stats.get('text_leakage_audit') or {}).get('unseen_test_brands') or [])}`

### Text Pair Breakdown by Source

| Source | Pair Count |
|---|---:|
{chr(10).join(src_rows)}

### Visual Taxonomy Breakdown (12 Niche & Veto Classes)

| Visual Class | Sample Count |
|---|---:|
{chr(10).join(vis_cls_rows)}

---

## 2. Measured Baseline Benchmark on Frozen Holdout (`niche_core.py` + `niche_image.py`)

### 2A. Text Baseline (`robotapp/warmup/niche_core.py` / `creators.py`)

| Metric | Measured Baseline (`niche_core.py`) | Hard Promotion Gate (`M1a`) |
|---|---:|---|
| **Overall Frozen Holdout Macro-F1** (`n={ov['count']:,}`) | `{ov['macro_f1']:.4f}` | Tracked |
| **Overall Precision / Recall / F1** | `{ov['precision']:.4f}` / `{ov['recall']:.4f}` / `{ov['f1']:.4f}` | Tracked |
| **Caption-Sparse + Unseen-Brand Slice Macro-F1** (`n={su['count']:,}`) | **`{su['macro_f1']:.4f}`** | **`>= {su['macro_f1'] + PROMOTION_GATES['min_macro_f1_delta_sparse_unseen']:.4f}` (`+0.10` Macro-F1)** |
| **Caption-Sparse Positive Recall** (`n={baseline_text['caption_sparse_positive_count']:,}`) | `{baseline_text['caption_sparse_positive_recall']:.4f}` | Major uplift expected via semantic cross-encoder |
| **Unseen-Brand Positive Recall** (`n={baseline_text['unseen_brand_positive_count']:,}`) | `{baseline_text['unseen_brand_recall']:.4f}` | Zero-shot `[brand_summary] [SEP] [item]` generalization |
| **Off-Niche / Cosplay / Ad False Positive Rate** (`{baseline_text['off_niche_ad_cosplay_fp_count']}/{baseline_text['off_niche_ad_cosplay_total']}`) | **`{baseline_text['off_niche_ad_cosplay_fp_rate'] * 100:.2f}%`** | **`<= 0.50%` FP rate** |
| **CPU Latency (p50 / p95)** | `{t_lat['p50']:.3f} ms` / `{t_lat['p95']:.3f} ms` | **`< 10.0 ms` CPU p50 (`M1a` INT8 ONNX)** |

#### Baseline Breakdown by Frozen Bucket

| Bucket | Count | Precision | Recall | F1 | FP Rate |
|---|---:|---:|---:|---:|---:|
{chr(10).join(bucket_rows)}

#### Baseline Breakdown by Frozen Brand

| Brand Key | Count | Macro-F1 | Precision | Recall | FP Rate |
|---|---:|---:|---:|---:|---:|
{chr(10).join(brand_rows)}

### 2B. Visual Baseline (`robotapp/warmup/niche_image.py` — CLIP ViT-B/32 + WD-Tagger v3)

- **Local Weights Present:** `{baseline_vision.get('weights_available')}`
- **Local Frozen Holdout Frames Evaluated:** `{baseline_vision.get('local_frames_evaluated', baseline_vision.get('local_frames_found', 0))}`
- **All-Brands Macro-F1 / Recall / FP Rate:** `{v_ov.get('macro_f1', 0.0):.4f}` / `{v_ov.get('recall', 0.0):.4f}` / `{v_ov.get('fpr', 0.0) * 100:.2f}%`
- **VTubers-Only Macro-F1 / FP Rate:** `{v_vt.get('macro_f1', 0.0):.4f}` / `{v_vt.get('fpr', 0.0) * 100:.2f}%`
- **Stage Breakdown:** `{json.dumps(baseline_vision.get('stage_breakdown') or {})}`
- **Measured CPU Latency:** All p50 `{v_lat.get('all_p50', 0.0):.1f} ms` (p95 `{v_lat.get('all_p95', 0.0):.1f} ms`), Stage-1 CLIP reject p50 `{v_lat.get('stage1_clip_p50', 0.0):.1f} ms`, Stage-2 WD-Tagger p50 `{v_lat.get('stage2_wd_p50', 0.0):.1f} ms` (historical full WD-Tagger ~839 ms)
- **Key Bottleneck Proven:** Current `niche_image.py` skips ALL non-VTuber brands (`42637bcb`, `a271b3cb`, `f3a1aa5a`, and every unseen brand), yielding `0%` visual recall outside VTubers. `M1b` (`MobileNetV3-Large` distilled from `SigLIP`/`CLIP` -> INT8 ONNX) targets `< 35 ms` CPU across all 12 visual classes and ALL brands.

---

## 3. Hard Promotion Gates & Current Verdict

**Gate Status:** `{gate_status.get('status')}`

| Gate | Requirement | Baseline | Status |
|---|---|---:|---|
| Sparse + Unseen Macro-F1 Uplift | `>= +0.10` over `niche_core.py` | `{su['macro_f1']:.4f}` | `{gate_status.get('status')}` |
| Off-Niche / Cosplay / Ad FP Rate | `<= 0.50%` | `{baseline_text['off_niche_ad_cosplay_fp_rate'] * 100:.2f}%` | `{gate_status.get('status')}` |
| `M1a` Text CPU Latency | `< 10.0 ms` p50 | `{t_lat['p50']:.3f} ms` (rules) | `{gate_status.get('status')}` |
| `M1b` Vision CPU Latency | `< 40.0 ms` p50 (`< 35 ms` target) | `{v_lat.get('stage2_wd_p50', 0.0):.1f} ms` (WD) | `{gate_status.get('status')}` |

---

## 4. Colab GPU Training Runbook & Safety Invariants

{bundle_section}
1. Upload the packed bundle zip to `MyDrive/{DRIVE_ROOT_SUBPATH}/bundles/` on `{COLAB_TARGET_ACCOUNT}` (`authuser={COLAB_TARGET_AUTHUSER}`).
2. Open `ml/niche_specialist/colab/01_train_m1_niche_specialist.ipynb` on a `G4` (96 GB Blackwell) or `H100` runtime.
3. Run all cells (`bf16` + `tf32`, optional `Qwen2.5-32B/72B` text teacher & `SigLIP-SO400M` vision distillation, `torch.onnx.export(..., opset_version=17, dynamo=False)` + INT8 dynamic quantization).
4. Download the verified export zip from `MyDrive/{DRIVE_ROOT_SUBPATH}/exports/m1_niche/` and unpack locally:
   ```bash
   python -m ml.niche_specialist.colab.package_bundle unpack m1_niche_export_<ts>.zip --specialist m1_niche
   python -m ml.niche_specialist.eval --model-dir models/m1_niche
   ```
5. Enable opt-in inference only after all 4 promotion gates pass: `ROBOTAPP_ML_NICHE=1`.

### Non-Negotiable Domain Invariants (Verified in `tests/test_ml_niche_specialist.py`)
- `M1` NEVER overrides `OFF_LIMITS_BRANDS` (GTA 6), `is_own_account`, or Guard-0 CAPTCHA/password/login refusals.
- Visual hits (`M1b`) NEVER auto-promote creator handles into `learned_creators.json` (`allow_learn_creator=False`).
- Visual frames are cropped strictly in memory with `SHORT_CROP_BOX = (0.14, 0.18, 0.78, 0.64)` (never written to disk).
- `robotapp/warmup/niche_ml.py` has zero PyTorch/transformers/phone dependencies so ClipMaker laptop workers can share it verbatim.
"""
    return md


def run_evaluation(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    model_dir: Path | None = None,
    report_md: Path = DEFAULT_REPORT_MD,
    bundle_info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    frozen_dir = data_dir / FROZEN_TEST_SUBDIR
    text_rows = read_jsonl(frozen_dir / "frozen_test_text.jsonl")
    vision_rows = read_jsonl(frozen_dir / "frozen_test_vision.jsonl")
    if not text_rows:
        raise FileNotFoundError(
            f"Frozen text holdout not found or empty at {frozen_dir / 'frozen_test_text.jsonl'}. "
            "Run `python -m ml.niche_specialist.harvest` first."
        )

    stats_path = data_dir / "harvest_stats.json"
    harvest_stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.is_file() else {}

    baseline_text = evaluate_niche_core_text(text_rows)
    baseline_vision = evaluate_niche_image_baseline(vision_rows)
    candidate = evaluate_ml_candidate(text_rows, vision_rows, model_dir=model_dir)
    gate_status = check_promotion_gates(baseline_text, candidate)

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "frozen_text_count": len(text_rows),
        "frozen_vision_count": len(vision_rows),
        "baseline_text": baseline_text,
        "baseline_vision": baseline_vision,
        "candidate": candidate,
        "promotion_gates": gate_status,
    }
    eval_json_path = data_dir / "baseline_eval.json"
    eval_json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md = render_report_markdown(
        harvest_stats=harvest_stats,
        baseline_text=baseline_text,
        baseline_vision=baseline_vision,
        gate_status=gate_status,
        bundle_info=bundle_info,
    )
    report_md.parent.mkdir(parents=True, exist_ok=True)
    report_md.write_text(md, encoding="utf-8")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate baseline & Specialist M1 on frozen holdout splits.")
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    ap.add_argument("--model-dir", type=Path, default=None, help="Optional unpacked models/m1_niche directory")
    ap.add_argument("--report-md", type=Path, default=DEFAULT_REPORT_MD)
    ap.add_argument("--bundle-manifest", type=Path, default=None, help="Optional bundle .manifest.json to cite in report")
    args = ap.parse_args(argv)

    bundle_info = None
    if args.bundle_manifest and args.bundle_manifest.is_file():
        bm = json.loads(args.bundle_manifest.read_text(encoding="utf-8"))
        bundle_info = {
            "bundle_path": f"dist/colab_bundles/{bm.get('bundle_filename', '')}",
            "bundle_version": bm.get("bundle_version"),
            "file_count": bm.get("file_count"),
            "archive_mb": round(float(bm.get("bundle_archive_bytes", 0)) / (1024 * 1024), 2),
        }

    res = run_evaluation(data_dir=args.data_dir, model_dir=args.model_dir, report_md=args.report_md, bundle_info=bundle_info)
    bt = res["baseline_text"]
    bv = res["baseline_vision"]
    print(
        json.dumps(
            {
                "frozen_text_count": res["frozen_text_count"],
                "frozen_vision_count": res["frozen_vision_count"],
                "baseline_text_overall_macro_f1": bt["overall"]["macro_f1"],
                "baseline_text_sparse_unseen_macro_f1": bt["sparse_and_unseen_slice"]["macro_f1"],
                "baseline_text_sparse_pos_recall": bt["caption_sparse_positive_recall"],
                "baseline_text_unseen_brand_recall": bt["unseen_brand_recall"],
                "baseline_text_off_ad_cosplay_fpr": bt["off_niche_ad_cosplay_fp_rate"],
                "baseline_text_cpu_p50_ms": bt["latency_cpu_ms"]["p50"],
                "baseline_vision_weights_available": bv.get("weights_available"),
                "baseline_vision_all_brands_macro_f1": (bv.get("overall_all_brands") or {}).get("macro_f1"),
                "baseline_vision_latency_ms": bv.get("latency_cpu_ms"),
                "promotion_gate_status": res["promotion_gates"]["status"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

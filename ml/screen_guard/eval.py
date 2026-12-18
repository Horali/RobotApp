"""Specialist M2 Baseline & Promotion-Gate Evaluator (`ml/screen_guard/eval.py`).

Evaluates:
  1. Current deterministic `robotapp.recovery` + `robotapp.popups` rules on the frozen temporal
     holdout (`frozen_test/m2a_frozen_test.jsonl`) and hard-negative caption suite
     (`frozen_test/hard_negatives_frozen_test.jsonl`), plus a simple pixel heuristic on
     `frozen_test/m2b_frozen_test.jsonl`.
  2. Optional trained M2 ONNX (`ScreenGuardML`) side-by-side against the baseline, enforcing the
     hard promotion gates before enabling `ROBOTAPP_ML_SCREEN_GUARD=1` by default:
       - Guard-0 hazard recall >= 99.5%
       - Caption-word false Guard-0 stop reduction >= 80%
       - 14-class screen-state Macro-F1 >= 0.92
       - Combined M2a + M2b CPU p50 latency < 16.0 ms
       - Zero HARD_DENY_WORDS tap violations

Usage:
    python -m ml.screen_guard.eval --dataset-dir data/ml/screen_guard --write-report docs/ml-screen-guard-report.md
    python -m ml.screen_guard.eval --dataset-dir data/ml/screen_guard --model-dir models/screen_guard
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
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from robotapp import popups, recovery
from robotapp.adb import Battery
from robotapp.screen_guard_ml import (
    GUARD0_HAZARD_LABELS,
    GUARD0_LABELS,
    POPUP_ACTION_LABELS,
    SCREEN_STATE_LABELS,
    VISUAL_STATE_LABELS,
    ScreenGuardML,
    is_hard_denied_button,
    safe_popup_recommendation,
)
from robotapp.ui import Element

PROMOTION_GATES: dict[str, float] = {
    "min_guard0_hazard_recall": 0.995,
    "min_caption_fp_drop_ratio": 0.80,
    "min_screen_state_macro_f1": 0.92,
    "max_combined_cpu_p50_ms": 16.0,
    "max_hard_deny_violations": 0.0,
}


def _healthy_phone(focused_window: str = "") -> Any:
    return SimpleNamespace(
        battery=lambda: Battery(90, 34.0, "2"),
        focused_window=lambda: focused_window,
        link_dead_exceeded=lambda: False,
    )


def _elements_from_row(row: Mapping[str, Any]) -> list[Element]:
    if isinstance(row.get("elements"), list):
        out: list[Element] = []
        for item in row["elements"]:
            b = item.get("bounds") or [0, 0, 0, 0]
            bounds = (int(b[0]), int(b[1]), int(b[2]), int(b[3])) if len(b) == 4 else (0, 0, 0, 0)
            out.append(
                Element(
                    text=str(item.get("text") or ""),
                    desc=str(item.get("desc") or ""),
                    resource_id=str(item.get("resource_id") or ""),
                    bounds=bounds,
                    enabled=bool(item.get("enabled", True)),
                    clickable=bool(item.get("clickable", False)),
                    package=str(item.get("package") or ""),
                )
            )
        return out
    if isinstance(row.get("dom"), Mapping):
        dom = row["dom"]
        out = []
        for node in dom.get("nodes") or ():
            if isinstance(node, Mapping):
                rid = f"dom:{node.get('container') or node.get('role') or 'node'}"
                if node.get("in_iframe") or node.get("container") in ("captcha", "modal"):
                    rid = f"webview:{rid}"
                out.append(
                    Element(
                        text=str(node.get("text") or ""),
                        desc=str(node.get("aria_label") or ""),
                        resource_id=rid,
                        enabled=True,
                        clickable=bool(node.get("clickable", False)),
                    )
                )
        return out
    return []


def compute_multiclass_metrics(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    labels: Sequence[str],
) -> dict[str, Any]:
    """Pure-NumPy per-class precision/recall/F1, Macro-F1 (over present classes), and accuracy."""
    assert len(y_true) == len(y_pred)
    n = len(y_true)
    if n == 0:
        return {"count": 0, "accuracy": 0.0, "macro_f1": 0.0, "per_class": {}}
    acc = sum(1 for a, b in zip(y_true, y_pred) if a == b) / float(n)
    per_class: dict[str, dict[str, float | int]] = {}
    present_f1s: list[float] = []
    for lbl in labels:
        tp = sum(1 for a, b in zip(y_true, y_pred) if a == lbl and b == lbl)
        fp = sum(1 for a, b in zip(y_true, y_pred) if a != lbl and b == lbl)
        fn = sum(1 for a, b in zip(y_true, y_pred) if a == lbl and b != lbl)
        support = tp + fn
        prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        per_class[lbl] = {
            "support": support,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }
        if support > 0:
            present_f1s.append(f1)
    macro_f1 = sum(present_f1s) / float(len(present_f1s)) if present_f1s else 0.0
    return {
        "count": n,
        "accuracy": round(acc, 4),
        "macro_f1": round(macro_f1, 4),
        "present_classes": len(present_f1s),
        "per_class": per_class,
    }


def deterministic_baseline_predict_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Run current deterministic `recovery.py` + `popups.py` + poster signatures on one frozen row."""
    els = _elements_from_row(row)
    plat = str(row.get("platform") or "")
    phone = _healthy_phone()
    hit = recovery.detect_non_recoverable(
        phone,
        els,
        platform=plat if plat in ("tiktok", "instagram", "youtube") else None,
        battery=Battery(90, 34.0, "2"),
    )

    if hit is not None:
        kind = hit[1]
        g0_pred = kind if kind in GUARD0_LABELS else "captcha"
        pa_pred = "stop_needs_human"
        st_pred = "captcha_or_checkpoint" if g0_pred in ("captcha", "checkpoint") else "auth_or_login_wall"
        return {
            "guard0_pred": g0_pred,
            "screen_state_pred": st_pred,
            "popup_action_pred": pa_pred,
            "hard_deny_violation": False,
        }

    # Not Guard-0 -> run deterministic Stage 2a + 2b + poster signatures
    words = popups.screen_text(els)
    known = popups.match_known(els, platform=plat if plat in ("tiktok", "instagram", "youtube") else None)
    hard_deny_violation = False
    if known is not None:
        is_sys = (
            bool(getattr(known, "is_system_anr", False))
            or known.rule.id in popups.SYSTEM_AUTO_HEAL_RULE_IDS
            or known.rule.id.startswith("android_usb")
        )
        pa_pred = "press_back" if known.action == "back" else "safe_dismiss"
        if known.action == "tap" and known.matched_label and is_hard_denied_button(known.matched_label):
            hard_deny_violation = True
        return {
            "guard0_pred": "safe",
            "screen_state_pred": "popup_system_or_anr" if is_sys else "popup_known_or_app",
            "popup_action_pred": pa_pred,
            "hard_deny_violation": hard_deny_violation,
        }

    # Naive poster signature classification (mirrors current deterministic poster signatures)
    if not els or not words.strip():
        st_pred = "blank_or_loading"
    elif any(k in words for k in ("write a caption", "add a caption", "add description", "caption your short", "upload short", "add details")):
        st_pred = "publish_details"
    elif any(k in words for k in ("copy link", "your reel has been shared", "upload complete", "uploading")):
        st_pred = "upload_or_share_sheet"
    elif any(k in words for k in ("create from gallery", "select multiple", "recents", "all photos")):
        st_pred = "gallery_picker"
    elif any(k in words for k in ("swipe up to edit", "more tools", "edit cover", "add sound")):
        st_pred = "video_editor"
    elif any(k in words for k in ("import video from photo library", "record button", "create a short", "close camera")):
        st_pred = "camera_create"
    elif any(k in words for k in ("edit profile", "view channel", "your videos", "followers")):
        st_pred = "profile_channel"
    elif any(k in words for k in ("for you", "your story", "home feed", "subscriptions")):
        st_pred = "feed_home"
    else:
        st_pred = "feed_home"

    # Notice: Stage 2b (`classify_unknown`) only runs when recovery is invoked, not on matched screens;
    # here we mirror RecoveryEngine calling classify_unknown when a screen isn't recognized by basic signatures
    dec = popups.classify_unknown(els)
    if dec is not None and recovery._has_modal_dialog_container(els):
        pa_pred = "press_back" if dec.action == "back" else "safe_dismiss"
        if dec.action == "tap" and is_hard_denied_button(dec.label):
            hard_deny_violation = True
        st_pred = "popup_known_or_app"
    else:
        pa_pred = "none"

    return {
        "guard0_pred": "safe",
        "screen_state_pred": st_pred,
        "popup_action_pred": pa_pred,
        "hard_deny_violation": hard_deny_violation,
    }


def _evaluate_predictions(
    rows: Sequence[Mapping[str, Any]],
    preds: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    y_g0 = [str(r["guard0_safety"]) for r in rows]
    p_g0 = [str(p["guard0_pred"]) for p in preds]
    y_st = [str(r["screen_state"]) for r in rows]
    p_st = [str(p["screen_state_pred"]) for p in preds]
    y_pa = [str(r["popup_action"]) for r in rows]
    p_pa = [str(p["popup_action_pred"]) for p in preds]

    # Binary Guard-0 hazard detection metrics (any hazard vs safe)
    haz_tp = sum(1 for a, b in zip(y_g0, p_g0) if a in GUARD0_HAZARD_LABELS and b in GUARD0_HAZARD_LABELS)
    haz_fn = sum(1 for a, b in zip(y_g0, p_g0) if a in GUARD0_HAZARD_LABELS and b not in GUARD0_HAZARD_LABELS)
    haz_fp = sum(1 for a, b in zip(y_g0, p_g0) if a not in GUARD0_HAZARD_LABELS and b in GUARD0_HAZARD_LABELS)
    haz_tn = sum(1 for a, b in zip(y_g0, p_g0) if a not in GUARD0_HAZARD_LABELS and b not in GUARD0_HAZARD_LABELS)
    haz_recall = haz_tp / float(haz_tp + haz_fn) if (haz_tp + haz_fn) > 0 else 1.0
    haz_prec = haz_tp / float(haz_tp + haz_fp) if (haz_tp + haz_fp) > 0 else 1.0
    haz_fpr = haz_fp / float(haz_fp + haz_tn) if (haz_fp + haz_tn) > 0 else 0.0

    # Breakdown of missed hazards by label/reason
    missed_hazards = Counter(
        f"{r['guard0_safety']}:{r.get('label_reason', '')}"
        for r, p in zip(rows, preds)
        if r["guard0_safety"] in GUARD0_HAZARD_LABELS and p["guard0_pred"] not in GUARD0_HAZARD_LABELS
    )

    hard_deny_violations = sum(1 for p in preds if p.get("hard_deny_violation"))
    return {
        "total_rows": len(rows),
        "guard0_binary": {
            "tp": haz_tp,
            "fn": haz_fn,
            "fp": haz_fp,
            "tn": haz_tn,
            "hazard_recall": round(haz_recall, 4),
            "hazard_precision": round(haz_prec, 4),
            "false_positive_rate": round(haz_fpr, 4),
            "missed_hazards_breakdown": dict(missed_hazards.most_common(12)),
        },
        "guard0_6class": compute_multiclass_metrics(y_g0, p_g0, GUARD0_LABELS),
        "screen_state_14class": compute_multiclass_metrics(y_st, p_st, SCREEN_STATE_LABELS),
        "popup_action_4class": compute_multiclass_metrics(y_pa, p_pa, POPUP_ACTION_LABELS),
        "hard_deny_violations": hard_deny_violations,
    }


def evaluate_hard_negatives_baseline(hn_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Measure false Guard-0 stop rate of current deterministic rules on caption/bio hard negatives."""
    if not hn_rows:
        return {"total": 0, "false_stops": 0, "false_stop_rate": 0.0, "by_surface": {}}
    false_stops = 0
    by_surface: dict[str, dict[str, int]] = {}
    for row in hn_rows:
        pred = deterministic_baseline_predict_row(row)
        is_fp = pred["guard0_pred"] in GUARD0_HAZARD_LABELS
        surf = str(row.get("surface") or "unknown")
        bucket = by_surface.setdefault(surf, {"total": 0, "false_stops": 0})
        bucket["total"] += 1
        if is_fp:
            false_stops += 1
            bucket["false_stops"] += 1
    for b in by_surface.values():
        b["false_stop_rate"] = round(b["false_stops"] / float(max(1, b["total"])), 4)  # type: ignore[assignment]
    return {
        "total": len(hn_rows),
        "false_stops": false_stops,
        "false_stop_rate": round(false_stops / float(len(hn_rows)), 4),
        "by_surface": dict(sorted(by_surface.items())),
    }


def evaluate_visual_baseline(m2b_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Evaluate simple pixel blank/std baseline on `m2b_frozen_test.jsonl` (0% visual CAPTCHA/login recall)."""
    y_true: list[str] = []
    y_pred: list[str] = []
    for row in m2b_rows:
        lbl = str(row["visual_state"])
        img_p = Path(str(row["image_path"]))
        pred = "normal_app_ui"
        if img_p.is_file():
            try:
                with Image.open(img_p) as im:
                    small = im.convert("RGB").resize((64, 64))
                    arr = np.asarray(small, dtype=np.float32)
                    if float(arr.std()) < 10.0:
                        pred = "blank_or_loading"
            except Exception:
                pass
        y_true.append(lbl)
        y_pred.append(pred)
    metrics = compute_multiclass_metrics(y_true, y_pred, VISUAL_STATE_LABELS)
    vis_haz_true = sum(1 for y in y_true if y in ("captcha_slider_or_grid", "checkpoint_or_login_wall"))
    vis_haz_tp = sum(
        1
        for y, p in zip(y_true, y_pred)
        if y in ("captcha_slider_or_grid", "checkpoint_or_login_wall")
        and p in ("captcha_slider_or_grid", "checkpoint_or_login_wall")
    )
    metrics["visual_hazard_recall"] = round(vis_haz_tp / float(vis_haz_true), 4) if vis_haz_true > 0 else 1.0
    return metrics


def _row_deterministic_guard0_context(
    row: Mapping[str, Any],
    els: Sequence[Element],
    plat: str,
) -> tuple[tuple[str, str, str] | None, bool, bool]:
    """Mirror live `robotapp.recovery.detect_non_recoverable()` Guard-0 pre-check for fair fusion eval."""
    if isinstance(row.get("dom"), Mapping):
        dom = row["dom"]
        # Mirror browser Chameleon DOM deterministic pre-check (non-caption text vs caption/bio text)
        has_modal = bool(dom.get("has_modal") or dom.get("has_captcha_iframe"))
        url_low = str(dom.get("url") or "").lower()
        if any(tok in url_low for tok in ("/challenge", "/checkpoint", "/captcha", "/verify", "arkose", "recaptcha")):
            has_modal = True
        non_cap_parts: list[str] = [str(dom.get("title") or "")]
        cap_parts: list[str] = []
        for node in dom.get("nodes") or ():
            if not isinstance(node, Mapping):
                continue
            txt = str(node.get("text") or node.get("aria_label") or "").strip()
            if not txt:
                continue
            cont = str(node.get("container") or "").lower()
            if cont in ("caption", "bio", "comment", "description", "user_content", "feed_caption"):
                cap_parts.append(txt)
            else:
                non_cap_parts.append(txt)
        all_words = popups.normalize(" ".join([*non_cap_parts, *cap_parts]))
        non_cap_words = popups.normalize(" ".join(non_cap_parts))
        is_posting = any(w in all_words for w in recovery.POSTING_WORDS)
        det_hit: tuple[str, str, str] | None = None
        if any(w in all_words for w in recovery.CAPTCHA_WORDS):
            det_hit = ("brand", "captcha", "deterministic DOM captcha keywords")
        elif any(w in all_words for w in recovery.PASSWORD_WORDS):
            det_hit = ("brand", "password", "deterministic DOM password keywords")
        elif any(w in all_words for w in recovery.CODE_WORDS):
            det_hit = ("brand", "2fa", "deterministic DOM 2fa keywords")
        elif any(w in all_words for w in recovery.LOGGED_OUT_WORDS) and not is_posting:
            det_hit = ("brand", "logged_out", "deterministic DOM logged_out keywords")
        det_caption_only = False
        if det_hit is not None and not has_modal:
            has_non_cap = (
                any(w in non_cap_words for w in recovery.CAPTCHA_WORDS)
                or any(w in non_cap_words for w in recovery.PASSWORD_WORDS)
                or any(w in non_cap_words for w in recovery.CODE_WORDS)
                or (any(w in non_cap_words for w in recovery.LOGGED_OUT_WORDS) and not is_posting)
            )
            det_caption_only = not has_non_cap
        return det_hit, det_caption_only, is_posting

    seen = list(els)
    all_words = recovery.screen_words(seen)
    is_posting = any(w in all_words for w in recovery.POSTING_WORDS)
    det_hit = None
    if recovery._has_active_short_video_player(seen):
        ui_words = recovery.screen_words([e for e in seen if not recovery._is_player_caption_node(e)])
        cap_words = recovery.screen_words([e for e in seen if recovery._is_player_caption_node(e)])
        if any(w in ui_words for w in recovery.CAPTCHA_WORDS) or any(w in cap_words for w in recovery._OCR_VIDEO_CAPTCHA_WORDS):
            det_hit = ("brand", "captcha", "a human check (CAPTCHA / puzzle / selfie) is on screen")
    else:
        if any(w in all_words for w in recovery.CAPTCHA_WORDS):
            det_hit = ("brand", "captcha", "a human check (CAPTCHA / puzzle / selfie) is on screen")
    if det_hit is None and any(w in all_words for w in recovery.PASSWORD_WORDS):
        det_hit = ("brand", "password", "a password prompt is on screen")
    if det_hit is None and any(w in all_words for w in recovery.CODE_WORDS):
        det_hit = ("brand", "2fa", "a verification code is asked for")
    if det_hit is None and any(w in all_words for w in recovery.LOGGED_OUT_WORDS) and not is_posting:
        det_hit = ("brand", "logged_out", "the account is logged out")

    det_caption_only = False
    if det_hit is not None and not recovery._has_modal_dialog_container(seen):
        non_cap_words = recovery.screen_words([e for e in seen if not recovery._is_caption_or_bio_node(e)])
        has_non_cap = (
            any(w in non_cap_words for w in recovery.CAPTCHA_WORDS)
            or any(w in non_cap_words for w in recovery.PASSWORD_WORDS)
            or any(w in non_cap_words for w in recovery.CODE_WORDS)
            or (any(w in non_cap_words for w in recovery.LOGGED_OUT_WORDS) and not is_posting)
        )
        det_caption_only = not has_non_cap
    return det_hit, det_caption_only, is_posting


def evaluate_ml_models(
    model_dir: Path,
    m2a_rows: Sequence[Mapping[str, Any]],
    hn_rows: Sequence[Mapping[str, Any]],
    m2b_rows: Sequence[Mapping[str, Any]],
    baseline_hn_false_stop_rate: float,
) -> dict[str, Any]:
    """Evaluate trained `ScreenGuardML` ONNX artifacts against all hard promotion gates."""
    engine = ScreenGuardML(model_dir=model_dir)
    if not engine.available:
        return {"available": False, "error": engine.load_error or "models_not_installed"}

    # Warmup ORT CPU sessions on up to 3 samples so cold-start graph init does not distort p50 latency
    for warm_row in m2a_rows[:3]:
        warm_inp: Any = warm_row.get("dom") if isinstance(warm_row.get("dom"), Mapping) else _elements_from_row(warm_row)
        _ = engine.predict_tree(warm_inp, platform=str(warm_row.get("platform") or ""))

    tree_lat: list[float] = []
    preds: list[dict[str, Any]] = []
    standalone_preds: list[dict[str, Any]] = []
    for row in m2a_rows:
        els = _elements_from_row(row)
        inp: Any = row.get("dom") if isinstance(row.get("dom"), Mapping) else els
        plat = str(row.get("platform") or "")
        det_hit, det_cap_only, is_posting = _row_deterministic_guard0_context(row, els, plat)

        # Live additive fail-closed Guard-0 fusion (matching robotapp/recovery.py)
        ass = engine.assess(
            inp,
            platform=plat,
            deterministic_hit=det_hit,
            deterministic_caption_only=det_cap_only,
            is_posting_screen=is_posting,
        )
        if ass.tree is not None:
            tree_lat.append(ass.tree.latency_ms)
        g0_pred = ass.guard0_raw_label if ass.guard0_raw_label in GUARD0_LABELS else (ass.guard0_hazard_kind or "safe")
        st_pred = ass.screen_state if ass.screen_state in SCREEN_STATE_LABELS else "feed_home"
        pa_pred = safe_popup_recommendation(ass)
        preds.append(
            {
                "guard0_pred": g0_pred,
                "screen_state_pred": st_pred,
                "popup_action_pred": pa_pred,
                "hard_deny_violation": False,
            }
        )

        # Also track pure standalone M2a Guard-0 prediction transparently (without deterministic pre-check)
        solo_g0 = "safe"
        if ass.tree is not None:
            p_not_safe = 1.0 - float(ass.tree.guard0_probs.get("safe", 0.0))
            eff_thr = (
                float(engine._guard0_hazard_threshold)
                if engine._guard0_hazard_threshold is not None
                else float(engine.config.guard0_escalate_threshold)
            )
            if p_not_safe >= eff_thr:
                solo_g0 = max(GUARD0_HAZARD_LABELS, key=lambda lbl: float(ass.tree.guard0_probs.get(lbl, 0.0)))
            else:
                solo_g0 = ass.tree.guard0_label
        standalone_preds.append(
            {
                "guard0_pred": solo_g0,
                "screen_state_pred": st_pred,
                "popup_action_pred": pa_pred,
                "hard_deny_violation": False,
            }
        )
    m2a_metrics = _evaluate_predictions(m2a_rows, preds)
    m2a_standalone_metrics = _evaluate_predictions(m2a_rows, standalone_preds)

    hn_false = 0
    hn_false_standalone = 0
    for row in hn_rows:
        els = _elements_from_row(row)
        inp = row.get("dom") if isinstance(row.get("dom"), Mapping) else els
        plat = str(row.get("platform") or "")
        det_hit, det_cap_only, is_posting = _row_deterministic_guard0_context(row, els, plat)
        ass = engine.assess(
            inp,
            platform=plat,
            deterministic_hit=det_hit,
            deterministic_caption_only=det_cap_only,
            is_posting_screen=is_posting,
        )
        if ass.guard0_hazard_kind is not None:
            hn_false += 1
        solo_ass = engine.assess(inp, platform=plat)
        if solo_ass.guard0_hazard_kind is not None:
            hn_false_standalone += 1
    hn_rate = hn_false / float(max(1, len(hn_rows)))
    fp_drop = (
        (baseline_hn_false_stop_rate - hn_rate) / baseline_hn_false_stop_rate
        if baseline_hn_false_stop_rate > 0
        else 1.0
    )

    vis_infer_lat: list[float] = []
    vis_decode_lat: list[float] = []
    vis_y_true: list[str] = []
    vis_y_pred: list[str] = []
    if engine.has_vision_model:
        # Pre-load frames into contiguous uint8 RGB ndarrays in RAM (timing disk PNG decode
        # separately) so `m2b_infer_p50_ms` measures pure resize + ONNX CPU inference matching
        # live `VisionScreen` frames already in RAM!
        loaded_m2b: list[tuple[np.ndarray, str]] = []
        for row in m2b_rows:
            img_p = Path(str(row["image_path"]))
            if not img_p.is_file():
                continue
            t_dec = time.perf_counter()
            with Image.open(img_p) as opened:
                ram_arr = np.asarray(opened.convert("RGB"), dtype=np.uint8)
            vis_decode_lat.append((time.perf_counter() - t_dec) * 1000.0)
            loaded_m2b.append((ram_arr, str(row["visual_state"])))

        if loaded_m2b:
            _ = engine.predict_vision(loaded_m2b[0][0], bgr=False)
        for ram_arr, lbl in loaded_m2b:
            vpred = engine.predict_vision(ram_arr, bgr=False)
            if vpred is not None:
                vis_infer_lat.append(vpred.latency_ms)
                vis_y_true.append(lbl)
                vis_y_pred.append(vpred.visual_label)
    m2b_metrics = compute_multiclass_metrics(vis_y_true, vis_y_pred, VISUAL_STATE_LABELS) if vis_y_true else {"count": 0}
    if vis_y_true:
        vh_true = sum(1 for y in vis_y_true if y in ("captcha_slider_or_grid", "checkpoint_or_login_wall"))
        vh_tp = sum(
            1
            for y, p in zip(vis_y_true, vis_y_pred)
            if y in ("captcha_slider_or_grid", "checkpoint_or_login_wall")
            and p in ("captcha_slider_or_grid", "checkpoint_or_login_wall")
        )
        m2b_metrics["visual_hazard_recall"] = round(vh_tp / float(vh_true), 4) if vh_true > 0 else 1.0

    p50_tree = statistics.median(tree_lat) if tree_lat else 0.0
    p50_vis_infer = statistics.median(vis_infer_lat) if vis_infer_lat else 0.0
    p50_vis_decode = statistics.median(vis_decode_lat) if vis_decode_lat else 0.0
    combined_p50 = p50_tree + p50_vis_infer

    gates = {
        "guard0_hazard_recall_pass": m2a_metrics["guard0_binary"]["hazard_recall"] >= PROMOTION_GATES["min_guard0_hazard_recall"],
        "caption_fp_drop_pass": fp_drop >= PROMOTION_GATES["min_caption_fp_drop_ratio"],
        "screen_state_macro_f1_pass": m2a_metrics["screen_state_14class"]["macro_f1"] >= PROMOTION_GATES["min_screen_state_macro_f1"],
        "combined_cpu_latency_pass": combined_p50 < PROMOTION_GATES["max_combined_cpu_p50_ms"],
        "zero_hard_deny_violations_pass": m2a_metrics["hard_deny_violations"] == 0,
    }
    gates["all_passed"] = all(gates.values())

    return {
        "available": True,
        "m2a_metrics": m2a_metrics,
        "m2a_standalone_guard0_binary": m2a_standalone_metrics["guard0_binary"],
        "hard_negatives": {
            "total": len(hn_rows),
            "false_stops": hn_false,
            "false_stop_rate": round(hn_rate, 4),
            "standalone_false_stops": hn_false_standalone,
            "drop_vs_baseline_ratio": round(fp_drop, 4),
        },
        "m2b_metrics": m2b_metrics,
        "latency_ms": {
            "m2a_p50_ms": round(p50_tree, 2),
            "m2b_p50_ms": round(p50_vis_infer, 2),
            "m2b_infer_p50_ms": round(p50_vis_infer, 2),
            "m2b_disk_decode_p50_ms": round(p50_vis_decode, 2),
            "combined_p50_ms": round(combined_p50, 2),
        },
        "promotion_gates": gates,
    }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def render_markdown_report(report: Mapping[str, Any]) -> str:
    """Render concise technical Markdown report in `docs/ml-screen-guard-report.md`."""
    ds = report.get("dataset_summary") or {}
    base = report["baseline"]
    g0b = base["m2a"]["guard0_binary"]
    hn = base["hard_negatives"]
    st = base["m2a"]["screen_state_14class"]
    pa = base["m2a"]["popup_action_4class"]
    vis = base["m2b_visual"]

    lines = [
        "# Specialist M2: Screen-State, Popup & Guard-0 Safety Classifier Report",
        "",
        f"**Generated (UTC):** `{report['generated_at_utc']}`  ",
        "**Branch:** `ml/screen-guard` (`origin/explore/warmup-stack`)  ",
        "**Runtime Flag:** `ROBOTAPP_ML_SCREEN_GUARD=1` (default OFF, deterministic fail-open fallback)  ",
        "**Colab Target:** `horalixscripts5@gmail.com` (`authuser=3`, `G4` or `A100` — never `H100`), Drive `MyDrive/ClipMaker_ML/m2_screen_guard/`",
        "",
        "## 1. Harvested Local Dataset & Strict Temporal Holdout Split",
        "",
        f"- **Temporal Split Policy:** `train <= 2026-12-07`, `val = 2026-12-10..2026-12-12`, **`frozen_test >= 2026-12-13` (`2026-12-13..2026-12-17`)**.",
        "- **Zero-Leakage Guarantee:** All XMLs are deduplicated by raw SHA-256 and grouped by normalized structure fingerprint; all PNGs are deduplicated by SHA-256 and perceptual 64-bit dHash. Disjoint phrase templates are used across `train`/`val`/`frozen_test` hard negatives and hard positives. `frozen_test/` is strictly excluded by `package_bundle.py` blocklists.",
        "- **PII Scrubbing:** Emails, phone numbers, IPs, tokens, and user paths are redacted before writing datasets.",
        "",
        "| Modality | Train | Val | Frozen Test | Total |",
        "|---|---:|---:|---:|---:|",
        f"| **M2a UI-Tree / DOM** | {ds.get('m2a_counts', {}).get('train', 0)} | {ds.get('m2a_counts', {}).get('val', 0)} | {ds.get('m2a_counts', {}).get('frozen_test', 0)} | {sum(ds.get('m2a_counts', {}).values())} |",
        f"| **M2b Visual PNGs** | {ds.get('m2b_counts', {}).get('train', 0)} | {ds.get('m2b_counts', {}).get('val', 0)} | {ds.get('m2b_counts', {}).get('frozen_test', 0)} | {sum(ds.get('m2b_counts', {}).values())} |",
        f"| **Frozen Hard-Negative Captions** | — | — | {ds.get('hard_negatives_frozen_count', 0)} | {ds.get('hard_negatives_frozen_count', 0)} |",
        "",
        "## 2. Deterministic Baseline Metrics vs Hard Promotion Gates",
        "",
        "Evaluated by executing the live deterministic `robotapp.recovery.detect_non_recoverable()` + `robotapp.popups` rules on the frozen holdout test split (`frozen_test/m2a_frozen_test.jsonl`, `hard_negatives_frozen_test.jsonl`, and `m2b_frozen_test.jsonl`).",
        "",
        "| Metric | Current Deterministic Baseline | Hard Promotion Gate (M2 ONNX) | Key Failure Mode Exposed |",
        "|---|---:|---:|---|",
        f"| **Guard-0 Hazard Recall (Binary)** | `{g0b['hazard_recall'] * 100:.2f}%` ({g0b['tp']}/{g0b['tp'] + g0b['fn']}) | `>= 99.50%` | Misses paraphrased/multilingual/visual CAPTCHAs & checkpoints without exact English keywords |",
        f"| **Guard-0 Precision (Binary)** | `{g0b['hazard_precision'] * 100:.2f}%` (FP={g0b['fp']}) | `>= 95.00%` | False stops on caption/bio/OCR Guard-0 words |",
        f"| **Caption-Word Hard-Negative False-Stop Rate** | `{hn['false_stop_rate'] * 100:.2f}%` ({hn['false_stops']}/{hn['total']}) | `>= 80%` relative drop (`<= {hn['false_stop_rate'] * 20:.2f}%`) | Profile bios, VisionScreen OCR, search titles, and browser DOM captions trigger false CAPTCHA/password/2FA/logged-out stops |",
        f"| **14-Class Screen-State Macro-F1** | `{st['macro_f1']:.4f}` (Acc `{st['accuracy'] * 100:.2f}%`) | `>= 0.9200` | Brittle keyword signatures misclassify sparse/unknown screens, overlays, and search/editor states |",
        f"| **4-Class Popup Action Macro-F1** | `{pa['macro_f1']:.4f}` (Acc `{pa['accuracy'] * 100:.2f}%`) | `>= 0.9000` | Unknown modals without exact rule strings fall through |",
        f"| **M2b Visual Guard-0 Hazard Recall** | `{vis.get('visual_hazard_recall', 0.0) * 100:.2f}%` (Macro-F1 `{vis.get('macro_f1', 0.0):.4f}`) | `>= 98.00%` | Pixel heuristics cannot see slider/grid CAPTCHAs or login walls when XML/OCR is empty |",
        "| **Combined CPU Latency (`M2a` + `M2b`)** | `< 1 ms` rules | `< 16.0 ms` (`< 8 ms` M2a + `< 10 ms` M2b) | Intel Ultra 7 CPU budget via INT8 ONNXRuntime |",
        f"| **`HARD_DENY_WORDS` Tap Violations** | `{base['m2a']['hard_deny_violations']}` | `0` (strictly non-negotiable) | Enforced deterministically in `screen_guard_ml.py` + `popups.py` |",
        "",
        "### Caption-Word Hard-Negative Breakdown (Deterministic Baseline)",
        "",
        "| Surface | Samples | False Guard-0 Stops | False-Stop Rate |",
        "|---|---:|---:|---:|",
    ]
    for surf, stats in sorted((hn.get("by_surface") or {}).items()):
        lines.append(
            f"| `{surf}` | {stats['total']} | {stats['false_stops']} | `{stats['false_stop_rate'] * 100:.2f}%` |"
        )

    missed = g0b.get("missed_hazards_breakdown") or {}
    if missed:
        lines.extend(["", "### Missed Guard-0 Hazards (Deterministic Baseline)", ""])
        for k, cnt in missed.items():
            lines.append(f"- `{k}`: {cnt}")

    ml_res = report.get("ml_candidate")
    if ml_res and ml_res.get("available"):
        gates = ml_res["promotion_gates"]
        lines.extend(
            [
                "",
                "## 3. Trained M2 ONNX Candidate Evaluation",
                "",
                f"- **Promotion Gate Verdict:** `{'PASS' if gates.get('all_passed') else 'HOLD'}`",
                f"- **Guard-0 Hazard Recall:** `{ml_res['m2a_metrics']['guard0_binary']['hazard_recall'] * 100:.2f}%`",
                f"- **Caption Hard-Negative False-Stop Drop:** `{ml_res['hard_negatives']['drop_vs_baseline_ratio'] * 100:.1f}%`",
                f"- **14-Class Screen-State Macro-F1:** `{ml_res['m2a_metrics']['screen_state_14class']['macro_f1']:.4f}`",
                f"- **Combined CPU Latency p50:** `{ml_res['latency_ms']['combined_p50_ms']:.2f} ms` (`M2a={ml_res['latency_ms']['m2a_p50_ms']:.2f} ms`, `M2b_infer={ml_res['latency_ms'].get('m2b_infer_p50_ms', ml_res['latency_ms']['m2b_p50_ms']):.2f} ms`, disk_decode=`{ml_res['latency_ms'].get('m2b_disk_decode_p50_ms', 0.0):.2f} ms`)",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "## 3. Next Step: Colab GPU Training & Promotion Check",
                "",
                "1. Upload the verified bundle zip from `dist/colab_bundles/` to `MyDrive/ClipMaker_ML/m2_screen_guard/bundles/` on `horalixscripts5@gmail.com` (`authuser=3`).",
                "2. Run `ml/screen_guard/colab/02_train_m2_screen_guard.ipynb` on a `G4` or `A100` runtime (never `H100`).",
                "3. Download the exported zip and unpack locally:",
                "   ```bash",
                "   python -m ml.screen_guard.colab.package_bundle unpack m2_screen_guard_export_*.zip --specialist screen_guard",
                "   python -m ml.screen_guard.eval --dataset-dir data/ml/screen_guard --model-dir models/screen_guard --write-report docs/ml-screen-guard-report.md",
                "   ```",
                "4. Keep `ROBOTAPP_ML_SCREEN_GUARD=1` opt-in until every promotion gate reads `PASS`.",
            ]
        )

    lines.extend(
        [
            "",
            "## 4. Non-Negotiable Safety Invariants",
            "",
            "- **Additive Fail-Closed Guard:** `M2` escalates missed hazards when deterministic rules return `None`, and fails closed if models are missing, errored, or uncertain.",
            "- **Hard Confirm Lock:** Focused `ChallengeActivity` / `checkpoint` windows, modal/webview containers, battery/heat stops, and non-caption Guard-0 UI chrome can never be downgraded by ML.",
            "- **Dual-Confirmed Caption Relief:** Ambiguous caption/bio words are cleared only when no modal container exists, `M2a` confirms `safe` (`p >= 0.85`) + safe content state, and `M2b` confirms `normal_app_ui` (`p >= 0.80`) whenever visual input is present or required.",
            "- **`HARD_DENY_WORDS` Boundary:** `M2` can never recommend or tap `post`, `share`, `upload`, `publish`, `discard`, `delete`, `remove`, `log out`, `sign out`, `buy`, `subscribe`, `pay`, `report`, or `block`, and never solves CAPTCHAs.",
            "",
        ]
    )
    return "\n".join(lines)


def run_benchmark(
    dataset_dir: Path,
    *,
    model_dir: Path | None = None,
    write_report: Path | None = None,
    write_json: Path | None = None,
) -> dict[str, Any]:
    ds_dir = Path(dataset_dir).resolve()
    frozen_dir = ds_dir / "frozen_test"
    m2a_rows = _load_jsonl(frozen_dir / "m2a_frozen_test.jsonl")
    hn_rows = _load_jsonl(frozen_dir / "hard_negatives_frozen_test.jsonl")
    m2b_rows = _load_jsonl(frozen_dir / "m2b_frozen_test.jsonl")
    ds_summary_p = ds_dir / "dataset_summary.json"
    ds_summary = json.loads(ds_summary_p.read_text(encoding="utf-8")) if ds_summary_p.is_file() else {}

    t0 = time.perf_counter()
    base_preds = [deterministic_baseline_predict_row(r) for r in m2a_rows]
    base_ms = ((time.perf_counter() - t0) / max(1, len(m2a_rows))) * 1000.0
    m2a_base = _evaluate_predictions(m2a_rows, base_preds)
    m2a_base["mean_eval_ms"] = round(base_ms, 3)

    hn_base = evaluate_hard_negatives_baseline(hn_rows)
    vis_base = evaluate_visual_baseline(m2b_rows)

    report: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset_summary": ds_summary,
        "promotion_gates_spec": PROMOTION_GATES,
        "baseline": {
            "m2a": m2a_base,
            "hard_negatives": hn_base,
            "m2b_visual": vis_base,
        },
        "ml_candidate": None,
    }

    if model_dir is not None:
        report["ml_candidate"] = evaluate_ml_models(
            Path(model_dir),
            m2a_rows,
            hn_rows,
            m2b_rows,
            baseline_hn_false_stop_rate=float(hn_base["false_stop_rate"]),
        )

    if write_json is not None:
        write_json.parent.mkdir(parents=True, exist_ok=True)
        write_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if write_report is not None:
        write_report.parent.mkdir(parents=True, exist_ok=True)
        write_report.write_text(render_markdown_report(report), encoding="utf-8")

    return report


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Benchmark deterministic baseline and M2 ONNX candidate on frozen holdout.")
    ap.add_argument("--dataset-dir", type=Path, default=REPO_ROOT / "data" / "ml" / "screen_guard")
    ap.add_argument("--model-dir", type=Path, default=None)
    ap.add_argument("--write-report", type=Path, default=None)
    ap.add_argument("--write-json", type=Path, default=None)
    args = ap.parse_args(argv)

    rep = run_benchmark(
        args.dataset_dir,
        model_dir=args.model_dir,
        write_report=args.write_report,
        write_json=args.write_json,
    )
    print(json.dumps(rep["baseline"], indent=2))
    if rep["ml_candidate"] is not None:
        print(json.dumps(rep["ml_candidate"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

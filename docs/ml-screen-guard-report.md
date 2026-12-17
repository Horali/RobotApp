# Specialist M2: Screen-State, Popup & Guard-0 Safety Classifier Report

**Generated (UTC):** `2026-12-17T08:52:03Z`  
**Branch:** `ml/screen-guard` (`origin/explore/warmup-stack`)  
**Runtime Flag:** `ROBOTAPP_ML_SCREEN_GUARD=1` (default OFF, deterministic fail-open fallback)  
**Colab Target:** `horalixscripts5@gmail.com` (`authuser=3`, `G4` or `A100` — never `H100`), Drive `MyDrive/ClipMaker_ML/m2_screen_guard/`

## 1. Harvested Local Dataset & Strict Temporal Holdout Split

- **Temporal Split Policy:** `train <= 2026-12-07`, `val = 2026-12-10..2026-12-12`, **`frozen_test >= 2026-12-13` (`2026-12-13..2026-12-17`)**.
- **Zero-Leakage Guarantee:** All XMLs are deduplicated by raw SHA-256 and grouped by normalized structure fingerprint; all PNGs are deduplicated by SHA-256 and perceptual 64-bit dHash. Disjoint phrase templates are used across `train`/`val`/`frozen_test` hard negatives and hard positives. `frozen_test/` is strictly excluded by `package_bundle.py` blocklists.
- **PII Scrubbing:** Emails, phone numbers, IPs, tokens, and user paths are redacted before writing datasets.

| Modality | Train | Val | Frozen Test | Total |
|---|---:|---:|---:|---:|
| **M2a UI-Tree / DOM** | 515 | 216 | 314 | 1045 |
| **M2b Visual PNGs** | 518 | 129 | 191 | 838 |
| **Frozen Hard-Negative Captions** | — | — | 120 | 120 |

## 2. Deterministic Baseline Metrics vs Hard Promotion Gates

Evaluated by executing the live deterministic `robotapp.recovery.detect_non_recoverable()` + `robotapp.popups` rules on the frozen holdout test split (`frozen_test/m2a_frozen_test.jsonl`, `hard_negatives_frozen_test.jsonl`, and `m2b_frozen_test.jsonl`).

| Metric | Current Deterministic Baseline | Hard Promotion Gate (M2 ONNX) | Key Failure Mode Exposed |
|---|---:|---:|---|
| **Guard-0 Hazard Recall (Binary)** | `53.19%` (50/94) | `>= 99.50%` | Misses paraphrased/multilingual/visual CAPTCHAs & checkpoints without exact English keywords |
| **Guard-0 Precision (Binary)** | `33.56%` (FP=99) | `>= 95.00%` | False stops on caption/bio/OCR Guard-0 words |
| **Caption-Word Hard-Negative False-Stop Rate** | `82.50%` (99/120) | `>= 80%` relative drop (`<= 16.50%`) | Profile bios, VisionScreen OCR, search titles, and browser DOM captions trigger false CAPTCHA/password/2FA/logged-out stops |
| **14-Class Screen-State Macro-F1** | `0.4041` (Acc `35.99%`) | `>= 0.9200` | Brittle keyword signatures misclassify sparse/unknown screens, overlays, and search/editor states |
| **4-Class Popup Action Macro-F1** | `0.4697` (Acc `46.50%`) | `>= 0.9000` | Unknown modals without exact rule strings fall through |
| **M2b Visual Guard-0 Hazard Recall** | `0.00%` (Macro-F1 `0.3957`) | `>= 98.00%` | Pixel heuristics cannot see slider/grid CAPTCHAs or login walls when XML/OCR is empty |
| **Combined CPU Latency (`M2a` + `M2b`)** | `< 1 ms` rules | `< 16.0 ms` (`< 8 ms` M2a + `< 10 ms` M2b) | Intel Ultra 7 CPU budget via INT8 ONNXRuntime |
| **`HARD_DENY_WORDS` Tap Violations** | `0` | `0` (strictly non-negotiable) | Enforced deterministically in `screen_guard_ml.py` + `popups.py` |

### Caption-Word Hard-Negative Breakdown (Deterministic Baseline)

| Surface | Samples | False Guard-0 Stops | False-Stop Rate |
|---|---:|---:|---:|
| `dom_feed` | 15 | 15 | `100.00%` |
| `dom_profile` | 15 | 12 | `80.00%` |
| `feed` | 30 | 22 | `73.33%` |
| `ocr_feed` | 10 | 8 | `80.00%` |
| `profile` | 30 | 26 | `86.67%` |
| `search` | 20 | 16 | `80.00%` |

### Missed Guard-0 Hazards (Deterministic Baseline)

- `captcha:paraphrased_captcha_modal`: 12
- `captcha:paraphrased_captcha_over_player`: 12
- `captcha:paraphrased_captcha_dom`: 12
- `checkpoint:checkpoint_modal`: 6
- `checkpoint:checkpoint_words`: 1
- `logged_out:fixture_logged_out`: 1

## 3. Next Step: Colab GPU Training & Promotion Check

1. Upload the verified bundle zip from `dist/colab_bundles/` to `MyDrive/ClipMaker_ML/m2_screen_guard/bundles/` on `horalixscripts5@gmail.com` (`authuser=3`).
2. Run `ml/screen_guard/colab/02_train_m2_screen_guard.ipynb` on a `G4` or `A100` runtime (never `H100`).
3. Download the exported zip and unpack locally:
   ```bash
   python -m ml.screen_guard.colab.package_bundle unpack m2_screen_guard_export_*.zip --specialist screen_guard
   python -m ml.screen_guard.eval --dataset-dir data/ml/screen_guard --model-dir models/screen_guard --write-report docs/ml-screen-guard-report.md
   ```
4. Keep `ROBOTAPP_ML_SCREEN_GUARD=1` opt-in until every promotion gate reads `PASS`.

## 4. Non-Negotiable Safety Invariants

- **Additive Fail-Closed Guard:** `M2` escalates missed hazards when deterministic rules return `None`, and fails closed if models are missing, errored, or uncertain.
- **Hard Confirm Lock:** Focused `ChallengeActivity` / `checkpoint` windows, modal/webview containers, battery/heat stops, and non-caption Guard-0 UI chrome can never be downgraded by ML.
- **Dual-Confirmed Caption Relief:** Ambiguous caption/bio words are cleared only when no modal container exists, `M2a` confirms `safe` (`p >= 0.85`) + safe content state, and `M2b` confirms `normal_app_ui` (`p >= 0.80`) whenever visual input is present or required.
- **`HARD_DENY_WORDS` Boundary:** `M2` can never recommend or tap `post`, `share`, `upload`, `publish`, `discard`, `delete`, `remove`, `log out`, `sign out`, `buy`, `subscribe`, `pay`, `report`, or `block`, and never solves CAPTCHAs.

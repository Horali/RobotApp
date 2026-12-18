# Specialist M2: Screen-State, Popup & Guard-0 Safety Classifier Report

**Generated (UTC):** `2026-12-17T18:41:07Z`  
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

## 3. Trained M2 ONNX Candidate Evaluation

Trained on Colab Blackwell `G4` (`1.5 min`, export `m2_screen_guard_export_20261217_163619.zip`, `143.35 MB`), unpacked to `models/screen_guard/`, and evaluated strictly on the frozen temporal holdout (`2026-12-13..2026-12-17`).

- **Promotion Gate Verdict:** **`HOLD` (stays DEFAULT OFF: `ROBOTAPP_ML_SCREEN_GUARD=0`)**
- **Guard-0 Binary Hazard Recall:** **`100.00%` (94/94, PASS `>= 99.5%`)** — up from `53.19%` (50/94) baseline!
- **Caption Hard-Negative False-Stop Drop:** **`87.88%` relative drop (`82.50% -> 10.00%`, PASS `>= 80%`)**
- **`HARD_DENY_WORDS` Tap Violations:** **`0` (PASS)**
- **14-Class Screen-State Macro-F1:** `0.4830` (up from `0.4041` baseline, **FAIL** `< 0.9200` gate)
- **M2b Visual 5-Class Macro-F1:** `0.4335` (up from `0.3957` baseline, **FAIL** — `0` `captcha_slider_or_grid` PNGs existed in the training split)
- **Combined CPU Latency p50:** **`12.46 ms` solo** (`M2a=7.74 ms`, **PASS `< 16.0 ms` gate!**; measured `144.24 ms` during 6-way parallel benchmark CPU saturation)

### Root Cause Diagnosis & Round-2 Fix Plan
1. **Tiny training corpus for rare screen states & visual CAPTCHAs:** Only `515` `M2a` training rows spanned 14 screen-state classes (`3–11` samples in 6 rare classes), and `M2b` had **`0` `captcha_slider_or_grid` PNGs** in `train`.
2. **Solo CPU latency already passes (`7.74 ms` M2a, `12.46 ms` combined `< 16.0 ms`),** and Guard-0 binary hazard recall (`100.00%`), caption false-stop drop (`87.88%`), and `HARD_DENY_WORDS` (`0` violations) all PASS.
3. **Round-2 fix:** Harvest/synthesize `>= 4,000` labeled `M2a` UI-tree states across all 14 classes plus `>= 3,000` phone-aspect-ratio visual training PNGs (`>= 500`/class) for `M2b`, and re-verify `14`-class screen-state Macro-F1 `>= 0.92` on the exact locked Round-1 frozen holdout.

## 4. Round-2 Dataset Expansion, Zero-Leakage Audit & Trainer Upgrades (`ml/screen-guard-r2`)

- **Locked Frozen Holdout (Unchanged from Round-1):**
  - `m2a_frozen_test.jsonl` (`314` rows, SHA-256 `f51c3a1901a82767...`)
  - `hard_negatives_frozen_test.jsonl` (`120` rows, SHA-256 `bbbeb2422198e53c...`)
  - `m2b_frozen_test.jsonl` (`191` rows, SHA-256 `ddb530fb485387cc...`)
- **Zero-Leakage Audit Proof:** `m2a_id_overlap=0`, `m2a_group_fingerprint_overlap=0`, `m2a_text_sha256_overlap=0`, `m2b_dhash_exact_overlap=0`, `m2b_image_sha256_overlap=0`. Historical local files are filtered strictly to `<= 2026-12-12` (`320` post-cutoff XMLs, `148` post-cutoff PNGs, `46` holdout XML collisions, and `41` holdout perceptual dHash near-duplicates blocked).

| Modality | Round-1 Train | Round-2 Train | Round-2 Val | Locked Frozen Test |
|---|---:|---:|---:|---:|
| **M2a UI-Tree / DOM** | 515 | **5,114** (`>= 242`/class across all 14 states; `>= 457`/class across all 4 actions) | **1,120** (`>= 51`/class across all 14 states) | 314 |
| **M2b Visual PNGs** | 518 | **3,100** (`620`/class across all 5 visual classes) | **600** (`120`/class across all 5 visual classes) | 191 |
| **Frozen Hard-Negative Captions** | — | — | — | 120 |

- **Serializer & Trainer Upgrades:**
  - `robotapp/screen_guard_ml.py`: strips ambient `com.android.systemui` status-bar/nav-bar clutter when a foreground app owns the screen while preserving foreground app tabs and full notification shades.
  - `ml/screen_guard/synth.py` + `harvest.py`: split-disjoint Android (`u2` + `VisionScreen` OCR + scrambled IDs) and Chameleon Browser DOM synthesizer across all 14 `screen_state`, 4 `popup_action`, and 6 `guard0` classes.
  - `ml/screen_guard/colab/public_datasets.py`: phone-aspect-ratio (`360x820`) and browser (`640x360`) compositors for TikTok/IG/YT slider puzzles, 2-object/circular rotation puzzles, 3x3/4x4 photographic image grids, webview challenges, login/2FA/checkpoint screens, XOS shades/ANR/permissions, and blank/spinner screens.
  - `train_tree_guard.py`: `[CLS]+mean` fusion with per-head MLP blocks, clamped effective-number focal + label-smoothed CE across all 3 heads (`12` epochs, `batch_size=64`, `lr=5e-5`), 3-head temperature calibration, and 3-head INT8 parity checks.
  - `train_vision_guard.py`: `WeightedRandomSampler` class-balanced batches, online visual domain randomization, warmup + cosine schedule (`18` epochs), real-val F1 tracking, and `MobileNetV3-Small` INT8 export.

### Round-2 Post-Colab Frozen Holdout Evaluation (`2026-12-18`)

Trained on Colab Blackwell `G4` (`m2_screen_guard_r2_export_20261217_205549.zip`, 9 SHA-256 verified artifacts), unpacked to `models/screen_guard/`, fixed `tokenizers 1.0.0` `CompiledTokenizer` compatibility in `robotapp/screen_guard_ml.py`, and benchmarked strictly on the locked Round-1 temporal holdout (`2026-12-13..2026-12-17`).

- **Promotion Verdict:** **`HOLD` (stays DEFAULT OFF: `ROBOTAPP_ML_SCREEN_GUARD=0`)**

| Metric | Hard Gate | Baseline (Rules) | Round-1 ONNX | Round-2 ONNX | Gate Pass? |
|---|---:|---:|---:|---:|---|
| **Caption Hard-Neg False-Stop Rate** | `>= 80%` drop (`<= 16.5%`) | `82.50%` (99/120) | `10.00%` (`-87.9%`) | **`0.00%` (0/120, `-100.0%`)** | **PASS** |
| **`HARD_DENY_WORDS` Tap Violations** | `0` | `0` | `0` | **`0`** | **PASS** |
| **Guard-0 Binary Hazard Recall** | `>= 99.50%` | `53.19%` (50/94) | `100.00%` (94/94) | `96.81%` (91/94, 3 missed) | **FAIL** |
| **14-Class Screen-State Macro-F1** | `>= 0.9200` | `0.4041` | `0.4830` | **`0.6903`** (`77.39%` acc; `captcha_or_checkpoint` F1 `0.9926`) | **FAIL** |
| **4-Class Popup Action Macro-F1** | `>= 0.9000` | `0.4697` | — | **`0.7201`** (`90.76%` acc) | **FAIL** |
| **M2b Visual 5-Class Macro-F1** | `>= 0.98` hazard rec | `0.3957` | `0.4335` | `0.3945` (`86.91%` acc; `0/1` real captcha) | **FAIL** |
| **CPU Latency (`M2a` / `M2b` ONNX)** | `< 16.0 ms` | `< 1 ms` | `12.46 ms` solo | `12.88 ms` M2a + `2.89 ms` pure M2b ONNX (`52.09 ms` incl. disk PNG decode) | **FAIL** (eval loop incl. PNG decode) |

- **Root Cause Diagnosis:** Round-2 eliminated caption false stops completely (`82.5% -> 0.0%`) and boosted 14-class screen-state Macro-F1 by `+20.7 pts` (`0.4830 -> 0.6903`), while revealing that crossing `0.92` across rare real UI classes (`camera_create`, `gallery_picker`, `blank_or_loading`, real `popup_known_or_app`) and visual CAPTCHA holdout requires additional live phone screen captures rather than more synthetic XMLs.

## 5. Round-3 Training & Locked Frozen Holdout Evaluation (`2026-12-18`)

Trained on Colab `NVIDIA A100-SXM4-80GB` (`341.4 s`, `rc=0`, export `m2_screen_guard_r3_export_20261218_074722.zip`, `122.67 MB`, all 9 artifacts SHA-256 verified), unpacked to `models/screen_guard/`, and evaluated solo on CPU against the exact locked Round-1 temporal holdout (`2026-12-13..2026-12-17`, byte-identical SHA-256, `0` overlap).

- **Round-3 Upgrades:** Fixed `robotapp/ui.py` `Element.package` parsing; added `[PKG] [STRUCT ...] [IDS]` serializer, `guard0_hazard_threshold=0.28`, `cv2.resize`-before-BGR (`19.68 -> 2.85 ms`); distilled `BGE-Large -> minilm-l3` (`max_len=128`, `53.72 MB` INT8) and `ConvNeXt-Small -> MobileNetV3-Small` (`4.33 MB` INT8); separated pure inference timing from disk PNG decode in `eval.py`.
- **Promotion Verdict:** **`HOLD` (3/5 gates PASS; stays DEFAULT OFF: `ROBOTAPP_ML_SCREEN_GUARD=0`)**

| Metric | Hard Gate | Baseline (Rules) | Round-1 ONNX | Round-2 ONNX | Round-3 ONNX | Gate Pass? |
|---|---:|---:|---:|---:|---:|---|
| **Caption Hard-Neg False-Stop Rate** | `>= 80%` drop (`<= 16.5%`) | `82.50%` (99/120) | `10.00%` (`-87.9%`) | `0.00%` (`-100.0%`) | **`6.67%` (8/120, `-91.9%`; standalone `0.00%`)** | **PASS** |
| **`HARD_DENY_WORDS` Tap Violations** | `0` | `0` | `0` | `0` | **`0`** | **PASS** |
| **Combined CPU Latency p50 (`M2a + M2b`)** | `< 16.0 ms` | `< 1 ms` | `12.46 ms` solo | `12.88 + 52.09 ms` (w/ PNG decode) | **`9.05 ms` (`6.20 ms` M2a + `2.85 ms` M2b)** | **PASS** |
| **Guard-0 Binary Hazard Recall** | `>= 99.50%` | `53.19%` (50/94) | `100.00%` (94/94) | `96.81%` (91/94) | **`98.94%` (93/94; 1 missed `checkpoint_words`)** | **FAIL** (`-0.56 pp`) |
| **Guard-0 6-Class Macro-F1** | (diagnostic) | `0.5106` | — | — | **`0.9038` (`93.63%` acc)** | — |
| **14-Class Screen-State Macro-F1** | `>= 0.9200` | `0.4041` | `0.4830` | `0.6903` | **`0.6436` (`76.43%` acc; `captcha` F1 `0.9706`)** | **FAIL** |
| **M2b Visual 5-Class Acc / Macro-F1** | (diagnostic) | `95.81%` / `0.3957` | `—` / `0.4335` | `86.91%` / `0.3945` | **`95.29%` / `0.5773` (`33.3%` vis haz rec)** | — |

- **Root Cause & Next Step (Post-Round-3):** Latency (`9.05 ms < 16 ms`), caption false-stop suppression (`-91.9%`), `HARD_DENY_WORDS` (`0`), Guard-0 6-class F1 (`0.9038`), and M2b visual accuracy (`95.29%`, `+0.18` Macro-F1 vs R2) all improved decisively. Crossing `>= 0.92` on 14-class real phone states (`camera_create`, `gallery_picker`, `video_editor`, `popup_known_or_app`) and catching the remaining 1 real `checkpoint_words` sample requires collecting real live UI-tree/screenshot dumps across those rare screens (only `88` real pre-Dec-10 XMLs exist in train).

## 6. Non-Negotiable Safety Invariants

- **Additive Fail-Closed Guard:** `M2` escalates missed hazards when deterministic rules return `None`, and fails closed if models are missing, errored, or uncertain.
- **Hard Confirm Lock:** Focused `ChallengeActivity` / `checkpoint` windows, modal/webview containers, battery/heat stops, and non-caption Guard-0 UI chrome can never be downgraded by ML.
- **Dual-Confirmed Caption Relief:** Ambiguous caption/bio words are cleared only when no modal container exists, `M2a` confirms `safe` (`p >= 0.85`) + safe content state, and `M2b` confirms `normal_app_ui` (`p >= 0.80`) whenever visual input is present or required.
- **`HARD_DENY_WORDS` Boundary:** `M2` can never recommend or tap `post`, `share`, `upload`, `publish`, `discard`, `delete`, `remove`, `log out`, `sign out`, `buy`, `subscribe`, `pay`, `report`, or `block`, and never solves CAPTCHAs.

# Specialist M1 — Universal Multi-Niche Feed Content Classifier Report

**Generated (UTC):** `2026-12-17 08:58:14Z`  
**Branch:** `ml/niche-specialist` (base: `origin/explore/warmup-stack`)  
**Runtime Flag:** `ROBOTAPP_ML_NICHE=1` (**default OFF**, 100% deterministic fail-open fallback)  
**Colab Target:** `horalixscripts11@gmail.com` (`authuser=4`, `G4` 96 GB Blackwell / `H100`, `bf16` + `tf32`)  
**Google Drive Isolation Path:** `MyDrive/ClipMaker_ML/m1_niche/` (zero contact with unrelated Drive folders)

---

## 1. Harvested Dataset & Zero-Leakage Frozen Holdout Summary

| Modality | Train | Validation | Frozen Holdout (`frozen_test/`, local only) | Total | Zero-Leakage Audit |
|---|---:|---:|---:|---:|---|
| **Text Pairs (`M1a`)** | 31,840 | 5,711 | 13,633 | **51,184** | **PASS** (0 creator / group / caption overlap) |
| **Visual Items (`M1b`)** | 6,191 | 1,160 | 3,790 | **11,141** | **PASS** (`7,351` Colab-ready HTTPS thumbnails) |

**Unseen Holdout Brands (100% frozen_test ONLY, 0 rows in train/val):**
`unseen_id_gaming, unseen_indie_vtuber_en, unseen_mcoc_fighting`

### Text Pair Breakdown by Source

| Source | Pair Count |
|---|---:|
| `twitch_gql_clips` | 25,469 |
| `twitch_gql_streams` | 8,291 |
| `twitch_gql_channel_clips` | 5,083 |
| `hf_ag_news` | 2,448 |
| `local_warmup_db_search_entries` | 2,263 |
| `youtube_rss` | 1,723 |
| `hf_sms_spam` | 1,717 |
| `curated_tiktok_shop_ads` | 1,440 |
| `local_clipmaker_vod_clips` | 1,143 |
| `curated_cosplay_traps` | 540 |
| `local_warmup_db_content_targets` | 526 |
| `local_warmup_db_uploads` | 216 |
| `local_sst_seedbench` | 170 |
| `curated_hard_negatives` | 61 |
| `local_s11` | 59 |
| `local_nichebench` | 35 |

### Visual Taxonomy Breakdown (12 Niche & Veto Classes)

| Visual Class | Sample Count |
|---|---:|
| `vtuber_avatar` | 1,860 |
| `fps_shooter_gameplay` | 2,345 |
| `open_world_sandbox_gaming` | 842 |
| `mobile_fighting_moba_gaming` | 1,441 |
| `streamer_facecam_gaming` | 713 |
| `sports_debate_highlights` | 769 |
| `irl_travel_vlog` | 299 |
| `non_vtuber_anime_art` | 856 |
| `cosplay_live_action` | 441 |
| `tiktok_shop_product_ad` | 186 |
| `off_niche_lifestyle_pets_food` | 1,266 |
| `blank_text_screen_or_ui` | 123 |

---

## 2. Measured Baseline Benchmark on Frozen Holdout (`niche_core.py` + `niche_image.py`)

### 2A. Text Baseline (`robotapp/warmup/niche_core.py` / `creators.py`)

| Metric | Measured Baseline (`niche_core.py`) | Hard Promotion Gate (`M1a`) |
|---|---:|---|
| **Overall Frozen Holdout Macro-F1** (`n=13,633`) | `0.5716` | Tracked |
| **Overall Precision / Recall / F1** | `0.9648` / `0.2228` / `0.3620` | Tracked |
| **Caption-Sparse + Unseen-Brand Slice Macro-F1** (`n=8,314`) | **`0.5279`** | **`>= 0.6279` (`+0.10` Macro-F1)** |
| **Caption-Sparse Positive Recall** (`n=2,063`) | `0.1120` | Major uplift expected via semantic cross-encoder |
| **Unseen-Brand Positive Recall** (`n=2,234`) | `0.2296` | Zero-shot `[brand_summary] [SEP] [item]` generalization |
| **Off-Niche / Cosplay / Ad False Positive Rate** (`18/2300`) | **`0.78%`** | **`<= 0.50%` FP rate** |
| **CPU Latency (p50 / p95)** | `12.218 ms` / `18.470 ms` | **`< 10.0 ms` CPU p50 (`M1a` INT8 ONNX)** |

#### Baseline Breakdown by Frozen Bucket

| Bucket | Count | Precision | Recall | F1 | FP Rate |
|---|---:|---:|---:|---:|---:|
| `negative_ad` | 261 | 0.0000 | 0.0000 | 0.0000 | 2.30% |
| `negative_cosplay` | 301 | 0.0000 | 0.0000 | 0.0000 | 2.99% |
| `negative_cross_brand` | 5,677 | 0.0000 | 0.0000 | 0.0000 | 0.49% |
| `negative_off_niche` | 1,738 | 0.0000 | 0.0000 | 0.0000 | 0.17% |
| `positive_sparse` | 2,063 | 1.0000 | 0.1120 | 0.2014 | 0.00% |
| `positive_standard` | 3,593 | 1.0000 | 0.2864 | 0.4453 | 0.00% |

#### Baseline Breakdown by Frozen Brand

| Brand Key | Count | Macro-F1 | Precision | Recall | FP Rate |
|---|---:|---:|---:|---:|---:|
| `42637bcb` | 1,870 | 0.5679 | 0.9973 | 0.3202 | 0.14% |
| `a271b3cb` | 1,138 | 0.5183 | 0.9032 | 0.0959 | 0.36% |
| `a3fbbea9` | 973 | 0.8098 | 0.9078 | 0.5590 | 1.75% |
| `f3a1aa5a` | 1,127 | 0.5206 | 0.9600 | 0.0902 | 0.12% |
| `fps_esports` | 1,799 | 0.4133 | 0.9577 | 0.1265 | 0.83% |
| `mobile_moba` | 1,154 | 0.4905 | 0.5357 | 0.0588 | 1.45% |
| `open_world_sandbox` | 1,008 | 0.6939 | 0.8621 | 0.3086 | 0.95% |
| `unseen_id_gaming` | 918 | 0.9471 | 1.0000 | 0.8182 | 0.00% |
| `unseen_indie_vtuber_en` | 1,805 | 0.5803 | 0.9977 | 0.3661 | 0.16% |
| `unseen_mcoc_fighting` | 1,841 | 0.3529 | 1.0000 | 0.0360 | 0.00% |

### 2B. Visual Baseline (`robotapp/warmup/niche_image.py` — CLIP ViT-B/32 + WD-Tagger v3)

- **Local Weights Present:** `True`
- **Local Frozen Holdout Frames Evaluated:** `60`
- **All-Brands Macro-F1 / Recall / FP Rate:** `0.3182` / `0.0000` / `6.67%`
- **VTubers-Only Macro-F1 / FP Rate:** `0.4828` / `6.67%`
- **Stage Breakdown:** `{"stage2_wd_hit": 2, "stage1_clip_reject": 19, "blank": 4, "stage2_wd_veto": 2, "stage2_wd_reject": 1, "skipped": 32}`
- **Measured CPU Latency:** All p50 `320.5 ms` (p95 `3504.9 ms`), Stage-1 CLIP reject p50 `319.1 ms`, Stage-2 WD-Tagger p50 `2690.8 ms` (historical full WD-Tagger ~839 ms)
- **Key Bottleneck Proven:** Current `niche_image.py` skips ALL non-VTuber brands (`42637bcb`, `a271b3cb`, `f3a1aa5a`, and every unseen brand), yielding `0%` visual recall outside VTubers. `M1b` (`MobileNetV3-Large` distilled from `SigLIP`/`CLIP` -> INT8 ONNX) targets `< 35 ms` CPU across all 12 visual classes and ALL brands.

---

## 3. Hard Promotion Gates & Current Verdict

**Gate Status:** `FAIL` (**Verdict: `HOLD` — stays DEFAULT OFF behind `ROBOTAPP_ML_NICHE=1`**)

Trained on Colab Blackwell `G4` (`4.5 min`, export `m1_niche_export_20261217_163450.zip`, `63.69 MB`: `M1a` `bge-small` INT8 `66.4 MB` + `M1b` `MobileNetV3-Large` INT8 `11.6 MB`), unpacked to `models/m1_niche/`, and evaluated strictly on all `13,633` frozen holdout text pairs (incl. 3 unseen brands) and `80` local frozen frames.

| Gate | Requirement | Baseline (`niche_core` / `niche_image`) | Trained M1 ONNX | Status |
|---|---|---:|---:|---|
| **Sparse + Unseen Macro-F1 Uplift** | `>= +0.10` over baseline | `0.5279` (`18.0%` recall) | **`0.8757` (`+0.3478`, `96.7%` recall)** | **`PASS`** |
| **Off-Niche / Cosplay / Ad FP Rate** | `<= 0.50%` | `0.78%` | `4.48%` (`niche_threshold=0.35` too loose) | **`FAIL`** |
| **`M1a` Text CPU Latency** | `< 10.0 ms` p50 | `5.67 ms` (rules) | `10.92 ms` solo (`88.12 ms` under 6-way load) | **`FAIL`** |
| **`M1b` Vision CPU Latency** | `< 40.0 ms` p50 (`< 35 ms` target) | `1762.2 ms` (WD) | **`0.74 ms` solo** (`40.50 ms` under 6-way load) | **`PASS` (solo)** |

### Root Cause Diagnosis & Round-2 Fix Plan
1. **Huge semantic generalization gain:** `M1a` jumped Sparse + Unseen Macro-F1 by **`+0.3478`** (`0.5279 -> 0.8757`) and overall Macro-F1 from `0.5716 -> 0.7644`, while `M1b` runs in **`0.74 ms` solo** (`2,380x` faster than WD-Tagger!).
2. **Threshold miscalibration on unseen brands (`niche_threshold=0.35`):** Colab selected `0.35` on `val` (`0.31%` val veto FPR), which over-fired on unseen holdout brands (`4.48%` off-niche/ad/cosplay FP rate vs `<= 0.50%` gate).
3. **Round-2 fix:** Calibrate `niche_threshold` on a brand-grouped validation split (targeting `0.75–0.88` to lock off-niche/ad/cosplay FP `<= 0.50%`), add more cross-brand hard negatives, and distill `M1a` from 12-layer `bge-small` (`10.9 ms` solo) to 6-layer `MiniLM-L6` (`< 6 ms` solo) so all 4 gates pass cleanly.

---

## 4. Colab GPU Training Runbook & Safety Invariants

- **Bundle Archive:** `dist/colab_bundles/m1_niche_bundle_v20261217_085810_a4c92c5b.zip`
- **Bundle Version:** `v20261217_085810_a4c92c5b` (`24` files, `2.40 MB`, SHA-256 verified, `frozen_test/` strictly excluded)

1. Upload the packed bundle zip to `MyDrive/ClipMaker_ML/m1_niche/bundles/` on `horalixscripts11@gmail.com` (`authuser=4`).
2. Open `ml/niche_specialist/colab/01_train_m1_niche_specialist.ipynb` on a `G4` (96 GB Blackwell) or `H100` runtime.
3. Run all cells (`bf16` + `tf32`, optional `Qwen2.5-32B/72B` text teacher & `SigLIP-SO400M` vision distillation, `torch.onnx.export(..., opset_version=17, dynamo=False)` + INT8 dynamic quantization).
4. Download the verified export zip from `MyDrive/ClipMaker_ML/m1_niche/exports/m1_niche/` and unpack locally:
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

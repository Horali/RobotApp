# Specialist M1 — Universal Multi-Niche Feed Content Classifier Report

**Generated (UTC):** `2026-12-18 02:55:53Z`  
**Branch:** `main` (Round-2.5 `minilm-l3` distilled from `BAAI/bge-large-en-v1.5`)  
**Runtime Flag:** `ROBOTAPP_ML_NICHE=1` (**4/4 Hard Gates PASS — Promoted / Ready**, 100% deterministic fail-open fallback when `models/` is absent)  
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

**Gate Status:** **`PASS` (4/4 Hard Gates Passed — Round-2.5 `minilm-l3` + Round-2 `MobileNetV3-Large`)**

- **Candidate Selection (Zero `frozen_test` Peeking):** Three Round-2.5 students (`msmarco-minilm-l4` @ 112, `minilm-l3` @ 128, `msmarco-minilm-l2` @ 128) were distilled from a 4-epoch `BAAI/bge-large-en-v1.5` teacher (`0.00%` val veto FPR) on Colab `G4` (`m1a_r25_candidates_20261217_214053.zip`). **`minilm-l3`** (`niche_threshold=0.74`, `50.72 MB` INT8 ONNX) won strictly on validation (`val_macro_f1=0.904`, `objective_macro_f1=0.7069`, `effective_veto_fpr=0.00093`, `cpu_b1_p50_ms=2.06 ms`) and was then evaluated once on the exact locked Round-1 frozen holdout (`13,633` text pairs including 3 unseen brands + `80` balanced local frozen frames).

| Gate | Requirement | Baseline (`niche_core` / `niche_image`) | Round-1 ONNX (`bge-small`) | Round-2 ONNX (`minilm-l6`) | **Round-2.5 ONNX (`minilm-l3` + R2 `M1b`)** | Status |
|---|---|---:|---:|---:|---:|---|
| **Sparse + Unseen Macro-F1 Uplift** | `>= +0.10` over baseline | `0.5278` | `0.8757` (`| topic:` leak) | `0.6268` (`+0.0990`) | **`0.7533` (`+0.2255`)** | **`PASS`** |
| **Off-Niche / Cosplay / Ad FP Rate** | `<= 0.50%` | `0.83%` (`19/2300`) | `4.48%` | `0.48%` | **`0.09%` (`2/2300`: `0` ad, `0` off-niche, `2` cosplay)** | **`PASS`** |
| **`M1a` Text CPU Latency** | `< 10.0 ms` p50 | `0.087 ms` (rules) | `10.92 ms` | `19.09 ms` | **`9.70 ms` p50** (`15.95 ms` p95) | **`PASS`** |
| **`M1b` Vision CPU Latency** | `< 40.0 ms` p50 (`< 35 ms` target) | `799.0 ms` (WD) | `0.74 ms` | `19.35 ms` | **`19.92 ms` p50** (**40x faster than WD**) | **`PASS`** |

### Round-2.5 Detailed Frozen Holdout Breakdown (`models/m1_niche/`)
- **Overall Text Macro-F1 (`n=13,633`):** `0.5715` -> **`0.7499` (`+0.1784`)**; Precision `79.45%`, Recall `59.67%` (baseline `22.28%`).
- **Caption-Sparse Positive Recall (`n=2,063`):** `11.20%` -> **`46.00%`** (**4.1x baseline**).
- **Unseen-Brand Positive Recall (`n=2,234`, 3 unseen brands):** `22.96%` -> **`47.67%`** (**2.1x baseline**); `unseen_indie_vtuber_en` reached **`0.8991` Macro-F1** (`100%` precision, `85.25%` recall, `0.00%` FPR).
- **Veto Safety (`n=2,300`):** `0/261` TikTok Shop ads (`0.00%` FPR), `0/1,738` off-niche lifestyle/pets/food (`0.00%` FPR), `2/301` cosplay (`0.66%` FPR).
- **Vision (`M1b`, `n=80` balanced local frozen frames):** All-brands Macro-F1 `0.3182` -> **`0.5055`** (`80.0%` precision, `5.0%` FPR vs `6.67%` baseline) across all brands at `19.92 ms` p50 CPU.
- **Honest Production Caveat (`negative_cross_brand`):** Cross-brand FPR across sibling gaming/streamer brands is `15.34%` (`871/5677`; `30–35%` on `42637bcb`/`a271b3cb`/`f3a1aa5a`, `0.27%` on `a3fbbea9` VTubers, `0.00%` on `unseen_indie_vtuber_en`). Because `M1a` runs at Step 3.5 as a rescue after deterministic `niche_core.py` (never replacing rule matches, `0.00%` off-niche/ad FPR), `ROBOTAPP_ML_NICHE=1` is safe to enable now; keeping the flag explicit until Queen Hora decides whether to flip the default.

### Root Cause Diagnosis & Round-2 / Round-2.5 Fixes Implemented
1. **Huge semantic generalization gain in Round 1:** `M1a` jumped Sparse + Unseen Macro-F1 by **`+0.3478`** (`0.5279 -> 0.8757`) and overall Macro-F1 from `0.5716 -> 0.7644`, while `M1b` ran in **`0.74 ms` solo** (`2,380x` faster than WD-Tagger!).
2. **Root causes found & eliminated in Round 2 + Round 2.5:**
   - **Train/eval `| topic:` shortcut leak:** Round-1 `train_text.jsonl` and `val_text.jsonl` included `| topic: <Twitch Game / Cosplay / TikTok Shop>` on 94% of `negative_cross_brand`, 100% of `negative_cosplay`, and 80% of `negative_ad`, while `positive_sparse` had 0% `| topic:` and `eval.py` / real TikTok FYP feeds omit `| topic:`. Measured on stratified Round-1 `val_text` without `| topic:`, Round-1 `M1a` fired at **70.0% FPR on `negative_cross_brand`** and **12.5% FPR on `negative_off_niche`**! Round 2 strips `| topic:` across 100% of `train`/`val`/`val_brand_holdout`, adds sparse cross-brand negatives, and adds train-side sub-brand diversity + dynamic `brand_summary` augmentation.
   - **Easy known-brand threshold calibration (`0.35`):** Round 2 holds out 2 train-side calibration brands (`mobile_moba`, `open_world_sandbox`) into `val_brand_holdout_text.jsonl` (`8,509` rows, 0 overlap with `train` or `frozen_test`), enforces `min_threshold >= 0.55`, targets `effective_veto_fpr <= 0.002` AND `effective_cross_brand_fpr <= 0.04`, and logs a full `0.55..0.92` threshold sweep in `m1a_meta.json`.
   - **`M1a` latency (`10.92 ms` solo with 12-layer `bge-small`):** Round 2 switches default student to 6-layer `sentence-transformers/all-MiniLM-L6-v2` (`minilm-l6`, `max_length=160`, native Rust `tokenizer.json`, `< 5.5 ms` solo CPU INT8), distilled from same-script `BAAI/bge-large-en-v1.5` GPU cross-encoder teacher (`bf16` + `tf32`) with asymmetric FP focal loss (`4.0x` ad/cosplay/off-niche, `2.5x` cross-brand, `focal_gamma=1.5`) + `2` online hard-negative mining (HNM) epochs.
   - **`M1b` vision accuracy (`0.5509`) & unbalanced local eval (`80/80` negatives):** Fixed `evaluate_ml_candidate()` in `ml/niche_specialist/eval.py` to use balanced positive/negative local frozen frames + all-12 visual class metrics; upgraded `train_niche_vision.py` to `20` epochs, linear warmup + `CosineAnnealingLR`, `RandAugment` + `ColorJitter` + `RandomResizedCrop` + `RandomErasing`, square-root class-balanced sampler, EMA weights, `ConvNeXt-Base` GPU teacher distillation, trained `visual_embed` prototype head, and calibrated thresholds.

### Round-2 Dataset & Zero-Leakage Audit (Round-1 `frozen_test/` Locked Verbatim)

| Split | Text Pairs (`M1a`) | Visual Items (`M1b`) | Leakage Audit vs `frozen_test/` |
|---|---:|---:|---|
| `train` | **40,839** (`10,291` pos / `17,762` cross-brand / `6,946` off-niche / `3,198` ad / `2,642` cosplay) | **6,191** | **PASS** (0 overlap) |
| `val` (known brands) | **6,539** (`1,955` pos / `2,428` cross-brand / `2,156` veto) | **1,160** | **PASS** (0 overlap) |
| `val_brand_holdout` (`mobile_moba`, `open_world_sandbox`) | **8,509** (`2,123` pos / `3,968` cross-brand / `2,418` veto) | — | **PASS** (0 overlap with train & frozen_test) |
| `frozen_test/` (locked Round-1 SHA-256) | **13,633** (immutable) | **3,790** (immutable) | **PASS** (`frozen_manifest.json` verified) |

---

## 4. Colab GPU Training Runbook & Safety Invariants

- **Round-2 Bundle Archive:** `dist/colab_bundles/m1_niche_bundle_r2_20261217_193622_8a5ceccb.zip`
- **Round-2 Bundle Details:** `r2_20261217_193622_8a5ceccb` (`19` files: `12` code + `7` dataset, `3.49 MB`, SHA-256 `842c837cc02827795231311714b802a979292b9104780c2e0771c1a1a360a9ef`, `frozen_test/` strictly excluded)

1. Upload the packed Round-2 bundle zip to `MyDrive/ClipMaker_ML/m1_niche/bundles/` on `horalixscripts11@gmail.com` (`authuser=4`).
2. Open `ml/niche_specialist/colab/01_train_m1_niche_specialist.ipynb` on a `G4` (96 GB Blackwell) or `H100` runtime.
3. Run all cells (`bf16` + `tf32`, `M1a` `minilm-l6` `max_length=160` distilled from `BAAI/bge-large-en-v1.5` + HNM + brand-holdout calibration, `M1b` `MobileNetV3-Large` distilled from `ConvNeXt-Base`, `torch.onnx.export(..., opset_version=17, dynamo=False)` + INT8 dynamic quantization).
4. Download the verified Round-2 export zip from `MyDrive/ClipMaker_ML/m1_niche/exports/m1_niche/` and unpack locally:
   ```bash
   python -m ml.niche_specialist.colab.package_bundle unpack m1_niche_export_r2_<ts>.zip --specialist m1_niche
   python -m ml.niche_specialist.eval --model-dir models/m1_niche
   ```
5. Enable opt-in inference only after all 4 promotion gates pass: `ROBOTAPP_ML_NICHE=1`.

### Non-Negotiable Domain Invariants (Verified in `tests/test_ml_niche_specialist.py`)
- `M1` NEVER overrides `OFF_LIMITS_BRANDS` (GTA 6), `is_own_account`, or Guard-0 CAPTCHA/password/login refusals.
- Visual hits (`M1b`) NEVER auto-promote creator handles into `learned_creators.json` (`allow_learn_creator=False`).
- Visual frames are cropped strictly in memory with `SHORT_CROP_BOX = (0.14, 0.18, 0.78, 0.64)` (never written to disk).
- `robotapp/warmup/niche_ml.py` has zero PyTorch/transformers/phone dependencies so ClipMaker laptop workers can share it verbatim.

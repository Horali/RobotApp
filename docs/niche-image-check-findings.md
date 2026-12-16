# Niche Image Check Findings (Option 2, Free Local CPU)

## 1. Summary and Verdict

**Verdict: Worth wiring behind an off switch (`ROBOTAPP_NICHE_IMAGE_CHECK=1`, default OFF).**

A free two-stage local ONNX CPU cascade catches real VTuber clips that have zero useful text. It runs on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid APIs, zero PyTorch, and zero new pip packages.

- **Selected design:** Stage 1 `CLIP ViT-B/32 INT8` pre-gate (`62.0 ms` median at 6 CPU threads) followed by Stage 2 `SmilingWolf/wd-vit-tagger-v3` (`838.9 ms` median at default threads) with five domain safety vetoes.
- **Speed on a typical 90% off-niche feed:** Stage 1 rejects `84.8%` of full-res off-niche clips (`39/46`) and `86.4%` of 160px off-niche clips (`38/44`) in `62 ms` without calling Stage 2. Weighted average cost on an idle CPU is `~185 ms/frame` (`7.6x` faster than local RapidOCR at `~1,400 ms/frame`).
- **False hits:** `0/46` on full-resolution `1080x2460` off-niche crops (including Naruto/Baelz cosplay, full-res Chiikawa store, Pixar 3D cartoon, Fortnite, BeamNG, pink-haired live-action woman, and pure icon-free Genshin Impact anime). Highest Stage-2 negative score on full-res crops is `0.0058` (`86x` below the `0.50` match threshold).
- **Misses before and after:**
  - Real Phase 2 saved-frame text miss (`fx_b6_ig_stream_2/holosolus`, Shirakami Fubuki Live2D): **caught** (`clip=+0.065`, `virtual_youtuber=0.971`, `shirakami_fubuki=0.968`).
  - Unknown-creator / sparse-caption stress test (`65` unique VTuber clips whose visible captions have zero VTuber keywords): text alone catches `49/114` (`43.0%`). Adding the local image check rescues **`34/65` (`52.3%`)** in 1 frame (`83/114`, `72.8%`) and **`43/65` (`66.2%`)** across up to 3 frames (`92/114`, `80.7%`) with `0` false hits.

---

## 2. Labelled Dataset and Text Miss Audit (Before Image Check)

We inventoried all saved frames across the capture roots and hand-labelled every unique clip by inspecting contact sheets:

| Source Root | Saved Images | Used in Labelled Set | Notes |
| :--- | ---: | ---: | :--- |
| `RobotApp-nsf2/data/nichebench/*/playback_crops/` | 155 | 155 | `160x160` central video crops (`SHORT_CROP_BOX`) |
| `RobotApp-nsf2-fix/data/nichebench/*/playback_crops/` | 188 | 188 | Includes real Phase 2 text miss `fx_b6_ig_stream_2/holosolus` |
| `RobotApp-nsf2-yt/data/nichebench/*/playback_crops/` | 59 | 59 | Includes `yt_fx_5` through `yt_fx_8` |
| `RobotApp/data/s11-2026-12-14/` | 3 | 0 (UI only) | `ig1` search list, `yt1` search result thumbnail (IRyS), `yt2` keyboard |
| `RobotApp/data/shots/` and `incidents/` | 951 | 42 | Hand-verified real TikTok/IG/YT off-niche video screens + 1 Genshin anime wallpaper |

Deduplicating repeat captures of the same video gave **157 unique hand-labelled items** (plus 1 icon-free cropped Genshin Impact face stress image = 46 total negative test frames when counting all 3 frames of `taotan cos`):

- **114 unique real VTuber clips:** `91` visually clear (Live2D/3D avatar, chibi, concert, or Hololive overlay visible in the middle crop) and `23` non-avatar middle frames (gameplay, music stem quiz, concert crowd, shop shelves, live-action meme, or black frame).
- **42 unique real off-niche video frames:** `21` live-action people (selfies, dance, music, vlogs, IRL streamers), `6` objects/places, `4` sports, `3` animals, `2` cosplay (`taotan cos` Naruto/Baelz cosplayer in `playback_crops`, plague doctor on TikTok), `2` games (Fortnite, BeamNG), `2` cute mascots (Chiikawa pop-up store on TikTok, dancing plush), `1` 3D Pixar cartoon Reel, `1` pink-haired live-action woman.
- **Non-VTuber anime stress traps:** `stress_058` (Genshin Impact Android home wallpaper) and `stress_genshin_pure` (icon-free crop of Hu Tao and Qiqi from Genshin Impact).

### Text Miss Count Before Image Check

- **Full 6-root saved text replay (`642` unique player screens):** Legacy text hit `75/642` (`11.7%`). Phase 2 text hit `256/642` (`39.9%`, `0` false hits). Two known real VTuber items still missed Phase 2 text: `fx_a4_ig_2/cakalanq` (no saved frame) and `fx_b6_ig_stream_2/holosolus` (`playback_crops/watch-009-*.png` saved; handle `holosolus`, display `✨Solus✨`, caption `"we just gotta lock in…"`). Another `20` sparse or truncated organic feed screens lacked saved frames.
- **On the 114 unique VTuber clips with saved frames:**
  - Legacy text: `45/114` (`39.5%`, `69` missed).
  - Phase 2 text with known creator allowlist: `113/114` (`99.1%`, `1` missed: `holosolus`).
  - Phase 2 caption-only (simulating unknown fan clippers and indie VTubers whose handles are not on our allowlist): **`49/114` (`43.0%`, `65` missed; `55/65` visually clear)**.

---

## 3. Local CPU Model Benchmark (Intel Core Ultra 7 155H)

We tested all options using `onnxruntime 1.32.0` (`CPUExecutionProvider`), `pillow`, `numpy`, and `opencv-python` with zero new packages. Embedding k-NN methods used strict Leave-One-Creator-Out (LOCO) validation so same-creator frames never leaked into the reference bank.

| Option / Model | Disk Size | Median CPU Speed | 0-FP Recall (Video Negs, n=42) | 0-FP Recall (+Pure Genshin Anime) | Catches `holosolus`? | Verdict |
| :--- | ---: | ---: | ---: | ---: | :---: | :--- |
| `dHash64` (perceptual hash) | 0 MB | 0.09 ms | 5/114 (4.4% LOCO) | 5/114 (4.4%) | No | Reject: video motion breaks hashes (median same-video dist `27/64`) |
| `pHash64` (DCT hash) | 0 MB | 0.30 ms | 3/114 (2.6% LOCO) | 3/114 (2.6%) | No | Reject: useful only for static profile avatars, not video frames |
| `HSVHist` (color hist) | 0 MB | 0.22 ms | 7/114 (6.1% LOCO) | 7/114 (6.1%) | No | Reject: no semantic separation |
| `DINOv2-small INT8` k-NN (LOCO) | 24.4 MB | 190.1 ms | 88/114 (77.2%) | 26/114 (22.8%) | Yes | Reject: confuses Genshin anime (`0.709`) with VTubers |
| `SigLIP-B16-224 INT8` Zero-Shot | 94.1 MB | 209.3 ms | 72/114 (63.2%) | 72/114 (63.2%) | Yes | Moderate: slower than CLIP and weak margin on pure anime |
| `SigLIP-B16-224 INT8` k-NN (LOCO) | 94.1 MB | 209.3 ms | 87/114 (76.3%) | 84/114 (73.7%) | Yes | Risky: small margin (`0.024`) over `stress_058` / cosplay |
| `SigLIP2-B16-224 INT8` k-NN (LOCO) | 94.6 MB | 262.4 ms | 48/114 (42.1%) | 44/114 (38.6%) | Yes | Reject: INT8 cosine anisotropy collapses separation |
| `CLIP ViT-B/32 INT8` Zero-Shot | 88.6 MB | **62.0 ms** | 84/114 (73.7%) | 84/114 (73.7%) | Yes | **Best Stage-1 fast pre-gate** (skips `80-88%` of off-niche in `62 ms`) |
| `WD-ConvNeXt-v3-q8` (community) | 111.1 MB | 592.7 ms | **Failed (1 FP)** | **Failed (1 FP)** | Yes | Reject: missed `taotan cos` cosplay (`cosplay=0.165`, `vt=0.956`) |
| `WD-ViT-Tagger-v3` (official FP32) + 5 vetoes | 378.5 MB | 838.9 ms | 65/114 (57.0%) | 65/114 (57.0%) | Yes | **Best Stage-2 domain verifier** (`0.0004` on pure Genshin, vetoes cosplay + Chiikawa) |
| **2-Stage Cascade (`CLIP` -> `WD-ViT-v3`)** | **467.4 MB** | **~185 ms avg** | **63/114 (1f), 84/114 (3f)** | **63/114 (1f), 84/114 (3f)** | **Yes** | **Selected winner** (`0/46` full-res FP, `86x` safety margin) |

### Hybrid CPU Thread Tuning (Intel Core Ultra 7 155H)

The Ultra 7 155H mixes 6 P-cores with 8 E-cores. Pinning `CLIP-B32-int8` to 6 threads avoids E-core barrier stalls (`2.4x` faster than 12 threads), while FP32 `WD-ViT-v3` runs fastest with ONNX default threading (`threads=0`):

| Model | `threads=4` | `threads=6` | `threads=8` | `threads=12` | `threads=0` (auto) | Chosen Setting |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `CLIP-B32-int8` (89 MB) | 95.9 ms | **62.0 ms** | 88.4 ms | 149.6 ms | 116.4 ms | `6` threads |
| `DINOv2-small-int8` (24 MB) | **190.1 ms** | 216.2 ms | 199.5 ms | 274.3 ms | 297.9 ms | — |
| `SigLIP-B16-int8` (94 MB) | 244.7 ms | 217.4 ms | **209.3 ms** | 380.1 ms | 401.3 ms | — |
| `WD-ViT-v3-fp32` (378 MB) | 1715.0 ms | 1522.4 ms | 1084.7 ms | 1599.6 ms | **838.9 ms** | `0` (auto) |
| `WD-ConvNeXt-v3-q8` (111 MB) | 1379.1 ms | 1122.8 ms | 823.6 ms | 832.1 ms | **592.7 ms** | Rejected (1 FP) |

---

## 4. Safety Vetoes and Full-Resolution Verification

Running full-resolution `1080x2460` crops exposed a critical failure mode that `160x160` crops hid: full-res `scr_088` (Chiikawa pink pop-up store on TikTok) scored `virtual_youtuber=0.481` because of cute pastel characters on a table, even though `no_humans=0.556` and `1girl=0.087`. We added five domain vetoes in `robotapp/warmup/niche_image.py`:

1. **Cosplay veto (`cosplay >= 0.40`):** Blocks real human cosplayers even in VTuber wigs (`taotan cos`: `cosplay=0.680`).
2. **Photo realism veto (`realistic >= 0.35` or `photorealistic >= 0.35`):** Blocks live-action photos and selfies (`ext_012`: `realistic=0.93`, `scr_084`: `realistic=0.58`).
3. **No-humans veto (`no_humans >= 0.45`):** Blocks plush displays, food, and mascot stores (full-res `Chiikawa` `scr_088`: `no_humans=0.556`).
4. **Non-VTuber character veto (`max_non_vtuber_char >= 0.45` and `> max_vtuber_char`):** Blocks Genshin Impact (`hu_tao=0.994`, `qiqi=0.765`), Blue Archive, Fate, Touhou, Precure (`hoshina_hikaru=0.92`), Naruto, and non-VTuber anime. After a full `2,751`-tag audit of `selected_tags.csv`, **`154` humanoid VTuber character tags** use exact Danbooru base matching (zero substring leaks like Idolmaster's `takamori_aiko`, rescuing previously missed VTubers such as `uruha_rushia`, `yozora_mel`, `tsukumo_sana`, `lize_helesta`, `ange_katrina`, `enna_alouette`, `kaguya_luna`, `natori_sana`, `kaf_(kamitsubaki_studio)`, and `siro_(dennou_shoujo_youtuber_siro)`), while `11` non-humanoid VTuber mascots (`bubba`, `bloop`, `mr._squeaks`, `takodachi`, `subaru_duck`, etc.) are kept neutral so they neither bypass the humanoid avatar gate nor falsely veto real VTuber clips.
5. **Avatar subject gate:** Requires a humanoid avatar (`1girl`/`1boy`/`2girls`/`multiple_girls` `>= 0.25`) or a strong known VTuber character (`>= 0.55`), plus final match score `>= 0.50`.

With these five vetoes plus Stage-1 `CLIP >= 0.020` verified directly on production `LocalImageNicheClassifier`:
- **Full-resolution negative check (`46` frames = `42` full-res `1080x2460` crops + `3` frames of `taotan cos` + `stress_genshin_pure`):** **`0/46` false hits** (`39/46 = 84.8%` rejected at Stage 1). Highest Stage-2 score is `0.0058` (`scr_030`), `86x` below `0.50`. Full-res `scr_088` (Chiikawa) is vetoed at Stage 2 (`no_humans=0.58`).
- **160px negative check (`44` frames):** **`0/44` false hits** (`38/44 = 86.4%` rejected at Stage 1). Highest Stage-2 score is `0.0082`, `61x` below `0.50`.

---

## 5. Hand-Checked 20-Item Audit (0 False Hits)

We hand-checked 10 rescued text-miss / unknown-creator VTuber clips across Instagram, TikTok, and YouTube plus the 10 hardest off-niche traps (and `stress_genshin_pure`):

| # | Sample ID | App / Category | Creator / Description | CLIP Margin | Stage-2 Verdict | Human Label | Result |
| ---: | :--- | :--- | :--- | ---: | :--- | :--- | :--- |
| 1 | `crop_096` | IG / real Phase 2 miss | `holosolus` (`we just gotta lock in…`) | `+0.065` | `image:virtual_youtuber:0.97` | **NICHE** (Fubuki) | **Rescued** |
| 2 | `crop_015` | YT / cap-only miss | `hololive` (`超速頭<方法I HowtoGetSma`) | `+0.061` | `image:koseki_bijou:0.99` | **NICHE** (Bijou) | **Rescued** |
| 3 | `crop_008` | TT / cap-only miss | `hololive production` (`#きゅるるん大作戦`) | `+0.063` | `image:virtual_youtuber:0.97` | **NICHE** (4-mem 3D) | **Rescued** |
| 4 | `crop_032` | IG / cap-only miss | `robocosan_hololive` (`弊社タレントなんですが…`) | `+0.049` | `image:virtual_youtuber:0.61` | **NICHE** (Roboco) | **Rescued** |
| 5 | `crop_124` | YT / orphan Litho | `@NekoExe-ch` (`Irys went to Kroni's…`) | `+0.034` | `image:virtual_youtuber:0.98` | **NICHE** (IRyS) | **Rescued** |
| 6 | `crop_025` | TT / cap-only miss | `hololiveclips26` (`nerissa triggers cali…`) | `+0.051` | `image:nerissa_ravencroft:0.99` | **NICHE** (Nerissa) | **Rescued** |
| 7 | `crop_055` | IG / cap-only miss | `hololiveproduction_en` (`I think I'm a bit tipsy…`) | `+0.039` | `image:virtual_youtuber:0.75` | **NICHE** (Noel) | **Rescued** |
| 8 | `crop_012` | TT / cap-only miss | `hololive production` (`From 3D Live`) | `+0.055` | `image:virtual_youtuber:0.98` | **NICHE** (3D Live) | **Rescued** |
| 9 | `crop_033` | IG / cap-only miss | `robocosan_hololive` (`ルイの Soar踊ってみた`) | `+0.072` | `image:roboco-san:1.00` | **NICHE** (Roboco) | **Rescued** |
| 10 | `crop_034` | IG / cap-only miss | `robocosan_hololive` (`質問に答えながら…`) | `+0.078` | `image:roboco-san:1.00` | **NICHE** (Roboco) | **Rescued** |
| 11 | `crop_049` | TT / cosplay trap | `taotan cos` (Naruto / Baelz cosplayer) | `+0.009` | Rejected Stage 1 (also `cos=0.68` veto) | Off-niche | Correct reject |
| 12 | `scr_088` | TT / mascot trap | Chiikawa pink pop-up store (full-res) | `+0.026` | Vetoed Stage 2 (`no_humans=0.56`) | Off-niche | Correct reject |
| 13 | `stress_058` | Android / anime trap | Genshin Impact home wallpaper | `-0.001` | Rejected Stage 1 (also Genshin veto) | Off-niche | Correct reject |
| 14 | `scr_031` | IG / cartoon trap | 3D Pixar animated cartoon meme | `-0.007` | Rejected Stage 1 | Off-niche | Correct reject |
| 15 | `scr_111` | YT / 3D game trap | Fortnite First Person gameplay | `+0.018` | Rejected Stage 1 (`wd=0.012`) | Off-niche | Correct reject |
| 16 | `scr_033` | IG / game trap | BeamNG car crash game Reel | `-0.026` | Rejected Stage 1 | Off-niche | Correct reject |
| 17 | `scr_016` | TT / cosplay trap | Plague doctor costume | `+0.011` | Rejected Stage 1 (`wd=0.004`) | Off-niche | Correct reject |
| 18 | `ext_000` | IG / plush trap | Green plush toy dancing on floor | `-0.006` | Rejected Stage 1 | Off-niche | Correct reject |
| 19 | `ext_009` | IG / alt hair trap | Pink/purple-haired woman talking | `-0.012` | Rejected Stage 1 | Off-niche | Correct reject |
| 20 | `scr_080` | IG / live-action | Acoustic guitar music feed | `+0.018` | Rejected Stage 1 (`wd=0.062`) | Off-niche | Correct reject |
| + | `stress_genshin_pure` | Pure anime crop | Icon-free Genshin Hu Tao + Qiqi | `-0.004` | Rejected Stage 1 (Stage 2 `vt=0.0004`, Genshin veto) | Off-niche | Correct reject |

---

## 6. Wiring, Off Switch, and Usage

All image-check code lives in `robotapp/warmup/niche_image.py`, with precomputed 28 KB CLIP text prompt vectors in `robotapp/data/niche_image_clip_prompts.npz` (so runtime never loads the CLIP text encoder or tokenizer). Existing files (`feed_enrich.py`, `base.py`, `instagram.py`, `tiktok.py`, `youtube.py`, `search_stream.py`, `first_post.py`, `nichebench.py`, `cli.py`) hold only tiny pass-through hooks; `creators.py` and `niche_extract.py` are untouched.

- **Off by default:** Set `ROBOTAPP_NICHE_IMAGE_CHECK=1` to enable. Without it, zero models load and zero frames are captured.
- **One-time free model download (467 MB, cached in `~/.cache/robotapp/niche_image`):**
  ```powershell
  .\.venv\Scripts\python.exe -m robotapp.warmup.niche_image --download
  ```
  If enabled before weights are downloaded, the classifier logs one warning and fails closed (never downloads during a live run and never crashes warmup).
- **Hard safety boundaries preserved:** Runs only for `vtubers` (`a3fbbea9`), only after text + settle + caption expand + OCR all miss, never on ads/search/replay screens, never writes full screenshots to disk, propagates all `_FATAL_STOP` exceptions, and never auto-promotes image-only matches into `learned_creators.json`.
- **Integration review hardening (`C-N6`, `H-N3`, Medium #1–#4):**
  - **Guarded live capture (`C-N6`):** `capture_screen_frame_rgb()` enforces `WindowGuard.check()` / `screen.verify()` (fail-closed if missing), removes the raw `capture_frame_adb()` fallback, clamps `phone.screencap_bytes(timeout=...)` to `<= 8s` and remaining deadline budget, blocks `ChallengeActivity`/`checkpoint`/CAPTCHA/login/SystemUI/wrong foreground app/wrong Android user before capture, and refreshes `feed_enrich.py` elements after Step 2 caption expand/collapse so Step 4 never trusts stale `pre_expand_els`.
  - **Cross-platform parity & thread safety (`H-N3`):** Post-watch checks across Instagram, TikTok (including `fyp_niche_min_60pct`), YouTube, and `organic_feed` preserve `image_reason` when `same_creator` holds; `search_stream._watch_item()` enforces deadline floor (`>= 10s`), ad/own-account/player guards, and populates `driver.item["image_reason"]` so `WatchEvidence` credits `search_stream` image matches without altering text-backed `seed_watch` audits; ONNX stage loading uses atomic `_Stage1State`/`_Stage2State` publication plus `close()`/`unload_image_classifier()`.
  - **Efficiency, captionless rescue & integrity (Medium #1–#4):** Reuses fresh (`<= 3s`) `U2Screen` OCR / `VisionScreen` frames to eliminate double ADB captures; preserves captionless image-rescued clips in `first_post.py` and `nichebench.py`; checks `onnxruntime` availability and corrupt-load state before touching ADB; pins immutable HuggingFace commit hashes and SHA-256 verification in `download_models()` with `.part` cleanup on failure.
- **Cycle 10 review hardening (`H-C10-3`..`H-C10-6`, `H-N3` #2, `M-C10-3`..`M-C10-5`, LOW):**
  - **Bounded guard & `VisionScreen` capture (`H-C10-3`):** Batches `am get-current-user` + `dumpsys window` + `dumpsys activity` into a single bounded `AdbPhone.shell(..., timeout<=5s)` call, re-checks remaining deadline budget before screencap, and routes `VisionScreen` through bounded `cap_timeout` (`<= 8s`, never 45–90s `capture_frame_adb`).
  - **Drift & pre-enrich guards (`H-C10-4`, `H-C10-6`):** Tracks `screen_drifted` across Steps 1–3 of `feed_enrich.py` (skipping Step 4 on OCR/expand drift or creator change without wiping caller `app_els`); checks ads, TikTok LIVE rooms/previews, and `is_own_account` *before* `enrich_feed_niche()` and before appending TikTok `seen_fyp_texts` / `seen_fyp_img_hits` (with stripped non-empty entries so `fyp_img_iter` never desyncs).
  - **CAPTCHA & benign caption split (`H-C10-5`):** Moves `"captcha"` into `_CHALLENGE_WINDOW_TOKENS` (`NonRecoverableStop(kind="captcha")`), while excluding unambiguous active-player video-caption nodes (`:id/clips_caption_text*`, `:id/caption_text_view`, `:id/reel_main_title`, bottom TikTok `:id/desc` when no modal is present) from text aborts while keeping modal `:id/title`/`android:id/alertTitle` protected.
  - **Evidence auditor & captionless IDs (`H-N3` #2, `M-C10-3`..`M-C10-5`, LOW):** `tools/nsf2_evidence.py` accepts strict regex-validated `image_reason` on `search_stream` watches while keeping `seed` strictly text-backed; `U2Screen` invalidates `last_frame` on every mutating UI action so fresh YouTube Shorts pre-OCR frames reuse cleanly; captionless image-rescued items use per-clip `frame_dhash`/element digests without leaking `"image:..."` into `caption`/`text` and `score_feed` accepts them; `first_post.collect()` and `cli.py` feed sampling propagate fatal stops; `henya_the_genius` is restored to humanoid VTuber tags; `classify_frame()` snapshots immutable stage states against concurrent `close()`; `search_stream._watch_item()` checks `is_own_account` on both `creator` and `match_creator`; `instagram.py` chains using post-watch `matched`.
- **Cycle 12 residual hardening (`H-C10-3`, `H-C10-4`, `H-C10-5`, `H-N3` #2, `H-C12-2`, `M-C12-4`, `M-C12-5`):**
  - **Multi-line `FOC` / ANR / `mLastResumedActivity` / `TimeoutExpired` (`H-C10-3`, `M-C12-5`):** `_parse_batched_guard_output()` + `_validate_focus_lines()` scan every non-`=null` `FOC` line for challenge/ANR/`SYSTEM_POPUP`/`permissioncontroller`/wrong-package/wrong-user, fail closed when `FOC` is empty, ignore `mLastResumedActivity`, disable `RELINK_ROUNDS` during optional `niche_image` calls, and catch `subprocess.TimeoutExpired` cleanly.
  - **Active-player subtitles & Litho captions (`H-C10-5`):** When `active_player and not has_modal`, excludes in-canvas `vision:ocr` subtitles, lower-band YouTube Shorts Litho `resource_id=""` captions, and TikTok `:id/ptm`/`:id/psc`/`:id/vp6` metadata while keeping modals and non-player screens fully scanned.
  - **Strict evidence auditor & drift/parity (`H-N3` #2, `H-C10-4`, `H-C12-2`, `M-C12-4`):** `tools/nsf2_evidence.py` gates `image_reason` strictly on `phase == "search_stream" and kind != "seed"`, requires score `>= 0.50`, and validates the tag against `niche_image` allowlist; `feed_enrich.py` fails closed on empty/errored live reads and empty post-mutation creators while preserving unfiltered `raw_els`; `cli.py` uses `getattr(stop, "kind", "needs_human")` and stripped `image_reason`; `first_post.py`, `nichebench.py`, `instagram.py`, and `tiktok.py` enforce pre-enrich ad/LIVE/`own_handles | {account_handle}` parity.

---

## 7. Live Phone Proof on Infinix X6815D (User 11, `ROBOTAPP_NICHE_IMAGE_CHECK=1`)

Tested strictly `--feed-only` (zero searches, zero writes, User 11 only, `NSF2_MAX_START_C=43`, shared `PhoneLock`, verified mDNS `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`):

1. **`img_ig_1` (`20261217-002525-307075-instagram-img_ig_1`, pre-fix `6ebc4f6`):**
   - Passed (`exit=0`, `5/8` text hits, `0` VPN drops, `0` stuck swipes, clean User 0 `Asia/Jakarta` free-lock cleanup), but surfaced a real live-only bug missed by synthetic unit tests: every real Infinix Android 13 hierarchy dump includes 33 permanent `com.android.systemui:` nodes for the top status bar (`y2 <= 108`) and bottom nav bar (`y1 >= 2340`), causing the naive `com.android.systemui:` check in `_check_live_capture_guards()` to skip Step 4 (`image_used=false` on all 3 unmatched Reels).
   - Fixed in `8f772ff` via `_has_blocking_systemui_overlay()`: ignores permanent top status-bar (`<= 8%`) and bottom nav-bar (`>= 90%`) chrome while still failing closed on real SystemUI overlays (notification shade, USB dialog, keyguard, Recents, mid-screen widgets).
2. **`img_ig_2` (`20261217-003852-527095-instagram-img_ig_2`, post-fix `8f772ff`, `00:38:51–00:42:43 WIB`, `3m 52s`):**
   - **PASSED (`exit=0`):** `10` feed positions read, `8` unique items, `organic_feed_confirmed=true`, `0` VPN drops, `0/9` stuck swipes, temp `42.4–43.5 C`, zero searches, zero writes, clean User 0 `Asia/Jakarta` free-lock cleanup.
   - **Image check ran live on `8/8` unmatched reads (`image_used=true`), reusing Step 3 OCR frames with zero double ADB captures:**
     - **Text-only hits:** `2/8` (`25.0%` — `pandabearlilyy` `#vtuber`, `moricalliope_official` seed handle).
     - **With Option 2 image check:** **`4/8` (`50.0%`) — doubled live recall with `0/8` false hits!**
     - **Live image rescues (hand-audited true positives):**
       - `@cyannicavt` (*Cyannica*, indie dog-girl VTuber & kindergarten teacher; caption `"Seemore"`, OCR `"so I will try my best to be the best teacher"`): missed by text/OCR -> **rescued `image:virtual_youtuber:0.94`** (`enrichment_source=local_image`).
       - `@lollipawpup` (*LolliPaw*, indie candy-puppy VTuber & VSinger; caption `"Chat only has one thing on their mind! …"`): missed by text/OCR -> **rescued `image:virtual_youtuber:0.63` & `0.79`** (`enrichment_source=local_image`).
     - **Live rejections (`0` false hits):** `@clixr` / `@claireslullabies` (*Claire Brooks* live-action Christmas singing video) rejected twice cleanly (`image_used=true`, `image_reason=""`); `@dozyriach` and `@enochvt` conservatively rejected on non-qualifying frames.
3. **TikTok (`img_tt_1` `20261217-003240-754981-tiktok-img_tt_1` & `img_tt_2` `20261217-010949-511006-tiktok-img_tt_2`):**
   - `img_tt_1` (`00:32–00:34 WIB`) timed out at startup (`ScreenTimeout`) because User 11 TikTok `@vtubersclips70` was logged out (`"Welcome back"` since `00:21 WIB`); cleanup left User 0 `Asia/Jakarta`, User 11 `SHUTDOWN`, and `PhoneLock` free.
   - After `handoffs/tiktok-google-signin.md` logged `@vtubersclips70` back in (`01:03–01:04 WIB`) and the battery cooled to `41.6 C`, `img_tt_2` ran (`01:09:48–01:10:43 WIB`, `55s`, `exit=1`, zero searches/writes, `PhoneLock` released cleanly).
   - **Root cause verified from `img_tt_2` `screen-0001..screen-0011`:** TikTok **was logged in** (`screen-0002..0006` loaded the real For You feed: `hare`, `bocchi the rock`). When `_tap_nav("Profile")` tapped `Profile`, `explore/niche-image-check` (forked from `explore/niche-seed-feed-2` `fddd6a7`) still had the pre-fix `robotapp/post/tiktok.py` `PROFILE = Signature(..., any_of=("Edit profile", "Followers", "Following"))`, which falsely matched For You's top `"Following"` tab on `screen-0006`; Google Play's `"Download additional files from Google Play?"` sheet then covered TikTok (`screen-0007..0010`), hiding `Profile` during the single Back retry and tripping `account_guard` (`"could not verify the exact vtubers account"`).
   - **Already fixed upstream & merge-safe:** That exact TikTok `PROFILE` (`none_of=("For You",)`) and Play-sheet `account_guard` retry is already fixed in `explore/nsf2-fixes` (`1aa050b`, `746c217`) and `explore/nsf2-robustness` (`4d4e159`, `7029c2e`) and merged in `explore/nsf2-integration` (`705b1b9`). To preserve zero merge conflicts (`git merge-tree --write-tree origin/explore/nsf2-integration HEAD` -> `rc=0`) and zero branch-ownership overlap, `explore/niche-image-check` does not touch `robotapp/post/tiktok.py` or `robotapp/warmup/probe_device.py`. Once `explore/nsf2-integration` merges `8f772ff` + docs, the integrated branch carries both the live-proven SystemUI chrome fix and the TikTok `account_guard` fix.

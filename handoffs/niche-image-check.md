# Niche detection: free local image check (Option 2)

Status: active
Needs user: no (Cycle 2/8 review fixes C-N6, H-N3, Medium #1-#4 landed & verified on explore/niche-image-check; waiting strictly behind NSF2 fixes and NSF2 YouTube for optional live User 11 feed-only check)
Updated: 2026-12-16 11:48
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Measure how many real VTuber clips Option 1 text/OCR still misses, test a free local CPU image check on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid AI and zero new false hits, resolve all NSF2 integration review findings, and run an optional live User 11 feed-only check once higher-priority phone threads finish.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` (`f963787..d867885`, pushed to `origin/explore/niche-image-check`), cleanly merged with `origin/explore/niche-seed-feed-2` (`fddd6a7`, commit `3855a95`):
  - **2-stage free local CPU cascade** (`CLIP ViT-B/32 INT8` @ 6 threads -> `SmilingWolf/wd-vit-tagger-v3` @ auto threads, weighted `~185 ms/frame`, default OFF behind `ROBOTAPP_NICHE_IMAGE_CHECK=1`, weights `467 MB` pre-cached in `~/.cache/robotapp/niche_image`).
  - **All Cycle 2/8 integration review findings fixed (`8bc0106`, `7c86f1a`, `d867885`):**
    - **`C-N6` (Critical):** `capture_screen_frame_rgb()` enforces `WindowGuard.check()` / `screen.verify()` (fails closed if missing), removes raw `capture_frame_adb()` fallback, bounds `phone.screencap_bytes(timeout=...)` to `<= 8s` and remaining deadline, blocks `ChallengeActivity`/`checkpoint`/CAPTCHA/login/SystemUI/wrong foreground app/wrong Android user before capture, and `feed_enrich.py` refreshes elements after Step 2 expand/collapse so Step 4 never trusts stale `pre_expand_els`.
    - **`H-N3` (High):** Post-watch checks on Instagram, TikTok (incl. `fyp_niche_min_60pct`), YouTube, and `organic_feed` preserve `image_reason` when `same_creator`; `search_stream._watch_item()` enforces `>= 10s` deadline floor, ad/own-account/player guards, and sets `driver.item["image_reason"]` so `WatchEvidence` credits `search_stream` image matches without altering text-backed `seed_watch` audits; ONNX stage init uses atomic `_Stage1State`/`_Stage2State` publication plus `close()`/`unload_image_classifier()`.
    - **Medium #1–#4 & Dead Code:** Full `2,751`-tag `selected_tags.csv` audit -> `154` humanoid VTuber tags (rescuing `uruha_rushia`, `yozora_mel`, `tsukumo_sana`, `lize_helesta`, `ange_katrina`, `enna_alouette`, `kaguya_luna`, `natori_sana`, `kaf_(kamitsubaki_studio)`, `siro_(dennou_shoujo_youtuber_siro)`, etc.), `11` neutral VTuber mascots (`bubba`, `bloop`, `mr._squeaks`, `takodachi`, `subaru_duck`), `photorealistic` veto, cached OCR frame reuse on `U2Screen`/`VisionScreen` (zero double ADB capture), captionless image rescue kept in `first_post.py` & `nichebench.py`, fail-closed missing `onnxruntime`/corrupt weights before ADB, pinned HuggingFace commits + SHA-256 + `.part` cleanup in `download_models()`, and `classify_frames()` rank fix.
  - **Verification (`d867885`):** `tests/test_niche_image.py` (`25/25` pass), 9-file regression sweep (`292/292` pass, 0 failures), `tools/nichebench.py --no-local` (`legacy(modeled) 9/9`), and re-run offline ONNX benchmark: **`0/46` full-res FP** (`max_wd=0.0058`), **`0/44` 160px FP** (`max_wd=0.0082`), catches `holosolus` (`wd=0.971`), rescues `34/65` (`52.3%`) 1-frame / `43/65` (`66.2%`) 3-frame unknown-creator misses.
- **Live phone check wait (`11:48 WIB`):** Lowest phone priority (`NSF2 fixes > NSF2 YouTube > image check`). Currently `NSF2 fixes` (`fx_done_tt_2`) holds `PhoneLock` and `NSF2 YouTube` (`yt_fx_15`) is queued behind it.

## Next steps
1. Wait until BOTH `NSF2 fixes` (`handoffs/nsf2-fixes.md`) and `NSF2 YouTube` (`handoffs/nsf2-youtube.md`) finish their live passes AND `PhoneLock` is free AND Infinix battery `>= 26%` & temp `< 43 C`.
2. Run one short `--feed-only` live check on User 11 with `ROBOTAPP_NICHE_IMAGE_CHECK=1` (`tools/nichebench.py --live ig --feed-only --vtubers-build-probe --verified-mdns --sample-feed 10 --minutes 6 --label img_ig_1`, plus `tt` `img_tt_1` if temp `< 43 C`), hand-audit every sampled item for `0` false hits, verify clean User 0 `Asia/Jakarta` free-lock cleanup, and record live proof in `docs/niche-image-check-findings.md`.
3. Push findings + update this handoff to `Status: waiting`, then report to Queen Hora.

## Where to look
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\docs\niche-image-check-findings.md`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\robotapp\warmup\niche_image.py`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\tests\test_niche_image.py`

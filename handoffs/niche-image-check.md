# Niche detection: free local image check (Option 2)

Status: active
Needs user: no (All Cycle 2/8, Cycle 10, and Cycle 12 review findings resolved on explore/niche-image-check; 209/209 targeted tests pass; waiting strictly 3rd behind NSF2 YouTube and NSF2 fixes for live img_ig_1 + img_tt_1)
Updated: 2026-12-16 17:16
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh
Touches: none

## Goal and why
Measure how many real VTuber clips Option 1 text/OCR still misses, test a free local CPU image check on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid AI and zero new false hits, resolve all NSF2 integration review findings, and run an optional live User 11 feed-only check (`img_ig_1`, `img_tt_1`) once higher-priority phone threads finish.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` (pushed to `origin/explore/niche-image-check`), cleanly merged with `origin/explore/niche-seed-feed-2` (`fddd6a7`, commit `3855a95`):
  - **2-stage free local CPU cascade** (`CLIP ViT-B/32 INT8` @ 6 threads -> `SmilingWolf/wd-vit-tagger-v3` @ auto threads, weighted `~185 ms/frame`, default OFF behind `ROBOTAPP_NICHE_IMAGE_CHECK=1`, weights `467 MB` pre-cached in `~/.cache/robotapp/niche_image`).
  - **Cycle 2/8 + Cycle 10 + Cycle 12 review findings resolved (0 open CRITICAL/HIGH/MEDIUM/LOW):**
    - `C-N6` / `H-C10-3` / `M-C12-5`: WindowGuard/verify + single bounded batched `AdbPhone.shell` guard (`timeout<=5s`, scans all non-`=null` `FOC` lines for challenge/ANR/`SYSTEM_POPUP`/`permissioncontroller`/wrong-pkg/wrong-user, ignores `mLastResumedActivity`, disables `RELINK_ROUNDS`, catches `TimeoutExpired`) + bounded `VisionScreen` capture (`<= 8s`).
    - `H-C10-4` / `H-C10-6` / `M-C12-4`: `feed_enrich.py` tracks `screen_drifted` across Steps 1–3, fails closed on empty/errored reads and empty post-mutation creators without wiping caller `app_els`, and keeps unfiltered `raw_els`; IG/TT/`first_post`/`nichebench` enforce pre-enrich ad/LIVE/`own_handles | {account_handle}` parity and synced stripped `seen_fyp_texts`.
    - `H-C10-5`: `"captcha"` in `_CHALLENGE_WINDOW_TOKENS` (`NonRecoverableStop`); active-player video-caption/subtitle nodes (`:id/clips_caption_text*`, `:id/caption_text_view`, `:id/reel_main_title`, in-canvas `vision:ocr`, lower-band YT Litho `rid=""`, TT `:id/ptm`/`:id/psc`/`:id/vp6`, bottom TT `:id/desc` without modal) excluded while modal `:id/title`/`android:id/alertTitle` stay protected.
    - `H-N3` #1–#4 / `M-C10-3`..`M-C10-5` / `H-C12-2`: `tools/nsf2_evidence.py` gates `image_reason` strictly on `phase == "search_stream" and kind != "seed"`, score `>= 0.50`, and `niche_image` allowlisted VTuber tag; `U2Screen` invalidates `last_frame` on every UI input for clean YT pre-OCR reuse; captionless image items use `frame_dhash`/element digests cleanly; `cli.py` uses `getattr(stop, "kind", "needs_human")` and stripped `image_reason`; `first_post.collect()` propagates fatal stops; full `2,751`-tag WD-v3 audit (`155` humanoid VTubers incl. `henya_the_genius`, `11` neutral mascots, `photorealistic` veto); pinned HF commits + SHA-256 verification.
  - **Verification:** `tests/test_niche_image.py` (`34/34`), 5-file Cycle 12 sweep (`209/209` pass, 0 failures), `compileall` clean, offline ONNX benchmark **`0/46` full-res FP** & **`0/44` 160px FP**.
- **Live phone check wait (`17:16 WIB`, post-reboot order):** Phone rebooted clean (`99%`, `41.6 C`, lock free). Guarded waiter `data/run_imgcheck_live.py` waits strictly **3rd** behind `1) NSF2 YouTube` (3/3 streak, updated `>= 17:11`) and `2) NSF2 fixes` (1 TT + 1 IG live probe, updated `>= 17:11`), checking both handoffs + `PhoneLock` + temp `< 43 C`.

## Next steps
1. Wait until BOTH `NSF2 YouTube` (`handoffs/nsf2-youtube.md`) and `NSF2 fixes` (`handoffs/nsf2-fixes.md`) finish their post-17:11 live passes AND `PhoneLock` is free AND Infinix battery `>= 26%` & temp `< 43 C`.
2. Run `img_ig_1` and `img_tt_1` (`--live ig|tt --feed-only --vtubers-build-probe --verified-mdns --sample-feed 10 --minutes 6`, `ROBOTAPP_NICHE_IMAGE_CHECK=1`), hand-audit every sampled item for `0` false hits, verify clean User 0 `Asia/Jakarta` free-lock cleanup, and record live proof in `docs/niche-image-check-findings.md`.
3. Push findings + update this handoff to `Status: waiting`, then report to Queen Hora.

## Where to look
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\docs\niche-image-check-findings.md`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\robotapp\warmup\niche_image.py`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\tests\test_niche_image.py`

# Niche detection: free local image check (Option 2)

Status: active
Needs user: no (All Cycle 2/8 + Cycle 10 review findings resolved on explore/niche-image-check at f524583; 349/349 tests pass; waiting strictly behind NSF2 YouTube for optional live User 11 feed-only check)
Updated: 2026-12-16 14:12
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh
Touches: none

## Goal and why
Measure how many real VTuber clips Option 1 text/OCR still misses, test a free local CPU image check on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid AI and zero new false hits, resolve all NSF2 integration review findings, and run an optional live User 11 feed-only check once higher-priority phone threads finish.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` (`f963787..f524583`, pushed to `origin/explore/niche-image-check`), cleanly merged with `origin/explore/niche-seed-feed-2` (`fddd6a7`, commit `3855a95`):
  - **2-stage free local CPU cascade** (`CLIP ViT-B/32 INT8` @ 6 threads -> `SmilingWolf/wd-vit-tagger-v3` @ auto threads, weighted `~185 ms/frame`, default OFF behind `ROBOTAPP_NICHE_IMAGE_CHECK=1`, weights `467 MB` pre-cached in `~/.cache/robotapp/niche_image`).
  - **Cycle 2/8 review findings fixed (`8bc0106`, `7c86f1a`, `d867885`):** `C-N6` WindowGuard/verify + bounded `screencap_bytes` + challenge/user/app guards, `H-N3` post-watch `image_reason` across TT/IG/YT/`organic_feed` + `search_stream` guards + atomic stage states, full `2,751`-tag WD-v3 audit (`155` humanoid VTubers incl. `henya_the_genius`, `11` neutral mascots, `photorealistic` veto), pinned HF commits + SHA-256 verification.
  - **Cycle 10 review findings fixed (`28b100d`, `fa8feaf`, `f524583` — 0 open CRITICAL/HIGH/MEDIUM/LOW):**
    - **`H-C10-3`:** Batches `am get-current-user` + `dumpsys window` + `dumpsys activity` into 1 bounded `AdbPhone.shell(..., timeout<=5s)` call, re-checks deadline before capture, and routes `VisionScreen` through bounded `cap_timeout` (`<= 8s`, never 45–90s `capture_frame_adb`).
    - **`H-C10-4`, `H-C10-6`:** Tracks `screen_drifted` across Steps 1–3 of `feed_enrich.py` (skipping Step 4 on OCR/expand drift or creator change without wiping caller `app_els`); moves ad/LIVE/`is_own_account` guards ahead of `enrich_feed_niche()` on IG/TT and before TikTok `seen_fyp_texts` (stripped entries prevent `fyp_img_iter` desync).
    - **`H-C10-5`:** Moves `"captcha"` into `_CHALLENGE_WINDOW_TOKENS` (`NonRecoverableStop(kind="captcha")`); excludes active-player video-caption-only nodes (`:id/clips_caption_text*`, `:id/caption_text_view`, `:id/reel_main_title`, bottom TikTok `:id/desc` when no modal present) while keeping modal `:id/title`/`android:id/alertTitle` protected.
    - **`H-N3` #2, `M-C10-3`..`M-C10-5`, LOW:** `tools/nsf2_evidence.py` accepts regex-validated `image_reason` on `search_stream` only (`seed` remains strictly text-backed); `U2Screen` invalidates `last_frame` on every mutating UI action so fresh YouTube Shorts pre-OCR frames reuse cleanly; captionless image items use `frame_dhash`/element digests without leaking `"image:..."` into `caption`/`text` and `score_feed` accepts them; `first_post.collect()` & `cli.py` propagate fatal stops; `henya_the_genius` restored; `classify_frame()` snapshots stage states against concurrent `close()`; `search_stream` checks both `creator` and `match_creator`; `instagram.py` chains using post-watch `matched`.
  - **Verification (`f524583`):** `tests/test_niche_image.py` (`33/33`), 11-file regression suite (`349/349` pass, 0 failures), `tools/nichebench.py --no-local` (`legacy(modeled) 9/9`), `compileall` clean, offline ONNX benchmark **`0/46` full-res FP** (`max_wd=0.0058`) & **`0/44` 160px FP** (`max_wd=0.0082`).
- **Live phone check wait (`14:12 WIB`):** `NSF2 fixes` is done (`Status: waiting`); `NSF2 YouTube` is still active (`yt_fx_21..22`). Guarded waiter `data/run_imgcheck_live.py` waits strictly behind `NSF2 YouTube`.

## Next steps
1. Wait until `NSF2 YouTube` (`handoffs/nsf2-youtube.md`) finishes its live passes AND `PhoneLock` is free AND Infinix battery `>= 26%` & temp `< 43 C`.
2. Run one short `--feed-only` live check on User 11 with `ROBOTAPP_NICHE_IMAGE_CHECK=1` (`img_ig_1`, plus `img_tt_1` if temp `< 43 C`), hand-audit every sampled item for `0` false hits, verify clean User 0 `Asia/Jakarta` free-lock cleanup, and record live proof in `docs/niche-image-check-findings.md`.
3. Push findings + update this handoff to `Status: waiting`, then report to Queen Hora.

## Where to look
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\docs\niche-image-check-findings.md`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\robotapp\warmup\niche_image.py`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\tests\test_niche_image.py`

# Niche detection: free local image check (Option 2)

Status: active
Needs user: no (Live Instagram proof img_ig_2 PASSED with 2 real indie VTuber rescues & 0 false hits; waiting for TikTok @vtubersclips70 relogin in handoffs/tiktok-google-signin.md before img_tt_2, cutoff 05:00 WIB)
Updated: 2026-12-17 00:56
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh
Touches: none

## Goal and why
Measure how many real VTuber clips Option 1 text/OCR still misses, test a free local CPU image check on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid AI and zero new false hits, resolve all NSF2 integration review findings, and prove live on User 11 (`img_ig_2`, plus `img_tt_2` after TikTok relogin).

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` (head `8f772ff` + live-proof docs, pushed to `origin/explore/niche-image-check`), cleanly merged with `origin/explore/niche-seed-feed-2` (`fddd6a7`).
- **Integration review status:** Cycle 16 (`fce9bee`, `2176/2176` green) confirmed **`0` open CRITICAL and `0` open HIGH** findings on `explore/niche-image-check`; `tests/test_niche_image.py` (`35/35`) and offline ONNX benchmark (`0/46` full-res FP, `0/44` 160px FP) pass.
- **Live Instagram proof COMPLETE (`ROBOTAPP_NICHE_IMAGE_CHECK=1`, User 11, `--feed-only`, zero searches/writes):**
  - `img_ig_1` (`00:25–00:28 WIB`, `exit=0`, `5/8` text hits) surfaced a real live-only bug: Infinix Android 13 dumps always include 33 permanent top status-bar (`y2 <= 108`) and bottom nav-bar (`y1 >= 2340`) `com.android.systemui:` nodes, which blocked Step 4 (`image_used=false`). Fixed in `8f772ff` (`_has_blocking_systemui_overlay()` keeps real SystemUI overlays/dialogs/shades/keyguard/recents blocked).
  - **`img_ig_2` (`20261217-003852-527095-instagram-img_ig_2`, `00:38:51–00:42:43 WIB`, `exit=0`, `3m 52s`):**
    - `10` positions read, `8` unique items, `organic_feed_confirmed=true`, `0` VPN drops, `0/9` stuck swipes, temp `42.4–43.5 C`, clean User 0 `Asia/Jakarta` free-lock cleanup.
    - Image check ran live on `8/8` unmatched reads (`image_used=true`), reusing Step 3 OCR frames with zero double ADB captures: lifted live feed hits from **`2/8` (`25%`) text-only -> `4/8` (`50%`) with image check** and **`0/8` false hits** (rejected live-action `@clixr`/`@claireslullabies` twice cleanly).
    - Hand-audited true positive rescues: `@cyannicavt` (*Cyannica*, indie VTuber, `image:virtual_youtuber:0.94`) and `@lollipawpup` (*LolliPaw*, indie VTuber, `image:virtual_youtuber:0.63` & `0.79`).
- **Live TikTok check (`img_tt_2`, waiting on relogin):**
  - `img_tt_1` (`00:32–00:34 WIB`) hit `ScreenTimeout` because User 11 TikTok `@vtubersclips70` is logged out (`"Welcome back"` since `00:21 WIB`); cleanup left User 0 `Asia/Jakarta`, User 11 `SHUTDOWN`, and `PhoneLock` free.
  - Guarded waiter `data/run_imgcheck_live.py` now waits strictly for `handoffs/tiktok-google-signin.md` (`Updated >= 2026-12-17 00:50`) confirming `@vtubersclips70` is logged back in + free `PhoneLock` + temp `< 43 C`, with a hard `05:00 WIB` cutoff (per PM: if not logged in by `05:00 WIB`, record TikTok blocked by login and finish with `img_ig_2` only; no phone use `05:30–10:00 WIB`).

## Next steps
1. Wait for `data/run_imgcheck_live.py`: either run `img_tt_2` after `handoffs/tiktok-google-signin.md` logs `@vtubersclips70` back in (under `43 C`, free lock), or stop cleanly at `05:00 WIB` and record TikTok blocked by login.
2. Hand-audit `img_tt_2` (if run), update `docs/niche-image-check-findings.md`, flip this handoff to `Status: waiting`, commit/push, and report to Queen Hora / PM.

## Where to look
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\docs\niche-image-check-findings.md`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\robotapp\warmup\niche_image.py`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\tests\test_niche_image.py`

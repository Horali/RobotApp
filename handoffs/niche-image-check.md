# Niche detection: free local image check (Option 2)

Status: waiting
Needs user: no (Option 2 ready for merge: 0 CRITICAL/0 HIGH review findings, 0 conflicts vs explore/nsf2-integration, live IG proof img_ig_2 PASSED with 2 real indie VTuber rescues & 0 FP; live TT img_tt_2 hit pre-fix robotapp/post/tiktok.py PROFILE/Play-sheet bug already fixed on nsf2-fixes/nsf2-robustness)
Updated: 2026-12-17 01:18
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh
Touches: none

## Goal and why
Measure how many real VTuber clips Option 1 text/OCR still misses, test a free local CPU image check on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid AI and zero new false hits, resolve all NSF2 integration review findings, and prove live on User 11 (`ROBOTAPP_NICHE_IMAGE_CHECK=1`, `--feed-only`, zero searches/writes).

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` pushed to `origin` (clean 17-file diff over `origin/explore/niche-seed-feed-2` `fddd6a7`; `git merge-tree --write-tree origin/explore/nsf2-integration HEAD` -> `rc=0`, **0 conflicts**).
- **Integration review & tests:** Cycle 16/17 (`explore/nsf2-integration`, `2179/2179` green) confirmed **`0` open CRITICAL and `0` open HIGH** findings on `explore/niche-image-check`. `tests/test_niche_image.py` (`35/35`), `tools/nichebench.py --no-local` (`9/9`), and offline ONNX benchmark (`0/46` full-res FP, `0/44` 160px FP, `66.2%` 3-frame unknown-creator rescue) all pass.
- **Live Instagram proof PASSED (`img_ig_2`, `20261217-003852-527095-instagram-img_ig_2`, `00:38:51–00:42:43 WIB`, `exit=0`, `3m 52s`):**
  - `img_ig_1` (`00:25 WIB`) caught a live-only bug: Infinix Android 13 dumps always include 33 permanent top status-bar (`y2 <= 108`) and bottom nav-bar (`y1 >= 2340`) `com.android.systemui:` nodes, blocking Step 4 (`image_used=false`). Fixed in `8f772ff` (`_has_blocking_systemui_overlay()` keeps real overlays blocked).
  - `img_ig_2` (post-`8f772ff`): `10` positions read, `8` unique items, `organic_feed_confirmed=true`, `0` VPN drops, `0/9` stuck swipes, temp `42.4–43.5 C`, zero searches/writes. Step 4 ran live on `8/8` unmatched reads (`image_used=true`), reusing fresh Step 3 OCR frames with zero double ADB captures: lifted live hits from **`2/8` (`25%`) text-only -> `4/8` (`50%`)** with **`0/8` false hits** (rejected live-action `@clixr`/`@claireslullabies` twice).
  - Hand-audited true positive rescues: `@cyannicavt` (*Cyannica*, indie VTuber, `image:virtual_youtuber:0.94`) and `@lollipawpup` (*LolliPaw*, indie VTuber, `image:virtual_youtuber:0.63` & `0.79`).
- **Live TikTok attempts (`img_tt_1` & `img_tt_2`):**
  - `img_tt_1` (`00:32 WIB`) stopped on logged-out `"Welcome back"` (`@vtubersclips70`).
  - After `tiktok-google-signin.md` relogged `@vtubersclips70` (`01:04 WIB`) and temp cooled to `41.6 C`, `img_tt_2` (`20261217-010949-511006-tiktok-img_tt_2`, `01:09:48–01:10:43 WIB`, `exit=1`, `PhoneLock` released cleanly) confirmed TikTok was logged in (For You loaded `hare`), then stopped at `account_guard` (`"could not verify the exact vtubers account"`): our branch inherits pre-fix `robotapp/post/tiktok.py` `PROFILE` (matches For You `"Following"` on `screen-0006`) without Play-sheet retry (`screen-0007..0010`). That exact `account_guard` bug is already fixed in `explore/nsf2-fixes` + `explore/nsf2-robustness` + `explore/nsf2-integration`; left untouched here to avoid merge conflicts.
- **Phone released:** Our `PhoneLock` released cleanly at `01:10:43 WIB` (`watch-variety-live` `pid=42036` subsequently acquired the lock at `01:10:57 WIB`).

## Next steps
1. `explore/nsf2-integration` merges `origin/explore/niche-image-check` (`8f772ff` + live-proof docs, 0 conflicts).
2. Optional after integration merge: run one 3-minute TikTok `--feed-only` smoke with `ROBOTAPP_NICHE_IMAGE_CHECK=1` on the integrated branch (which has both `8f772ff` and the TikTok `PROFILE` / Play-sheet `account_guard` fix).
3. Keep `ROBOTAPP_NICHE_IMAGE_CHECK` OFF by default until Queen Hora decides to enable it (`--download` caches the 467 MB free local ONNX weights in `~/.cache/robotapp/niche_image`).

## Where to look
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\docs\niche-image-check-findings.md`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\robotapp\warmup\niche_image.py`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\tests\test_niche_image.py`

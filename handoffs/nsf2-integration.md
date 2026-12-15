# NSF2 integration and review

Status: active
Needs user: no
Updated: 2026-12-16 04:20
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Five threads change the warmup robot across 5 branches: `explore/niche-seed-feed-2`, `explore/nsf2-fixes`, `explore/nsf2-youtube`, `explore/nsf2-robustness`, and `explore/niche-image-check`. Keep one integration branch (`explore/nsf2-integration`) that always merges all 5 cleanly, passes full tests, and maintains a deep ranked code review so final landing on `main` is fast and safe.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-integ`, branch `explore/nsf2-integration`. Never push to the other branches; never edit the other worktrees. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`. No phone use at all.

## Current state (Cycle 2 complete at 2026-12-16 04:20 WIB)
- **Merged & pushed:** `explore/nsf2-integration` at `a6c5b56` (merge `5aec910` + docs `a6c5b56`), combining `niche-seed-feed-2` (`42b701d`), `nsf2-fixes` (`96aaa59`), `nsf2-youtube` (`58425de`), `nsf2-robustness` (`e1b5c6c`), and `niche-image-check` (`0fe1784`).
- **Conflicts resolved (6 files + 1 silent auto-merge duplicate):** `nichebench.py` (twice), `tiktok.py`, `post/tiktok.py`, `ui.py` (removed shadowed old `_rebind_u2`, kept `nsf2-robustness` no-double-tap `tap_xy`), `probe_device.py`, `search_stream.py`. Dry-run `git merge-tree origin/main HEAD`: `0` code conflicts (`1` doc conflict in `HANDOFF.md`).
- **Full pytest suite (base Python 3.12):** **`2102 passed, 22 failed, 0 skipped`** (`2124` total, `23m 58s`). `test_nichebench.py:92` fixed (`540ef2f`); `test_niche_image.py` (`14/14`) and `test_nsf2_robust_*.py` (`44/44`) pass. Failure groups in `docs/nsf2-integration-log.md`:
  - `1` cross-branch clash (`test_nsf2_batch_c_resilience.py:132` expects `tap_xy` click retry vs `nsf2-robustness` C1 fix).
  - `3` TikTok hard-deadline zero-buffer crashes (`test_nsf2_tiktok.py:316,547`, `test_nsf2_verified_continuation.py:222`).
  - `7` `refresh_feed_tab()` 3x Back regressions (`test_warmup_search_replay.py:169` `21 < 20` backs + all `6` `test_search_stream.py` tests).
  - `5` robustness-triggered breaks (`test_adb_persistent_socket.py`, `test_login_flow.py:320` `_ensure_vpn_up`, `test_nsf2_cleanup_integration.py:218` `OutsideWindow`, plus 2 real-clock `WindowGuard` tests `test_step_runner_perf.py` & `test_youtube_you_tab.py`).
  - `6` surviving Cycle 1 failures (`3` `test_nsf2_route_integration.py` reload pollution + `3` TikTok `>= 38.0` asserts).
- **Deep ranked review updated (`docs/nsf2-review.md`):** Cycle 1 `H3` and `H15` FIXED; `C1`/`C10`/`H4`/`H9`/`H14`/`H20`/`H28` PARTIAL; **6 NEW CRITICAL blockers** found in Cycle 2 for the PM to forward immediately:
  - `C-N1` (`niche-seed-feed-2` `42b701d`): `recovery.py:66-76,156-165` strips `:id/title` and `:id/desc` across ALL apps and ALL Guard 0 wordlists, blinding CAPTCHA, password, 2FA, and logged-out modal dialogs.
  - `C-N2` (`nsf2-robustness` `444fdee`): `popups.py:410-436` `_is_system_dialog_tree()` matches `android:id/content` on 45/45 real XML dumps (100% pass-through) and fires direct `adb shell input tap` (bypassing `GuardedScreen`).
  - `C-N3`/`C-N4` (`nsf2-robustness`): `input_driver.py:218,262-264` `bufsize=1` flushes before `dispatched=True` (still double/triple-taps `Post`); `ui.py:1087-1176` `swipe_curve`/`swipe_up`/`drag` swallow hard stops and can fire 4x.
  - `C-N5` (`nsf2-robustness`): `probe_device.py:961,1251-1266,1371-1384` `_OCR_LOOKALIKE_TRANS` + YT `You`-tab OCR overwrites a confirmed wrong handle.
  - `C-N6` (`niche-image-check`): `niche_image.py:683-740` bypasses `WindowGuard` on `capture_frame_adb` fallback, uses 60s unbounded `screencap_bytes()`, and skips `ChallengeActivity`/CAPTCHA/foreground checks (plus `H-N3`: all 3 feed loops drop `image_reason` post-watch).
  - Plus Cycle 1 `C2–C9`, `C11`, `C12` remain open.

## Next steps (repeat about every 60 minutes until PM says branches are final)
1. Wait ~50 minutes (or wake early on PM message), then `git fetch` and merge all 5 branches into `explore/nsf2-integration`.
2. Re-run full Python 3.12 pytest suite, update `docs/nsf2-integration-log.md` and `docs/nsf2-review.md`, push, and update this file.
3. Once PM marks branches final and tests/high findings are clear, write the `main` landing plan.

## Rules (owner)
- Antigravity ULTRA (no quota limit), Gemini 4 Neon xhigh; subagents allowed.
- No secrets, no AI attribution, Conventional Commits, stage by name (`git commit -- <paths>`), no phone use.

## Done when
The PM says all branches are final; then `explore/nsf2-integration` merges clean, full tests pass, the review has no open high/critical findings, and a landing plan for `main` is written.

# NSF2 integration and review

Status: active
Needs user: no
Updated: 2026-12-16 05:39
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Five threads change the warmup robot across 5 branches: `explore/niche-seed-feed-2`, `explore/nsf2-fixes`, `explore/nsf2-youtube`, `explore/nsf2-robustness`, and `explore/niche-image-check`. Keep one integration branch (`explore/nsf2-integration`) that always merges all 5 cleanly, passes full tests, and maintains a deep ranked code review so final landing on `main` is fast and safe.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-integ`, branch `explore/nsf2-integration`. Never push to the other branches; never edit the other worktrees. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`. No phone use at all.

## Current state (Cycle 3 complete at 2026-12-16 05:39 WIB)
- **Merged & pushed:** `explore/nsf2-integration` at `f1754c7` (merge `d86e0de` + docs `f1754c7`), combining `niche-seed-feed-2` (`5e66dc3`), `nsf2-fixes` (`d2343f9`), `nsf2-youtube` (`5274f17`), `nsf2-robustness` (`3ee2cec`), and `niche-image-check` (`0fe1784`).
- **Conflicts resolved (1):** `nichebench.py:2333-2339` (`worker = None` + `ledger_snapshotted = False`). Dry-run `git merge-tree origin/main HEAD`: `0` code conflicts (`1` doc conflict in `HANDOFF.md`).
- **Full pytest suite (base Python 3.12):** **`2116 passed, 18 failed, 0 skipped`** (`2134` total, `26m 15s`; down from `22` failures in Cycle 2). `6` Cycle 2 failures fixed (`test_adb_persistent_socket`, `test_login_flow`, `test_nsf2_cleanup_integration`, `test_nsf2_regressions`, `test_step_runner_perf`, `test_youtube_you_tab`). Remaining `18` failures in `docs/nsf2-integration-log.md`:
  - `2` new YT Shorts OCR breaks (`test_first_post_checks.py:481` `y_range` kwarg; `test_nsf2_yt_shorts_ocr.py:916` missing `.guard` on `U2Screen.__new__`).
  - `1` cross-branch clash (`test_nsf2_batch_c_resilience.py:132` expects `tap_xy` retry vs `nsf2-robustness` `C1` fix).
  - `3` TikTok hard-deadline crashes (`test_nsf2_tiktok.py:316,547`, `test_nsf2_verified_continuation.py:222`).
  - `7` `refresh_feed_tab()` 3x Back regressions (`test_warmup_search_replay.py:169` + all `6` `test_search_stream.py`).
  - `5` surviving Cycle 1 failures (`3` `test_nsf2_route_integration.py` reload pollution + `2` TikTok `>= 38.0` asserts).
- **Deep ranked review updated (`docs/nsf2-review.md`):** Cycle 3 closed `H12`, `H26 (nan)`, `Main #3 (cmd_setup_next & focused_window)`, `Main #4 (U2Screen entry guard.check)`, and `H-N11 (5 robustness tests)`. **2 NEW CRITICAL blockers** found in Cycle 3 for the PM:
  - `C-C3-1` (`nsf2-fixes` `d2343f9`): `nichebench.py:2668-2674` runs `current_user()` + `phone.force_stop()` inside `with guard.cleanup():` BEFORE `05:30-10:00 WIB` blackout check.
  - `C-C3-2` (`nsf2-fixes` `d2343f9`): `base.py:932-985` `_dismiss_foreign_pip()` runs `phone.force_stop()` with NO `user != 0` guard, NO active-upload check, and swallows fatal stops.
  - Plus Cycle 2 criticals `C-N1` (`recovery.py` `:id/title`/`:id/desc` blinding Guard 0), `C-N2` (`popups.py` `android:id/content` 100% pass-through + direct ADB tap), `C-N3` (`input_driver.py` `bufsize=1` double-Post), `C-N5` (`probe_device.py` YT OCR overwriting wrong handle), `C-N6` (`niche_image.py` capture guards), and Cycle 1 `C2–C12` remain open.

## Next steps (repeat about every 60 minutes until PM says branches are final)
1. Wait ~50 minutes (or wake early on PM message), then `git fetch` and merge all 5 branches into `explore/nsf2-integration`.
2. Re-run full Python 3.12 pytest suite, update `docs/nsf2-integration-log.md` and `docs/nsf2-review.md`, push, and update this file.
3. Once PM marks branches final and tests/high findings are clear, write the `main` landing plan.

## Rules (owner)
- Antigravity ULTRA (no quota limit), Gemini 4 Neon xhigh; subagents allowed.
- No secrets, no AI attribution, Conventional Commits, stage by name (`git commit -- <paths>`), no phone use.

## Done when
The PM says all branches are final; then `explore/nsf2-integration` merges clean, full tests pass, the review has no open high/critical findings, and a landing plan for `main` is written.

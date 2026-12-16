# NSF2 integration and review

Status: active
Needs user: no
Updated: 2026-12-16 11:37
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Five threads change the warmup robot across 5 branches: `explore/niche-seed-feed-2`, `explore/nsf2-fixes`, `explore/nsf2-youtube`, `explore/nsf2-robustness`, and `explore/niche-image-check`. Keep one integration branch (`explore/nsf2-integration`) that always merges all 5 cleanly, passes full tests, and maintains a deep ranked code review so final landing on `main` is fast and safe.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-integ`, branch `explore/nsf2-integration`. Never push to the other branches; never edit the other worktrees. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`. No phone use at all.

## Current state (Cycle 9 complete at 2026-12-16 11:37 WIB)
- **Merged & pushed:** `explore/nsf2-integration` at `aba3fa8`, combining `niche-seed-feed-2` (`fddd6a7`), `nsf2-fixes` (`d12d75f`), `nsf2-youtube` (`26b9bb1`), `nsf2-robustness` (`5d0cde9`), and `niche-image-check` (`0fe1784`). Both `d12d75f` and `26b9bb1` were catch-up merges of `fddd6a7`.
- **Conflicts:** `0` conflicts in Cycle 9 (`0` file/line changes vs Cycle 8 `dc11604`; `0` code/test lines changed since Cycle 3 `f1754c7`). Dry-run `git merge-tree origin/main HEAD`: `0` code conflicts (`1` doc conflict in `HANDOFF.md`).
- **Full pytest suite (base Python 3.12, exact from Cycle 3 on identical code/tests):** **`2116 passed, 18 failed, 0 skipped`** (`2134` total; breakdown in `docs/nsf2-integration-log.md`):
  - `explore/nsf2-fixes` (`13` failures): `test_nsf2_batch_c_resilience.py:132` (`tap_xy` retry vs `C1`), `3` TikTok deadline crashes, `2` TikTok `>= 38.0` asserts, `7` `refresh_feed_tab()` 3x Back regressions (`test_warmup_search_replay.py:169` + all `6` `test_search_stream.py`).
  - `explore/niche-seed-feed-2` (`3` failures): `test_nsf2_route_integration.py` (reload pollution on `youtube.py:681`).
  - `explore/nsf2-youtube` (`2` failures): `test_first_post_checks.py:481` (`y_range` kwarg) & `test_nsf2_yt_shorts_ocr.py:916` (missing `.guard` on `U2Screen.__new__`).
  - `explore/nsf2-robustness` & `explore/niche-image-check`: `0` failures.
- **Per-Branch PM Action Matrix in `docs/nsf2-review.md`:** Ready to dispatch zero-overlap fix lists. Top CRITICAL blockers still open:
  - `explore/niche-seed-feed-2`: `C-N1` (`recovery.py` `:id/title`/`:id/desc` blinding ALL 4 Guard 0 checks — `fddd6a7` docs confirm only caption `"puzzle"` was intended), `C3`, `C5`, `C7`, `C8`, `C9`, `C11`.
  - `explore/nsf2-fixes`: `C-C3-1` (`nichebench.py:2668-2674` `force_stop` inside `guard.cleanup()` before `05:30-10:00` blackout), `C-C3-2` (`base.py:932-985` `_dismiss_foreign_pip()` `force_stop` without `user != 0` or upload check), `C2`, `C4`, `C6`, `C10`.
  - `explore/nsf2-youtube`: `C11`, `C12`, `C10`, `H-C3-1` (`_recover_focus_and_os_overlays` caption false-trigger), `H-C3-4` (`2` OCR tests).
  - `explore/nsf2-robustness`: `C-N2` (`popups.py` `android:id/content` 45/45 real XML pass-through + direct ADB tap), `C-N3` (`input_driver.py` `bufsize=1` double-Post), `C-N5` (`probe_device.py` YT OCR overwriting wrong handle), `C10` (note: live `robust_tt_3` passed on TikTok `--feed-only` without exercising these 4).
  - `explore/niche-image-check`: `C-N6` (`niche_image.py` `WindowGuard` fallback bypass, 60s timeout, no `ChallengeActivity` guard), `H-N3` (post-watch `image_reason` drop).

## Next steps (repeat about every 60 minutes until PM says branches are final)
1. Wait ~60 minutes (or wake early on PM message), then `git fetch` and merge all 5 branches into `explore/nsf2-integration`.
2. When any code/test commits land, re-run full Python 3.12 pytest suite, update `docs/nsf2-integration-log.md` and `docs/nsf2-review.md`, push, and update this file.
3. Once PM marks branches final and tests/high findings are clear, write the `main` landing plan.

## Rules (owner)
- Antigravity ULTRA (no quota limit), Gemini 4 Neon xhigh; subagents allowed.
- No secrets, no AI attribution, Conventional Commits, stage by name (`git commit -- <paths>`), no phone use.

## Done when
The PM says all branches are final; then `explore/nsf2-integration` merges clean, full tests pass, the review has no open high/critical findings, and a landing plan for `main` is written.

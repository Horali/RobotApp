# NSF2 integration and review

Status: active
Needs user: no
Updated: 2026-12-16 13:27
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Five threads change the warmup robot across 5 branches: `explore/niche-seed-feed-2`, `explore/nsf2-fixes`, `explore/nsf2-youtube`, `explore/nsf2-robustness`, and `explore/niche-image-check`. Keep one integration branch (`explore/nsf2-integration`) that always merges all 5 cleanly, passes full tests, and maintains a deep ranked code review so final landing on `main` is fast and safe.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-integ`, branch `explore/nsf2-integration`. Never push to the other branches; never edit the other worktrees. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`. No phone use at all.

## Current state (Cycle 10 complete at 2026-12-16 13:27 WIB)
- **Merged & pushed:** `explore/nsf2-integration` at `9d8e67c`, combining `niche-seed-feed-2` (`fddd6a7`, Phase 2 done), `nsf2-fixes` (`4d19ce4`, Done-when IG 3/3 + TT 3/3 live), `nsf2-youtube` (`f13c574`), `nsf2-robustness` (`5d0cde9`, live `robust_tt_3` done), and `niche-image-check` (`d867885`, Cycle 2/8 review fixes).
- **Conflicts:** Resolved `7` conflict files cleanly across `a53fc56` (`nichebench.py` startup VPN retry) and `becc754` (`ui.py`, `instagram.py`, `tiktok.py`, `youtube.py`, `search_stream.py`, `nichebench.py`, plus `image_reason` plumbing in `base.py:watch_niche_item`). `compileall` passed. Dry-run `git merge-tree origin/main HEAD`: `0` code conflicts (`1` doc conflict in `HANDOFF.md`).
- **Full pytest suite (base Python 3.12, `21m 57s`):** **`2131 passed, 18 failed, 0 skipped`** (`2149` total; all `15` new Cycle 10 tests pass, exact same `18` pre-existing failures; breakdown in `docs/nsf2-integration-log.md`):
  - `explore/nsf2-fixes` (`13` failures): `test_nsf2_batch_c_resilience.py:132` (`tap_xy` retry vs `C1`), `3` TikTok deadline crashes, `2` TikTok `>= 38.0` asserts, `7` `refresh_feed_tab()` 3x Back regressions (`test_warmup_search_replay.py:169` + all `6` `test_search_stream.py`).
  - `explore/niche-seed-feed-2` (`3` failures): `test_nsf2_route_integration.py` (reload pollution on `youtube.py:681`).
  - `explore/nsf2-youtube` (`2` failures): `test_first_post_checks.py:481` (`y_range` kwarg) & `test_nsf2_yt_shorts_ocr.py:916` (missing `.guard` on `U2Screen.__new__`).
  - `explore/nsf2-robustness` & `explore/niche-image-check`: `0` failures.
- **Per-Branch PM Action Matrix updated in `docs/nsf2-review.md`:**
  - `explore/niche-image-check`: **0 open CRITICALs!** (`C-N6` downgraded to partial HIGH `H-C10-3`/`H-C10-4`/`H-C10-5`; `H-N3` #1/#3/#4 + Medium #1/#3/#4 CLOSED. Remaining HIGHs: `H-N3` #2 `nsf2_evidence.py` `unbacked_credit` on `search_stream`, `H-C10-3` unclamped ADB guard/`VisionScreen` timeouts, `H-C10-4` Step 3 OCR drift, `H-C10-5` `"captcha"` window token/caption abort, `H-C10-6` IG/TT pre-ad/LIVE enrich).
  - `explore/niche-seed-feed-2`: `C-N1` (`recovery.py` `:id/title`/`:id/desc`), `C3`, `C5`, `C7`, `C8`, `C9`, `C11`.
  - `explore/nsf2-fixes`: **`C-C10-1`** (`base.py:1002,1013,1054,1060` swallowed fatal stops in VPN recovery), `C-C3-1`, `C-C3-2`, `C2`, `C4`, `C6`, `C10`; new HIGHs `H-C10-1` (`max_watch_s=85.0` vs `70%` credit), `H-C10-2` (`_resume_app_after_vpn` deadline bypass), `H-C10-7` (`cli.ensure_vpn` skips 25s wait).
  - `explore/nsf2-youtube`: **`C-C10-2`** (`youtube.py:432-437` `_with_optional_ocr` swallows `OutsideWindow`/`AdbLinkLostError`/`LockHeld` + re-touches phone), `C11`, `C12`, `C10`; new HIGH `H-C10-8` (`safe_filter` drops `force_ocr` & amplifies `H-C3-1`).
  - `explore/nsf2-robustness`: `C-N2`, `C-N3`, `C-N5`, `C10` (note: live `robust_tt_3` passed on TikTok `--feed-only` without exercising these 4).

## Next steps (repeat about every 60 minutes until PM says branches are final)
1. Wait ~60 minutes (or wake early on PM message), then `git fetch` and merge all 5 branches into `explore/nsf2-integration`.
2. When any code/test commits land, re-run full Python 3.12 pytest suite, update `docs/nsf2-integration-log.md` and `docs/nsf2-review.md`, push, and update this file.
3. Once PM marks branches final and tests/high findings are clear, write the `main` landing plan.

## Rules (owner)
- Antigravity ULTRA (no quota limit), Gemini 4 Neon xhigh; subagents allowed.
- No secrets, no AI attribution, Conventional Commits, stage by name (`git commit -- <paths>`), no phone use.

## Done when
The PM says all branches are final; then `explore/nsf2-integration` merges clean, full tests pass, the review has no open high/critical findings, and a landing plan for `main` is written.

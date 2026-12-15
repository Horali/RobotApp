# NSF2 integration and review

Status: active
Needs user: no
Updated: 2026-12-16 02:55
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Five threads change the warmup robot across 5 branches: `explore/niche-seed-feed-2`, `explore/nsf2-fixes`, `explore/nsf2-youtube`, `explore/nsf2-robustness`, and `explore/niche-image-check`. Keep one integration branch (`explore/nsf2-integration`) that always merges all 5 cleanly, passes full tests, and maintains a deep ranked code review so final landing on `main` is fast and safe.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-integ`, branch `explore/nsf2-integration`. Never push to the other branches; never edit the other worktrees. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`. No phone use at all.

## Current state (Cycle 1 complete at 2026-12-16 02:55 WIB)
- **Merged & pushed:** `explore/nsf2-integration` at `6400067` (merge `04ceb09` + docs `6400067`), combining `niche-seed-feed-2` (`c8c0886`), `nsf2-fixes` (`0476747`), `nsf2-youtube` (`1732675`), `nsf2-robustness` (`c8c0886`), and `niche-image-check` (`c8c0886`).
- **Conflict resolved (1):** `robotapp/warmup/tiktok.py:1808-1812` (redundant `"try tiktok template"` check already in `_META_IGNORE_TEXT`). Dry-run `git merge-tree origin/main HEAD`: 0 code conflicts (1 doc conflict in `HANDOFF.md` only).
- **Full pytest suite (base Python 3.12):** **`2042 passed, 14 failed, 0 skipped`** (`2056` total, `36m 08s`). Logged in `docs/nsf2-integration-log.md`:
  - `1` API break: `tiktok.py:1808` `self._META_NON_CAPTION_IDS` (`AttributeError` on `SimpleNamespace` in `test_nichebench.py:92`).
  - `3` test-order pollution failures: `test_nsf2_cleanup_integration.py:57` `importlib.reload(bench)` breaks `youtube.py:681` `_uses_guarded_screen` (`test_nsf2_route_integration.py` passes `5/5` alone).
  - `1` TikTok hard-deadline bug: `tiktok.py:938` taps a new tile with `<2s` before `must_finish_by` (`test_nsf2_tiktok.py:316`).
  - `4` outdated `>= 38.0` / `>= est_len_s` asserts after the 70-130% watch change (`test_nsf2_regressions.py`, `test_nsf2_tiktok.py`, `test_search_stream.py`).
  - `5` `refresh_feed_tab` regressions in `test_search_stream.py` (runs even when 0 searches ran or on `"grid"`/`"home"`).
- **Deep ranked review written:** `docs/nsf2-review.md` (`12 CRITICAL`, `28 HIGH`, `26 MEDIUM`, plus `main` holes, dead code, and test gaps). Top CRITICAL blockers for the PM to forward:
  - `C1` (`nsf2-fixes`): `ui.py:579-597` `tap_xy()` retry on disconnect risks double-pressing `Post`/`Share`/`Upload`.
  - `C2`/`C3` (`nsf2-fixes`/`niche-seed-feed-2`): `WatchEvidence` stays hooked during `sample_probe_feed` (corrupting `playback_evidence.json`), and `nsf2_evidence.py:150` drops `creator_handle`/`niche_extract` (`@IRyS` -> `unbacked_credit`).
  - `C4` (`nsf2-fixes`): `base.py:935-956` wall-clock credits VPN/Play-sheet stalls as watch time & screencaps before `check_environment()`.
  - `C5` (`niche-seed-feed-2`): `playback_proof.py:1104,1143` leaks `observed_sleep` onto `driver.sleep`.
  - `C6` (`nsf2-fixes`): `niche_writes.py` bypasses `engage_after_s`, Day-1 follow ban, and `is_own_account` for non-`vtubers` brands (and YouTube never wires `niche_writes`).
  - `C7`/`C8`/`C9` (`niche-seed-feed-2`): GTA 6 Clips leaks via `extra_keywords`/`learned_handles`; `feed_enrich` is blind to SystemUI on `U2Screen` and taps ads/LIVE before ad checks; live `ProbeDriver` writes `data/learned_creators.json` and `_read_store()` wipes on error.
  - `C10`/`C11`/`C12` (`nsf2-fixes`/`nsf2-youtube`/`nsf2-robustness`): swallowed hard stops (`tiktok.py:350`, `ui.py:503`, `base.py:748,897,1118`, `youtube.py:299`); YT blank-grid recovery gets 0 `WatchEvidence` credit; `YouTubeWarmup.run()` never verifies `account_handle`.

## Next steps (repeat about every 60 minutes until PM says branches are final)
1. Wait ~60 minutes (or wake early on PM message), then `git fetch` and merge all 5 branches into `explore/nsf2-integration`.
2. Re-run the full Python 3.12 test suite, update `docs/nsf2-integration-log.md`, and deep-review the new diff vs `main` in `docs/nsf2-review.md` (marking fixed findings closed and adding new ones).
3. Push `explore/nsf2-integration` and update this task file on `main`.

## Rules (owner)
- Antigravity ULTRA (no quota limit), Gemini 4 Neon xhigh; subagents allowed.
- No secrets, no AI attribution, Conventional Commits, stage by name (`git commit -- <paths>`), no phone use.

## Done when
The PM says all branches are final; then `explore/nsf2-integration` merges clean, full tests pass, the review has no open high/critical findings, and a landing plan for `main` is written.

# Perf & Reliability Exploration — RobotApp

Status: waiting
Needs user: review/merge PRs #2-#9 (safe with defaults OFF); run 1 more Pass 2 + Pass 3 before flipping socket ON
Updated: 2026-12-11 05:46
Agent: T3 Code, Gemini 4 Neon, worktrees perf-pr-split-robotapp + audit-dry-run-robotapp

## Goal and why
Verify the PR `#2`–`#9` perf stack on the real Infinix X6815D phone (`--dry-run` Passes 1–2 before `05:45 WIB`) and fix clean-checkout / real-phone defects before merge.

## Current state
- **Real-phone dry-run passes complete** (`audit-dry-run-robotapp-845fb5803bc1ffb6/dry_run_evidence/real_phone_2026-12-11/real-phone-dry-run-report.md`, Space 12 `Timmy Clips`, all phone use stopped at `05:13 WIB`, cleanup verified):
  - **`origin/main` (`05afad6`)**: `3/3` `dry_run`, total `1195.5 s` (`775.9 s` cooling), **active `419.6 s`** (IG `87.7`, TT `145.4`, YT `95.0`), `399` ADB cmds, `404` spawns, `175` UI dumps.
  - **`tip OFF` (`038e994`, `n=2`)**: `3/3` (`t1`), `2/3` (`t2`, caught IG `New reel` miss), **active `269.2 s` (`245.7–292.7 s`, -35.8%)**, `241` ADB cmds (`-39.6%`), `76.5` UI dumps (`-56.3%`).
  - **`tip socket ON` original (`038e994`)**: **FAILED** in `35.7 s` (`0/3`) — Android 13 `mksh` PTY echoed prompt/cmd + `\r` (`0/6` probe match) and `TimeoutError` retried commands.
  - **`tip socket ON` fixed (`a901b92`, `shell,v2,raw:`)**: **`3/3` `dry_run`**, **active `306.6 s` (-26.9%)**, `230` ADB cmds, **`2` spawns (-99.5%)**, `60` UI dumps (`-65.7%`), `0` `\r`/prompt leaks, `4/4` socket probes GREEN (`2.71x` raw echo speed).
- **PR stack `#2`–`#9` fixed, rebased, and pushed** (tip `d4507c9`, never merged):
  - PR `#2` (`1a6445e`): guarded optional `sklearn` + missing local datasets in `tools/eval_input_fidelity.py`; ignored `com.android.systemui:` status-bar ticks in `elements_key()` (fixed `tip_off_2` IG miss across all 3 platforms); kept `_guard_no_prior_publish` intact and added `test_existing_uploading_banner_on_open_refuses_share_and_returns_unsure`.
  - PR `#3` (`020a6aa`): switched persistent shell to `shell,v2,raw:` (fallback `shell:` + `\r` strip) and raised `TimeoutExpired` immediately on timeout with zero retries.
- **Clean-checkout full `pytest` (`d4507c9`, no `.git`, no `data/detect`)**: **`695 passed, 0 failed`** OFF (`421.9 s`) and **`695 passed, 0 failed`** ON (`409.2 s`).
- **Paired A/B loopback `AdbPhone` OFF microbench (`8` pairs)**: `main` `2085.7 ms` vs `tip` OFF `1985.1 ms` (`-4.8%`; `+0.14 us` dispatch) — default OFF is not slower than `main`.

## Next steps
1. Check `ClipMaker/data/logs/robot_watch.log` (`05:35`/`05:40` flagged `still in a secondary space (user 0)`) before/during morning run.
2. Review and merge PRs `#2 -> #3 -> #4 -> #5 -> #6 -> #7 -> #8 -> #9` in order (safe with defaults OFF).
3. Run 1 more Pass 2 `--dry-run` (outside `06:00-10:00 WIB`) + 1 supervised Pass 3 morning sitting before flipping `ROBOTAPP_ADB_PERSISTENT_SOCKET` or Upload Sandwich flags ON in `.env`.

## Open problems
- `ROBOTAPP_ADB_PERSISTENT_SOCKET=1` has 1 clean Pass 2 run after the `shell,v2,raw:` fix (needs 1 more clean Pass 2 + Pass 3 to meet the 2-run flip gate).
- `robot_watch.log` (`05:35`/`05:40`) reported `phone is still in a secondary space (user 0) after leave-space (exit 0)` after our `05:13` cleanup (`tun0`/User 12 background restart); not touched after `05:45`.

## Decisions and lessons (keep)
- Never weaken `_guard_no_prior_publish` (`a6a0079`): `state={"uploading": True}` on open MUST refuse `Share` and return `unsure_after_post` (`main` `05afad6` already failed the old pre-`a6a0079` test for this reason).
- Android 13 persistent ADB shell must use `shell,v2,raw:` (non-PTY) and must never retry on `TimeoutError`.
- `elements_key()` must exclude `com.android.systemui:` nodes so live network-speed ticks never trigger `poll_screen_change()` early.

## Where to look
- Real-phone report & evidence: `C:\Users\child\.t3\worktrees\RobotApp\audit-dry-run-robotapp-845fb5803bc1ffb6\dry_run_evidence\real_phone_2026-12-11\real-phone-dry-run-report.md`
- PR stack (`#2`–`#9`, tip `d4507c9`): `https://github.com/Horali/RobotApp/pull/2` .. `/9`

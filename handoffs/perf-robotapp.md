# Perf & Reliability Exploration — RobotApp

Status: waiting
Needs user: fix clean-checkout sklearn guard in PR #2, review/merge #2-#9, run supervised real-phone dry-run checklist
Updated: 2026-12-11 01:26
Agent: T3 Code, Gemini 4 Neon, worktree perf/explore-robotapp

## Goal and why
Cut RobotApp sitting time by >= 70% and reach 0 failed runs on `pytest` + 10-sitting fault stress bench (`--fake` only, all stealth & safety boundaries intact), delivered as PR stack `#2 -> #9`.

## Current state
- Exploration PR `#1` is **closed** (branch `perf/explore-robotapp` kept). Stack `#2 -> #9` on `origin/main` (`05afad6`) has all Part 1 fixes landed (0 test-detection paths in prod; YouTube `4.5 s` floor & `test_youtube_flow.py` restored verbatim; 3 opt-in flags default `False`; none merged).
- **Part 2 independent dry run complete** (`audit-dry-run-robotapp-845fb5803bc1ffb6/dry_run_evidence/robotapp-dry-run-report.md`, 18 locked trials, `--fake` + `pytest` only, phone untouched):
  - **`--fake` 3x (`main` -> `tip-defaults` OFF -> `tip-all-on` ON)**:
    - Real-clock ref avg: `110.84 s` -> **`4.70 s` (-95.8%, 23.6x)** -> `4.72 s` (-95.7%).
    - 10-sitting stress `--fake` wall: `152.48 s` -> **`9.56 s` (-93.7%)** -> `9.62 s`; failures **`3/10 -> 0/10` (27/27 posts)** on both OFF and ON.
    - Modeled real-phone proj: `389.08 s` -> **`109.81 s` (-71.8%, 3.54x)** -> **`104.56 s` (-73.1%, 3.72x)**.
    - Loopback `AdbPhone` (40 cmds): `1046.98 ms` (`40` spawns) -> `2271.49 ms` (`40` spawns, OFF) -> **`43.78 ms` (`0` spawns, 23.9x, ON)**.
    - Upload Sandwich dup `engage()` / `force_stop`s: `12.0 m / 7` (`main` & OFF) -> **`0.0 m / 4` (ON)**, keeping `22.0 m` intended dwell.
  - **Full `pytest` 3x clean checkout**: `main` `664 passed, 7 failed` (`873.75 s`) -> `tip-defaults` **`690 passed, 1 failed` (`408.07 s`, 2.14x)** -> `tip-all-on` **`690 passed, 1 failed` (`395.93 s`, 2.21x)**. Both `test_link_read_retries_after_engage_when_reel_still_uploading` and `test_wait_uploaded_waits_for_uploading_notification_to_clear` PASSED 3/3 OFF & ON.
  - **Supervised real-phone dry-run checklist** written for Queen Hora (NOT executed).

## Next steps
1. Wrap `from sklearn...` in `tools/eval_input_fidelity.py:80-86` (PR `#2`) with `try/except ModuleNotFoundError` so clean checkouts pass `691/691`.
2. Review and merge `#2 -> #3 -> #4 -> #5 -> #6 -> #7 -> #8 -> #9` in order.
3. Run the supervised real-phone dry-run checklist (Passes 1–3) before enabling any of the 3 opt-in flags permanently.

## Open problems
- **[CLEAN-CHECKOUT TEST DEFECT in PR #2]** `tests/test_touch_model.py::test_eval_live_jsonl_uhid_size_zero_schema` fails `3/3` in clean checkouts (`ModuleNotFoundError: No module named 'sklearn'` at `tools/eval_input_fidelity.py:80`) because `sklearn` lacks the `try/except` guard added for `lightgbm`.
- Real-phone speedups are still modeled projections until Queen Hora runs the real-phone checklist (`--dry-run` skips `pre_browse`/`post_stay`, so Pass 3 verifies Upload Sandwich live).

## Decisions and lessons (keep)
- Zero test-detection branches in prod; inject via config/params (`adb_persistent_socket`, `SUPPORTS_SHELL_BATCH`, `battery`, `check_screen`).
- All 3 new settings default `False` (`OFF`): `ROBOTAPP_ADB_PERSISTENT_SOCKET`, `ROBOTAPP_SKIP_POSTER_ENGAGE_WITH_POST_STAY`, `ROBOTAPP_REUSE_PREBROWSE_APP`.
- YouTube `_wait_uploaded()` preserves the `4.5 s` floor (`[1.5, 1.5, 1.5]`); adds `+1.2–1.6 s` vs stale `4b87798` timings.

## Where to look
- PR stack: `#2`–`#9` on `Horali/RobotApp` (PR `#1` closed, branch `perf/explore-robotapp` kept)
- Dry-run report: `C:\Users\child\.t3\worktrees\RobotApp\audit-dry-run-robotapp-845fb5803bc1ffb6\dry_run_evidence\robotapp-dry-run-report.md`
- Real-phone checklist: `C:\Users\child\.t3\worktrees\RobotApp\audit-dry-run-robotapp-845fb5803bc1ffb6\dry_run_evidence\real-phone-dry-run-checklist.md`

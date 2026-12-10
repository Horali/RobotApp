# Perf & Reliability Exploration — RobotApp

Status: waiting
Needs user: no
Updated: 2026-12-10 16:17
Agent: T3 Code, Gemini 4 Neon, worktree perf/pr-split-robotapp

## Goal and why
Cut RobotApp sitting time by >= 70% (both `--fake` wall-clock and honest real-phone projection) and reach 0 failed runs on full `pytest` + 10-sitting fault stress bench (`--fake` only, all stealth & safety boundaries intact), delivered as a clean reviewable PR stack (`#2`..`#9`).

## Current state
- Exploration PR `#1` is **closed** (conflicted with `main`; branch `perf/explore-robotapp` kept for reference).
- Clean rebased stack on `origin/main` (`05afad6`) with all Part 1 review fixes landed and force-pushed (`#2 -> #9`, none merged):
  - `#2` `perf/step-runner-reliability` (`d36f0f6`): StepRunner snapshot reuse, Guard 0.5 `u2` recovery, baseline test fixes (each proven failing on unmodified `origin/main`).
  - `#3` `perf/adb-persistent-socket` (`e14b8a2`): `adb_persistent_socket` (default `False` / OFF, env `ROBOTAPP_ADB_PERSISTENT_SOCKET=1`), all test-detection hacks removed, 4 persistent-shell risks documented (ON only after supervised real-phone test).
  - `#4` `perf/shell-batching-media-upload` (`3bc75d4`): Media staging/URI/UID batching & caches.
  - `#5` `perf/shell-batching-system-guards` (`49c3b34`): System-guard `batch_shell()` across permissions, vpn, spaces, timezone, recovery.
  - `#6` `perf/adaptive-polling-tiktok` (`9f092bc`): TikTok adaptive polling, notification-first upload watch, snapshot reuse.
  - `#7` `perf/adaptive-polling-instagram` (`7c85713`): Instagram adaptive polling, notification-first share watch, snapshot reuse.
  - `#8` `perf/adaptive-polling-youtube` (`28eb931`): YouTube adaptive polling + restored **4.5 s minimum** (`1.5 s` initial cadence) in `_wait_uploaded()`; `tests/test_youtube_flow.py` restored verbatim (0 diff vs `origin/main`).
  - `#9` `perf/sandwich-continuity-sanitize` (`038e994`): Upload Sandwich flags `skip_poster_engage_with_post_stay` & `reuse_prebrowse_app` (both default `False` / OFF), `_ORIG_DETECT_NON_RECOVERABLE` removed via `detect_non_recoverable(..., battery=..., check_screen=False)`, parallel sanitize, touch index cache.
- Dual full `pytest` verification on stack tip `#9` (`038e994`):
  - All new settings **OFF**: **691 passed, 0 failed** (`516.42s`).
  - All new settings **ON**: **691 passed, 0 failed** (`560.34s`).
- Exploration `--fake` benchmark (branch `perf/explore-robotapp`): 10-sitting wall `-94.8%`, real-phone proj `-73.2%`, 0/10 failed (27/27 posts).

## Next steps
1. Review and merge `#2 -> #3 -> #4 -> #5 -> #6 -> #7 -> #8 -> #9` in order once approved.
2. Run a supervised real-phone dry-run on Infinix X6815D before flipping `adb_persistent_socket`, `skip_poster_engage_with_post_stay`, or `reuse_prebrowse_app` ON in production.

## Open problems
- None in RobotApp. No ClipMaker or CustomBrowser contract changes needed (`data/status.json` & `Sitting` JSON unchanged).

## Decisions and lessons (keep)
- Zero test-detection branches in production (`adb.py`, `sitting.py`): inject behavior through explicit config/params (`adb_persistent_socket`, `adb_port`, `battery`, `check_screen`, `SUPPORTS_SHELL_BATCH`).
- `adb_persistent_socket` stays default OFF until real-phone check covers PTY `\r\n`, shell state carryover, mid-command timeout sentinel desync, and binary output.
- `skip_poster_engage_with_post_stay` & `reuse_prebrowse_app` stay default OFF; IG/YT still run poster `engage()` when `not result.url` so post-engage link retry never breaks.
- Keep `4.5 s` minimum (`1.5 s` initial cadence) in YouTube `_wait_uploaded()` until real-phone timing evidence exists.
- Keep poster internal signatures unchanged; pass fresh snapshots via `_cached_elements` + `getattr`. Never weaken `publish_latch`, journal claims, CAPTCHA/heat/battery guards, or `06:00-10:00 WIB` window.

## Where to look
- PR stack: `#2`..`#9` on `Horali/RobotApp` (worktree `perf-pr-split-robotapp-23b1a445ec8015ed`)
- Benchmark & reports (on `perf/explore-robotapp`): `tools/perf_bench.py`, `docs/perf-baseline.md`, `docs/perf-results.md`

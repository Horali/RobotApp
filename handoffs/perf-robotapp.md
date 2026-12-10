# Perf & Reliability Exploration — RobotApp

Status: waiting
Needs user: no
Updated: 2026-12-10 12:55
Agent: T3 Code, gemini-4-neon, worktree perf/explore-robotapp

## Goal and why
Cut RobotApp sitting time by >= 70% (both `--fake` wall-clock and honest real-phone projection) and reach 0 failed runs on full `pytest` + 10-sitting fault stress bench (`--fake` only, all stealth & safety boundaries intact).

## Current state
- ALL targets met and verified under shared lock (`C:\Users\child\AppData\Local\Temp\perf-swarm-bench.lock`):
  - Real-clock ref avg/sitting (no sleep mocking): **3.47s** vs 110.84s baseline (**-96.9%**, 31.9x).
  - 10-sitting `--fake` wall avg: **8.00s** vs 152.51s baseline (**-94.8%**, 19.1x).
  - 10-sitting honest real-phone proj avg: **104.00s** vs 388.77s baseline (**-73.2%**, 3.74x).
  - Counts/sitting: ADB 304.9 -> **128.2** (-58.0%), UI dumps 246.9 -> **79.9** (-67.6%), spawns 304.9 -> **1.2** (-99.6%).
  - 10-sitting stress bench: **0/10 failed (27/27 posts)** vs 3/10 failed (22/27) baseline.
  - Full `pytest`: **665 passed, 0 failed** (~440s) vs 649 passed / 7 failed (~882s) baseline.
  - Loopback `AdbPhone` (40 cmds): **48.2ms (1.21 ms/cmd, 0 spawns)** vs 1071.8ms (40 spawns).
  - Warm startup (`TouchSynthesizer` + `popups`): **2.2ms** vs 11.5ms baseline (-80.9%).
  - Upload Sandwich audit: **22.0 min intended dwell kept**, redundant poster `engage()` 12.0m -> **0.0m**, `force_stop`s 7 -> **4**.
- Commits on `perf/explore-robotapp`:
  - `b674da0` baseline bench + report
  - `fa3a0e1` Wave 1 reliability + step-runner dump fixes
  - `ed64929` Wave 2 persistent ADB shell socket + batching + caches
  - `bbcb47d` Wave 3 adaptive polling + notification-first upload watch + UI reuse
  - `f2cbc0b` Wave 4 sandwich continuity + parallel FFmpeg sanitize + touch index cache
  - `4b87798` Wave 5 regression tests (`tests/test_perf_optimizations.py`) + socket drop retry

## Next steps
1. Review exploration PR on `Horali/RobotApp` (`perf/explore-robotapp`) and test one real-phone dry-run when ready.

## Open problems
- None in RobotApp. No ClipMaker or CustomBrowser contract changes needed (`data/status.json` & `Sitting` JSON unchanged).

## Decisions and lessons (keep)
- Persistent ADB socket guards against host `:5037` during tests (`subprocess.run is _ORIG_SUBPROCESS_RUN` and not `PYTEST_CURRENT_TEST`, unless explicit `adb_port` passed).
- Keep poster internal method signatures (`_pick_video`, `_tap_exact`, `_tap_nav`, `_open_gallery`) unchanged; pass fresh snapshots via `_cached_elements` + `getattr` for `__new__`/subclass test compatibility.
- Notification-first `upload_watch` refreshes UI every 10s while `notif_active` is True (fewer AccessibilityService dumps, faster finish detection, auto-heals `u2` drops via `_safe_elements()`).
- Never weaken stealth dwell, `publish_latch`, journal one-claim, CAPTCHA/heat/battery guards, or 06:00-10:00 WIB window.

## Where to look
- Benchmark script: `tools/perf_bench.py`
- Baseline & final reports: `docs/perf-baseline.md`, `docs/perf-results.md`
- Regression suite: `tests/test_perf_optimizations.py`

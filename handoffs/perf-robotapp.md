# Perf & Reliability Exploration — RobotApp

Status: active
Needs user: no
Updated: 2026-12-10 11:28
Agent: T3 Code, gemini-4-neon, worktree perf/explore-robotapp

## Goal and why
Cut RobotApp sitting time by >= 70% (both `--fake` wall-clock and honest real-phone projection) and reach 0 failed runs on full `pytest` + 10-sitting fault stress bench without touching any real phone or weakening stealth/safety guards.

## Current state
- Step 1 (baseline measurement) complete and committed.
- Baseline (`tools/perf_bench.py --json-out tmp_bench/baseline.json`):
  - Real-clock ref (2 clean sittings): 221.69s total, 110.84s avg (US 3-app 133.81s, G2G 2-app 87.88s).
  - 10-sitting stress bench: 152.51s avg `--fake` wall, 388.77s avg real-phone proj, 304.9 ADB cmds, 246.9 UI dumps, 304.9 spawns, 3/10 failed sittings (22/27 posts).
  - Full `pytest`: 649 passed, 7 failed (656 total, ~882s).
  - Loopback `AdbPhone` transport (40 cmds): 1071.8ms (26.80 ms/cmd), 40 spawns, persistent=False.
  - Startup (`TouchSynthesizer` + `popups`): cold 198.7ms, warm 11.5ms.
  - Upload Sandwich audit: 22.0 min intended dwell + 12.0 min redundant poster `engage()`, 7 `force_stop`s.
- Shared swarm lock pinned to `C:\Users\child\AppData\Local\Temp\perf-swarm-bench.lock`.

## Next steps
1. Fix all 7 baseline pytest failures and 3 stress-suite production reliability bugs (0 failures).
2. Implement persistent ADB server TCP socket (`127.0.0.1:5037`) + component/SDK/UID caching in `adb.py` / `media.py` / `upload_watch.py`.
3. Eliminate redundant UI dumps & Guard 0 calls in `recovery.py` and all 3 posters.
4. Replace blind fixed sleeps with adaptive event-driven polling across TikTok, IG, YT, `cli.py`, `leakcheck.py`, `clip.py`, `upload_watch.py`, `vpn.py`, `spaces.py`.
5. Batch shell commands safely (`permissions.py`, `vpn.py`, `upload_watch.py`, `spaces.py`, `timezone.py`, `media.py`) with sentinel/capability fallback.
6. Fix Upload Sandwich double-engage & `already_open` continuity in `sitting.py`, cache dataset index in `touch_model.py`, overlap FFmpeg sanitize with phone prep.
7. Re-run exact benchmark + full `pytest` under shared lock, push `perf/explore-robotapp`, open exploration PR (do not merge).

## Open problems
- 7 baseline pytest failures + 3 production stress-bench failures documented in `docs/perf-baseline.md`.
- Note for ClipMaker/CustomBrowser: none yet (`data/status.json` contract unchanged).

## Decisions and lessons (keep)
- Use base Python 3.12 + `PYTHONPATH=<worktree>;<main>/.venv/Lib/site-packages` + `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` + local `tmp_pytest` dir (avoids sandbox temp-dir issue).
- Persistent ADB socket must guard against touching real host `:5037` during tests (`subprocess.run is _ORIG_SUBPROCESS_RUN` and not `PYTEST_CURRENT_TEST`, unless explicit `adb_port` passed).
- Never weaken stealth dwell, `publish_latch`, journal one-claim, CAPTCHA/heat/battery guards, or 06:00-10:00 WIB window.

## Where to look
- Benchmark script: `tools/perf_bench.py`
- Baseline report: `docs/perf-baseline.md`

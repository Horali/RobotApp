# RobotApp Performance & Reliability Baseline (`--fake` ONLY)

- **Branch:** `perf/explore-robotapp`
- **Base commit:** `ee0ef2d`
- **Measured at:** `2026-12-10 11:25 WIB`
- **Benchmark command:** `python -u tools/perf_bench.py --json-out tmp_bench/baseline.json` (holding shared lock `C:\Users\child\AppData\Local\Temp\perf-swarm-bench.lock`)
- **Safety:** 100% `--fake` / local loopback only. Zero real `adb` calls to physical devices, zero `.env` or secret reads.

## 1. Headline Baseline Summary

| Metric | Baseline | Target |
| --- | ---: | ---: |
| Real-clock reference avg/sitting (2 clean sittings, no sleep mocking) | **110.84 s** (US 3-app: 133.81 s, G2G 2-app: 87.88 s) | <= 33.25 s (>= 70% less) |
| 10-sitting stress suite avg/sitting (`--fake` wall) | **152.51 s** | <= 45.75 s (>= 70% less) |
| 10-sitting stress suite avg/sitting (real-phone projected) | **388.77 s** | <= 116.63 s (>= 70% less) |
| 10-sitting stress suite reliability | **3/10 failed sittings (30.0%)**, 22/27 posts | **0/10 failed (0%)**, 27/27 posts |
| Full `pytest` suite | **649 passed, 7 failed** (656 total, ~882 s) | **0 failed** |
| Avg ADB commands / sitting | **304.9** | minimize via batching + caching |
| Avg UI hierarchy dumps / sitting | **246.9** | minimize redundant dumps |
| Avg `adb.exe` subprocess spawns / sitting | **304.9** | ~1.2 (pushes only; persistent socket for shell) |
| Loopback `AdbPhone` transport (40 shell cmds) | **1071.8 ms** (26.80 ms/cmd, 40 spawns) | persistent socket, 0 spawns |
| Startup (`TouchSynthesizer` + `popups.load_rules`) | **cold 198.7 ms / warm 11.5 ms** | warm < 1 ms |
| Upload Sandwich audit (3-app US sitting) | **22.0 min intended + 12.0 min redundant poster `engage()`**, 7 `force_stop`s | **0.0 min redundant**, keep 22.0 min intended |

## 2. Real-Phone Cost Model & Projected Breakdown (Per Sitting Avg)

Cost parameters grounded in Infinix X6815D Wi-Fi ADB measurements:
- `adb.exe` subprocess spawn: `45 ms` vs persistent ADB server socket (`127.0.0.1:5037`): `3 ms`
- Shell round-trip: light `90 ms`, medium `180 ms`, heavy `350 ms`, incremental batched subcommand `22 ms`
- UI hierarchy dump: `650 ms`; UI action: `85 ms`; physical 20 MB Wi-Fi clip push: `4000 ms` (invariant)
- Physical app cold-start render floor: `3.2 s` per cold start (prevents cheating by zeroing fake launch sleeps)

| Component | Baseline Projected Avg/Sitting | Share |
| --- | ---: | ---: |
| UI dumps + UI actions (246.9 dumps) | **165.1 s** | 42.5% |
| Orchestration sleeps / cold-start floor | **151.9 s** | 39.1% |
| ADB shell round-trips (304.9 cmds) | **52.6 s** | 13.5% |
| `adb.exe` subprocess spawns (304.9 spawns) | **13.7 s** | 3.5% |
| Physical media push (~20 MB/clip) | **4.8 s** | 1.2% |
| Python CPU overhead | **0.6 s** | 0.2% |
| **Total projected real-phone sitting (excl. stealth dwell)** | **388.77 s (~6.5 min)** | **100%** |

## 3. Per-Stage Breakdown (10-Sitting Average)

| Stage | Wall (`--fake`) | ADB Cmds | UI Dumps |
| --- | ---: | ---: | ---: |
| `startup_tz` | 0.01 s | 11.0 | 0.0 |
| `space_switch` | 2.10 s | 8.7 | 0.0 |
| `vpn_leakcheck` | 2.31 s | 23.1 | 2.2 |
| `media_prep` | 0.00 s | 13.2 | 0.0 |
| `post_instagram` | 21.94 s | 51.1 | 47.8 |
| `post_tiktok` | 41.18 s | 79.4 | 85.3 |
| `post_youtube` | 63.07 s | 65.5 | 85.8 |
| `upload_watch` | 21.20 s | 41.2 | 25.8 |
| `cleanup` | 0.70 s | 11.7 | 0.0 |

## 4. Per-Scenario Stress Results (10 Sittings)

| Scenario | User | Wall (`--fake`) | Real-Phone Proj | ADB | UI Dumps | Posts | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `01_us_clean_3app` | 10 | 133.75 s | 376.5 s | 327 | 250 | 3/3 | OK |
| `02_g2g_clean_2app` | 0 | 87.84 s | 246.1 s | 203 | 165 | 2/2 | OK |
| `03_us_vpn_wake_and_popups` | 10 | 148.78 s | 397.9 s | 338 | 256 | 3/3 | OK |
| `04_us_focus_play_disabled_next` | 11 | 157.24 s | 415.4 s | 346 | 266 | 3/3 | OK |
| `05_us_adb_drop_screen_reconnect` | 11 | 108.43 s | 298.8 s | 279 | 189 | 2/3 | **FAIL** (IG crash on transient u2 disconnect) |
| `06_g2g_wifi_noise_live_escape` | 0 | 111.33 s | 284.1 s | 203 | 187 | 2/2 | OK |
| `07_us_chooser_ownreel_private_flip` | 12 | 144.74 s | 389.5 s | 329 | 252 | 3/3 | OK |
| `08_us_multi_video_chrome_paste` | 10 | 160.15 s | 432.4 s | 353 | 274 | 2/3 | **FAIL** (YT link not readable w/o Chrome paste fallback) |
| `09_us_slow_ui_settle` | 12 | 366.56 s | 733.5 s | 411 | 411 | 0/3 | **FAIL** (IG editor double-Next, TT share-sheet race, YT View channel single read) |
| `10_g2g_repeat_and_publish_latch` | 0 | 106.23 s | 313.5 s | 260 | 219 | 2/2 | OK |

## 5. Baseline Reliability Defects Found

### A. Baseline `pytest` Failures (7 / 656)
1. `tests/test_instagram_flow.py::test_the_reel_flow_walks_instagram_screens_and_stops_before_share` — `_back_to_feed()` taps bottom-nav `Home` before `back`; `ScriptedScreen` lacks `("profile", "Home")` and asserts `["Profile", "back", ...]`.
2. `tests/test_instagram_flow.py::test_an_older_build_still_walks_the_reel_sheet` — same `_back_to_feed()` mismatch.
3. `tests/test_instagram_flow.py::test_read_link_does_not_dismiss_share_sheet_and_falls_back_to_share_button` — real production bug: `PROFILE` matches `"Following"` on `HOME`, so `instagram.py:1313` skipped tapping `Profile` when starting from `home`.
4. `tests/test_instagram_flow.py::test_link_read_retries_after_engage_when_reel_still_uploading` — `UploadingScreen` displays `"Reel uploading…"` before `Share` is ever pressed, triggering the Dec 8 resumed-upload guard before Share.
5. `tests/test_stealth_env.py::test_timezone_stops_all_running_secondary_spaces_before_flip` — after `to_us()` stops user 10 (clearing `running` in `FakePhone.user_rows`), setting `phone.current = 10` leaves user 10 unmarked in `cmd user list`, so `stop_secondary_spaces()` skips `stop_user(10)`.
6. `tests/test_tiktok_input_driver.py::test_tiktok_post_starts_driver_before_launch_and_routes_every_touch_via_driver` — time-of-day flake outside `06:00-10:00 WIB`: test mocks `engage.in_window = True`, but `_wall_remaining()` still computes `10:00 - now = 0.0 s` when `build_mode()` is False.
7. `tests/test_touch_model.py::test_eval_live_jsonl_uhid_size_zero_schema` — `tools/eval_input_fidelity.py` imports `lightgbm` at module top-level and only checks worktree-local `data/detect/ml-site` (missing in git worktrees).

### B. Production Stress-Suite Failures (3 / 10 Sittings)
1. **Transient screen disconnect crash (`05_us_adb_drop_screen_reconnect`):** `StepRunner._guard()` / `_settle()` and poster `_guard_no_prior_publish()` call `screen.elements()` outside Guard 0.5 recovery, crashing instead of calling `reconnect_screen`.
2. **YouTube Android 13 clipboard gap (`08_us_multi_video_chrome_paste`):** `YouTubePoster._read_link()` lacks `clip.paste_in_chrome` fallback when direct clipboard returns `None` and Search button is absent.
3. **Slow UI transition races (`09_us_slow_ui_settle`):**
   - `InstagramPoster._editor_to_caption()` double-taps `Next` while transitioning off `new_post`.
   - `TikTokPoster._read_link()` / `_tap_share()` does not check if `SHARE_SHEET` already opened before retrying `Share`.
   - `YouTubePoster._read_link()` reads `elements()` only once after `View channel` and crashes on legacy fallback if channel Shorts are still loading.

## 6. Lucid Stealth vs Machine Overhead Distinction

- **Machine / orchestration overhead (optimize aggressively):**
  - 304.9 `adb.exe` subprocess spawns -> persistent ADB server TCP socket (`127.0.0.1:5037`) with clean fallback + `_relink`.
  - 246.9 UI dumps/sitting (4 wasted dumps per `StepRunner.run()` step + duplicate reads in `_pick`, `_open`, `_read_link`, `dismiss_chrome_intro`) -> reuse snapshots, skip `_settle` when signature is `None`.
  - 151.9 s of blind fixed `time.sleep(1.5..8.0)` across app launch, screen transitions, `enter_space`, `leave_space`, `vpn_check`, `upload_watch`, `clip.paste_in_chrome` -> event-driven adaptive polling.
  - Sequential single-command shell calls (`grant_all`, `vpn_state`, `upload_watch`, `spaces`, `timezone`, `media`) -> batched shell round-trips + per-sitting immutable metadata caches (`resolve-activity`, `sdk`, `uids`, `grant_all`).
  - Redundant `engage()` double-run under Upload Sandwich (12.0 min duplicate dwell + cold-restarting an app just pre-browsed) -> skip redundant poster internal `engage()` when `sitting.post_stay_minutes[1] > 0`, and reuse already-open app after `pre_browse`.
- **Stealth-sensitive humanizer timings (DO NOT weaken):**
  - Intended Upload Sandwich pre-browse (3-5 min first app, 2-4 min later apps) and post-stay (3-5 min) stays 100% intact (22.0 min/3-app sitting).
  - Touch trajectory synthesis (`touch_model.py`), bimodal feed watch dwell (`engage.py`), `publish_latch`, journal one-claim, CAPTCHA/heat/battery hard stops, and `06:00-10:00 WIB` guard remain 100% intact.

# RobotApp Performance & Reliability Exploration Results

Branch: `perf/explore-robotapp`
Mode: `--fake` and local loopback mock transport only (no physical phone touched)
Baseline report: `docs/perf-baseline.md` (`b674da0`)
Benchmark command: `python -u tools/perf_bench.py --json-out tmp_bench/final.json` (shared lock: `C:\Users\child\AppData\Local\Temp\perf-swarm-bench.lock`)

## Target Verification Summary

| Metric | Baseline (`b674da0`) | Final (`4b87798`) | Reduction / Speedup | Target | Met |
|---|---:|---:|---:|---:|:---:|
| Real-clock reference avg/sitting (2 clean sittings, no sleep mocking) | 110.84 s (221.69 s total) | **3.47 s** (6.94 s total) | **-96.9% (31.9x)** | >= 70% less (<= 33.25 s) | YES |
| Real-clock US 3-app (`01_us_clean_3app`) | 133.81 s | **4.13 s** | **-96.9% (32.4x)** | <= 40.14 s | YES |
| Real-clock G2G 2-app (`02_g2g_clean_2app`) | 87.88 s | **2.81 s** | **-96.8% (31.3x)** | <= 26.36 s | YES |
| 10-sitting stress `--fake` wall avg | 152.51 s | **8.00 s** | **-94.8% (19.1x)** | >= 70% less (<= 45.75 s) | YES |
| 10-sitting honest real-phone projected avg | 388.77 s | **104.00 s** | **-73.2% (3.74x)** | >= 70% less (<= 116.63 s) | YES |
| 10-sitting stress reliability | 3/10 failed (22/27 posts) | **0/10 failed (27/27 posts)** | **100% pass** | 0 failed | YES |
| Full `pytest` suite | 649 passed, 7 failed (656 total, ~882 s) | **665 passed, 0 failed** (~440 s) | **0 failed (~2.0x faster)** | 0 failed | YES |
| Real `AdbPhone` loopback transport (40 shell cmds) | 1071.8 ms (26.80 ms/cmd, 40 spawns) | **48.2 ms (1.21 ms/cmd, 0 spawns)** | **-95.5% (22.2x)** | persistent | YES |
| Warm startup (`TouchSynthesizer` + `popups`) | 11.5 ms | **2.2 ms** | **-80.9% (5.2x)** | — | YES |
| Upload Sandwich redundant poster `engage()` | 12.0 min (3 extra calls) | **0.0 min (0 extra calls)** | **-100%** | keep 22.0 min intended | YES |
| Upload Sandwich `force_stop`s (3-app US) | 7 | **4** | **-42.9%** | — | YES |

## Honest Real-Phone Projected Breakdown (10-Sitting Avg)

| Component | Baseline | Final | Delta |
|---|---:|---:|---:|
| ADB shell round-trips | 57.5 s (304.9 cmds) | **28.9 s** (128.2 cmds) | **-49.7%** (-58.0% cmds) |
| Subprocess spawns | 12.2 s (304.9 spawns) | **0.4 s** (1.2 spawns) | **-96.7%** (-99.6% spawns) |
| UI XML hierarchy dumps | 161.3 s (246.9 dumps) | **56.0 s** (79.9 dumps) | **-65.3%** (-67.6% dumps) |
| Orchestration sleeps + cold-start floor | 153.0 s | **13.2 s** | **-91.4%** |
| Media push transfer | 4.8 s | **4.8 s** | 0% (unchanged wire size) |
| **Total projected real-phone sitting** | **388.77 s** | **104.00 s** | **-73.2% (3.74x)** |

Note: `COLD_APP_START_S = 3.2 s` floor per cold `force_stop + start_app` remains enforced in the projection even when blind launch sleeps are replaced with adaptive polling.

## Per-Stage Averages (10-Sitting Suite)

| Stage | Baseline Wall / ADB / UI | Final Wall / ADB / UI |
|---|---:|---:|
| `startup_tz` | 1.02 s / 14.4 / 0.0 | **0.03 s / 6.2 / 0.0** |
| `space_switch` | 4.02 s / 17.6 / 0.0 | **0.17 s / 6.6 / 0.0** |
| `vpn_leakcheck` | 7.91 s / 19.3 / 6.9 | **0.09 s / 10.0 / 0.7** |
| `media_prep` | 0.60 s / 22.1 / 0.0 | **0.02 s / 9.4 / 0.0** |
| `post_instagram` | 24.49 s / 36.1 / 46.5 | **1.23 s / 17.4 / 18.2** |
| `post_tiktok` | 40.31 s / 60.4 / 65.7 | **3.92 s / 31.5 / 24.8** |
| `post_youtube` | 64.96 s / 47.4 / 73.1 | **1.42 s / 25.3 / 27.0** |
| `upload_watch` | 9.18 s / 51.4 / 54.7 | **1.13 s / 13.2 / 9.2** |
| `cleanup` | 0.02 s / 36.2 / 0.0 | **0.01 s / 8.6 / 0.0** |

## Ranked Wins

1. **Adaptive event-driven polling + notification-first `upload_watch` across all 3 platforms & CLI (`bbcb47d`)**: Replaced blind `sleep(1.0..8.0)` waits across `ui.py`, `leakcheck.py`, `clip.py`, `cli.py`, and all three posters (`instagram.py`, `tiktok.py`, `youtube.py`) with `poll_adaptive()` backoff, and switched active upload watching to lightweight batched `dumpsys notification + netstats` with 10 s UI refresh instead of dumping XML every second. Cut projected sleeps/cold floor by 91.4% and `upload_watch` dumps from 54.7 -> 9.2.
2. **UI XML snapshot reuse & `StepRunner` handoff (`fa3a0e1`, `bbcb47d`)**: Eliminated duplicate `StepRunner._guard()`/`_settle()` dumps, added `last_seen` / `before_seen` / `note_seen()` fresh-snapshot handoffs across consecutive steps, reused `wait_for()` and `dismiss_keyboard_safely()` results, and removed `dumpsys battery` spam inside `instagram._open()`. Cut UI XML dumps from 246.9 -> 79.9 (-67.6%, saving 105.3 s real-phone time).
3. **Persistent interactive ADB daemon TCP socket + batched shell + metadata caches (`ed64929`, `4b87798`)**: Replaced per-command `adb.exe` subprocess spawning with a persistent `127.0.0.1:5037` interactive `shell:` socket with sentinel framing, auto-reconnect on drop, `shell,v2:` and `subprocess.run` fallback, plus `batch_shell()` across `permissions.py`, `media.py`, `upload_watch.py`, `vpn.py`, `spaces.py`, `timezone.py`, `recovery.py`, and `cli.py`, plus `start_app` component, `ro.*` prop, SDK, media URI, and package UID caches. Cut spawns by 99.6% (304.9 -> 1.2), ADB commands by 58.0% (304.9 -> 128.2), and loopback shell latency 22.2x.
4. **Zero-failure cross-platform reliability hardening (`fa3a0e1`, `bbcb47d`, `4b87798`)**: Fixed all 7 baseline pytest failures and all 3 stress-bench failures (plus mid-upload `u2` disconnect): Guard 0.5 recovery on transient `screen.elements()` drops across `StepRunner` + `_wait_shared`/`_wait_uploaded`/`_open`/`_read_link`, IG `_on_profile_page()` no longer confuses Home's `"Following"` tab with Profile, YT secondary-space `paste_in_chrome` fallback, TikTok late `SHARE_SHEET` check, and `stop_secondary_spaces` stopping `prev_user`.
5. **Upload Sandwich continuity, parallel FFmpeg sanitization & touch index cache (`f2cbc0b`)**: Eliminated duplicate legacy poster `engage()` when `post_stay_minutes` is active (saves 12.0 min redundant dwell per 3-app sitting while keeping all 22.0 min intended Upload Sandwich dwell), passed `already_open=True` after `pre_browse` (cuts 3 unnecessary `force_stop` + cold restarts), overlapped laptop-side `sanitize_video_for_upload()` with phone prep via `ThreadPoolExecutor`, and cached `TouchSynthesizer` dataset indices (warm startup 11.5 ms -> 2.2 ms).

## Failed / Adjusted Experiments & Lessons

- **Adding `elements=` kwargs to poster internal methods (`_pick_video`, `_tap_exact`, `_tap_nav`, `_open_gallery`)**: Broke test subclasses/monkeypatches (`test_tiktok_double_publish.py`, `test_post_once.py`, `test_upload_watch.py`, `test_tiktok_handle_check.py`) that override those methods with original signatures. Resolved by keeping all original method signatures intact and passing fresh snapshots through `_cached_elements` + `getattr` guards.
- **Reusing Profile snapshot into TikTok `pick video` step**: Prevented `PlayScreen` in `test_tiktok_recovery.py` from triggering on the 2nd Profile read. Removed `reuse_seen=True` on `pick video` so `check handle` -> `pick video` reads fresh.
- **Unpacking `fore_app()` as `(pkg, activity)` in `instagram._open()`**: `fore_app()` returns `(package: str, user_id: int)`, caught immediately by the stress bench (`AttributeError: 'int' object has no attribute 'lower'`). Fixed to read `focused_window()` only when not on HOME.
- **Capping `dismiss_chrome_intro()` empty-screen timeout to 1.5 s**: Broke `test_late_chrome_notification_prompt_is_dismissed` where Chrome returns `[]` for 6 s before the prompt arrives. Kept full `timeout_s` on empty screens while still returning immediately (0 ms) on non-empty normal Chrome screens.
- **Returning `None` on first persistent-socket EOF in `_shell_via_persistent`**: Caused fallback to `shell,v2:` on transient socket drops instead of reconnecting the persistent shell. Added 1-retry auto-reopen when `was_open` is True, verified by `test_adb_persistent_shell_zero_spawns_and_self_heals_on_drop`.

## Stealth & Safety Boundary Audit

- **Unchanged hard safety boundaries**: `publish_latch` and journal `claim_press` one-claim enforcement, CAPTCHA/2FA/password/logged-out Guard 0 stops, `unsure_after_post` force-stop protection, 06:00-10:00 WIB posting window, battery/heat stops, `stuck_100_s` and stall detection, and `data/status.json` ClipMaker contract are all 100% preserved.
- **Honest humanizer / stealth posture**: Zero stealth dwell timings, swipe curves, or keystroke profiles were shortened or removed. Upload Sandwich preserves 100% of its intended 22.0 min pre-browse + post-stay dwell while removing only the unintended duplicate 12.0 min poster `engage()` call and unnatural mid-session `force_stop` restarts. Fewer `uiautomator2` XML dumps during upload also reduce AccessibilityService footprint on social apps.

## Cross-Repo Notes (ClipMaker / CustomBrowser)

- No changes required in ClipMaker or CustomBrowser; the `data/status.json` and `Sitting` JSON contracts remain 100% backwards compatible.

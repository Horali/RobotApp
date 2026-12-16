# NSF2 Deep Code Review (Ranked) — Cycle 12

Reviewed branch: `explore/nsf2-integration` (`7a3b285`, combining `niche-seed-feed-2` `fddd6a7`, `nsf2-fixes` `cdc1dd5`, `nsf2-youtube` `84f3005`, `nsf2-robustness` `5d0cde9`, `niche-image-check` `f524583`) vs `origin/main` (`fd2f2fa`).
Cycle 12 delta: `nsf2-fixes` (`db8b175`, `cdc1dd5` — closed `C1` `tap_xy` no-retry and all `13` prior `nsf2-fixes` test failures), `nsf2-youtube` (`1a239ed`, `84f3005` — closed `H-C3-4` OCR tests, added GMS Help overlay recovery & `scale=1.0` Shorts OCR), and `niche-image-check` (`28b100d`, `fa8feaf`, `f524583` — closed `M-C10-3`, `M-C10-4`, `VisionScreen` timeouts, `"captcha"` token, and Cycle 10 LOW notes; `+788` lines of regression tests).
Full pytest result (base Python 3.12): **`2164 passed, 3 failed, 0 skipped`** (`2167` total, `22m 01s`; down from `18` failures in Cycle 11 to `3`, with **`0` failures** on `nsf2-fixes`, `nsf2-youtube`, `nsf2-robustness`, and `niche-image-check`).
Review date: `2026-12-16 15:52 WIB`. Every finding below was verified directly in the source files.

---

## PM Action Matrix by Branch (Zero-Overlap Fix Dispatch)

| Branch / Thread | Failing Tests (`3` total) | Open CRITICAL Blockers | Top Open HIGH Blockers |
| --- | --- | --- | --- |
| **`explore/niche-seed-feed-2`** (`RobotApp-nsf2`) | `3`: `tests/test_nsf2_route_integration.py` (3 tests fail after `test_nsf2_cleanup_integration.py:57` reloads `nichebench`, breaking `youtube.py:681` `_uses_guarded_screen`) | **`C-N1`** (`recovery.py:66-76,182` strips `:id/title`/`:id/desc` across ALL 4 Guard 0 wordlists — still open after `7b3147e`), **`C3`** (`nsf2_evidence.py:150` drops `creator_handle`/`niche_extract`), **`C5`** (`playback_proof.py:1104,1146` `driver.sleep` leak), **`C7`** (`creators.py` GTA 6 Clips leak via `extra_keywords`/`learned_handles`), **`C8`** (`feed_enrich.py` SystemUI blind on `U2Screen` + pre-tap ads/LIVE), **`C9`** (`ProbeDriver` writes `data/learned_creators.json` + `_read_store()` wipe), **`C11`** (YT blank-grid recovery missing `seed_profile` + double events) | **`H-C11-1`** (`recovery.py:152` reads only `batched[1].splitlines()[0]`, missing `mFocusedWindow=ChallengeActivity` when line 0 is `mCurrentFocus=null`), `H-N1` (1-edit OCR `sololive`/`HaloLive`/`ironhouse`/`ytuber_clips`, `d->ol`, `vallure`), `H-N9` (`feed_enrich` swallows `write_guard`/`search_guard` + `remaining_items` starves 10–20 feeds), `H-N10` (YT CTA watermark on primary creator + 1-char `@9`), `H1`/`H2` (`creators.py` & `niche_extract.py`), `H8` (`extract_player_time_s` `None` on real YT Shorts + looping clips), `H11` (3-app `same_creator=False` caption leak), `H13` (`out.mkdir()` before lock), `H17`/`H18` (`youtube_route.py` blank-Litho & 22/34 hyphenated titles), `H20`–`H25` |
| **`explore/nsf2-fixes`** (`RobotApp-nsf2-fix`) | **`0`** (all `13` prior failures FIXED in `db8b175` + `cdc1dd5`!) | **`C2`** (`WatchEvidence` stays hooked during post-seed `sample_probe_feed`), **`C4`** (`base.py:1197-1231` wall-clock credits VPN/Play-sheet stalls + screencap before `check_environment()`), **`C6`** (`niche_writes.py` bypasses `engage_after_s`, Day-1 follow ban, `is_own_account` for non-`vtubers` brands), **`C10`** (remaining: `tiktok.py:350,421`, `base.py:1304,1439` `_feed_fingerprint`, `nichebench.py:2276,2339`) — **`C1` `tap_xy` CLOSED** | **`H-C12-1`** (`nichebench.py:1843-1855` `_mkdir_with_retry` returns uncreated path on final `FileExistsError`), **`H-C12-2`** (`nichebench.py:2276` & `tiktok.py:421` swallow fatal stops), **`C-C3-2` residual** (`base.py:1019-1033` `_dismiss_foreign_pip` fails open on empty `dumpsys notification` & misses `"Sharing to Reels"` / `unsure_after_post`), **`H-N2` residual** (`first_post.py:535-628` `refresh_feed_tab` fail-open empty `fore_app()`, unchecked pre-loop Backs, Launcher strand), `H5`, `H6`/`H7`, `H9`, `H19`, `H26`, `H27`/`H28` |
| **`explore/nsf2-youtube`** (`RobotApp-nsf2-yt`) | **`0`** (both prior `H-C3-4` OCR test failures FIXED in `1a239ed`!) | **`C-C10-2`** (`youtube.py:432-437` `_with_optional_ocr` swallows `OutsideWindow`/`LockHeld`/`AdbLinkLostError`/`RobotError` and re-touches phone + `probe_device.py:1021` bare `except Exception`), **`C11`** (shared with `niche-seed-feed-2`: YT blank-grid recovery missing `seed_profile` + double events), **`C12`** (`YouTubeWarmup.run()` never verifies `spec.account_handle`), **`C10`** (`youtube.py:299,341,672,2908,3058`) | **`H-C12-3`** (`youtube.py:2685-2807` `_open_channel_filter` zero `check_environment()`/deadline checks, broad `com.google.android.gms:`, no GMS Help check on `"Search filters"`), **`H-C11-1`** (`recovery.py:152` `mCurrentFocus=null`), `H-C10-8` (`youtube.py:422-428` `safe_filter` drops `force_ocr=True`), `H-C3-1` (partial: `base.py:923` `timeout=1.0` `mCurrentFocus` + caption false-trigger; fatal stops now CLOSED), `H10`, `H16`, `M-C11-1`, `M-C3-1` (`ui.py:655-670` top-40% crop hides upper CAPTCHA/ads) |
| **`explore/nsf2-robustness`** (`RobotApp-robust`) | **`0`** (live `robust_tt_3` passed `10:04 WIB`, `5d0cde9`) | **`C-N2`** (`popups.py:410-436` `android:id/content` matches 45/45 real XML dumps -> 100% pass-through + direct ADB tap), **`C-N3`** (`input_driver.py:218,262-264` `bufsize=1` flushes before `dispatched=True` + `ui.py:818` `long_press` `retries=1`), **`C-N5`** (`probe_device.py:961,1251-1266,1371-1384` `_OCR_LOOKALIKE_TRANS` + YT OCR overwriting confirmed wrong handle), **`C10`** (`recovery.py:152,158-172,339-355,425-482` `stage_2d` zero fatal-guard checks; `vpn.py:344-455,934-1266`) | **`H-C11-1`** (`recovery.py:152` `mCurrentFocus=null` parity with `9a6e688`), `H-C3-3` (`adb.py:227-235,481,526` `_MUTATING_ADB_SHELL_RE` gaps + `TimeoutError` replay), `H-N4` (`cli.py:823-830` `setup_vpn` `finally:` outside `_phone_cleanup`), `H-N5` (`adb.py:201-204,569-628` `_shell_via_socket_once` replay + v2 EOF=0), `H-N6` (`vpn.py` tight-deadline floors), `H-N7` (`reconnect.py` Samsung denylist gaps), `H-N8` (`window.py:384-400` 64-bit `ctypes`), `H14` (`probe_recovery._stop_user11_verified` fail-open + `open_pinned_usb_phone` hardware verify), `C-N4` (`ui.py` `_stroke_dispatched` on swipe/drag + `press_back` `retries=1`) |
| **`explore/niche-image-check`** (`RobotApp-imgcheck`) | **`0`** (`33/33` `test_niche_image.py` pass; default OFF) | **0 OPEN CRITICALs** (default-OFF, zero-network, GTA 6 block, `learned_creators.json` isolation, `WindowGuard`, and `VisionScreen` `<=8s` capture timeout all VERIFIED) | **`H-N3 #2` (partial)** (`tools/nsf2_evidence.py:324-335` allows `phase="search_stream"` + `image_reason` inside `kind=="seed"` runs), **`H-C10-5` (partial)** (`niche_image.py:1077-1171` active-player `vision:ocr` subtitles & YT Shorts Litho `resource_id=""` captions still raise `NonRecoverableStop`), **`H-C10-3` (partial)** (`niche_image.py:1211-1236,1315-1341` batched guard breaks on first `FOC` line, misses ANR/system overlays & matches `mLastResumedActivity`), **`M-C10-5` (partial -> HIGH)** (`cli.py:2522-2527,2575` swallows plain `NeedsHuman` & `stop.kind` `AttributeError` + `nichebench.py:2276` bare catch) |

---

## 0. Cycle 1–11 -> Cycle 12 Resolution Tracker

| Finding ID | Status | Summary |
| --- | --- | --- |
| **H3** (`U2Screen._rebind_u2` dead-device pin) | **FIXED** | `ui.py:401-505` (`explore/nsf2-robustness`). |
| **H12** (`PhoneLock` 30m lease expiry on >30m probes) | **FIXED** | `nichebench.py:2381-2385` (`483c4d6`) sets `until = opened_at + max(30, minutes + 10)`. |
| **H15** (IG early follow exit before verified target) | **FIXED** | `instagram.py:1259-1283` (`4d2f3cb`). |
| **H26 (`NSF2_MAX_START_C=nan`)** | **FIXED** | `nichebench.py:2454-2458` (`483c4d6`) validates `math.isfinite` and `> 0`. |
| **Main #3 (`cmd_setup_next` `int` vs `set[str]`)** | **FIXED** | `cli.py:1143-1144` (`9a6e688`) uses `busy_users = {s["user_id"] ...}` and deletes dead `free`/`taken`. |
| **Main #3 (`adb.py:focused_window` `=null` line 0)** | **FIXED** | `adb.py:1070-1076` (`9a6e688`) skips lines ending in `=null`. |
| **Main #4 (`U2Screen` missing entry `guard.check`)** | **FIXED** | `ui.py:1093-1275` (`9a6e688`) guards `clear_field`, `press_back`, `hide_keyboard`, `swipe_up`, `size`, `clipboard`, `focused_text` and re-raises `_is_fatal_guard_error` on `swipe_curve`/`swipe_up`/`drag`. |
| **H-N11 (robustness test breaks)** | **FIXED** | `709c4c0` fixed all 5 Cycle 2 robustness test breaks (`test_adb_persistent_socket`, `test_login_flow`, `test_nsf2_cleanup_integration`, `test_step_runner_perf`, `test_youtube_you_tab`). |
| **H-N3 #1/#3/#4 (`niche-image-check` post-watch, `search_stream`, DCL)** | **FIXED** | `8bc0106`, `7c86f1a` (`explore/niche-image-check`) preserved `image_reason` across TT/IG/YT/`organic_feed`/`base.py`, guarded `search_stream.py:123-157`, and switched `_ensure_stage1`/`_ensure_stage2` to atomic frozen state objects. (`H-N3` #2 `tools/nsf2_evidence.py` `unbacked_credit` on `search_stream` remains OPEN.) |
| **Cycle 2 Medium #1, #3, #4 (`niche-image-check` tag audit, captionless drop, pinned weights)** | **FIXED** | `8bc0106`, `7c86f1a` audited all 2,751 `category=4` WD-v3 tags, kept captionless image-rescued items (minor ID-collision side effect in `M-C10-4`), and pinned 40-char commit SHAs + 64-char SHA-256 verification with zero-network cached skip. |
| **C1 (`U2Screen.tap_xy` no-retry & `nsf2-fixes` test parity)** | **FIXED (Cycle 12)** | `db8b175` aligned `nsf2-fixes` with `nsf2-robustness` (`ui.py:758-804` never retries dispatched taps); `test_nsf2_batch_c_resilience.py:133-139` now asserts `click == 1` + `RemoteDisconnected` raised. (`input_driver.py` `C-N3` `bufsize=1` and `long_press` `retries=1` stay open on `nsf2-robustness`.) |
| **H-C3-4 (`2` YouTube Shorts OCR test breaks)** | **FIXED (Cycle 12)** | `1a239ed` (`explore/nsf2-youtube`) omits `y_range` when `None` (`ui.py:746`) and fixes `U2Screen.__new__` test `.guard`; both tests now pass. |
| **M-C10-3 (`U2Screen` frame cache invalidation & reuse)** | **FIXED (Cycle 12)** | `28b100d` (`explore/niche-image-check`) invalidates `last_frame` on every mutating `U2Screen` action and reuses fresh pre-crop OCR frames (`ui.py:623-1226`, `niche_image.py:1391-1410`). |
| **M-C10-4 (captionless image-rescued IDs & clean `caption`/`text`)** | **FIXED (Cycle 12)** | `fa8feaf` uses `img:<dhash>` / SHA-256 IDs with zero `"image:"` leakage into `caption`/`text` across `first_post.py`, `organic_feed.py`, and `nichebench.py`. |
| **Cycle 10 `niche-image-check` LOW notes & `H-C3-2` caption `"Reply"`** | **FIXED (Cycle 12)** | `28b100d`/`fa8feaf` restored `henya_the_genius`, snapshotted immutable stage states against `close()`, checked `own_handles` on `creator` & `match_creator`, and chained IG on post-watch `matched`; `db8b175` added `_is_ig_comments_sheet()` (new ID typo tracked as `M-C12-1`). |
| **H-C3-1 (`_recover_focus_and_os_overlays` fatal stops), `C-C3-2`, `H-N2`, `H-N11`, `H-C10-3..6`, `H-N3 #2`, `M-C10-5`** | **PARTIAL (Cycle 12)** | Major portions fixed in `db8b175`, `cdc1dd5`, `84f3005`, `28b100d`, `fa8feaf`; verified residual gaps documented in Cycle 12 HIGH/MEDIUM sections below (`base.py:923` `timeout=1.0`; `_dismiss_foreign_pip` empty `dumpsys notification`; `refresh_feed_tab` empty `fore_app()` & Launcher strand; `_mkdir_with_retry` final `FileExistsError`; `nsf2_evidence.py:332` `seed` + `search_stream`; `niche_image.py:1077-1341` `vision:ocr`/Litho & batched `FOC`; `cli.py:2524,2575` plain `NeedsHuman`). |
| **C-C10-1 (`base.py` VPN/PiP/battery/submit/detach fatal stops)** | **FIXED (Cycle 11)** | `781fe0d` (`explore/nsf2-fixes`) added `_is_fatal_stop(exc)` (`base.py:109-114`) across `check_environment`, `_dismiss_foreign_pip`, `_check_vpn`, `_resume_app_after_vpn`, `submit_search`, `watch_slice_loop`, and `nichebench.py:2193`. Remaining bare catches in `base.py:1304,1439` (`_feed_fingerprint`), `nichebench.py:2276`, and `tiktok.py:421` stay under `C10`/`H-C12-2`. |
| **C-C3-2 (`base.py:_dismiss_foreign_pip` User 0 & fatal stops)** | **FIXED (Cycle 11)** | `781fe0d` (`explore/nsf2-fixes`) added `if self.spec.user == 0: return False` (`base.py:960`) and `_is_fatal_stop(exc)` re-raise at `L1003, 1011`. |
| **C-C3-1 (`nichebench.py` `force_stop` before blackout)** | **DOWNGRADED -> MEDIUM (Cycle 11)** | `781fe0d` added `check_probe_window(now())` before `with guard.cleanup():` (`nichebench.py:2688`), closing the `05:30-10:00 WIB` blackout bypass. Remaining minor hardware-order gap tracked as `M-C11-2`. |
| **H-C10-1 (`base.py` `max_watch_s=85.0` vs `full`/`can_write`)** | **FIXED (Cycle 11)** | `781fe0d` added `effective_item_pct()` (`base.py:636-645, 742, 1285-1286, 1304`) capping denominator at short-form `max_watch_s >= 60.0` while keeping truncated `limit_s` strict and logging raw `pct` in `end_item()`. |
| **H-C10-2 (`base.py:_resume_app_after_vpn` deadline/window clamp)** | **FIXED (Cycle 11)** | `781fe0d` added `_remaining_window_s()` (`base.py:1015-1026, 1061-1068, 1087-1143`) and removed `max(0.2, ...)` overshoot; `vpn.py` internal 1.5s floors stay under `H-N6`. |
| **H-C10-7 (`cli.py:ensure_vpn` initial unreadable `vpn_state`)** | **FIXED (Cycle 11)** | `0edc2d8` (`explore/nsf2-fixes`) retries transient unreadable `vpn_state` up to `min(wait_s, 3.0)` (`cli.py:2050-2065`) before skipping wait or rebuilding; integration merge preserved `_is_fatal_adb_guard(exc)` at all 4 catch sites. |
| **H-C3-2 (`nichebench.py` IG comments-sheet swallow & `"Reply"`)** | **DOWNGRADED -> MEDIUM (Cycle 11)** | `781fe0d` re-raises fatal stops at `nichebench.py:2192-2194`; bare `e.says("Reply")` without bounds check remains MEDIUM. |
| **M-C10-1, M-C10-2, M-C10-6(a) (`clip_length.py` `:id/vxb`, `base.py` clock)** | **FIXED (Cycle 11)** | `781fe0d` ignores `0.0` buffering, requires `prev_val >= 4000.0` for wrap-loop (`clip_length.py:236-242,273,361,370,390-391`; minor restart-to-`0.0` residual in `M-C11-3`), and passes `time.monotonic() + 5.0` to `vpn_state` (`base.py:1035,1050`). |
| **C-N6 (`niche_image.py` WindowGuard/timeout/challenge guards)** | **DOWNGRADED -> HIGH (`PARTIAL`)** | `8bc0106`, `7c86f1a` removed raw `capture_frame_adb` bypass, enforced `verify()`/`guard.check()` fail-closed, clamped `screencap_bytes(timeout<=8s)`, added challenge/user/app guards, and refreshed post-expand elements. Remaining gaps tracked as `H-C10-3`, `H-C10-4`, `H-C10-5`. |
| **Cycle 2 Medium #2 (`niche-image-check` double ADB capture reuse)** | **PARTIAL** | `ui.py:702-704` caches uncropped `last_frame` before `y_range` crop; YouTube Shorts pre-OCR still double-captures and `U2Screen` tap/swipe/back do not invalidate `last_frame` (`M-C10-3`). |
| **H-N6 (`base.py` / `vpn.py` VPN recovery deadline)** | **PARTIAL** | `base.py` half now CLOSED in `781fe0d`; `vpn.py:602-767` internal `1.5s–2.5s` timeout floors remain OPEN (`explore/nsf2-robustness`). |
| **H4 (`adb.py:start_app` silent failure)** | **PARTIAL** | `483c4d6` fixed cached-component `_am_start_ok` and `if int(user) != 0:` for `pm install-existing`. Remaining: `vpn.py:693,722` cached-component parity and `adb.py:1153,1245` `saw_clean_shell` masking `AdbError`. |
| **H14 (`probe_device`/`probe_recovery`)** | **PARTIAL** | `483c4d6`/`d8c99f5`/`709c4c0` added `guard.check()` to `open_pinned_usb_phone()`, fail-closed `am get-current-user` on `AdbPhone`, `prefer_transport` for USB+mDNS, and report-preserving `finally:`. Remaining: `open_pinned_usb_phone` hardware verify and `probe_recovery._stop_user11_verified` (`L154-175`) fail-open. |
| **C-N4 (`U2Screen` swipe/drag/back)** | **PARTIAL** | `9a6e688` fixed fatal-guard propagation on `swipe_curve`/`swipe_up`/`drag`; `_stroke_dispatched` double-swipe/drag and `press_back`/`long_press` `retries=1` remain open. |
| **C-N1, C-N2, C-N3, C-N5, C-C10-2, C2–C12, H-C12-1..3, H-C11-1, H-C10-3..5, H-C10-8, H-C3-1/3, H-N1..10, H1–H28 (others)** | **OPEN** | Unfixed at `7a3b285`; Cycle 12 additions and partial residuals listed below. |

---

## 1. CRITICAL (Must Fix Before Landing on `main`)

### OPEN FROM CYCLE 10 (Cycle 11 closed `C-C10-1`, `C-C3-2`, and downgraded `C-C3-1` -> MEDIUM `M-C11-2`)

#### C-C10-2. `youtube.py:432-437` `_with_optional_ocr` swallows `OutsideWindow` / `LockHeld` / `AdbLinkLostError` / `RobotError` and re-touches the phone (`probe_device.py:1021` swallows even `SessionCutoff`/`NonRecoverableStop`)
- **Where:** `robotapp/warmup/youtube.py:421-437` (plus `657, 2854, 3004`); `robotapp/warmup/probe_device.py:1018-1027`
- **Owner:** `explore/nsf2-youtube` (`f13c574`)
- **Failure scenario:** `youtube.py:432` only re-raises `(AbortPost, NeedsHuman, NonRecoverableStop, SessionCutoff)`. None of `OutsideWindow`, `LockHeld`, `AdbLinkLostError`, or `RobotError` inherit from those four. When `safe_filter` -> `check_environment(filtered)` or `screen.elements()` hits blackout (`OutsideWindow`) or link loss (`AdbLinkLostError`), line `434` catches it as `"OCR fallback unavailable"` and executes `safe_filter(self.screen.elements())` on line `436`, issuing a second unauthorized phone read/check. Worse, `probe_device.py:1018-1022` wraps `_with_optional_ocr` in bare `except Exception: pass`, swallowing even CAPTCHA/heat stops raised inside `safe_filter`.
- **Minimal fix:** Re-raise `_is_fatal_adb_guard(exc)` plus `(AbortPost, RobotError)` in `youtube.py:432, 657, 2854, 3004` and `probe_device.py:1021, 1027`.

---

### STILL OPEN FROM CYCLES 1 & 2

- **C-N1 (`explore/niche-seed-feed-2` `42b701d`):** `robotapp/recovery.py:66-76, 156-165` strips `:id/title` and `:id/desc` across ALL apps and ALL four Guard 0 wordlists (`CAPTCHA_WORDS`, `PASSWORD_WORDS`, `CODE_WORDS`, `LOGGED_OUT_WORDS`), blinding real TikTok/IG/GMS/Android modal CAPTCHA, 2FA, password, and logged-out dialogs.
- **C-N2 (`explore/nsf2-robustness` `444fdee`):** `robotapp/popups.py:46-50, 369-375, 410-436` `_is_system_dialog_tree()` puts `"android:id/"` in `_SYSTEM_DIALOG_RES_MARKERS`, matching `<node resource-id="android:id/content">` on **45/45 real XML fixtures** (100% pass-through) and firing direct `adb shell input tap` (bypassing `GuardedScreen`) or `press_back()` on captions containing `"has stopped"` / `"not responding"` / `"get notifications"`.
- **C-N3 (`explore/nsf2-robustness` `444fdee` — Cycle 1 `C1` remaining half):** `robotapp/input_driver.py:218, 259-291, 338-368` opens `stdin` with `text=True, bufsize=1`, flushing stroke lines to the daemon *before* `dispatched = True` (`L264`). A drop mid-`write()`/`flush()` leaves `_stroke_dispatched` unset -> `execute_stroke()` retries + `ui.py:720` falls back to `u2` `_do_tap()` (up to 3 taps on `Post`/`Share`/`Upload`). Also `U2Screen.long_press()` (`ui.py:784`) still uses `retries=1`.
- **C-N5 (`explore/nsf2-robustness` `4d4e159`, `7029c2e`):** `robotapp/warmup/probe_device.py:961, 1251-1266, 1371-1384` runs `_OCR_LOOKALIKE_TRANS` (`0->o`, `1/i/|->l`, `5->s`, `8->b`) on YouTube accessibility text too, and `L1371-1384` falls back to `You`-tab OCR (up to `0.60h`) and **overwrites** a confirmed wrong accessibility handle (`@wrongaccount`) with the expected handle if any bio/header text mentions it.
- **C-N6 (`explore/niche-image-check`):** **DOWNGRADED to HIGH in Cycle 10** (`8bc0106`, `7c86f1a` closed raw `capture_frame_adb` bypass, enforced `WindowGuard`/`verify()`, bounded `screencap_bytes(timeout<=8s)`, added challenge/user/app guards, and post-expand refresh; surviving holes tracked as `H-C10-3`, `H-C10-4`, `H-C10-5` below).
- **C2 (`explore/nsf2-fixes` + `explore/niche-seed-feed-2`):** `WatchEvidence` stays hooked during post-seed `sample_probe_feed(..., watch_niche=True)` (`nichebench.py:469-492, 2245, 2295, 2600-2650, 2765-2785`), corrupting `playback_evidence.json` (`metrics_mismatch` in `nsf2_evidence.py:297-300` and conflict veto in `nsf2_metrics.py:135-144`).
- **C3 (`explore/niche-seed-feed-2`):** `tools/nsf2_evidence.py:150` `_backed_proof()` omits `creator_handle` and `niche_extract` signals, rejecting valid `WatchEvidence` credits (`@IRyS`, etc.) as `unbacked_credit`.
- **C4 (`explore/nsf2-fixes`):** `robotapp/warmup/base.py:1100, 1115-1136` wall-clock `watch_s` credits VPN / Play-sheet stalls as watched video and runs `tracker.sample(0.0)` (`screencap_bytes()`) before the first `check_environment()`.
- **C5 (`explore/niche-seed-feed-2`):** `robotapp/warmup/playback_proof.py:1093-1104, 1136-1143` permanently leaks `observed_sleep` onto `driver.sleep` whenever `capture_middle()` runs after `finally:` restored `base_sleep`.
- **C6 (`explore/nsf2-fixes`):** `robotapp/warmup/niche_writes.py:101-193` (called by `tiktok.py:1109-1114`, `instagram.py:1255-1258`) weakens write guards for **non-`vtubers`** brands (bypasses `engage_after_s`, Day-1 follow ban, `is_own_account` on likes, and 100% first-write probability). YouTube still never wires `niche_writes`.
- **C7 (`explore/niche-seed-feed-2`):** Off-limits brand `GTA 6 Clips` (`a71775cde9e44208b00c71b2be00fdce` / `gta6`) still leaks through `creators.py:527-569, 673-703` when `extra_keywords` or `learned_handles` is passed.
- **C8 (`explore/niche-seed-feed-2`):** `feed_enrich.py:30-75, 136-167, 631, 724-737` is still blind to `com.android.systemui:` overlays on `U2Screen` (no `.current`, callers pass pre-filtered `app_els`) and `instagram.py` / `tiktok.py` call `enrich_feed_niche()` before ad/LIVE checks.
- **C9 (`explore/niche-seed-feed-2`):** Live `ProbeDriver` (`nichebench.py:1721` -> `base.py:378-382`) still writes to production `data/learned_creators.json`, and `learned_creators.py:62-74` `_read_store()` wipes the entire store on read/JSON error.
- **C10 (`explore/nsf2-fixes` / `explore/nsf2-youtube` / `explore/nsf2-robustness`):** Swallowed hard stops remain in `tiktok.py:350, 421` (`except RuntimeError` -> raw `adb shell input text`, `_in_tiktok_app`), `base.py:1304, 1439` (`_feed_fingerprint`), `youtube.py:299, 341, 672, 2908, 3058`, `recovery.py:158-172, 339-355, 425-482` (`stage_2d` has zero fatal-guard checks), `vpn.py:344-455, 934-1266`, and `nichebench.py:2276, 2339`. (`base.py:912-983` `_recover_focus_and_os_overlays` is FIXED in `84f3005`.)
- **C11 (`explore/niche-seed-feed-2` + `explore/nsf2-youtube`):** YouTube `_recover_blank_shorts_grid_and_watch()` (`youtube.py:686-903`) still gets `0` verified credit under real `WatchEvidence` (missing `seed_profile` + double `seed_watch`/`search_stream_item` events).
- **C12 (`explore/nsf2-youtube` / `explore/nsf2-robustness`):** `YouTubeWarmup.run()` (`youtube.py:228-232, 302-348`) still never verifies `spec.account_handle` against the signed-in channel.

---

## 2. HIGH (New Cycle 12 Findings + Open Cycle 1–11 Findings)

### NEW / UPDATED IN CYCLE 12

#### H-C12-1. `nichebench.py:1843-1855` `_mkdir_with_retry` returns an uncreated directory on final-attempt `FileExistsError` (`explore/nsf2-fixes` `db8b175`)
- **Where:** `robotapp/warmup/nichebench.py:1843-1855`
- **Failure scenario:** If `FileExistsError` hits on `attempt == attempts - 1`, line `1854` rewrites `path = path.with_name(f"{path.name}-{attempt + 1}")` (also compounding `-1-2-3-4`), exits the loop, and returns `path` without calling `mkdir()` -> crashes with `FileNotFoundError` at `L2412` / `L2841-2847`.
- **Minimal fix:** Save `base = path.name`; on `FileExistsError`, raise when `attempt + 1 >= attempts`, else set `path = path.with_name(f"{base}-{attempt + 1}")`.

#### H-C12-2. Bare `except Exception` blocks swallow fatal stops in `nichebench.py:2276`, `tiktok.py:421`, and `cli.py:2524, 2575` (`explore/nsf2-fixes` + `explore/niche-image-check`)
- **Where:** `robotapp/warmup/nichebench.py:2271-2277`; `robotapp/warmup/tiktok.py:418-425`; `robotapp/cli.py:2522-2527, 2572-2576`
- **Failure scenario:** (a) `nichebench.py:2276` swallows `OutsideWindow`/`NonRecoverableStop`/`SessionCutoff`/`AdbLinkLostError`/`LockHeld` on post-expand `gate.screen.elements()` and proceeds into `watch_niche_item()`; (b) `tiktok.py:421` (`_in_tiktok_app`) swallows fatal stops from `fore_app()` and returns `False`; (c) `cli.py:2524` swallows plain `NeedsHuman` during `--sample-feed-niche` (still returning `EXIT_OK`), and `cli.py:2575` accesses `stop.kind` (`AttributeError` on plain `NeedsHuman`, which lacks `.kind`).
- **Minimal fix:** Re-raise `_is_fatal_stop(exc)` in `nichebench.py:2276` and `tiktok.py:421`; move `NeedsHuman` to `cli.py:2522` and use `getattr(stop, "kind", "needs_human")` at `cli.py:2575`.

#### H-C12-3. `youtube.py:2685-2807` `_open_channel_filter` lacks `check_environment()`/deadline guards, uses broad `com.google.android.gms:`, and misses GMS Help on `"Search filters"` (`explore/nsf2-youtube` `84f3005`)
- **Where:** `robotapp/warmup/youtube.py:2685-2807`; `robotapp/warmup/base.py:965`
- **Failure scenario:** (a) The `More options` -> GMS Help retry -> `Search filters` -> `Type` -> `Apply` -> Back cleanup flow sleeps up to ~22 s with zero `check_environment()` or `seed_deadline_t` checks, bypassing `04:55 WIB` cutoff, `must_finish_by`, thermal stop, VPN drop, and `detect_non_recoverable`; (b) `youtube.py:2695, 2702` and `base.py:965` match any `com.google.android.gms:` prefix instead of `com.google.android.gms:id/gh_`, risking Back presses on GMS Sign-in / reCAPTCHA dialogs; (c) tapping `"Help & feedback"` below `"Search filters"` at `L2733` has no GMS Help check and can tap `"All"`/`"Channel"` inside Help WebView.
- **Minimal fix:** Call `self.driver.check_environment(els)` + check deadline after each UI read in `_open_channel_filter`, tighten all GMS Help checks to `com.google.android.gms:id/gh_`, and guard both taps.

#### H-C12-4. `C-C3-2` & `H-N2` residuals: `_dismiss_foreign_pip` fails open on empty `dumpsys notification` and `refresh_feed_tab` fails open on empty `fore_app()` / Launcher exit (`explore/nsf2-fixes` `db8b175`)
- **Where:** `robotapp/warmup/base.py:1019-1033`; `robotapp/warmup/first_post.py:535-628`
- **Failure scenario:** (a) `_dismiss_foreign_pip` fails closed when `phone.shell("dumpsys notification --noredact")` raises on `AdbPhone`, **but fails open** into `phone.force_stop()` when `shell()` returns `""` or truncated/error output (`if notif_dump and ...`), and misses `"Sharing to Reels"` without a progress bar or `unsure_after_post` state; (b) `refresh_feed_tab` `_in_target_app()` (`L544`) returns `True` on empty `pkg` and ignores `user`, leaves pre-loop `_back_to_feed()` unchecked, fails to recover focus if Back exits IG/YT to Launcher (`L581`), and omits `recovered_focus` re-reads at `L585, 600, 612, 623`.
- **Minimal fix:** Require `"Notification Manager"` or `"NotificationRecord("` in `notif_dump` on `AdbPhone` (plus PiP-sized foreign bounds); require `bool(pkg) and pkg == app_pkg and usr == worker.spec.user` in `_in_target_app()` and run `check_environment(screen.elements())` before returning on exit.

### OPEN FROM CYCLE 11

#### H-C11-1. `recovery.py:152` `detect_non_recoverable()` `batch_shell` path reads only `splitlines()[0]`, missing `mFocusedWindow=ChallengeActivity` when line 0 is `mCurrentFocus=null`
- **Where:** `robotapp/recovery.py:136-152, 180` (compare `robotapp/adb.py:1070-1076` fixed in `9a6e688`)
- **Owner:** Shared (`explore/niche-seed-feed-2` / `explore/nsf2-robustness` / `explore/nsf2-youtube`)
- **Failure scenario:** On Android 13, `dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'` routinely emits `mCurrentFocus=null` on line 0 and `mFocusedWindow=Window{... ChallengeActivity}` on line 1. `adb.py:focused_window()` was fixed in `9a6e688` to skip `=null` lines, but `recovery.py:152` still executes `focus_low = (batched[1].splitlines()[0] if batched[1].strip() else "").lower()`, discarding line 1 and blinding Guard 0's `"challengeactivity"` / `"checkpoint"` check at `L180`!
- **Minimal fix:** Scan non-empty lines of `batched[1]` for the first line not ending in `=null` (matching `adb.py:1070-1076`) or join all non-`=null` lines.

### OPEN FROM CYCLE 10 (`H-C10-1`, `H-C10-2`, `H-C10-7` CLOSED in Cycle 11)

#### H-C10-3 (PARTIAL). `niche_image.py:1211-1236, 1315-1341` batched ADB guard misses multi-line `ChallengeActivity`, fails open on ANR/system overlays, and matches stale `mLastResumedActivity` (`explore/niche-image-check` `28b100d`)
- **Where:** `robotapp/warmup/niche_image.py:151, 1211-1236, 1308-1341`
- **Status:** `VisionScreen` `<=8s` capture bounding and `mCurrentFocus=null` line-0 handling are **CLOSED**.
- **Remaining failure scenario:** `_parse_batched_guard_output()` breaks on the *first* non-`=null` `FOC` line (missing line-1 `mFocusedWindow=ChallengeActivity`), never validates `focus_raw` against `SYSTEM_POPUP`/ANR/`permissioncontroller`/User 0/`allowed_pkgs` (fails open when an ANR sits over Instagram because `topResumedActivity` is still Instagram), and `grep -E 'topResumedActivity|mResumedActivity|ResumedActivity'` matches stale `mLastResumedActivity`.
- **Minimal fix:** Scan all non-null `FOC` lines for challenge/blocked/ANR/`permissioncontroller` tokens, fail closed if `FOC` is empty when `allowed_pkgs` is set, validate `FOC` `(pkg, user)` when present, and anchor the `ACT` grep away from `LastResumedActivity`.

#### H-C10-4 (DOWNGRADED -> MEDIUM). `feed_enrich.py:429-434, 755-760, 837-838, 904-911` residual Step 4 drift/empty-creator/SystemUI gaps (`explore/niche-image-check` `fa8feaf`)
- **Where:** `robotapp/warmup/feed_enrich.py:429-434, 755-760, 837-838, 904-911`
- **Status:** Primary `screen_drifted` tracking, Step 2 creator check, and caller `app_els` preservation are **CLOSED**. Residual MEDIUM gaps: empty `settle_raw`/`ocr_raw` or failed reads leave `screen_drifted=False`; `_same_creator(a, "")` returns `True`; Step 2 recovery stores filtered `rec_els` in `raw_els`, blinding `U2Screen` SystemUI element checks.

#### H-C10-5 (PARTIAL). `niche_image.py:1077-1171` active-player `vision:ocr` subtitles & YouTube Shorts Litho `resource_id=""` captions still trigger false `NonRecoverableStop` (`explore/niche-image-check` `28b100d`)
- **Where:** `robotapp/warmup/niche_image.py:1077-1171`
- **Status:** `"captcha"` moved into `_CHALLENGE_WINDOW_TOKENS` (`L113`) and modal `:id/title`/`android:id/alertTitle` protection are **CLOSED**.
- **Remaining failure scenario:** `feed_enrich` Step 3 appends `vision:ocr` elements to `raw_els`, real Infinix YouTube Shorts Litho captions have `resource_id=""` (not `:id/reel_main_title`), and TikTok `:id/ptm`/`:id/psc`/`:id/vp6` are unexcluded -> benign video subtitles/titles saying `"captcha"`, `"not a robot"`, `"2fa"`, `"forgot password"`, or `"logged out"` still raise `NonRecoverableStop(scope="brand")`.
- **Minimal fix:** When `active_player and not has_modal`, exclude `vision:ocr` inside the video canvas, lower-band YouTube `rid == ""` captions, and TikTok `:id/ptm`/`:id/psc`/`:id/vp6`, while keeping modals/non-player screens fully scanned.

#### H-N3 #2 (PARTIAL, HIGH). `tools/nsf2_evidence.py:151-155, 324-335` allows `phase="search_stream"` + forged `image_reason` inside `kind=="seed"` attempts (`explore/niche-image-check` `fa8feaf`)
- **Where:** `tools/nsf2_evidence.py:151-155, 324-335`
- **Status:** Regex compatibility verified (`0/157` WD-v3 VTuber tags fail) and `search_stream` credit wired.
- **Remaining failure scenario:** `real(e)` checks `if phase == "search_stream": return bool(p.get("text_backed") or p.get("image_backed"))` without checking `kind != "seed"`, allowing `phase="search_stream"` events with forged `image_reason` (even sub-threshold `0.00` or vetoed tags like `hu_tao_(genshin_impact)`) to inflate `bucket_floor` on `kind=="seed"` runs.
- **Minimal fix:** Gate `L332` on `if phase == "search_stream" and kind != "seed":`, tighten score regex to `(?:0\.[5-9]\d|1\.00)`, and validate tag against `niche_image` allowlist.

#### H-C10-8. `youtube.py:422-428` `safe_filter` discards `force_ocr=True` on focus recovery and amplifies `H-C3-1` false-triggers on `vision:ocr` (`explore/nsf2-youtube` `f13c574`)
- **Where:** `robotapp/warmup/youtube.py:422-428`; `robotapp/warmup/seed_steer.py:625-629`; `robotapp/warmup/base.py:847-875, 916-934`
- **Failure scenario:** On the `force_ocr=True` pass of `find_with_ocr_fallback`, if focus recovery runs inside `safe_filter`, `youtube.py:427` re-reads `self.screen.elements()` **without `force_ocr=True`**, dropping OCR elements on the restored screen. Because `_detect_focus_hijack` also scans `vision:ocr` text and YouTube always shows `"Download"`, any video/OCR text containing `"goroutines"` or `"usb preferences"` / `"your phone is charging"` now fires `press_back()` + `start_recovery_app()` during `_with_optional_ocr`.
- **Minimal fix:** Require OS/SFA package/resource-id or `fore_app()` confirmation in `_detect_focus_hijack` (ignoring `vision:ocr` and caption IDs), and preserve `force_ocr=True` when re-reading after recovery.

### OPEN FROM CYCLE 3

#### H-C3-1 (PARTIAL). `base.py:869-983` `_recover_focus_and_os_overlays()` still uses `timeout=1.0` on Windows ADB `mCurrentFocus` and false-triggers on captions (`explore/nsf2-youtube` `5dcfadf`, `84f3005`)
- **Where:** `robotapp/warmup/base.py:869-983`
- **Status:** Fatal-stop re-raise at `L925, 952, 962, 971, 978` is **CLOSED** in `84f3005`.
- **Remaining failure scenarios:**
  1. `_detect_focus_hijack()` still checks `"your phone is charging"`, `"use usb for"`, `"goroutines"`+`"dashboard"`/`"upload"`/`"download"` against all element text/desc (including captions/OCR).
  2. Line `923` still runs `dumpsys window | grep -m1 mCurrentFocus` with `timeout=1.0` (violates the 2.5 s Windows Wi-Fi ADB floor, triggers `TimeoutExpired` -> `_mark_link_lost()`, and misses `mFocusedWindow=` when `mCurrentFocus=null`).
  3. Lines `957-983` emit `"focus recovered"` and return `True` even when GMS Help 2x Back or `_resume_app_after_vpn()` fails to return to the target app.

#### H-C3-3. `adb.py:227-235, 481, 526` `_MUTATING_ADB_SHELL_RE` misses mutating commands and skips `TimeoutError` (`explore/nsf2-robustness` `709c4c0`)
- **Where:** `robotapp/adb.py:227-235, 481, 526`
- **Failure scenario:** `_MUTATING_ADB_SHELL_RE` omits `cmd wifi`, `cmd vpn`, `cmd appops`, `cmd notification`, `cmd deviceidle`, `content`, `setprop`, `sh -c`, `kill`, `pkill`, and `echo ... >`, so drops on those commands replay silently. Worse, `L481, 526` exclude `TimeoutError`/`socket.timeout`, so a timed-out `input tap` or `am start` after dispatch still retries and can double-fire!

---

### STILL OPEN FROM CYCLES 1 & 2 (Condensed Index — Full Details Preserved Above / In Cycle 2)

- **Cycle 2 Highs still open:**
  - `H-N1` (`explore/niche-seed-feed-2`): `creators.py:177-184, 468-524` 1-edit OCR (`sololive`, `HaloLive`, `ironhouse`, `ytuber_clips`), `d->ol` substring (`hd_olive_oil`), `vallure`, `holocute` false hits.
  - `H-N2` (`explore/nsf2-fixes`): `first_post.py:486-554` `refresh_feed_tab()` 3x Back without `fore_app()` check (breaks `test_warmup_search_replay.py:169` + all 6 `test_search_stream.py`).
  - `H-N3` (`explore/niche-image-check` — **PARTIAL**): #1 (post-watch drop), #3 (`search_stream` guards), and #4 (DCL race) are **FIXED** in `8bc0106`/`7c86f1a`. **#2 remains OPEN:** `tools/nsf2_evidence.py:150` still ignores `image_reason`, flagging image-rescued `--search-stream` watches (`nichebench.py:766-798`) as `INTEGRITY` violation `"unbacked_credit"`.
  - `H-N4` (`explore/nsf2-robustness`): `cli.py:786, 823-830` `setup_vpn()` `finally:` calls `always_on()` outside `_phone_cleanup(phone)` -> strands US space unlocked on `OutsideWindow`.
  - `H-N5` (`explore/nsf2-robustness`): `adb.py:201-204, 569-628, 897-901` `_shell_via_socket_once()` replays mutating commands and `_adb_read_shell_v2` treats EOF as exit `0`.
  - `H-N6` (`explore/nsf2-robustness` + `explore/nsf2-fixes`): `vpn.py:602-748` tight-deadline timeout floors + `base.py:828-897` shared 10s deadline causing false `vpn_resume_failed` & mixed monotonic/sim clocks.
  - `H-N7` (`explore/nsf2-robustness`): `reconnect.py:84-85, 116-132, 330-333, 394-415` Samsung denylist gaps (`allow_shell_verify=True`, `usb_serial=""`, cache stripping, `sm-`/`galaxy` prefixes).
  - `H-N8` (`explore/nsf2-robustness`): `window.py:384-400` `_pid_alive()` missing `ctypes` `argtypes`/`restype` on 64-bit Windows (`OverflowError` / HANDLE truncation).
  - `H-N9` (`explore/niche-seed-feed-2` + `explore/nsf2-fixes`): `feed_enrich.py` swallows ALL `write_guard`/`search_guard` cutoffs and `remaining_items` throttling starves expand & OCR on 10–20 item feeds.
  - `H-N10` (`explore/niche-seed-feed-2`): `youtube.py:64, 2844-2861` CTA watermark bypass on primary creator (`y >= 0.60h`) + 1-char ASCII `@9` handle hijack.
  - `H-N11` (remaining): `test_nsf2_batch_c_resilience.py:132` (`nsf2-fixes` test vs `nsf2-robustness` `C1` fix); `tiktok.py:944, 975` zero-buffer deadline fails 3 TikTok deadline tests; `nichebench.py:1808-1818` `_mkdir_with_retry` returns uncreated path after 4 `FileExistsError`s.
  - `C-N4` (remaining): `ui.py:1145-1215` `swipe_curve`/`swipe_up`/`drag` still omit `_stroke_dispatched` (double-swipe/drag) and `press_back`/`long_press` still use `retries=1`.
- **Cycle 1 Highs still open:**
  - `H1`/`H2` (`creators.py` false hits; `niche_extract.py` IG `"Followed by"`/`audio`, TT blank title/3-char prefix/`:id/psc`/`:id/ptm`, YT `vision:ocr` leak into `sig.handles`).
  - `H4` (remaining: `vpn.py:693,722` cached-component `_am_start_ok`; `adb.py:1153,1245` `saw_clean_shell` masking `AdbError`).
  - `H5`/`H6`/`H7` (`niche_writes` stale pre-watch `elements`; `clip_length.py` caption `"of 5 seconds"` false match & latency skew on `:id/vxb`).
  - `H8` (`playback_proof.py` `extract_player_time_s` always `None` on real YT Shorts `resource_id=""` + looping-clip false rejection).
  - `H9` (remaining: `nichebench.py:2015-2033` `refresh_feed_tab`/`_back_to_feed`/`gate.tap` outside `try/except window_cutoff`).
  - `H10`/`H11`/`H13`/`H14` (remaining)/`H16`/`H17`/`H18`/`H19`/`H20` (remaining)/`H21`/`H22`/`H23`/`H24`/`H25`/`H26` (`<=6 min` probe loop)/`H27`/`H28` (`_follow_creator` `:id/tf5`).

---

## 3. MEDIUM (New Cycle 12 Findings + Open Cycle 1–11 Items)

### NEW / DOWNGRADED IN CYCLE 12
1. **`M-C12-1` — `nichebench.py:2039, 2050-2055` (`explore/nsf2-fixes` `db8b175`):** `_is_ig_comments_sheet()` checks `":id/layout_comment_thread_edittext"` instead of Instagram's real `":id/layout_comment_thread_edittext_multiline"` (missing empty/new comments sheets), and `has_sheet_cue` checks `e.text` only (ignoring `e.desc`).
2. **`M-C12-2` — `tiktok.py:608-611, 748-786, 919, 954, 990, 1149, 1167` (`explore/nsf2-fixes` `db8b175`):** In `long_session`, when `0 < target_watch_s - watch_s < min_watch_s`, `watch_niche_item` returns `(0.0, False)` and the loop spins until `eff_deadline`; `_open_seed_profile` also takes raw `seed_deadline_t` without a per-handle deadline check.
3. **`M-C12-3` — `youtube.py:2990-2992` vs `3043` (`explore/nsf2-youtube` `1a239ed`):** `_canonicalize_ocr_shorts_caption` runs only on the OCR path, causing `identity_stable=False` if a Short uses a11y at start and OCR at end (e.g. `【...】` vs `[...]`); also `(?<=\S)#` turns `##hololive` into `# #hololive` and `C#` into `C #`.
4. **`M-C12-4` — `H-C10-6` parity (`nichebench.py:2148-2190, 2313`, `first_post.py:221-294`, `niche_writes.py:101-143`, `instagram.py:1524`, `tiktok.py:1430`, `youtube.py:2210`):** IG/TT `_reels_loop`/`_feed_loop` pre-enrich ad/LIVE/own guards and `seen_fyp_texts` sync are CLOSED, but `sample_probe_feed`, `maybe_like_current_niche_item`, and `first_post.PhoneGateReader.feed` still lack pre-enrich `is_own_account`/ad/LIVE parity, and IG/TT check `own_handles` without `| {account_handle}`.
5. **`M-C12-5` — `niche_image.py:1309-1314, 1462, 1490` (`explore/niche-image-check` `28b100d`):** Batched `phone.shell()` can still trigger unbounded `_relink_rounds()` (~27 s) on link loss, and `subprocess.TimeoutExpired` propagates uncaught to direct callers of `capture_screen_frame_rgb()`/`check_live_screen_niche()`.
6. **Cycle 12 LOW notes:** `nichebench.py:2412` (`dump()`) uses raw `.write_text()` instead of `_write_text_with_retry()`; `nichebench.py:209` & `cli.py:2534` check unstripped `bool(item.get("image_reason"))`; `cli.py:3024-3035` lacks `except LockHeld:` returning `EXIT_LOCKED`; `test_nsf2_batch_c_resilience.py:95` stale docstring still says "retries ... tap".

### OPEN FROM CYCLE 11
1. **`M-C11-1` — `recovery.py:78-103, 183-189` (`explore/nsf2-youtube` `7b3147e`):** (a) `:id/view_pager` in `_ACTIVE_SHORT_VIDEO_IDS` is a generic Android ViewPager suffix matching non-video screens across apps; (b) an overlay CAPTCHA dialog/WebView with empty `resource_id=""` rendered above an active player's accessibility tree still satisfies `_has_active_short_video_player()` and misses bare `"puzzle"` OCR wording not matching the 6 exact phrases; (c) `tests/test_nsf2_yt_shorts_ocr.py:1001` asserts `"Complete the puzzle"` (which already matches `_OCR_VIDEO_CAPTCHA_WORDS`) rather than bare `"puzzle"`.
2. **`M-C11-2` — `nichebench.py:2705-2714` (`explore/nsf2-fixes` `781fe0d`/`db8b175`, downgraded from `C-C3-1`):** Guarded by `locked` + `check_probe_window(now())`, but pre-cleanup `current_user()`/`force_stop()` still runs ahead of `recover_probe_cleanup()`'s pinned hardware check and can hang 27–60 s in `_relink_rounds()` on dead link.
3. **`M-C11-3` — `clip_length.py:359-391` (`explore/nsf2-fixes` `781fe0d`):** When TikTok `:id/vxb` restarts to `cur_val == 0.0` after a positive reading (`dropped=True`), `L369` resets `self.first_tt_progress = None`, but `L390` (`if cur_val > 0.0:`) leaves stale pre-restart `(prev_t, prev_val)` in `self.last_tt_progress`, skewing the next positive `dv_prev` estimate.

### OPEN FROM CYCLE 10 (`M-C10-1..4`, `M-C10-6(a)`, and Cycle 10 LOW notes CLOSED)
1. **`M-C10-6` (remaining `(b)`–`(d)`) — `base.py:957-983, 1218-1229` & `playback_proof.py:1136-1143` (`explore/nsf2-fixes` + `explore/nsf2-youtube`):** `(b)` `base.py:982-983` emits `"focus recovered"` and returns `True` even when GMS Help 2x Back or `_resume_app_after_vpn` fails; `(c)` `_playback_proof_active` skips `u2.detach()` even on `start_ok=False` and 180–330s YouTube long-form watches; `(d)` `safe_filter` Recents recovery was only wired in `youtube.py:422`, not `youtube.py:441` / `tiktok.py` / `instagram.py` (`AGENTS.md` Rule #1).

### OPEN FROM CYCLES 1–3
1. **`ui.py:645-660` (`explore/nsf2-youtube` `1d909c8`):** `_shorts_ocr_y_range()` crops `0.40..0.94h` on ALL fullscreen YouTube Shorts `elements(force_ocr=True)` calls, blinding `feed_enrich.py` Step 3 OCR to top-half (`0.00..0.40h`) VTuber titles, logos, and overlays.
2. **`feed_enrich.py:553-570` & `instagram.py:165-179` (`explore/niche-seed-feed-2` `5e66dc3`):** `_collapse_expanded_caption`'s `opened_sheet` loop calls `screen.press_back()` up to 2x with no `phone.fore_app()` check and catches bare `Exception` around `screen.elements()` (`_FATAL_STOP` still omits `ScreenTimeout`). `_reel_caption` `<creator> said ...` fallback runs whenever `not caption_boxes`, even outside an expanded sheet if `clips_caption_component` failed to hydrate.
3. **`instagram.py:507-518, 629-634` (`explore/nsf2-fixes` `bbc2b52`):** `_lookalike_rotation_enabled()` now enables lookalike miss rotation on `vtubers` automatically (fine for test brand) and resets `self._nsf2_search_used = False` up to 2x (`vtubers_miss_retries < 2`), allowing up to 3 live searches per run on `vtubers` (ensure `nsf2_evidence.py` denominator expectations align).

### OPEN FROM CYCLES 1 & 2
All Cycle 2 Medium items (`#1–#12` covering `niche_image.py` WD-v3 tag audit / double ADB capture / captionless drop / fail-closed & download integrity, `vpn.py` ANR focus & `read_http_proxy`, `g2g.py` DND strand & `journal.pressed()`, `cli.py` `_tap_start_if_present` & leaks, `probe_device.py` YouTube multi-channel XML, `instagram.py:296` Back exit, `feed_enrich.py` Tako `" more"`, `tiktok.py` scrolled profile & `seen_watch_ids`, `reconnect.py` Step 5 mDNS) and Cycle 1 Medium items remain open, along with the 4 pre-existing `main` safety holes (`_open()` force-stop before `_guard_no_prior_publish`, missing GTA 6 / User 0 guards in `cmd_login`/`cmd_post`/`cmd_sitting`, `U2Screen` User 0 `XOSLauncher` force-stop, etc.).

---

## 4. Open Cycle 3–12 Test Gaps
1. **Zero test covering `tools/nsf2_evidence.py:324-335` rejecting `phase="search_stream"` + `image_reason` inside a `kind=="seed"` attempt, or sub-threshold/vetoed `image_reason` strings** — hid **H-N3 #2**.
2. **Zero test covering `niche_image.py:1077-1341` active-player `vision:ocr` / YouTube Litho `resource_id=""` benign captions, multi-line `mCurrentFocus + mFocusedWindow=ChallengeActivity`, ANR overlay over Instagram, or `cli.py:2524, 2575` plain `NeedsHuman`** — hid **H-C10-3**, **H-C10-5**, **H-C12-2**.
3. **Zero test covering `_dismiss_foreign_pip` on empty `dumpsys notification` output, `_mkdir_with_retry` final-attempt `FileExistsError`, `refresh_feed_tab` on empty `fore_app()` / Launcher exit, or `_open_channel_filter` deadline & GMS Help on `"Search filters"`** — hid **H-C12-1**, **H-C12-3**, **H-C12-4**.
4. **Zero test covering `recovery.py:152` `batch_shell` `mCurrentFocus=null` + `mFocusedWindow=ChallengeActivity` on line 1, or bare `"puzzle"` outside a player (vs `"Complete the puzzle"`)** — hid **H-C11-1**, **M-C11-1**.
5. **Zero test covering `clip_length.py:359-391` TikTok `:id/vxb` drop to `0.0` after positive reading, `youtube.py:_with_optional_ocr` / `nichebench.py:2276` / `tiktok.py:421` / `base.py:1439` fatal stops, or `adb.py` `_MUTATING_ADB_SHELL_RE` gaps/`TimeoutError`** — hid **M-C11-3**, **C-C10-2**, **H-C12-2**, **H-C3-3**.

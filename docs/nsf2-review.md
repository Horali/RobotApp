# NSF2 Deep Code Review (Ranked) — Cycle 10

Reviewed branch: `explore/nsf2-integration` (`becc754`, combining `niche-seed-feed-2` `fddd6a7`, `nsf2-fixes` `4d19ce4`, `nsf2-youtube` `f13c574`, `nsf2-robustness` `5d0cde9`, `niche-image-check` `d867885`) vs `origin/main` (`3c97aef`).
Cycle 10 delta: `niche-image-check` (`8bc0106`, `7c86f1a`, `d867885` — directly addressing Cycle 2/8 findings), `nsf2-fixes` (`e45af72`, `cd8625e`, `4d19ce4`), and `nsf2-youtube` (`efec4c6`, Recents `safe_filter`, merges of `nsf2-fixes`).
Full pytest result (base Python 3.12): **`2131 passed, 18 failed, 0 skipped`** (`2149` total, `21m 57s`; all `15` new Cycle 10 tests pass, exact same `18` pre-existing failures).
Review date: `2026-12-16 13:26 WIB`. Every finding below was verified directly in the source files.

---

## PM Action Matrix by Branch (Zero-Overlap Fix Dispatch)

| Branch / Thread | Failing Tests (`18` total) | Open CRITICAL Blockers | Top Open HIGH Blockers |
| --- | --- | --- | --- |
| **`explore/niche-seed-feed-2`** (`RobotApp-nsf2`) | `3`: `tests/test_nsf2_route_integration.py` (3 tests fail after `test_nsf2_cleanup_integration.py:57` reloads `nichebench`, breaking `youtube.py:681` `_uses_guarded_screen`) | **`C-N1`** (`recovery.py:66-76,156-165` strips `:id/title`/`:id/desc` across ALL 4 Guard 0 wordlists — docs `fddd6a7` confirm only caption `"puzzle"` was intended), **`C3`** (`nsf2_evidence.py:150` drops `creator_handle`/`niche_extract`), **`C5`** (`playback_proof.py:1104,1146` `driver.sleep` leak — still open after `efec4c6`), **`C7`** (`creators.py` GTA 6 Clips leak via `extra_keywords`/`learned_handles`), **`C8`** (`feed_enrich.py` SystemUI blind on `U2Screen` + pre-tap ads/LIVE), **`C9`** (`ProbeDriver` writes `data/learned_creators.json` + `_read_store()` wipe), **`C11`** (YT blank-grid recovery missing `seed_profile` + double events) | `H-N1` (1-edit OCR `sololive`/`HaloLive`/`ironhouse`/`ytuber_clips`, `d->ol`, `vallure`), `H-N9` (`feed_enrich` swallows `write_guard`/`search_guard` + `remaining_items` starves 10–20 feeds), `H-N10` (YT CTA watermark on primary creator + 1-char `@9`), `H1`/`H2` (`creators.py` & `niche_extract.py`), `H8` (`extract_player_time_s` `None` on real YT Shorts + looping clips), `H11` (3-app `same_creator=False` caption leak), `H13` (`out.mkdir()` before lock), `H17`/`H18` (`youtube_route.py` blank-Litho & 22/34 hyphenated titles), `H20`–`H25` |
| **`explore/nsf2-fixes`** (`RobotApp-nsf2-fix`) | `13`: `test_nsf2_batch_c_resilience.py:132` (expects `tap_xy` retry vs `C1` fix); `test_nsf2_tiktok.py:316,547` + `test_nsf2_verified_continuation.py:222` (3 deadline crashes); `test_nsf2_tiktok.py:400,426` (2 `>= 38.0` asserts); `test_warmup_search_replay.py:169` (`21 < 20` backs) + all `6` `test_search_stream.py` (`refresh_feed_tab`) | **`C-C10-1`** (`base.py:1002,1013,1054,1060` VPN/focus recovery swallows `_is_fatal_adb_guard` `OutsideWindow`/`main_busy`/`AdbLinkLostError`), **`C-C3-1`** (`nichebench.py:2668-2674` `force_stop` inside `guard.cleanup()` BEFORE `05:30-10:00` blackout check), **`C-C3-2`** (`base.py:932-985` `_dismiss_foreign_pip()` `force_stop` with no `user != 0` or active-upload guard + swallowed stops), **`C2`** (`WatchEvidence` stays hooked during post-seed `sample_probe_feed`), **`C4`** (`base.py:1100-1152` wall-clock credits VPN/Play-sheet stalls + screencap before `check_environment()`), **`C6`** (`niche_writes.py` bypasses `engage_after_s`, Day-1 follow ban, `is_own_account` for non-`vtubers` brands), **`C10`** (`tiktok.py:350`, `base.py:772,897,920,929,980,987,1082,1304`, `nichebench.py:2187,2339`) | **`H-C10-1`** (`base.py:1169,1223` `max_watch_s=85.0` breaks `full=True` on `>121.4s` clips & `can_write()` on `107-121s` TT / `114-121s` YT), **`H-C10-2`** (`base.py:1020,1048,1057,1059,1064` `_resume_app_after_vpn` ignores `must_finish_by`/blackout & overshoots via `max(0.2, ...)`), **`H-C10-7`** (`cli.py:2045-2049` `ensure_vpn` skips 25s wait on initial transient `vpn_state`, bypassing `4d19ce4` 2x retry), `H-N2` (`refresh_feed_tab`), `H-C3-2` (IG comments-sheet swallow + `"Reply"`), `H5`, `H6`/`H7` (`clip_length.py`), `H9`, `H19`, `H26`, `H27`/`H28` |
| **`explore/nsf2-youtube`** (`RobotApp-nsf2-yt`) | `2`: `test_first_post_checks.py:481` (`y_range` kwarg on monkeypatched `_ocr_elements`); `test_nsf2_yt_shorts_ocr.py:916` (`U2Screen.__new__` missing `.guard`) | **`C-C10-2`** (`youtube.py:432-437` `_with_optional_ocr` swallows `OutsideWindow`/`LockHeld`/`AdbLinkLostError`/`RobotError` and re-touches phone + `probe_device.py:1021` bare `except Exception`), **`C11`** (shared with `niche-seed-feed-2`: YT blank-grid recovery missing `seed_profile` + double events), **`C12`** (`YouTubeWarmup.run()` never verifies `spec.account_handle`), **`C10`** (`youtube.py:299,341,657,2854,3004` + `base.py:897,920,929`) | **`H-C10-8`** (`youtube.py:422-428` `safe_filter` discards `force_ocr=True` on focus recovery & amplifies `H-C3-1` caption false-triggers on `vision:ocr`), `H-C3-1` (`base.py:847-934` `_recover_focus_and_os_overlays` caption false-trigger, 1.0s `mCurrentFocus`, swallowed stops), `H-C3-4` (`2` OCR test breaks), `H10` (`non_niche_skips` shadows drift), `H16` (`_subscribe_seed_channel` after `end_item()`), `M-C3-1` (`ui.py:656-671` 40–94% crop blinds top-half `feed_enrich` OCR) |
| **`explore/nsf2-robustness`** (`RobotApp-robust`) | `0` (all 5 Cycle 2 breaks fixed in `709c4c0`; live `robust_tt_3` passed at `10:04 WIB`, `5d0cde9`) | **`C-N2`** (`popups.py:410-436` `android:id/content` matches 45/45 real XML dumps -> 100% pass-through + direct ADB tap), **`C-N3`** (`input_driver.py:218,262-264` `bufsize=1` flushes before `dispatched=True` + `ui.py:784` `long_press` `retries=1`), **`C-N5`** (`probe_device.py:961,1251-1266,1371-1384` `_OCR_LOOKALIKE_TRANS` + YT OCR overwriting confirmed wrong handle), **`C10`** (`recovery.py:132-145,339-355,425-482` `stage_2d` zero fatal-guard checks; `vpn.py:344-455,934-1266`) — none exercised by TikTok `--feed-only` `robust_tt_3` | `H-C3-3` (`adb.py:227-235,481,526` `_MUTATING_ADB_SHELL_RE` gaps + `TimeoutError` replay), `H-N4` (`cli.py:823-830` `setup_vpn` `finally:` outside `_phone_cleanup`), `H-N5` (`adb.py:201-204,569-628` `_shell_via_socket_once` replay + v2 EOF=0), `H-N6` (`vpn.py` tight-deadline floors; `base.py` half partially fixed in `cd8625e`), `H-N7` (`reconnect.py` Samsung denylist gaps), `H-N8` (`window.py:384-400` 64-bit `ctypes` `argtypes`/`restype`), `H14` (`probe_recovery._stop_user11_verified` fail-open + `open_pinned_usb_phone` hardware verify), `C-N4` (`ui.py` `_stroke_dispatched` on swipe/drag + `press_back` `retries=1`) |
| **`explore/niche-image-check`** (`RobotApp-imgcheck`) | `0` (`tests/test_niche_image.py` all pass; default OFF) | **0 OPEN CRITICALs** (`C-N6` closed raw `capture_frame_adb` bypass, enforced `verify()`/`guard.check()`, bounded `screencap_bytes(timeout<=8s)`, added challenge/user/app guards, and post-expand refresh; surviving holes downgraded to HIGH `H-C10-3`, `H-C10-4`, `H-C10-5`) | **`H-C10-3`** (`niche_image.py:1060-1110,1176-1180` unclamped ADB guard calls up to 110s + `VisionScreen.capture_frame()` 45–90s), **`H-C10-4`** (`feed_enrich.py:844-865,896-939` Step 3 OCR drift leaves stale elements + Step 2 creator change), **`H-C10-5`** (`niche_image.py:111-126,983-996` `"captcha"` window token only returns `False`, while caption text triggers `NonRecoverableStop`), **`H-C10-6`** (`instagram.py:1514-1551`, `tiktok.py:1398-1451` enrich runs before ad/LIVE/own-account & pollutes `seen_fyp_texts`), **`H-N3` #2** (`tools/nsf2_evidence.py:150` still rejects image-rescued `search_stream` watches as `unbacked_credit`) |

---

## 0. Cycle 1–3 -> Cycle 10 Resolution Tracker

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
| **C-N6 (`niche_image.py` WindowGuard/timeout/challenge guards)** | **DOWNGRADED -> HIGH (`PARTIAL`)** | `8bc0106`, `7c86f1a` removed raw `capture_frame_adb` bypass, enforced `verify()`/`guard.check()` fail-closed, clamped `screencap_bytes(timeout<=8s)`, added challenge/user/app guards, and refreshed post-expand elements. Remaining gaps tracked as `H-C10-3`, `H-C10-4`, `H-C10-5`. |
| **Cycle 2 Medium #2 (`niche-image-check` double ADB capture reuse)** | **PARTIAL** | `ui.py:702-704` caches uncropped `last_frame` before `y_range` crop; YouTube Shorts pre-OCR still double-captures and `U2Screen` tap/swipe/back do not invalidate `last_frame` (`M-C10-3`). |
| **H-N6 (`base.py` / `vpn.py` VPN recovery deadline)** | **PARTIAL** | `cd8625e` (`explore/nsf2-fixes`) gave `AdbPhone` a 5s `vpn_state` deadline, fresh `max(deadline, clock()+6.0)` resume budget, and 2.5s `recovery_foreground` cap. Remaining: `C-C10-1`, `H-C10-2`, `vpn.py` floors, and `self.clock()` vs `time.monotonic()` mismatch (`M-C10-6`). |
| **H4 (`adb.py:start_app` silent failure)** | **PARTIAL** | `483c4d6` fixed cached-component `_am_start_ok` and `if int(user) != 0:` for `pm install-existing`. Remaining: `vpn.py:693,722` cached-component parity and `adb.py:1153,1245` `saw_clean_shell` masking `AdbError`. |
| **H14 (`probe_device`/`probe_recovery`)** | **PARTIAL** | `483c4d6`/`d8c99f5`/`709c4c0` added `guard.check()` to `open_pinned_usb_phone()`, fail-closed `am get-current-user` on `AdbPhone`, `prefer_transport` for USB+mDNS, and report-preserving `finally:`. Remaining: `open_pinned_usb_phone` hardware verify and `probe_recovery._stop_user11_verified` (`L154-175`) fail-open. |
| **C-N4 (`U2Screen` swipe/drag/back)** | **PARTIAL** | `9a6e688` fixed fatal-guard propagation on `swipe_curve`/`swipe_up`/`drag`; `_stroke_dispatched` double-swipe/drag and `press_back`/`long_press` `retries=1` remain open. |
| **C-N1, C-N2, C-N3, C-N5, C-C3-1, C-C3-2, C2–C12, H-C3-1..4, H-N1..H-N10, H1–H28 (others)** | **OPEN** | Unfixed at `becc754`; Cycle 10 additions listed below. |

---

## 1. CRITICAL (Must Fix Before Landing on `main`)

### NEW IN CYCLE 10

#### C-C10-1. `base.py:1002, 1013, 1054, 1060` VPN & focus recovery swallows `_is_fatal_adb_guard` (`OutsideWindow`, `main_busy`, `AdbLinkLostError`, `NonRecoverableStop`)
- **Where:** `robotapp/warmup/base.py:991-1066` (plus adjacent `772, 897, 920, 929, 980, 987`)
- **Owner:** `explore/nsf2-fixes` (`cd8625e`)
- **Failure scenario:** `vpn.py` (`475, 634, 641, 772`) and `adb.py` (`286`) explicitly propagate `_is_fatal_adb_guard(exc)` (`OutsideWindow` at `05:30 WIB` blackout, `SessionCutoff("main_busy"|"window_cutoff")`, `NonRecoverableStop`, `NeedsHuman`, `LockHeld`, `AdbLinkLostError`). In `_check_vpn`, `base.py:1002` catches bare `Exception` as `ready = False`, retries `vpn_state` (`1011`), swallows it again (`1013`), and invokes `ensure_vpn()`. Inside `_resume_app_after_vpn`, `1054` (`cmd statusbar collapse`) and `1060` (`start_recovery_app`) swallow fatal stops too, continuing the loop or converting blackout/`main_busy`/link-loss into `SessionCutoff("vpn_resume_failed")`.
- **Minimal fix:** Re-raise `if _is_fatal_adb_guard(exc): raise` in every `except Exception as exc:` block across `_check_vpn`, `_resume_app_after_vpn`, `_recover_focus_and_os_overlays`, `_dismiss_foreign_pip`, and `check_environment`.

#### C-C10-2. `youtube.py:432-437` `_with_optional_ocr` swallows `OutsideWindow` / `LockHeld` / `AdbLinkLostError` / `RobotError` and re-touches the phone (`probe_device.py:1021` swallows even `SessionCutoff`/`NonRecoverableStop`)
- **Where:** `robotapp/warmup/youtube.py:421-437` (plus `657, 2854, 3004`); `robotapp/warmup/probe_device.py:1018-1027`
- **Owner:** `explore/nsf2-youtube` (`f13c574`)
- **Failure scenario:** `youtube.py:432` only re-raises `(AbortPost, NeedsHuman, NonRecoverableStop, SessionCutoff)`. None of `OutsideWindow`, `LockHeld`, `AdbLinkLostError`, or `RobotError` inherit from those four. When `safe_filter` -> `check_environment(filtered)` or `screen.elements()` hits blackout (`OutsideWindow`) or link loss (`AdbLinkLostError`), line `434` catches it as `"OCR fallback unavailable"` and executes `safe_filter(self.screen.elements())` on line `436`, issuing a second unauthorized phone read/check. Worse, `probe_device.py:1018-1022` wraps `_with_optional_ocr` in bare `except Exception: pass`, swallowing even CAPTCHA/heat stops raised inside `safe_filter`.
- **Minimal fix:** Re-raise `_is_fatal_adb_guard(exc)` plus `(AbortPost, RobotError)` in `youtube.py:432, 657, 2854, 3004` and `probe_device.py:1021, 1027`.

### OPEN FROM CYCLE 3

#### C-C3-1. `nichebench.py:2668-2674` runs `current_user()` and `phone.force_stop()` inside `with guard.cleanup():` BEFORE the `05:30-10:00 WIB` blackout check
- **Where:** `robotapp/warmup/nichebench.py:2668-2674`
- **Owner:** `explore/nsf2-fixes` (`d2343f9`)
- **Failure scenario:** In `run_live()`'s `finally:` block, lines `2668-2674` wrap `current_user(phone)` and `phone.force_stop(worker.package, user=USER)` inside `with guard.cleanup():` and execute *before* `recover_probe_cleanup()` enforces the `05:30-10:00 WIB` posting-window blackout (`probe_recovery.py`) or hardware/transport pin verification. If a probe stops at `05:30 WIB` (`OutsideWindow`), `guard.cleanup()` bypasses the blackout guard and runs ADB shell commands against the phone during the morning posting window! (`test_nsf2_cleanup_integration.py` missed this only because its stub phone lacked `force_stop` or `worker` was `None`.)

#### C-C3-2. `base.py:932-985` `_dismiss_foreign_pip()` runs `phone.force_stop()` with NO `user != 0` guard, NO active-upload check, and swallows fatal stops
- **Where:** `robotapp/warmup/base.py:794, 932-985`
- **Owner:** `explore/nsf2-fixes` (`d2343f9`)
- **Failure scenario:** Every `check_environment(elements)` call now runs `_dismiss_foreign_pip(elements)`, which calls `self.phone.force_stop(pkg, user=self.spec.user)` whenever any element on screen carries another social app's package prefix (`tiktok`, `instagram`, `youtube`).
  1. **User 0 & active-upload violation:** Has no `self.spec.user != 0` guard and no `unsure_after_post` / upload-in-flight check. During G2G User 0 warmup (`spec.user == 0`), it can `force_stop` Queen Hora's apps or kill an app with an upload in flight (directly violating the hard rule against `force-stop` on an active upload).
  2. **Swallows fatal stops:** Lines `976` and `983` catch bare `Exception: pass` around `phone.force_stop()` and `screen.elements()` (`GuardedScreen.elements()` raises `NonRecoverableStop` CAPTCHA/heat/battery, `OutsideWindow`, `user_guard`, `AdbLinkLostError`).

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
- **C10 (`explore/nsf2-fixes` / `explore/nsf2-youtube` / `explore/nsf2-robustness`):** Swallowed hard stops remain in `tiktok.py:350` (`except RuntimeError` -> raw `adb shell input text`), `base.py:768, 893, 916, 925, 976, 983, 1000, 1011, 1078, 1300`, `youtube.py:299, 341, 647, 2810, 2960`, `recovery.py:132-145, 339-355, 425-482` (`stage_2d` has zero fatal-guard checks), `vpn.py:344-455, 934-1266`, and `nichebench.py:2177, 2242`.
- **C11 (`explore/niche-seed-feed-2` + `explore/nsf2-youtube`):** YouTube `_recover_blank_shorts_grid_and_watch()` (`youtube.py:686-903`) still gets `0` verified credit under real `WatchEvidence` (missing `seed_profile` + double `seed_watch`/`search_stream_item` events).
- **C12 (`explore/nsf2-youtube` / `explore/nsf2-robustness`):** `YouTubeWarmup.run()` (`youtube.py:228-232, 302-348`) still never verifies `spec.account_handle` against the signed-in channel.

---

## 2. HIGH (New Cycle 10 Findings + Open Cycle 1–3 Findings)

### NEW IN CYCLE 10

#### H-C10-1. `base.py:1169, 1223` `max_watch_s=85.0` breaks `full=True` watch credit (`>121.4s`) and `can_write()` (`107–121s` TT / `114–121s` YT) (`explore/nsf2-fixes` `e45af72`)
- **Where:** `robotapp/warmup/base.py:722, 1169, 1192-1195, 1223`
- **Failure scenario:** Short-form clips (TikTok, IG Reels, 3-min YT Shorts) regularly exceed `121.4s` (`LiveClipLengthTracker` accepts `<=240s`; `parse_ui_clip_len_s` accepts `<=3600s`). Clamping `eff_max_s = 85.0` makes `self.item_pct() >= 0.70` evaluate `85/150 = 0.567 < 0.70` -> **`full = False` after burning 85s**: `0` verified credit across all 3 apps, Instagram aborts the seed reel chain (`instagram.py:1304`), and YouTube skips `seen_clips`/`seed_watch` (`youtube.py:1889`). For `107–121s` TikTok and `114–121s` YouTube clips, `full=True` yet `can_write()` (`base.py:722`) refuses every like/follow (`watch_pct`).
- **Minimal fix:** Either skip/quick-exit clips whose known `est_len_s * 0.70 > eff_max_s` instead of burning 85s, or cap `item["est_len_s"]` consistently with `eff_max_s` across `full` and `can_write()`.

#### H-C10-2. `base.py:1020, 1048, 1057, 1059, 1064` `_resume_app_after_vpn` ignores `must_finish_by`/blackout and overshoots expired `deadline` via `max(0.2, ...)` (`explore/nsf2-fixes` `cd8625e`)
- **Where:** `robotapp/warmup/base.py:1020, 1048, 1057, 1059, 1064`; `robotapp/vpn.py:702, 708, 721, 748, 767`
- **Failure scenario:** `base.py:1020` grants `clock() + 6.0` without clamping to `must_finish_by` or `04:55`/`05:30`, and `1048/1057/1064` return `True` unconditionally on `is_adb` even after deadline. At line `1059`, `max(0.2, deadline - self.clock())` passes `0.2` after `deadline` has already expired, bypassing `vpn.py:678` (`if timeout <= 0: return`) and hitting `1.5s` timeout floors in `start_recovery_app()` (up to `3s` of ADB commands past deadline).
- **Minimal fix:** Clamp `resume_deadline` to `must_finish_by` / `warmup_seconds_left`, return `False` before `start_recovery_app` when `deadline - self.clock() <= 0`, and re-check window before returning `True`.

#### H-C10-3. `niche_image.py:1060-1110, 1176-1180` unclamped ADB guard calls (up to 110s) and `VisionScreen.capture_frame()` (45–90s) defeat `C-N6` deadline bounding (`explore/niche-image-check` `8bc0106`)
- **Where:** `robotapp/warmup/niche_image.py:1060-1110, 1176-1180`; `robotapp/vision_screen.py:155, 1192-1208`; `robotapp/adb.py:981, 1008, 1065`
- **Failure scenario:** `_resolve_capture_timeout()` clamps `cap_timeout <= 8s`, then `_check_live_capture_guards()` runs unclamped `focused_window()` (20s), `current_user()` (15s), and `fore_app()` (up to 75s) — up to `110s` before `screencap_bytes(timeout=cap_timeout)`. On `VisionScreen` / `GuardedScreen(VisionScreen)`, `L1178` calls `cap()` with zero timeout (up to `45–90s` in `capture_frame_adb`).
- **Minimal fix:** Batch `mCurrentFocus` + `am get-current-user` + `topResumedActivity` with `timeout=cap_timeout` and route `VisionScreen` through bounded `cap_timeout`.

#### H-C10-4. `feed_enrich.py:844-865, 896-939` Step 4 trusts stale pre-Step-3 elements on OCR drift and never checks `_same_creator` after Step 2 mutation (`explore/niche-image-check` `7c86f1a` + `explore/niche-seed-feed-2`)
- **Where:** `robotapp/warmup/feed_enrich.py:784, 818-821, 844-865, 896-939`
- **Failure scenario:** If Step 3 OCR (`L844`) detects an ad/search/modal/different creator, `L845-851` leaves `app_els`/`raw_els` untouched and `ui_mutated=False`, so Step 4 validates against stale pre-OCR elements and captures the drifted screen. After Step 2 mutation (`L784, L819, L897`), Step 4 never checks `_same_creator(cur_creator, post_creator)`, grafting a new clip's `image_reason` onto the old clip.
- **Minimal fix:** Set `screen_drifted = True` whenever Step 2 or Step 3 rejects a refreshed screen, and require `_same_creator(cur_creator, post_creator)` before running Step 4.

#### H-C10-5. `niche_image.py:111-126, 983-996` aborts warmup on benign video captions while `"captcha"` in `focused_window()` only skips capture (`explore/niche-image-check` `8bc0106`)
- **Where:** `robotapp/warmup/niche_image.py:111-126, 983-996, 1054-1075`
- **Failure scenario:** `_has_non_recoverable_elements()` scans `screen_words(list(raw_elements))` across ALL nodes including video captions (`"I'm not a robot"`, `"my 2FA broke"`, `"forgot password"`, `"logged out"`), raising `NonRecoverableStop(scope="brand")`. Conversely, `"captcha"` (`CaptchaActivity`) sits in `_BLOCKED_WINDOW_TOKENS` (`L113`, silent `return False`) instead of `_CHALLENGE_WINDOW_TOKENS` (`raise NonRecoverableStop`).
- **Minimal fix:** Move `"captcha"` into `_CHALLENGE_WINDOW_TOKENS`, and exclude video-caption-only IDs (`:id/clips_caption_text*`, `:id/caption_text_view`) when `is_real_video_player` is active (keeping modal `:id/title`/`:id/alertTitle` protected).

#### H-C10-6. `instagram.py:1514-1551` & `tiktok.py:1398-1451` run `enrich_feed_niche()` before ad/LIVE/own-account checks and pollute `seen_fyp_texts` (`explore/niche-image-check` `7c86f1a` + `explore/niche-seed-feed-2`)
- **Where:** `robotapp/warmup/instagram.py:1514-1551`; `robotapp/warmup/tiktok.py:1398-1451`
- **Failure scenario:** Both runners call `enrich_feed_niche()` (including Step 4 image inference) *before* checking sponsored/ads, TikTok LIVE rooms/previews, and `is_own_account`. On TikTok, `L1424-1427` appends to `seen_fyp_texts`/`seen_fyp_img_hits` *before* those `continue` guards, inflating `fyp_niche_min_60pct` with LIVE rooms and own-account clips.
- **Minimal fix:** Move ad/LIVE/`is_own_account` guards ahead of `enrich_feed_niche()`, and append `seen_fyp_texts`/`seen_fyp_img_hits` only after post-enrichment skips pass.

#### H-C10-7. `cli.py:2045-2049` `ensure_vpn` skips its 25s wait loop on a single transient initial `vpn_state` hiccup, bypassing `4d19ce4`'s startup retry (`explore/nsf2-fixes` `4d19ce4` + `explore/nsf2-robustness`)
- **Where:** `robotapp/warmup/nichebench.py:2532-2541`; `robotapp/cli.py:2045-2049, 2093-2095`
- **Failure scenario:** `nichebench.py:2535` only runs its new 2x retry when `startup_ok` is `True`. If a transient ADB hiccup hits the very first `vpn_state()` inside `cli.ensure_vpn` (`cli.py:2045`), `always_on_app` is `""`, so `cli.py:2049` skips the entire 25s wait loop and immediately returns `startup_ok = False` in `0s` (or triggers destructive `pm clear` SFA rebuild when `proxy_id` is set).
- **Minimal fix:** Retry unreadable initial `vpn_state` (`not always_on_app and sfa_alive is None`) inside `cli.ensure_vpn` before deciding whether to wait or rebuild.

#### H-C10-8. `youtube.py:422-428` `safe_filter` discards `force_ocr=True` on focus recovery and amplifies `H-C3-1` false-triggers on `vision:ocr` (`explore/nsf2-youtube` `f13c574`)
- **Where:** `robotapp/warmup/youtube.py:422-428`; `robotapp/warmup/seed_steer.py:625-629`; `robotapp/warmup/base.py:847-875, 916-934`
- **Failure scenario:** On the `force_ocr=True` pass of `find_with_ocr_fallback`, if focus recovery runs inside `safe_filter`, `youtube.py:427` re-reads `self.screen.elements()` **without `force_ocr=True`**, dropping OCR elements on the restored screen. Because `_detect_focus_hijack` also scans `vision:ocr` text and YouTube always shows `"Download"`, any video/OCR text containing `"goroutines"` or `"usb preferences"` / `"your phone is charging"` now fires `press_back()` + `start_recovery_app()` during `_with_optional_ocr`.
- **Minimal fix:** Require OS/SFA package/resource-id or `fore_app()` confirmation in `_detect_focus_hijack` (ignoring `vision:ocr` and caption IDs), and preserve `force_ocr=True` when re-reading after recovery.

### OPEN FROM CYCLE 3

#### H-C3-1. `base.py:842-930` `_recover_focus_and_os_overlays()` false-triggers on normal video captions, swallows fatal stops, and uses 1.0s Windows ADB `mCurrentFocus` (`explore/nsf2-youtube` `5dcfadf`)
- **Where:** `robotapp/warmup/base.py:842-930`
- **Failure scenarios:**
  1. `_detect_focus_hijack()` checks `"your phone is charging"`, `"use usb for"`, `"goroutines"`+`"dashboard"`/`"upload"`/`"download"` against **all** element text/desc (including video captions/comments!), triggering `press_back()` + `start_recovery_app()` on normal videos.
  2. Line `892` runs `dumpsys window | grep -m1 mCurrentFocus` with `timeout=1.0` (regularly times out on Windows ADB, and misses `mFocusedWindow=` when `mCurrentFocus=null` — the exact bug `9a6e688` just fixed in `adb.py:focused_window()`).
  3. Lines `893`, `916`, `925` swallow `OutsideWindow`, `AdbLinkLostError`, `NeedsHuman`, `SessionCutoff`, and `NonRecoverableStop`; line `928` ignores `_resume_app_after_vpn()` returning `False` and still returns `recovered_focus = True`.

#### H-C3-2. `nichebench.py:2156-2180` IG comments-sheet recovery swallows fatal `GuardedScreen` stops and false-matches `"Reply"` (`explore/nsf2-fixes` `bbc2b52`)
- **Where:** `robotapp/warmup/nichebench.py:2097-2104, 2156-2180`
- **Failure scenario:** `try: live_after = filter_app_elements(gate.screen.elements()) ... gate.screen.press_back() ... except Exception: pass` (`L2177`) silently drops `NonRecoverableStop` (CAPTCHA/heat/battery), `OutsideWindow`, `user_guard`, and `AdbLinkLostError` raised by `GuardedScreen.elements()`. Matching bare `e.says("Reply")` with no bounds/container check also risks pressing Back on a Reel caption/button containing `"Reply"`.

#### H-C3-3. `adb.py:227-235, 481, 526` `_MUTATING_ADB_SHELL_RE` misses mutating commands and skips `TimeoutError` (`explore/nsf2-robustness` `709c4c0`)
- **Where:** `robotapp/adb.py:227-235, 481, 526`
- **Failure scenario:** `_MUTATING_ADB_SHELL_RE` omits `cmd wifi`, `cmd vpn`, `cmd appops`, `cmd notification`, `cmd deviceidle`, `content`, `setprop`, `sh -c`, `kill`, `pkill`, and `echo ... >`, so drops on those commands replay silently. Worse, `L481, 526` exclude `TimeoutError`/`socket.timeout`, so a timed-out `input tap` or `am start` after dispatch still retries and can double-fire!

#### H-C3-4. YouTube Shorts OCR crop breaks 2 tests via signature & missing `.guard` (`explore/nsf2-youtube` `1d909c8`, `a86ec4a`)
- **Where:** `robotapp/ui.py:668, 737`; `tests/test_first_post_checks.py:481`; `tests/test_nsf2_yt_shorts_ocr.py:916`
- **Failure scenarios:** `ui.py:737` passes `y_range=...` unconditionally to `self._ocr_elements(...)`, breaking `test_u2_ocr_runs_only_when_the_caller_requests_it` (monkeypatched zero-arg lambda); `a86ec4a` constructs `U2Screen.__new__(U2Screen)` without `.guard`, failing `test_shorts_ocr_crops_fullscreen_shorts_only_and_offsets_bounds` at `ui.py:668`.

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

## 3. MEDIUM (New Cycle 10 Findings + Open Cycle 1–3 Items)

### NEW IN CYCLE 10
1. **`M-C10-1` — `clip_length.py:236-241, 368-375, 389` (`explore/nsf2-fixes` `e45af72`):** TikTok `:id/vxb == 0.0` buffering values are still saved in `last_tt_progress` and used in `dv_prev = cur_val - prev_val` without checking `prev_val > 0.0` (e.g., 2s buffering at `0.0` + 1s play to `1000` -> 3x over-estimate `30s`), bypassing the `first_tt_progress > 0.0` guard.
2. **`M-C10-2` — `clip_length.py:360-366` (`explore/nsf2-fixes` `e45af72`):** TikTok wrap-around loop formula accepts `prev_val >= 801` and `wrapped_dv <= 9500`, misclassifying a player restart-to-0 (`915 -> 50` in `5s`) as a `5.5s` `"loop"` and terminating watch early (`base.py:1157`). Require `prev_val >= 3500`–`5000` for wrap-loop resolution.
3. **`M-C10-3` — `ui.py:753-831, 1138-1238` & `feed_enrich.py:924` (`explore/niche-image-check` `8bc0106`):** YouTube Shorts still double-captures because `_extract_shorts_meta_with_ocr`/`_resolve_youtube_shorts_elements` run OCR before `enrich_feed_niche()` (leaving `ocr_used=False -> reuse_cached_frame=False`), and `U2Screen` tap/swipe/back never clear `last_frame`/`_last_frame_ts`/`_last_frame_xml`.
4. **`M-C10-4` — `first_post.py:233-248, 276-292`, `nichebench.py:204, 2204-2226`, `organic_feed.py:426-430` (`explore/niche-image-check` `7c86f1a`):** Using `image_reason` as synthetic `effective_caption` causes duplicate `stable_target_id`/`stable_watch_id` collisions across two captionless clips by the same creator (tripping snap-back retry or dropping clip 2), leaks `"image:..."` into `caption`/`text`, and `nichebench.py:204` still rejects `not real_feed_text(raw_text)` even when `image_reason` is set.
5. **`M-C10-5` — `first_post.py:449` & `cli.py:2512` (`explore/niche-image-check` `7c86f1a`):** `first_post.collect()` and `cli.py` feed sampling only re-raise `(NeedsHuman, SessionCutoff)`, swallowing `NonRecoverableStop`, `OutsideWindow`, `LockHeld`, and `AdbLinkLostError` now raised by `niche_image`. Also `feed_enrich.py:906` overwrites `app_els = []` on transient post-mutation refresh failure (wiping caller elements), and `tiktok.py:1424-1427, 1594-1604` `fyp_img_iter` can desync on whitespace-only `niche_text`.
6. **`M-C10-6` — `base.py:931-934, 998, 1011, 1099-1109` & `playback_proof.py:1136-1143` (`explore/nsf2-fixes` + `explore/nsf2-youtube`):** (a) `base.py:998, 1011` passes `self.clock() + 5.0` to `vpn_state` which compares against `time.monotonic()` (clock-domain mismatch); (b) `base.py:931-934` emits `"focus recovered"` and returns `True` even when `_resume_app_after_vpn` returns `False`; (c) `_playback_proof_active` skips `u2.detach()` even on `start_ok=False` and 180–330s YouTube long-form watches; (d) `safe_filter` Recents recovery was only wired in `youtube.py:422`, not `youtube.py:441` / `tiktok.py` / `instagram.py` (`AGENTS.md` Rule #1).
7. **Cycle 10 LOW notes:** `niche_image.py:266` puts `"henya_the_genius"` (real VShojo VTuber) in `_VT_NON_CHARACTER_BASES`; `niche_image.py:781-865` minor `classify_frame()` vs `close()` TOCTOU; `youtube.py:422` `filter_app_elements(raw or [])` None guard; `instagram.py:1665` post-watch chain uses pre-watch `kind == "niche"`; `search_stream.py:133` should check `is_own_account` on both `creator` and `match_creator`.

### OPEN FROM CYCLES 1–3
1. **`ui.py:645-660` (`explore/nsf2-youtube` `1d909c8`):** `_shorts_ocr_y_range()` crops `0.40..0.94h` on ALL fullscreen YouTube Shorts `elements(force_ocr=True)` calls, blinding `feed_enrich.py` Step 3 OCR to top-half (`0.00..0.40h`) VTuber titles, logos, and overlays.
2. **`feed_enrich.py:553-570` & `instagram.py:165-179` (`explore/niche-seed-feed-2` `5e66dc3`):** `_collapse_expanded_caption`'s `opened_sheet` loop calls `screen.press_back()` up to 2x with no `phone.fore_app()` check and catches bare `Exception` around `screen.elements()` (`_FATAL_STOP` still omits `ScreenTimeout`). `_reel_caption` `<creator> said ...` fallback runs whenever `not caption_boxes`, even outside an expanded sheet if `clips_caption_component` failed to hydrate.
3. **`instagram.py:507-518, 629-634` (`explore/nsf2-fixes` `bbc2b52`):** `_lookalike_rotation_enabled()` now enables lookalike miss rotation on `vtubers` automatically (fine for test brand) and resets `self._nsf2_search_used = False` up to 2x (`vtubers_miss_retries < 2`), allowing up to 3 live searches per run on `vtubers` (ensure `nsf2_evidence.py` denominator expectations align).

### OPEN FROM CYCLES 1 & 2
All Cycle 2 Medium items (`#1–#12` covering `niche_image.py` WD-v3 tag audit / double ADB capture / captionless drop / fail-closed & download integrity, `vpn.py` ANR focus & `read_http_proxy`, `g2g.py` DND strand & `journal.pressed()`, `cli.py` `_tap_start_if_present` & leaks, `probe_device.py` YouTube multi-channel XML, `instagram.py:296` Back exit, `feed_enrich.py` Tako `" more"`, `tiktok.py` scrolled profile & `seen_watch_ids`, `reconnect.py` Step 5 mDNS) and Cycle 1 Medium items remain open, along with the 4 pre-existing `main` safety holes (`_open()` force-stop before `_guard_no_prior_publish`, missing GTA 6 / User 0 guards in `cmd_login`/`cmd_post`/`cmd_sitting`, `U2Screen` User 0 `XOSLauncher` force-stop, etc.).

---

## 4. Cycle 3 & Cycle 10 Test Gaps
1. **Zero blackout test covering `nichebench.py:2668-2674` (`force_stop` inside `with guard.cleanup():` when `worker is not None` and `phone` has `force_stop`)** — hid **C-C3-1**.
2. **Zero test covering `base.py:_dismiss_foreign_pip()` on User 0 (`G2G`) or with `GuardedScreen.elements()` raising `NonRecoverableStop`/`OutsideWindow`** — hid **C-C3-2**.
3. **Zero test covering `base.py:_check_vpn`/`_resume_app_after_vpn` and `youtube.py:_with_optional_ocr` propagating `OutsideWindow`/`AdbLinkLostError`/`LockHeld`** — hid **C-C10-1**, **C-C10-2**.
4. **Zero test covering `watch_niche_item(..., max_watch_s=85.0)` with `est_len_s > 121.4s` (`full=True` & `can_write()` invariants)** — hid **H-C10-1**.
5. **Zero end-to-end test feeding an image-rescued `WatchEvidence` `search_stream` run into `tools/nsf2_evidence.py:audit_attempt()`, or testing `capture_screen_frame_rgb()` with `VisionScreen` / bounded guard timeouts, `feed_enrich` Step 3 OCR drift, benign `"2fa"`/`"not a robot"` captions, or cached zero-network `download_models()`** — hid **H-N3 #2**, **H-C10-3**, **H-C10-4**, **H-C10-5**, **H-C10-6**.
6. **Zero negative test verifying `base.py:_detect_focus_hijack()` ignores `"your phone is charging"` or `"goroutines"`+`"upload"` inside video captions/OCR, or `safe_filter` preserving `force_ocr=True` on recovery** — hid **H-C3-1**, **H-C10-8**.
7. **Zero test covering `nichebench.py:2187` IG comments-sheet fatal-stop propagation, `adb.py` `_MUTATING_ADB_SHELL_RE` gaps/`TimeoutError`, `clip_length.py` `:id/vxb == 0.0` `last_tt_progress` & low-`prev_val` restart, or top-half YouTube Shorts OCR with `_shorts_ocr_y_range`** — hid **H-C3-2**, **H-C3-3**, **M-C3-1**, **M-C10-1**, **M-C10-2**.

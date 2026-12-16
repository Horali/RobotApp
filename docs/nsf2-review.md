# NSF2 Deep Code Review (Ranked) — Cycle 9

Reviewed branch: `explore/nsf2-integration` (`2293c63`, merging `explore/nsf2-fixes` `d12d75f` and `explore/nsf2-youtube` `26b9bb1` cleanly on `dc11604`) vs `origin/main` (`8f38cd3`).
Cycle 9 delta: `2` catch-up merge commits (`d12d75f`, `26b9bb1`) syncing `explore/niche-seed-feed-2` (`fddd6a7`); `git diff dc11604..2293c63` is empty (`0` code or test lines changed since Cycle 3 `a6c5b56..d86e0de`).
Full pytest result (exact from Cycle 3 on identical code/tests): **`2116 passed, 18 failed, 0 skipped`** (`2134` total).
Review date: `2026-12-16 11:36 WIB`. Every finding below was verified directly in the source files.

---

## PM Action Matrix by Branch (Zero-Overlap Fix Dispatch)

| Branch / Thread | Failing Tests (`18` total) | Open CRITICAL Blockers | Top Open HIGH Blockers |
| --- | --- | --- | --- |
| **`explore/niche-seed-feed-2`** (`RobotApp-nsf2`) | `3`: `tests/test_nsf2_route_integration.py` (3 tests fail after `test_nsf2_cleanup_integration.py:57` reloads `nichebench`, breaking `youtube.py:681` `_uses_guarded_screen`) | **`C-N1`** (`recovery.py:66-76,156-165` strips `:id/title`/`:id/desc` across ALL 4 Guard 0 wordlists — docs `fddd6a7` confirm only caption `"puzzle"` was intended), **`C3`** (`nsf2_evidence.py:150` drops `creator_handle`/`niche_extract`), **`C5`** (`playback_proof.py:1104,1143` `driver.sleep` leak), **`C7`** (`creators.py` GTA 6 Clips leak via `extra_keywords`/`learned_handles`), **`C8`** (`feed_enrich.py` SystemUI blind on `U2Screen` + pre-tap ads/LIVE), **`C9`** (`ProbeDriver` writes `data/learned_creators.json` + `_read_store()` wipe), **`C11`** (YT blank-grid recovery missing `seed_profile` + double events) | `H-N1` (1-edit OCR `sololive`/`HaloLive`/`ironhouse`/`ytuber_clips`, `d->ol`, `vallure`), `H-N9` (`feed_enrich` swallows `write_guard`/`search_guard` + `remaining_items` starves 10–20 feeds), `H-N10` (YT CTA watermark on primary creator + 1-char `@9`), `H1`/`H2` (`creators.py` & `niche_extract.py`), `H8` (`extract_player_time_s` `None` on real YT Shorts + looping clips), `H11` (3-app `same_creator=False` caption leak), `H13` (`out.mkdir()` before lock), `H17`/`H18` (`youtube_route.py` blank-Litho & 22/34 hyphenated titles), `H20`/`H21`/`H22`/`H23`/`H24`/`H25` |
| **`explore/nsf2-fixes`** (`RobotApp-nsf2-fix`) | `13`: `test_nsf2_batch_c_resilience.py:132` (expects `tap_xy` retry vs `C1` fix); `test_nsf2_tiktok.py:316,547` + `test_nsf2_verified_continuation.py:222` (3 deadline crashes); `test_nsf2_tiktok.py:400,426` (2 `>= 38.0` asserts); `test_warmup_search_replay.py:169` (`21 < 20` backs) + all `6` `test_search_stream.py` (`refresh_feed_tab`) | **`C-C3-1`** (`nichebench.py:2668-2674` `force_stop` inside `guard.cleanup()` BEFORE `05:30-10:00` blackout check), **`C-C3-2`** (`base.py:932-985` `_dismiss_foreign_pip()` `force_stop` with no `user != 0` or active-upload guard + swallowed stops), **`C2`** (`WatchEvidence` stays hooked during post-seed `sample_probe_feed`), **`C4`** (`base.py:1100-1136` wall-clock credits VPN/Play-sheet stalls + screencap before `check_environment()`), **`C6`** (`niche_writes.py` bypasses `engage_after_s`, Day-1 follow ban, `is_own_account` for non-`vtubers` brands), **`C10`** (`tiktok.py:350`, `base.py:768,1000,1011,1078,1300`, `nichebench.py:2177,2242`) | `H-N2` (`first_post.py:refresh_feed_tab` 3x Back with no `fore_app()` check), `H-C3-2` (`nichebench.py:2156-2180` IG comments-sheet swallow + `"Reply"`), `H5` (stale pre-watch `elements` in `niche_writes`), `H6`/`H7` (`clip_length.py` caption `"of 5 seconds"` & `:id/vxb` latency skew), `H9` (`nichebench.py:2015-2033` outside `try`), `H19` (`search_stream.py` mid-player ad + `@hololive` `creator_stems`), `H26` (`<=6 min` probe loop + `tiktok.py:944,975`), `H27`/`H28` (`_follow_creator` `:id/tf5`) |
| **`explore/nsf2-youtube`** (`RobotApp-nsf2-yt`) | `2`: `test_first_post_checks.py:481` (`y_range` kwarg on monkeypatched `_ocr_elements`); `test_nsf2_yt_shorts_ocr.py:916` (`U2Screen.__new__` missing `.guard`) | **`C11`** (shared with `niche-seed-feed-2`: YT blank-grid recovery missing `seed_profile` + double events), **`C12`** (`YouTubeWarmup.run()` never verifies `spec.account_handle`), **`C10`** (`youtube.py:299,341,647,2810,2960` + `base.py:893,916,925`) | `H-C3-1` (`base.py:842-930` `_recover_focus_and_os_overlays` caption false-trigger, 1.0s `mCurrentFocus`, swallowed stops), `H-C3-4` (2 OCR test breaks), `H10` (`youtube.py:782-816,1804-1838` `non_niche_skips` shadows drift), `H16` (`_subscribe_seed_channel` after `end_item()`), `M-C3-1` (`ui.py:645-660` 40–94% crop blinds top-half `feed_enrich` OCR) |
| **`explore/nsf2-robustness`** (`RobotApp-robust`) | `0` (all 5 Cycle 2 breaks fixed in `709c4c0`; live `robust_tt_3` passed at `10:04 WIB`, `5d0cde9`) | **`C-N2`** (`popups.py:410-436` `android:id/content` matches 45/45 real XML dumps -> 100% pass-through + direct ADB tap), **`C-N3`** (`input_driver.py:218,262-264` `bufsize=1` flushes before `dispatched=True` + `ui.py:784` `long_press` `retries=1`), **`C-N5`** (`probe_device.py:961,1251-1266,1371-1384` `_OCR_LOOKALIKE_TRANS` + YT OCR overwriting confirmed wrong handle), **`C10`** (`recovery.py:132-145,339-355,425-482` `stage_2d` zero fatal-guard checks; `vpn.py:344-455,934-1266`) — note: none of these 4 were exercised by TikTok `--feed-only` `robust_tt_3` | `H-C3-3` (`adb.py:227-235,481,526` `_MUTATING_ADB_SHELL_RE` gaps + `TimeoutError` replay), `H-N4` (`cli.py:823-830` `setup_vpn` `finally:` outside `_phone_cleanup`), `H-N5` (`adb.py:201-204,569-628` `_shell_via_socket_once` replay + v2 EOF=0), `H-N6` (`vpn.py` tight-deadline floors + `base.py` shared 10s deadline), `H-N7` (`reconnect.py` Samsung denylist gaps), `H-N8` (`window.py:384-400` 64-bit `ctypes` `argtypes`/`restype`), `H14` (`probe_recovery._stop_user11_verified` fail-open + `open_pinned_usb_phone` hardware verify), `C-N4` (`ui.py` `_stroke_dispatched` on swipe/drag + `press_back` `retries=1`) |
| **`explore/niche-image-check`** (`RobotApp-imgcheck`) | `0` (`tests/test_niche_image.py` `14/14` pass; default OFF) | **`C-N6`** (`niche_image.py:683-740` bypasses `WindowGuard` on `capture_frame_adb` fallback, 60s unbounded `screencap_bytes()`, no `ChallengeActivity`/CAPTCHA/`fore_app` guard, stale `pre_expand_els` in Step 4) | `H-N3` (post-watch drop of `image_reason` across TT/IG/YT, `nichebench`/`nsf2_evidence` clash, unguarded `search_stream.py:118-144`, `niche_image.py:460-512` DCL race); Medium #1–#4 (20+ real VTuber tags in `non_vt_char_indices`, double ADB capture after OCR, captionless drop in `first_post.py`, unpinned HF downloads) |

---

## 0. Cycle 1 & 2 -> Cycle 3/4 Resolution Tracker

| Finding ID | Status | Summary |
| --- | --- | --- |
| **H3** (`U2Screen._rebind_u2` dead-device pin) | **FIXED** | `ui.py:398-502` (`explore/nsf2-robustness`). |
| **H12** (`PhoneLock` 30m lease expiry on >30m probes) | **FIXED** | `nichebench.py:2381-2385` (`483c4d6`) sets `until = opened_at + max(30, minutes + 10)`. |
| **H15** (IG early follow exit before verified target) | **FIXED** | `instagram.py:1259-1283` (`4d2f3cb`). |
| **H26 (`NSF2_MAX_START_C=nan`)** | **FIXED** | `nichebench.py:2454-2458` (`483c4d6`) validates `math.isfinite` and `> 0`. |
| **Main #3 (`cmd_setup_next` `int` vs `set[str]`)** | **FIXED** | `cli.py:1143-1144` (`9a6e688`) uses `busy_users = {s["user_id"] ...}` and deletes dead `free`/`taken`. |
| **Main #3 (`adb.py:focused_window` `=null` line 0)** | **FIXED** | `adb.py:1070-1076` (`9a6e688`) skips lines ending in `=null`. |
| **Main #4 (`U2Screen` missing entry `guard.check`)** | **FIXED** | `ui.py:1093-1275` (`9a6e688`) guards `clear_field`, `press_back`, `hide_keyboard`, `swipe_up`, `size`, `clipboard`, `focused_text` and re-raises `_is_fatal_guard_error` on `swipe_curve`/`swipe_up`/`drag`. |
| **H-N11 (robustness test breaks)** | **FIXED** | `709c4c0` fixed all 5 Cycle 2 robustness test breaks (`test_adb_persistent_socket`, `test_login_flow`, `test_nsf2_cleanup_integration`, `test_step_runner_perf`, `test_youtube_you_tab`). |
| **H4 (`adb.py:start_app` silent failure)** | **PARTIAL** | `483c4d6` fixed cached-component `_am_start_ok` and `if int(user) != 0:` for `pm install-existing`. Remaining: `vpn.py:693,722` cached-component parity and `adb.py:1153,1245` `saw_clean_shell` masking `AdbError`. |
| **H14 (`probe_device`/`probe_recovery`)** | **PARTIAL** | `483c4d6`/`d8c99f5`/`709c4c0` added `guard.check()` to `open_pinned_usb_phone()`, fail-closed `am get-current-user` on `AdbPhone`, `prefer_transport` for USB+mDNS, and report-preserving `finally:`. Remaining: `open_pinned_usb_phone` still skips `verify_hardware_identity()` / relink verify, and `probe_recovery._stop_user11_verified` (`L154-175`) still fails OPEN on error/empty output. |
| **C-N4 (`U2Screen` swipe/drag/back)** | **PARTIAL** | `9a6e688` fixed fatal-guard propagation on `swipe_curve`/`swipe_up`/`drag`; `_stroke_dispatched` double-swipe/drag and `press_back`/`long_press` `retries=1` remain open. |
| **C-N1, C-N2, C-N3, C-N5, C-N6, C2–C12, H-N1..H-N10, H1–H28 (others)** | **OPEN** | Unfixed at `d86e0de`; listed below with Cycle 3 additions. |

---

## 1. CRITICAL (Must Fix Before Landing on `main`)

### NEW IN CYCLE 3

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
- **C-N6 (`explore/niche-image-check` `f963787`, `4999bd1`):** `robotapp/warmup/niche_image.py:683-740` bypasses `WindowGuard` when falling back to `capture_frame_adb(..., timeout=8.0)`, calls `screencap_bytes()` with 60s unbounded default timeout, and never checks `ChallengeActivity` / CAPTCHA / `fore_app()` / `current_user()` (while `feed_enrich.py` Step 4 validates `is_real_video_player()` on stale `pre_expand_els`).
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

## 2. HIGH (New Cycle 3 Findings + Open Cycle 1 & 2 Findings)

### NEW IN CYCLE 3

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
  - `H-N3` (`explore/niche-image-check`): post-watch drop of `image_reason` across TT/IG/YT (`instagram.py:1614`, `tiktok.py:1524`, `youtube.py:2286`), `nichebench`/`nsf2_evidence` clash, unguarded `search_stream.py:118-144`, `niche_image.py:460-512` DCL race.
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

## 3. MEDIUM (New Cycle 3 Findings + Key Open Items)

### NEW IN CYCLE 3
1. **`ui.py:645-660` (`explore/nsf2-youtube` `1d909c8`):** `_shorts_ocr_y_range()` crops `0.40..0.94h` on ALL fullscreen YouTube Shorts `elements(force_ocr=True)` calls, blinding `feed_enrich.py` Step 3 OCR to top-half (`0.00..0.40h`) VTuber titles, logos, and overlays.
2. **`feed_enrich.py:553-570` & `instagram.py:165-179` (`explore/niche-seed-feed-2` `5e66dc3`):** `_collapse_expanded_caption`'s `opened_sheet` loop calls `screen.press_back()` up to 2x with no `phone.fore_app()` check and catches bare `Exception` around `screen.elements()` (`_FATAL_STOP` still omits `ScreenTimeout`). `_reel_caption` `<creator> said ...` fallback runs whenever `not caption_boxes`, even outside an expanded sheet if `clips_caption_component` failed to hydrate.
3. **`instagram.py:507-518, 629-634` (`explore/nsf2-fixes` `bbc2b52`):** `_lookalike_rotation_enabled()` now enables lookalike miss rotation on `vtubers` automatically (fine for test brand) and resets `self._nsf2_search_used = False` up to 2x (`vtubers_miss_retries < 2`), allowing up to 3 live searches per run on `vtubers` (ensure `nsf2_evidence.py` denominator expectations align).

### OPEN FROM CYCLES 1 & 2
All Cycle 2 Medium items (`#1–#12` covering `niche_image.py` WD-v3 tag audit / double ADB capture / captionless drop / fail-closed & download integrity, `vpn.py` ANR focus & `read_http_proxy`, `g2g.py` DND strand & `journal.pressed()`, `cli.py` `_tap_start_if_present` & leaks, `probe_device.py` YouTube multi-channel XML, `instagram.py:296` Back exit, `feed_enrich.py` Tako `" more"`, `tiktok.py` scrolled profile & `seen_watch_ids`, `reconnect.py` Step 5 mDNS) and Cycle 1 Medium items remain open, along with the 4 pre-existing `main` safety holes (`_open()` force-stop before `_guard_no_prior_publish`, missing GTA 6 / User 0 guards in `cmd_login`/`cmd_post`/`cmd_sitting`, `U2Screen` User 0 `XOSLauncher` force-stop, etc.).

---

## 4. New Cycle 3 Test Gaps
1. **Zero blackout test covering `nichebench.py:2668-2674` (`force_stop` inside `with guard.cleanup():` when `worker is not None` and `phone` has `force_stop`)** — hid **C-C3-1**.
2. **Zero test covering `base.py:_dismiss_foreign_pip()` on User 0 (`G2G`) or with `GuardedScreen.elements()` raising `NonRecoverableStop`/`OutsideWindow`** — hid **C-C3-2**.
3. **Zero negative test verifying `base.py:_detect_focus_hijack()` ignores `"your phone is charging"` or `"goroutines"`+`"upload"` inside video captions** — hid **H-C3-1**.
4. **Zero test covering `nichebench.py:2156-2180` propagating `NonRecoverableStop`/`OutsideWindow` or rejecting non-comment `"Reply"` labels** — hid **H-C3-2**.
5. **Zero test covering `adb.py` `_MUTATING_ADB_SHELL_RE` on `cmd wifi`/`content`/`setprop`/`echo >` or `TimeoutError` after mutating command dispatch** — hid **H-C3-3**.
6. **Zero test verifying `feed_enrich.py` Step 3 OCR still sees top-half (`y < 0.40h`) YouTube Shorts overlays with `U2Screen._shorts_ocr_y_range` active** — hid **M-C3-1**.

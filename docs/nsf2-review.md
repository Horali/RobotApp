# NSF2 Deep Code Review (Ranked) — Cycle 2

Reviewed branch: `explore/nsf2-integration` (`5aec910`) vs `origin/main` (`be4fe5d`).
Cycle 2 delta reviewed: `6400067..5aec910` (`28` code files, `+3,377 / -878` lines, including `explore/nsf2-robustness` `e1b5c6c`, `explore/niche-image-check` `0fe1784`, `explore/niche-seed-feed-2` `42b701d`, `explore/nsf2-fixes` `96aaa59`, `explore/nsf2-youtube` `58425de`).
Full pytest result: **`2102 passed, 22 failed, 0 skipped`** (`2124` total, `23m 58s`).
Review date: `2026-12-16 04:18 WIB`. Every finding below was verified directly in the source files.

---

## 0. Cycle 1 -> Cycle 2 Resolution Tracker

| Cycle 1 ID | Status | Summary |
| --- | --- | --- |
| **H3** (`U2Screen._rebind_u2` dead-device pin) | **FIXED** | `ui.py:398-502` (`explore/nsf2-robustness`) commits `self.serial` only after `_attach()` succeeds and runs `guard.check()`. |
| **H15** (IG early follow exit before verified target) | **FIXED** | `instagram.py:1259-1283` (`explore/nsf2-fixes` `4d2f3cb`) calls `record_full_watch()` before `_maybe_follow_seed_creator()`. |
| **C1** (`ui.py` `tap_xy` + `input_driver.py` double-Post) | **PARTIAL** | `u2` path fixed (`ui.py:740-752`, breaks `test_nsf2_batch_c_resilience.py:132`); **`InputDriver` `bufsize=1` line-buffered write still leaks double/triple-tap** (see **C1** below) and `long_press()` still uses `retries=1`. |
| **C10** (swallowed hard stops) | **PARTIAL** | Fixed in `ui.py` read/tap/clear, `window.py`, and parts of `adb.py`/`vpn.py`/`recovery.py`; still open in `ui.py` swipes/drags, `recovery.py:stage_2d/2c`, `tiktok.py:350`, `base.py:759,839,850,919,1141`, `youtube.py`, plus new swallow in `nichebench.py:2182`. |
| **H4** (`adb.py:start_app` silent failure) | **PARTIAL** | Main path fixed (`adb.py:1137-1244`); cached-component path (`L1120-1122`, `vpn.py:693,722`), `pm install-existing --user 0` (`L1173`), and `saw_clean_shell` masking `AdbError` (`L1153,1245`) remain open. |
| **H9** (post-seed feed cutoff fails passed seed probe) | **PARTIAL** | Loop wrapped in `except SessionCutoff("window_cutoff")` (`nichebench.py:2041-2246`), but `refresh_feed_tab`/`_back_to_feed`/`gate.tap` (`L2015-2033`) stay outside `try:`. |
| **H14** (`probe_recovery`/`cleanup_probe`/USB verify) | **PARTIAL** | `cleanup_probe` gates `stop_user(11)`/TZ on `owner_ok`; `_stop_user11_verified` (`probe_recovery.py:154-175`) still fails OPEN on error/empty output; `open_pinned_usb_phone` (`probe_device.py:744-798`) still skips `guard.check()` and `verify_hardware_identity()`. |
| **H20** (`feed_enrich.py` production issues) | **PARTIAL** | TT `:id/cqd` collapse + IG 30px guard + YT pass-1 OCR cache added; IG Step 1 settle still defeated, YT post-watch OCR discarded, collapse unverified, `not _same_creator` unrecovered. |
| **H28** (TT `_extract_meta` + `_follow_creator` `:id/tf5`) | **PARTIAL** | Class-qualified `_META_*` fixed (`540ef2f`, fixing `test_nichebench.py:92`); `_follow_creator` (`tiktok.py:1785-1793`) still fails on `:id/tf5`. |
| **Main #2** (`popups.py` ANR guard) | **OPEN (BROKEN)** | `_is_system_dialog_tree()` (`popups.py:410-436`) includes `"android:id/"`, matching `android:id/content` on **45/45 real XML fixtures** -> 100% pass-through + direct ADB tap (escalated to **C2**). |
| **Main #3** (`adb.py` `AdbLinkLostError` + socket replay) | **PARTIAL** | `fore_app`/`package_version`/`focused_window` and persistent shell fixed; `online()` (`L891`), `_shell_via_socket_once()` (`L569-628`), `_adb_read_shell_v2` EOF (`L203`), and `focused_window()` line 0 (`L1060`) remain open. |
| **C2–C9, C11, C12, H1, H2, H5–H8, H10–H13, H16–H19, H21–H27** | **OPEN** | Unchanged since Cycle 1; carried forward below. |

---

## 1. CRITICAL (Must Fix Before Landing on `main`)

### NEW IN CYCLE 2

#### C-N1. `robotapp/recovery.py` strips universal `:id/title` and `:id/desc` across ALL apps and ALL Guard 0 wordlists, blinding CAPTCHA, password, 2FA, and logged-out detection
- **Where:** `robotapp/recovery.py:66-76, 156-165`
- **Owner:** `explore/niche-seed-feed-2` (`42b701d`)
- **Failure scenario:** `_USER_CONTENT_IDS` strips every element whose `resource_id` ends with `:id/title` or `:id/desc` with **no package check**, **no video-player check**, and **before all four** Guard 0 checks (`CAPTCHA_WORDS`, `PASSWORD_WORDS`, `CODE_WORDS`, `LOGGED_OUT_WORDS`). Real Android/GMS/TikTok/IG modal dialogs use `:id/title` and `:id/desc` (verified in repo fixtures `tiktok_gms_signin_sheet.xml`, `youtube_accounts_sheet.xml`, `google_settings_accounts.xml`). Verified bypasses returning `detect_non_recoverable(...) is None`:
  1. TikTok modal CAPTCHA (`com.zhiliaoapp.musically:id/title` `"Slide to verify"` + `:id/desc` `"Drag the slider to fit the puzzle"`).
  2. Instagram modal human check (`com.instagram.android:id/title` `"Confirm you're human"`).
  3. GMS/Android 2FA & password prompts (`com.google.android.gms:id/title` `"2-Step Verification"`, `android:id/title` `"Enter your password"`).
  4. TikTok/IG session-expired dialogs (`:id/title` `"Session expired"`, `:id/desc` `"Log in to TikTok"`).
- **Fix direction:** Never strip `:id/title` or `:id/desc` globally. Exempt only the single ambiguous word `"puzzle"` (never `"captcha"`, `"slide to verify"`, `"verify you are human"`, password, 2FA, or logged-out phrases), and only on a confirmed feed video player for that app's exact caption ID.

#### C-N2. Broken `_is_system_dialog_tree()` guard matches `android:id/content` on 100% of real app screens and fires direct `adb shell input tap` (bypassing `GuardedScreen`)
- **Where:** `robotapp/popups.py:46-50, 369-375, 410-436`; `robotapp/ui.py:692`
- **Owner:** `explore/nsf2-robustness` (`444fdee`)
- **Failure scenario:** `_SYSTEM_DIALOG_RES_MARKERS` includes `"android:id/"` (`L411`). Every real TikTok/IG/YT hierarchy dump (**45/45 XML fixtures verified**) contains `<node resource-id="android:id/content">`, so `_is_system_dialog_tree()` returns `True` on **100% of real social-app screens** (and `L436` also returns `True` on blank-Litho/OCR screens with no listed IDs). Worse, `444fdee` added all 4 ANR/crash rules to `_DIRECT_ADB_TAP_RULE_IDS` (`L46-50`): any caption or Post-composer text containing `"has stopped"`, `"not responding"`, or `"get notifications"` now triggers direct `adb shell input tap` (bypassing `GuardedScreen`) or `press_back()` on every `U2Screen.elements()` read.

#### C-N3. `InputDriver` line-buffered `stdin` (`bufsize=1`) can STILL double/triple-tap `Post` / `Share` / `Upload` (Cycle 1 `C1` partial)
- **Where:** `robotapp/input_driver.py:218, 259-291, 338-368`; `robotapp/ui.py:716-752, 784`
- **Owner:** `explore/nsf2-robustness` (`444fdee`)
- **Failure scenario:** `_start_backend()` (`L218`) opens `stdin` with `text=True, bufsize=1`. `proc.stdin.write(payload)` (`L262`) flushes every `\n` to the phone daemon **before** `dispatched = True` (`L264`). A `BrokenPipeError`/`OSError` mid-`write()` or during `flush()` leaves `_stroke_dispatched` unset -> `execute_stroke()` retries (`L338, 361`) and `ui.py:720` falls back to `u2` `_do_tap()` (up to 3 taps on `Post`/`Share`/`Upload`). Also `U2Screen.long_press()` (`ui.py:784`) still uses `retries=1`.
- **Fix direction:** Set `dispatched = True` *before* `proc.stdin.write(payload)` (or guard only pre-write `poll() is not None`), and set `retries=0` on `long_press()`.

#### C-N4. `U2Screen` `swipe_curve` / `swipe_up` / `drag` / `press_back` swallow hard stops and can fire 2–4x per call
- **Where:** `robotapp/ui.py:1087-1089, 1100-1176`
- **Owner:** `explore/nsf2-robustness` (`e2c7aaa`, `444fdee`)
- **Failure scenario:** `swipe_curve()` (`L1113`), `swipe_up()` (`L1142`), and `drag()` (`L1160`) catch bare `Exception` around `input_driver` with **no `_is_fatal_guard_error(exc)`** and **no `_stroke_dispatched`** check. When `input_driver` raises `OutsideWindow`, `AdbLinkLostError`, `NeedsHuman`, or `SessionCutoff` (or drops post-dispatch), `swipe_up()`/`drag()` fall into `swipe_curve()` (calling `input_driver` a 2nd time) and then `u2` `_do_swipe` with `retries=1` (up to 4 swipes/drags, swallowing hard stops). `press_back()` (`L1087-1089`) also omits `guard.check()` and uses `retries=1`.

#### C-N5. `account_guard` wrong-account PASS via aggressive `_OCR_LOOKALIKE_TRANS` and YouTube OCR overwriting a confirmed wrong handle
- **Where:** `robotapp/warmup/probe_device.py:961, 969-1005, 1114-1119, 1251-1266, 1348-1384`
- **Owner:** `explore/nsf2-robustness` (`4d4e159`, `7029c2e`)
- **Failure scenario:**
  1. `_OCR_LOOKALIKE_TRANS` (`0->o`, `1/i/|->l`, `5->s`, `8->b`) runs on YouTube accessibility elements too (`L1259-1265`), passing wrong lookalike accounts (`@vtubersclips7o` / `horalixscriptsb`).
  2. **YouTube overwrite (`L1371-1384`):** If `View channel` reads an exact **wrong** accessibility handle (`@wrongaccount`), `norm_handle_strict(yt_handle) != want` triggers `You`-tab OCR (up to `0.60h`). If any text/bio/header mentions `@vtubersclips90`, line `1384` **overwrites** the confirmed wrong handle and passes `account_guard`!
  3. YouTube `View channel` scans down to `max_y_frac=0.60` (`L1264`, covering bio text), and IG `allow_bare=True` (`L1118`) matches bare words in the top 25% of the screen.

#### C-N6. `niche_image.py` live capture bypasses `WindowGuard` on fallback, uses 60s unbounded ADB timeout, and lacks `ChallengeActivity` / CAPTCHA / foreground guards
- **Where:** `robotapp/warmup/niche_image.py:683-740`; `robotapp/adb.py:30, 950-953`; `robotapp/warmup/feed_enrich.py:734-785, 850-865`
- **Owner:** `explore/niche-image-check` (`f963787`, `4999bd1`)
- **Failure scenario (when `ROBOTAPP_NICHE_IMAGE_CHECK=1`):**
  1. `capture_screen_frame_rgb()` calls `screen.verify()` only when present (absent on production `U2Screen`/`VisionScreen`). If `phone.screencap_bytes` is missing or returns `b""`, line `714` falls through to `capture_frame_adb(..., timeout=8.0)` — running up to `3 x 8s = 24s` of raw `subprocess.run(["adb", ...])` with **zero `WindowGuard.check()`** and bypassing `AdbPhone._mark_link_lost()`.
  2. Line `704` calls `screencap_bytes()` with no `timeout=` (inherits `ADB_TIMEOUT = 60s`), blowing past `feed_enrich` `min_s=10.0` and `04:55 WIB` (`search_stream.py:127` checks no deadline at all).
  3. Unlike `playback_proof._check_capture_guards()`, `capture_screen_frame_rgb()` never checks `focused_window()` (`challengeactivity`/`checkpoint`), `fore_app()`, or `current_user()`. Worse, after Step 2 caption expand/collapse in `feed_enrich.py`, `app_els` stays stale `pre_expand_els`, so Step 4 validates `is_real_video_player()` on stale elements and can screenshot a live CAPTCHA/login screen.

---

### OPEN FROM CYCLE 1 (Still Unfixed at `5aec910`)

- **C2 (`explore/nsf2-fixes` + `explore/niche-seed-feed-2`):** `WatchEvidence` stays hooked during post-seed `sample_probe_feed(..., watch_niche=True)` (`nichebench.py:469-492, 2185, 2235, 2541-2581, 2704-2722`), corrupting `playback_evidence.json` (`metrics_mismatch` in `nsf2_evidence.py:297-300` and conflict veto in `nsf2_metrics.py:135-144`).
- **C3 (`explore/niche-seed-feed-2`):** `tools/nsf2_evidence.py:150` `_backed_proof()` omits `creator_handle` and `niche_extract` signals, rejecting valid `WatchEvidence` credits (`@IRyS`, etc.) as `unbacked_credit`.
- **C4 (`explore/nsf2-fixes`):** `robotapp/warmup/base.py:942, 957-978` wall-clock `watch_s` credits VPN / Play-sheet stalls as watched video (bypassing `min_watch_pct_before_write`) and runs `tracker.sample(0.0)` (`screencap_bytes()`) before the first `check_environment()`.
- **C5 (`explore/niche-seed-feed-2`):** `robotapp/warmup/playback_proof.py:1093-1104, 1136-1143` `observe_watch()` permanently leaks `observed_sleep` onto `driver.sleep` whenever `capture_middle()` runs after `finally:` restored `base_sleep`.
- **C6 (`explore/nsf2-fixes`):** `robotapp/warmup/niche_writes.py:101-193` (called by `tiktok.py:1109-1114`, `instagram.py:1255-1258`) weakens warmup write guards for **non-`vtubers`** brands (bypasses `engage_after_s`, Day-1 follow ban, `is_own_account` for likes, and 100% first-write probability). YouTube still never wires `niche_writes`.
- **C7 (`explore/niche-seed-feed-2`):** Off-limits brand `GTA 6 Clips` (`a71775cde9e44208b00c71b2be00fdce` / `gta6`) still leaks through `creators.py:527-569, 673-703` when `extra_keywords` or `learned_handles` is passed.
- **C8 (`explore/niche-seed-feed-2`):** `feed_enrich.py:30-75, 136-167, 631, 724-737` is still blind to `com.android.systemui:` overlays on `U2Screen` (no `.current`, callers pass pre-filtered `app_els`), and `instagram.py:1488` / `tiktok.py:1397` call `enrich_feed_niche()` *before* ad/LIVE checks.
- **C9 (`explore/niche-seed-feed-2`):** Live `ProbeDriver` (`nichebench.py:1721` -> `base.py:378-382`) still writes to production `data/learned_creators.json`, and `learned_creators.py:62-74` `_read_store()` still wipes the entire file on read/JSON error.
- **C10 (`explore/nsf2-fixes` / `explore/nsf2-youtube` / `explore/nsf2-robustness`):** Remaining swallowed hard stops in `tiktok.py:350` (`except RuntimeError` -> raw `adb shell input text`), `base.py:759, 839, 850, 919, 1141`, `youtube.py:299, 341, 647, 2810, 2960`, `recovery.py:132-145, 339-355, 425-482` (`stage_2d` has zero fatal-guard checks!), `vpn.py:344-455, 934-1266`, and new `nichebench.py:2182` (`except Exception: pass` around post-expand `GuardedScreen.elements()`!).
- **C11 (`explore/niche-seed-feed-2` + `explore/nsf2-youtube`):** YouTube `_recover_blank_shorts_grid_and_watch()` (`youtube.py:686-903`) still gets `0` verified credit under real `WatchEvidence` (missing `seed_profile` + double `seed_watch`/`search_stream_item` events).
- **C12 (`explore/nsf2-youtube` / `explore/nsf2-robustness`):** `YouTubeWarmup.run()` (`youtube.py:228-232, 302-348`) still never verifies `spec.account_handle` against the signed-in channel.

---

## 2. HIGH (New Cycle 2 Findings + Open Cycle 1 Findings)

### NEW IN CYCLE 2

#### H-N1. `creators.py` Cycle 2 OCR 1-edit / `d->ol/lo` ligature / `vallure` additions cause wide false hits (`explore/niche-seed-feed-2` `d2f4bae`)
- **Where:** `robotapp/warmup/creators.py:177, 181, 184, 468-524`
- **Verified false hits:** 1-edit tolerance on all 127 `>=8`-char roots matches `"sololive"`, `"HaloLive"`, `"BoloLive"`, `"YoloLive"`, `"PoloLive"`, `"hololife"`, `"hololove"`, `"holocore"`, `"ironhouse"`, `"ytuber_clips"`, `"tuberclips"`, `"solostars"`, `"mikaneko"`; `d -> ol/lo` substring matches `"hd_olive_oil"`, `"HD.Olive"`; new `compound_roots` `"vallure"` matches fashion/beauty `"vallure"`, `"@vallurebeauty"`; unbounded `[a-z0-9]*` matches `"holocute"`, `"holofancy"`, `"nijicute"`.

#### H-N2. `first_post.py:refresh_feed_tab()` presses Back up to 3x with zero foreground-app check, exiting to Launcher and breaking 7 tests (`explore/nsf2-fixes` `96aaa59`)
- **Where:** `robotapp/warmup/first_post.py:486-554`; callers `tiktok.py:136`, `instagram.py:231`, `youtube.py:248`, `nichebench.py:2019`
- **Failure scenario:** Adds 3 unconditional `screen.press_back()` calls (on top of `_return_to_foryou` / `_back_to_feed`) with zero `phone.fore_app()` check and before Guard 0 inspects elements — exiting the app to Android Launcher when the bottom nav is hidden/unlabelled, pushing `test_tiktok_hololive_fyp_not_trapped_as_live_room` to `21` backs (`>= 20`), and breaking all 6 `test_search_stream.py` tests (because `did_search` checks spec flags instead of actual searches).

#### H-N3. `niche_image.py` post-watch drop of `image_reason` across ALL 3 platforms, `nichebench`/`nsf2_evidence` clash, unguarded `search_stream` hook, and double-checked locking race (`explore/niche-image-check` `f963787`, `4999bd1`)
- **Where:** `instagram.py:1440, 1614`; `tiktok.py:1420, 1524, 1583`; `youtube.py:2286`; `nichebench.py:535-545, 758-762, 2173-2204, 2569-2581`; `search_stream.py:118-144`; `niche_image.py:460-512`
- **Failure scenarios:**
  1. All 3 feed loops overwrite `matched = self.driver.is_niche_text(...)` post-watch without `image_reason`, disabling `_maybe_engage`, creator chaining, TikTok `fyp_niche_min_60pct`, and passive nightly `organic_feed` (`result.feed_niche`) for every image-matched clip.
  2. In `nichebench.py`, image-matched clips score `is_niche=False` in `WatchEvidence` (`search_stream` & post-seed `sample_probe_feed`), causing `metrics_mismatch` / `unbacked_credit` in `tools/nsf2_evidence.py`.
  3. `search_stream._watch_item()` runs `check_live_screen_niche()` with zero deadline floor (before `watch_left < min_s`), skips settle/expand/OCR, and skips ad/own-account checks.
  4. `_ensure_stage1()` / `_ensure_stage2()` publish `self._clip_sess` / `self._wd_sess` *before* setting `_clip_input_name` / `_wd_input_name` / `_wd_size` (thread race on unlocked fast-path).

#### H-N4. `setup_vpn()` fail-closed `finally:` calls `always_on()` outside `_phone_cleanup(phone)`, stranding US space with `lockdown=0` on `OutsideWindow` (`explore/nsf2-robustness` `fca5395`)
- **Where:** `robotapp/cli.py:786, 823-830`
- **Failure scenario:** `setup_vpn()` clears lockdown at `L786`. If rebuild fails at `10:00 WIB` (`OutsideWindow`), `finally:` calls `always_on(phone, user)` without `_phone_cleanup(phone)`, raises `OutsideWindow`, swallows it at `L829`, and leaves the US space without VPN lockdown (IP leak).

#### H-N5. Persistent-socket fallback `_shell_via_socket_once()` still replays mutating shell commands on drop & turns unexpected EOF into `exit_code=0` (`explore/nsf2-robustness` `444fdee`)
- **Where:** `robotapp/adb.py:201-204, 569-628, 897-901`
- **Failure scenario:** Unlike `_persistent_run_v2_locked`, `_shell_via_socket_once()` has no `_AdbCommandDispatchedError` guard: `OSError`/`EOFError` after dispatch returns `None` -> `shell()` (`L899-901`) replays the command via subprocess. `_adb_read_shell_v2` (`L203`) also treats mid-stream EOF before `pkt_id == 3` as `exit_code=0`.

#### H-N6. `vpn.py` tight-deadline timeout floors overrun caller deadlines and cause false `vpn_resume_failed` cutoffs (`explore/nsf2-robustness` `fca5395` + `explore/nsf2-fixes` `4d2f3cb`)
- **Where:** `robotapp/vpn.py:602, 606, 623, 702, 708, 721, 748`; `robotapp/warmup/base.py:828-897`
- **Failure scenario:** `vpn_state()` (`max(2.5, ...)` x2 + fallback), `start_recovery_app()` (`max(1.5, ...)` without `<= 0` check), and `recovery_foreground()` (`max(timeout, 2.5)`) overrun tight deadlines. Meanwhile `base.py:854` shares one `10.0s` deadline across `ensure_vpn()` + `_resume_app_after_vpn()`: if recovery finishes at `8.5–10s`, `_resume_app_after_vpn` returns `False` even when the target app IS in focus, aborting with `vpn_resume_failed`. Also `base.py:835, 848` passes `self.clock()` into `vpn_state()` which compares against `time.monotonic()`.

#### H-N7. Samsung denylist gaps in `reconnect.py` (`explore/nsf2-robustness` `444fdee`)
- **Where:** `robotapp/reconnect.py:84-85, 116-132, 330-333, 394-415`
- **Failure scenario:** `_matches_this_phone()` (`L330-333`) executes `adb -s <serial> shell getprop ro.serialno` when `allow_shell_verify=True` and `model` is missing WITHOUT checking `_is_forbidden_target(serial)`. `find_on_lan_5555()` (`L394-398`) skips mDNS foreign-IP exclusion when `usb_serial == ""`. `load_transport_cache()` does not strip forbidden serials if `device_model` is Infinix. `_FORBIDDEN_SERIAL_TOKENS` omits `sm-`/`sm_`/`galaxy` prefixes.

#### H-N8. `window.py:_pid_alive()` omits `ctypes` `argtypes`/`restype` on 64-bit Windows (`explore/nsf2-robustness` `a1709da`)
- **Where:** `robotapp/window.py:384-400`
- **Failure scenario:** Default `c_int` return truncates 64-bit `HANDLE` on Windows (leaking handles / false `True`); verified live on host Python 3.12 that a corrupt `pid` (`> 2**31 - 1`) raises `ctypes.ArgumentError: OverflowError`, crashing `PhoneLock.is_stale()` / `acquire()`.

#### H-N9. `feed_enrich.py` swallows ALL `write_guard` / `search_guard` cutoffs and `remaining_items` throttling starves expand & OCR on 10–20 item feeds (`explore/niche-seed-feed-2` `54135a3`, `42b701d` + `explore/nsf2-fixes` `4d2f3cb`)
- **Where:** `robotapp/warmup/feed_enrich.py:449-451, 482-485, 518-521, 540-542, 722-727, 736-796, 854`; `robotapp/warmup/nichebench.py:2101-2122, 2534-2538`
- **Failure scenarios:**
  1. `_is_optional_tap_guard_cutoff()` silently swallows real `GuardedScreen` violations (`Play sheet remained over target coordinate`, protected `Follow`/`Like`/`Post`/`Share`/`SystemUI` coordinate, `--feed-only` `search_guard`) and leaves uncollapsed captions open.
  2. With `feed_reserve_s <= 105s` and `--sample-feed 20`, `rem_feed_s / 20 < 5.5` disables `allow_heavy_enrich`, and `expand_min_s = 114.5s` / `ocr_min_s = 154.5-160.5s` exceed the entire reserve, starving items 0..10+. Step 4 (`niche_image`) ignores `remaining_items`, inverting priority.

#### H-N10. `youtube.py:_extract_shorts_meta()` CTA watermark bypass on primary creator (`y >= 0.60h`) + 1-char ASCII `@handle` hijack (`explore/niche-seed-feed-2` `540ef2f`, `54135a3`)
- **Where:** `robotapp/warmup/youtube.py:64, 2844-2861`; `robotapp/warmup/niche_extract.py:34, 528-531`
- **Verified failures:** `_YT_CTA_WATERMARK_RE` is checked only on `fallback_creator` (`L2853`), not primary `creator` (`L2848-2850`), so `"Subscribe to @hololive_fan"` at `y=1550` hijacks an off-niche Short's creator. Relaxing `@handle` regex removed min length for ASCII handles, so `"meet me @9 tonight"` hijacks `creator = "@9"`.

#### H-N11. Cross-branch test regressions introduced in Cycle 2 (`explore/nsf2-robustness` + `explore/nsf2-fixes`)
- **Where:** `tests/test_nsf2_batch_c_resilience.py:132`, `robotapp/warmup/nichebench.py:1806-1818, 2584`, `robotapp/cli.py:1710-1727`, `robotapp/warmup/tiktok.py:944, 975`
- **Failure scenarios:**
  1. `test_nsf2_batch_c_resilience.py:132` (`nsf2-fixes`) asserts `tap_xy` retries click twice, clashing with `nsf2-robustness` `C1` fix.
  2. `nichebench.py:2584` (`nsf2-robustness` `7029c2e`) re-raises `OutsideWindow` out of `run_live()`, skipping `events.json`/`report.json` and failing `test_nsf2_cleanup_integration.py:218`; `_mkdir_with_retry()` (`L1808-1818`) returns an uncreated path after 4 `FileExistsError`s.
  3. `cli.py:1710-1727` (`nsf2-robustness` `b8e93bc`) wakes SFA even when `lockdown=False`, breaking `test_login_flow.py:320` on `FakePhone`.
  4. `tiktok.py:944, 975` (`nsf2-fixes` `9e9ce75`) checks `clock() >= eff_deadline` with zero buffer before human swipes/taps, now failing **3** TikTok deadline tests (`test_nsf2_tiktok.py:316, 547`, `test_nsf2_verified_continuation.py:222`).

---

### OPEN FROM CYCLE 1 (Still Unfixed at `5aec910`)

- **H1 (`explore/niche-seed-feed-2`):** Broad `vtubers` false-hit regressions (`creators.py`: unanchored `fan_handle_patterns`, `mikeneko`, `takamori`, `#holo_foil`, everyday `cooccur_groups`, cross-platform `_seed_handle_set` `@IRyS`).
- **H2 (`explore/niche-seed-feed-2`):** `niche_extract.py` contamination (IG `"Followed by"` in `sig.audio`, no IG audio ownership check, TT `_tt_sound_owned_by_creator` fail-open on blank title + 3-char prefix, TT `:id/psc`/`:id/ptm` bypasses, YT `vision:ocr` leaking into `sig.handles`/`sig.extra`).
- **H4 (`explore/niche-seed-feed-2` / `explore/nsf2-robustness`):** `adb.py:1120-1122` & `vpn.py:693,722` cached-component launch accepts empty/error output; `adb.py:1173` runs `pm install-existing --user 0`; `saw_clean_shell` masks `AdbError` as `"not installed"` (`L1153,1245`).
- **H5 (`explore/nsf2-fixes`):** Stale pre-watch `elements` tapped by `niche_writes.py` (`tiktok.py:1110`, `instagram.py:1256`, `nichebench.py:2218-2229`).
- **H6 & H7 (`explore/nsf2-fixes`):** `parse_ui_clip_len_s` false-matches captions like `"Best of 5 seconds"` (`clip_length.py:21, 37-60`); `LiveClipLengthTracker` timestamps before slow `screencap_bytes()`/`elements()`, underestimating TikTok `:id/vxb` duration ~2x (`L231-240, 262-271, 336-386`).
- **H8 (`explore/niche-seed-feed-2` + `explore/nsf2-youtube`):** `extract_player_time_s()` always returns `None` on real YouTube Shorts (`resource_id=""` SeekBar), misparses commas, and `evaluate_playback_proof()` false-rejects looping clips (`playback_proof.py:87-90, 257-282, 834-872`).
- **H9 (`explore/nsf2-fixes`):** `nichebench.py:2015-2033` (`refresh_feed_tab`, `_back_to_feed`, `gate.tap`) stays outside the `try/except window_cutoff` block.
- **H10 (`explore/nsf2-youtube` + `explore/niche-seed-feed-2`):** YouTube `non_niche_skips` shadows drift recovery and aborts the channel (`youtube.py:782-816, 1804-1838`).
- **H11 (`explore/niche-seed-feed-2`):** Stale-screen metadata leak across TT/IG/YT feed loops when `same_creator` is `False` and `f_caption` is empty (`tiktok.py:1487-1499`, `instagram.py:1577-1589`, `youtube.py:2249-2261`).
- **H12 & H13 (`explore/niche-seed-feed-2` + `explore/nsf2-robustness`):** `PhoneLock` 30-minute lease expires on daytime `--minutes > 30` build probes (`nichebench.py:2320`); `out.mkdir()` runs before `lock.acquire()` (`L2299`), causing `reservation_out_of_run` on concurrent invocations.
- **H14 (`explore/niche-seed-feed-2` + `explore/nsf2-robustness`):** `probe_recovery.py:154-175` `_stop_user11_verified` fails OPEN on error/empty output before 12h TZ jump; `open_pinned_usb_phone()` (`probe_device.py:744-798`, used at `nichebench.py:2364`) skips `guard.check()`, `verify_hardware_identity()`, and relink/cleanup hardware verification; plain `--live` uses unpinned serial & shared `transports.json`.
- **H16, H17, H18 (`explore/nsf2-youtube` + `explore/niche-seed-feed-2`):** YT `_subscribe_seed_channel()` runs after `end_item()` (`youtube.py:1997-2011`); `youtube_route.py` breaks blank-Litho Shorts verification (`L488`), fails 22/34 hyphenated VTuber channel names (`L311`), and makes `sp_boxes` dead (`L340-342`); `_run_search_stream` falls through to blank tiles (`youtube.py:921-931`), and `_uses_guarded_screen` (`L681-684`) `sys.modules` check breaks 3 tests after `test_nsf2_cleanup_integration.py:57` reloads `nichebench`.
- **H19 (`explore/nsf2-fixes` + `explore/niche-seed-feed-2`):** `search_stream.py` mid-player ad/live/photo skips `press_back()` and aborts (`L251-253, 302-313`); `creator_stems` marks entire `"hololive"` grid watched after 1 clip (`L268-280`).
- **H20–H28:** IG Step 1 settle defeated + YT post-watch OCR discarded + unverified collapse (`H20`); `learned_creators.py` brand-key fragmentation & display-name pollution (`H21`); organic feed selection bias (`effective_caption` now also appends `sig.ocr_text[:120]` only `if reason`) + `organic_feed.py` drops pure-CJK creators (`H22`); loosened `is_real_video_player` & `FROZEN_VTUBERS_SHA256` drift (`H23`); `norm_handle` keeps bidi/`\ufffc` + `own_handles` missing `account_handle` (`H24`); `_check_capture_guards` misses `ChallengeActivity` (`H25`); `NSF2_MAX_START_C=nan` & `<=6 min` probe search loop (`H26`); stale `_last_feed_fp` & incomplete seekbar filters (`H27`); TikTok `_follow_creator()` fails on `:id/tf5` (`H28`).

---

## 3. MEDIUM (New Cycle 2 Findings + Key Open Items)

### NEW IN CYCLE 2
1. **WD-ViT-Tagger-v3 tag-audit & veto holes (`robotapp/warmup/niche_image.py:101-144, 199-224, 333-403` — `explore/niche-image-check`):** 20+ real VTuber `category == 4` tags (`uruha_rushia`, `yozora_mel`, `tsukumo_sana`, `lize_helesta`, `ange_katrina`, `enna_alouette`, `kaguya_luna`, etc.) sit in `non_vt_char_indices` and actively veto genuine VTuber clips; non-humanoid mascots (`bubba`, `bloop`, `mr._squeaks`) bypass `no_avatar_subject`; `photorealistic` is not vetoed alongside `realistic`; only 1 non-VTuber anime franchise (Genshin) was tested.
2. **Double full-res ADB capture after Step 3 OCR (`feed_enrich.py:807, 860`; `niche_image.py:692-715`; `ui.py:660`; `vision_screen.py:1207` — `explore/niche-image-check`):** `U2Screen._ocr_elements()` discards its decoded frame and `VisionScreen` doesn't reuse `self.last_frame`, forcing a redundant ADB screenshot.
3. **Captionless image-rescued clips abort `first_post.py:feed_sample()` and are dropped in `nichebench.py` (`first_post.py:116-117, 230-272`; `nichebench.py:2133-2139` — `explore/niche-image-check`).**
4. **Fail-closed & resource bugs in `niche_image.py:233-247, 445-512, 662-680, 719-765` (`explore/niche-image-check`):** Missing `onnxruntime` or corrupt weights still trigger live ADB screenshots before failing silently; `np.load(...)` leaks its `ZipFile` handle; `<= 100`-byte stub files confuse `is_ready()` vs `_warn_once_missing()`; `_is_replay_screen()` misses `FakeWarmupScreen`/`AuditedLegacyScreen`; `download_models()` uses unpinned `/resolve/main/` with no SHA-256 or `.part` cleanup; singleton caches ~600–900 MB with no `close()`/unload API.
5. **`vpn.py:728-763` (`recovery_foreground` blind to Android ANR dialogs) & `vpn.py:1130` (`read_http_proxy` fail-open on ADB error — `explore/nsf2-robustness`).**
6. **`g2g.py:60, 117, 136-151` (`explore/nsf2-robustness`):** Empty `settings_get("global", "zen_mode", 0)` writes DND `"1"` and then refuses to restore it, stranding User 0 in DND; `L117` fails open if `journal.pressed()` raises (risking force-stopping an active upload); `L60` swallows `OutsideWindow`/`AdbLinkLostError`.
7. **`cli.py:903, 925-959, 1005-1037, 1189, 1710-1724, 2118-2409` & `sitting.py:1165-1168` (`explore/nsf2-robustness`):** `_tap_start_if_present` fast path taps `"No, thanks"`/`"Allow"`/`"Dashboard"` without `_is_sfa_or_dialog_fore()` check; `cmd_vpn` cleanup leaks `screen`; `screen_for()` runs outside `try/finally` across 5 commands; `sitting.hold()` swallows `OutsideWindow` from `phone.online()`.
8. **`probe_device.py:688-689, 1014-1020, 1404-1425, 1482` (`explore/nsf2-robustness`):** `_PinnedTransportAdbPhone._relink()` swallows `SessionCutoff` from hardware mismatch instead of aborting immediately; `_read_screen_ocr()` swallows fatal stops; YouTube multi-channel `Accounts` sheet check (`selected`/`checked` on `:id/channel_handle`) is always `False` on real XML (`youtube_accounts_sheet.xml` puts selection on parent `content-desc="Selected account: ..."` and `:id/selection_checkmark`).
9. **`instagram.py:296-322` (`explore/nsf2-fixes` `746c217`):** `_enter_search_and_submit()` presses Back on `attempt == 0` with no foreground-app check, risking exiting Instagram to Android Launcher and tapping Launcher's `"Search"`.
10. **`feed_enrich.py` Tako `" more"` & `:id/cqd` clamping (`feed_enrich.py:212-219, 302-335, 508-512`; `niche_extract.py:480-483` — `explore/niche-seed-feed-2` `42b701d`):** Tako `" more"` still leaves `sig.truncated=True` -> triggers slow RapidOCR; `:id/cqd` omits `e.enabled` and leaves tap x-offsets unclamped on narrow boxes.
11. **`tiktok.py:836-852, 897, 1024-1043, 1142` (`explore/nsf2-fixes` `4d2f3cb`, `9e9ce75`):** `_profile_still_verified(..., scrolled=True)` accepts search/Sound/Hashtag pages and omits `check_environment(after_back)`; `seen_watch_ids` is local to one profile and doesn't increment `dup_skips` (can swipe ~30x on jittering clips).
12. **`reconnect.py:613, 848` (`explore/nsf2-robustness`):** Step 5 cable fallback still passes mDNS aliases to `adb connect`.

### OPEN FROM CYCLE 1 (Still Relevant)
All Cycle 1 Medium items (`#1–#26`, except `#20`/`#24` partially improved) remain open in `docs/nsf2-review.md` history (`GuardedScreen._forbidden` gaps, `niche_writes` YouTube like / IG follow check, `_has_confirmed_organic_feed_surface`, custom `--out-dir` vs `unsafe_save_path`, `nsf2_metrics.py` IEEE-754 float summation, `nsf2_replay.py` loosened verdicts, `creators.py:473` `_ocr_fuzzy_hit` leaking VTuber roots to non-VTuber brands, `niche_extract.py` `merge_niche_signals` clearing `truncated=True`, `niche_detection_replay.py` double-counting once merged to `RobotApp`, `search_stream.py` omitting `ocr_text` & double `emit_search`, `popups.json:52-62` `"your phone is charging"`, etc.).

---

## 4. Pre-Existing `main` Safety Holes (Unchanged from Cycle 1)
1. **HIGH — `_open()` force-stops apps before `_guard_no_prior_publish()` checks `_baseline_notif.active` (`post/tiktok.py:337-345, 667`; `post/instagram.py:299-309, 608`; `post/youtube.py:294-304, 584`).**
2. **HIGH — Missing GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce`) and non-G2G User 0 guards in `cmd_login`, `cmd_post`, `cmd_sitting`, and `Sitting.from_json` (`cli.py:1185-1351, 1780-1850, 2133-2250`; `sitting.py:96-178`).**
3. **HIGH — `cmd_setup_next()` compares `int` user IDs against `set[str]` brand IDs (`cli.py:1144-1146`), reassigning occupied spaces.**
4. **MEDIUM — `U2Screen` missing entry `guard.check()` on `clear_field`/`press_back`/`hide_keyboard`/`swipe_up`/`size`/`clipboard`/`focused_text` and User 0 `XOSLauncher` force-stop (`ui.py:222-223`), spurious `POSTED` row before `UNSURE` (`post/tiktok.py:504-508`), Instagram `"Save"` matching `"Save to device"` (`instagram.py:1781`), YouTube `_search_and_watch_long` stale `cards[1:]` (`youtube.py:981-1040`).**

---

## 5. Dead Code & New Cycle 2 Test Gaps

### New Dead Code Surfaced in Cycle 2 (in addition to Cycle 1 list)
- `robotapp/warmup/niche_image.py:615-655`: `classify_frames()` unused in production (also `"blank"` beats `"stage1_clip_reject"` at `L642`).
- `robotapp/warmup/probe_recovery.py:324`: unreachable `"detach_error"` branch; stale docstring (`L3-4`).
- `robotapp/warmup/probe_device.py:32, 1422-1424`: unused `NeedsHuman` import; `selected`/`checked` on `:id/channel_handle` never true on real YouTube XML.
- `robotapp/input_driver.py:32, 292`: unused `TouchSample` import; unreachable `return line`.
- `robotapp/popups.py:76`: unused `_TAP_ACTIONS`.
- `robotapp/ui.py:1234-1235`: unused `_SAFE_DISMISS`, `_NEVER`.
- `robotapp/vpn.py:26`: unused `Path` import; `robotapp/sitting.py:46-49`: unused `AT_100_REAL_TX_BYTES`, `STUCK_100_DONE_S`; `robotapp/cli.py:47, 52`: unused `PostResult`, `import_profile`; `robotapp/post/tiktok.py:14, 24, 29`: unused `random`, `PRESSED`, `hard_timeout_s`, `upload_timeout_s`.
- `tests/test_niche_image.py:654`: unused `_CHIIKAWA_FULL_SCREEN` (and hardcoded `C:\Users\child\PROJECTS\RobotApp-nsf2-fix\...` path).

### Critical New Cycle 2 Test Gaps
1. **`recovery.py` `_USER_CONTENT_IDS`:** Zero tests for CAPTCHA, password, 2FA, or logged-out dialogs carrying `:id/title` or `:id/desc` (`test_phase2_feed_detection.py:1658` used `resource_id=""`) — hid **C-N1**.
2. **`popups.py` `_is_system_dialog_tree`:** Zero real-XML fixture tests (`test_nsf2_robust_adb_u2.py:333` omitted `android:id/content`) — hid **C-N2**.
3. **`input_driver.py` `_stroke_dispatched` & `ui.py` swipe/drag/back:** Zero tests for `bufsize=1` mid-write drop, `U2Screen.tap_xy` + `InputDriver` fallback, or `swipe_curve`/`swipe_up`/`drag` fatal-guard propagation — hid **C-N3** and **C-N4**.
4. **`probe_device.py` `account_guard`:** Zero tests for lookalike wrong handles (`@vtubersclips7o`), YouTube OCR overwriting a confirmed wrong handle, or `probe_recovery._stop_user11_verified` failing open — hid **C-N5** and **H14**.
5. **`niche_image.py`:** Zero tests for `phone.screencap_bytes()`/`capture_frame_adb()` (`WindowGuard`, `ChallengeActivity`, `60s` timeout), platform feed loops (`instagram`/`tiktok`/`youtube`/`first_post`/`nichebench` + `WatchEvidence`), missing `onnxruntime`, corrupt weights/PNGs, or `download_models()` — hid **C-N6** and **H-N3**.
6. **`creators.py` / `first_post.py` / `feed_enrich.py` / `youtube.py`:** Zero tests for 1-edit OCR traps (`sololive`, `halolive`, `ironhouse`, `ytuber_clips`, `hd_olive_oil`, `vallure`), `refresh_feed_tab` 3x Back Launcher exit, `remaining_items` throttling on 10–20 item feeds, `nichebench.py:2182` post-expand fatal-stop propagation, or YT lower-third CTA watermark / 1-char `@9` — hid **H-N1**, **H-N2**, **H-N9**, **H-N10**.
7. **Pre-existing time-of-day flaky tests:** `test_step_runner_perf.py:49` and `test_youtube_you_tab.py:178` construct real-clock `WindowGuard()` and fail whenever pytest runs outside `06:00-10:00 WIB`.

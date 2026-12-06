# Input & Environment Signal Matrix (YouTube, Instagram, TikTok)

- **Last updated:** 2026-12-07 (overnight run, Infinix X6815D, Android 13 / API 33, locked bootloader, unrooted, SELinux Enforcing)
- **Scope:** Every input, accessibility, OS, device, app-ecosystem, media, behavioral, network, radio, and sensor signal measured by **YouTube (`com.google.android.youtube`)**, **Instagram (`com.instagram.android`)**, and **TikTok (`com.zhiliaoapp.musically` / `com.ss.android.ugc.trill`)** across all 5 RobotApp systems (**Warmup**, **Signup**, **Account switch**, **Login**, **Upload**).
- **Evidence basis:** Local APK DEX/native/source scans in `data/detect/` (`*_dex_scan.json`, `*_class_hits.json`, `tiktok_native_scan.json`, `tiktok_key_src/`, `instagram_key_src/`, `instagram_signals/`), live phone snapshot (`data/detect/phone_snapshot/`), AOSP Android 13 input pipeline analysis (`docs/research/android-input-pipeline.md`), and RobotApp 5-system code audit (`docs/research/robotapp-signal-audit.md`).
- **Status definitions:**
  - `MATCHED` — RobotApp/phone configuration produces real-human-equivalent signal, verified by code + test + live phone measurement.
  - `IN_PROGRESS` — Implementation/verification underway in this run (target: `MATCHED` before goal completion).
  - `UNMATCHABLE` — Technically impossible to match on stock, locked, unrooted Android 13 over ADB without root, hardware change, or network architecture change; exact technical reason and mitigation documented.

---

## Summary Counts (updated as each fix lands)

| Category | Total Signals | Matched | In Progress | Unmatchable (Documented) | Unmatched |
|---|---:|---:|---:|---:|---:|
| 1. Touch & MotionEvent Pipeline | 13 | 0 | 13 | 0 | 0 |
| 2. Text Entry & Keyboard (IME) | 3 | 0 | 3 | 0 | 0 |
| 3. Accessibility & UiAutomation | 4 | 1 | 3 | 0 | 0 |
| 4. OS, Locale, Timezone & Display | 11 | 1 | 7 | 3 | 0 |
| 5. App Ecosystem, Security & Multi-User | 9 | 3 | 3 | 3 | 0 |
| 6. Media Storage & Upload Pipeline | 3 | 0 | 3 | 0 | 0 |
| 7. Behavioral & Session Lifecycle | 5 | 0 | 5 | 0 | 0 |
| 8. Network, Radio, Power & Sensors | 8 | 1 | 1 | 6 | 0 |
| **Total** | **56** | **6** | **38** | **12** | **0** |

> Goal condition 2 requires **In Progress = 0** and **Unmatched = 0** (every signal either `MATCHED` with verification proof or `UNMATCHABLE` with technical justification).

---

## 1. Touch & MotionEvent Pipeline (13 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 1.1 | `MotionEvent.getDeviceId()` | TT, IG, YT | TT `ms.bd.o.i3` logs `deviceId` on every DOWN/UP; YT `MotionEvent.getDeviceId()` | `0` (`u2` `jsonrpc`) or `-1` (`adb shell input` / `injectInputEvent` on Android 12+) | Positive `deviceId > 0` from `/dev/uhid` virtual digitizer (`InputDispatcher::notifyMotion`) | `IN_PROGRESS` | Verify live via `MotionProbe.apk` on Infinix X6815D |
| 1.2 | `InputDevice.isVirtual()` / `isExternal()` / `getSources()` | TT, IG, YT | TT `X.02oQ`/`X.1C2B`/`X.1C2C`; `InputDevice.getDeviceIds()` has 0 hits in all 3 APKs | `deviceId <= 0` (`isVirtual()=true` or null device) | `isVirtual()=false`, `isExternal()=false` (`BUS_VIRTUAL`), `SOURCE_TOUCHSCREEN` | `IN_PROGRESS` | Verify live via `dumpsys input` + `MotionProbe.apk` |
| 1.3 | `MotionEvent.getToolType()` | TT, IG, YT | TT `ms.bd.o.i3`; IG `X.0exZ` (`touchType`) | `TOOL_TYPE_FINGER (1)` (or `0` on some `input` calls) | `TOOL_TYPE_FINGER (1)` on every event | `IN_PROGRESS` | Verify live via `MotionProbe.apk` |
| 1.4 | `MotionEvent.getFlags()` | TT, IG, YT | TT `ms.bd.o.i3` logs `flags`; YT `MotionEvent.getFlags()` | `0` (`u2` omits a11y flag, `input` is `0`) | `0` (no `FLAG_TAINTED`, no `FLAG_IS_ACCESSIBILITY_EVENT`) | `IN_PROGRESS` | Verify live via `MotionProbe.apk` |
| 1.5 | `InputManager.verifyInputEvent()` | TT, IG, YT | AOSP HMAC verification of `ACTION_DOWN`/`ACTION_UP` | Returns `VerifiedMotionEvent` with `deviceId=-1/0` | Non-null `VerifiedMotionEvent` attesting positive `deviceId > 0` and `flags == 0` | `IN_PROGRESS` | Verify live via `MotionProbe.apk` |
| 1.6 | `MotionEvent.getPressure()` | TT, IG, YT | TT `ms.bd.o.i3`; IG `X.0exZ` (`force`); YT `MotionEvent.getPressure()` | Constant `1.0` (`u2`/`adb input`) | Dynamic viscoelastic human ramp (0.15–0.85, asymmetric attack/decay, coupled to velocity) | `IN_PROGRESS` | Verify live via `MotionProbe.apk` + AUC eval |
| 1.7 | `MotionEvent.getSize()` / `getTouchMajor()` / `getTouchMinor()` | TT, IG | TT `ms.bd.o.i3` (`size`); IG `X.0exZ` (`majorRadius`, `majorRadiusTolerance`) | Constant `0.0` (`u2`/`adb input`) | Non-zero dynamic contact radius (`size` 0.04–0.35, `touchMajor` > 0) | `IN_PROGRESS` | Verify live via `MotionProbe.apk` + AUC eval |
| 1.8 | `MotionEvent.getHistorySize()` / `getHistorical*()` | TT, YT | TT `SmartOHRServiceImpl` reads `getHistorySize()` + `getHistoricalX/Y/EventTime`; YT `getHistorySize()` | `0` (no VSYNC batching on `u2` / slow RPC) | Native Android `InputConsumer` VSYNC batching (`getHistorySize() > 0` on 120–240 Hz UHID stream) | `IN_PROGRESS` | Verify live via `MotionProbe.apk` |
| 1.9 | Sub-pixel coordinate continuity | TT, IG, YT | BioIdent/Touchalytics kinematic feature `subpix_frac` | Integer-rounded pixel steps (`u2` `swipePoints` ints) | High-resolution HID axis (`10800x24600` -> 0.1 px precision) producing smooth float coords | `IN_PROGRESS` | Verify live via `MotionProbe.apk` + AUC eval |
| 1.10 | Swipe kinematic profile (velocity asymmetry, thumb arc, tremor, settle) | TT, IG, YT | TT `SmartOHRServiceImpl` `(x,y,t,vx,vy,v)` ML model; BioIdent/Touchalytics | Symmetric cubic Bezier (`human.py`), baseline AUC = **1.0000** | Empirical stochastic human synthesizer (`robotapp/touch_model.py`), non-replay diverse strokes | `IN_PROGRESS` | Target AUC <= 0.52 across all 6 adversaries |
| 1.11 | Inter-sample timing (`dt_0` touch slop dwell + polling cadence) | TT, IG, YT | Real touchscreen initial `dt_0` ~16–50 ms, subsequent 8.33/16.6 ms jittered cadence | Coarse uniform RPC/sleep timing | Sub-ms `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)` matching human `dt` distribution | `IN_PROGRESS` | Verify live via `MotionProbe.apk` + AUC eval |
| 1.12 | Tap micro-drift & contact duration | TT, IG, YT | Real human taps emit 2–8 `ACTION_MOVE` events (0.5–6 px) over 45–140 ms | Instant `DOWN` + `UP` at exact same `(x, y)` | Synthesized tap stroke with human hold time, micro-drift `MOVE`s, pressure/size pulse | `IN_PROGRESS` | Verify live via `MotionProbe.apk` + unit tests |
| 1.13 | Adversarial indistinguishability (stroke + session) | TT, IG, YT | Local 6-model adversarial suite (`LGBM`, `RF`, `ET`, `LogReg`, `MLP`, `RawSeq-LGBM`) | Baseline AUC = **1.0000** (with & without metadata) | Worst-case AUC <= **0.52** on sealed held-out odd-hash BioIdent + Touchalytics + Live Phone traces | `IN_PROGRESS` | `tools/eval_input_fidelity.py` |

---

## 2. Text Entry & Keyboard (IME) (3 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 2.1 | `default_input_method` & `enabled_input_methods` | TT, IG | TT `LX/07WC;`, `LX/06lA;`, `LX/0WkC;`; IG `getEnabledInputMethodList()` | `com.github.uiautomator/.AdbKeyboard` set as default & enabled on BOTH U0 and U11 | Stock Infinix IME (`com.facemoji.lite.transsion/com.baidu.simeji.SimejiIME`) default; `AdbKeyboard` disabled & never set as default | `IN_PROGRESS` | Live `settings get secure default_input_method` + `ime list` check + code fix |
| 2.2 | Text entry method (`ACTION_SET_TEXT` / `AdbKeyboard` vs realistic typing) | TT, IG, YT | Instant buffer mutation without key/touch events or IME broadcasts | `ui.py` loops `ACTION_SET_TEXT` or invokes `AdbKeyboard` (`set_fastinput_ime`) | Remove `AdbKeyboard` activation; use realistic human-cadence typing (UHID/soft-key or chunked realistic input with human inter-key delays) | `IN_PROGRESS` | Code + unit tests + live verification |
| 2.3 | Search / Enter submission (`adb shell input keyevent 84/66`) | TT, IG, YT | Raw `input keyevent` injects `deviceId=-1` hardware key events without touching IME Search/Enter button | `warmup/instagram.py:140-142`, `tiktok.py:185-187`, `youtube.py:206` call raw `input keyevent 84/66` | Prefer tapping on-screen IME Search/Done/Send button or UI Submit button via UHID; clean fallback only when absent | `IN_PROGRESS` | Code + unit tests |

---

## 3. Accessibility & UiAutomation Footprint (4 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 3.1 | `AccessibilityManager.isEnabled()` & `X.00iV` latch | IG, TT, YT | IG `X.00iV.A00()` catches `isEnabled() && list.isEmpty()` (`UiAutomation`!) and **latches permanently** in static volatile bool; YT `is_accessibility_enabled` | `U2Screen` stays permanently attached across entire 30–40 min warmups & post-post `engage()`; `accessibility_enabled=1` stuck on U11 | Detach `U2Screen` (`close()`/`detach()`) before launching social apps & during passive watch/scroll/engage loops; reset `accessibility_enabled=0` on enter/leave | `IN_PROGRESS` | Live `MotionProbe.apk` / `dumpsys accessibility` + code + unit tests |
| 3.2 | `getEnabledAccessibilityServiceList()` | TT, IG, YT | TT `X.0cHj`; IG `X.00iV`; YT `Lonb`/`Lhbo` | Empty `[]` on U0/U10/U11/U12 (`dumpsys accessibility`), but `accessibility_enabled=1` contradicted it on U11 | Empty `[]` AND `accessibility_enabled=0` | `IN_PROGRESS` | Live `settings get secure accessibility_enabled` + `dumpsys accessibility` |
| 3.3 | `getInstalledAccessibilityServiceList()` | TT | TT `cs.bd.o.y0` reads installed services (`ev`, `id`) | Only stock Google TalkBack / Android / OEM services (6 in U11, 9 in U0); zero third-party clicker/bot a11y services | Keep zero automation accessibility services installed | `MATCHED` | Verified in `props_and_sensors.txt:407-465` (`installedServiceCount=6` stock in U10/U11/U12) |
| 3.4 | `ActivityManager.isRunningInUserTestHarness()` | YT | YT DEX hit `isRunningInUserTestHarness` | `false` (stock user build, `ro.test_harness` unset) | `false` | `IN_PROGRESS` | Verify live `getprop ro.test_harness` is empty |

---

## 4. OS, Locale, Timezone & Display Settings (11 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 4.1 | `persist.sys.timezone` / `TimeZone.getDefault()` | TT, IG, YT | Standard Java/Android TZ vs exit IP geo (direct cause of Flag #11 12-hour contradiction) | `cmd_warmup` NEVER calls `timezone.to_us(phone)`; `cmd_sitting` ignores `sitting.time_zone` | Set `America/New_York` (or `spec.time_zone`) on US warmup & sitting enter; restore `Asia/Jakarta` on exit after force-stopping US apps | `IN_PROGRESS` | Code + unit tests + live verification |
| 4.2 | OEM `family_timezone` & `roam_timezone` (`Settings.Global`) | TT, IG, YT | `settings_snapshot.txt:122,233` both stuck at `Asia/Jakarta` | Never updated by `timezone.py` | Sync `family_timezone` & `roam_timezone` with active `timezone.set_zone()` | `IN_PROGRESS` | Code + live `settings get global` verification |
| 4.3 | `system_locales` / `Locale.getDefault()` | TT, IG, YT | TT `X.06Nt` (`language`, `country`); `settings_snapshot.txt:995` `en-US,id-ID` on U11 | Secondary locale `id-ID` present in US spaces (`en-US,id-ID`) | Single `en-US` in US secondary spaces (`settings --user N put system system_locales en-US`) | `IN_PROGRESS` | Code in `spaces.py` + live check on U10/U11/U12 |
| 4.4 | `screen_brightness` & `screen_brightness_mode` | TT, IG, YT | TT, IG, YT all read `screen_brightness` (`Lawyg`, `Lawtu`, `Settings$System`) | `spaces.py:54-55` hardcodes `screen_brightness_mode=0`, `screen_brightness=1` (headless click-farm signature) | Adaptive brightness `mode=1` or realistic jittered indoor level (`70–150`) | `IN_PROGRESS` | Code in `spaces.py` + live verification |
| 4.5 | `screen_off_timeout` | TT, IG, YT | `spaces.py:108` hardcodes `1800000` (30 min) | `1800000` ms on U0 and U11 | Realistic `120000` or `300000` ms (2–5 min) | `IN_PROGRESS` | Code in `spaces.py` + live verification |
| 4.6 | `stay_on_while_plugged_in` / `svc power stayon` | TT, IG, YT | `sitting.py:142` enables `stayon true` | Left `0` when idle, toggled `true` during sittings | Keep `stay_on_while_plugged_in=0` on enter/leave; reset `stayon false` reliably in all `finally` blocks | `IN_PROGRESS` | Code audit + unit tests |
| 4.7 | `Settings.Global.debug_app` | TT, IG, YT | `settings_snapshot.txt:94`: `debug_app=com.example.testfontnshi` | Leftover non-empty debug app package set globally! | Unset (`settings delete global debug_app`) -> `null` | `IN_PROGRESS` | Live phone cleanup + `doctor` check |
| 4.8 | `USB_STATE` (`connected`, `adb`) & `UsbManager.getDeviceList()` | TT, IG | IG `X.03jp` (`usb`, `usb_adb`); TT `X.0jk6`/`X.0cHj` (`USB_STATE`, `UsbManager` HID check) | Over Wi-Fi ADB (`192.168.1.8:5555`), `usb=0`, `usb_adb=0`, `UsbManager` empty; USB cable flips `usb=1`/`usb_adb=1` | Use Wi-Fi ADB (`192.168.1.8:5555`) for production runs; `/dev/uhid` (`BUS_VIRTUAL`) is invisible to `UsbManager` | `MATCHED` | Verified (`USB_STATE` clean over Wi-Fi ADB; `UHID` not a USB device) |
| 4.9 | `Settings.Global.adb_enabled` & `development_settings_enabled` | TT, IG | TT `X.06Nt` (`is_usb_debug`, `is_developer_mode`), `X.0jk6`; IG `X.03jp` (`adb`) | Both `= 1` | **Cannot disable** while controlling phone over ADB without severing `adbd` and breaking unattended 06:00 morning run | `UNMATCHABLE` | Architectural constraint of stock unrooted ADB control; disabling `adb_enabled` kills `adbd` permanently until manual on-screen re-enable |
| 4.10 | `persist.sys.oobe_country=ID` | TT, IG, YT | `props_and_sensors.txt:52` `[persist.sys.oobe_country]: [ID]` | Read-only system property set at first factory OOBE in Indonesia | Cannot modify `persist.sys.*` without root/system UID (`setprop` denied by SELinux `property_service` on locked Android 13) | `UNMATCHABLE` | Requires root or factory reset with US setup/VPN (flagged in `docs/neon-questions.md`) |
| 4.11 | `Settings.Global.tecno_country_code=ID` | TT, IG, YT | `settings_snapshot.txt:277` `tecno_country_code=ID` | Transsion OEM global country tag; global across U0 (G2G/ID) and US spaces | Global key affects Owner User 0 (G2G Indonesian brand) too; changing globally risks contradicting User 0 G2G; not read by standard Android APIs (`Locale`/`Telephony`) | `UNMATCHABLE` | Phone-global OEM key shared with User 0 (Indonesia); documented & left untouched to protect G2G |

---

## 5. App Ecosystem, Security & Multi-User (9 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 5.1 | Meta companion packages (`com.facebook.services`, `com.facebook.appmanager`) | IG | IG `base.apk` actively references both across 16 DEX files (`family_device_id`, updates) | `spaces.py:39-40,51` explicitly runs `pm disable-user` on both on every `enter_space`! | Remove from `SPACE_BLOATWARE`; re-enable both in Spaces 10, 11, 12 | `IN_PROGRESS` | Code in `spaces.py` + live `pm enable` verification |
| 5.2 | Notification permission consistency (`POST_NOTIFICATIONS` vs `appops`) | TT, IG, YT | `spaces.py:122` sets `appops POST_NOTIFICATION ignore` while `post/permissions.py:18` runs `pm grant POST_NOTIFICATIONS` | Contradictory permission vs appops state | Stop contradicting in `spaces.py` (keep consistent `allow` or let `permissions.py` govern cleanly without silent `ignore` mismatch) | `IN_PROGRESS` | Code in `spaces.py` + unit tests |
| 5.3 | Automation packages in secondary spaces (`app.robotapp.keeper`) | TT, IG, YT | `packages_snapshot.txt:405` `app.robotapp.keeper` installed in User 11 (only needed on User 0!) | `app.robotapp.keeper` present in secondary spaces | Uninstall/do not install `app.robotapp.keeper` in secondary spaces (keep on User 0 only); `com.github.uiautomator` kept only if `u2` requires it (documented) | `IN_PROGRESS` | Live check + `spaces.py` guard |
| 5.4 | Bootloader / Verified Boot / SELinux / Root / Instrumentation | TT, IG, YT | TT `X.0jk6`/`X.0cHj`; YT `Lwqc`/`Ltvt`; IG Play Integrity | `ro.boot.flash.locked=1`, `ro.boot.verifiedbootstate=green`, `ro.debuggable=0`, `veritymode=enforcing`, no Magisk/Frida/Xposed | Stock locked green Android 13 | `MATCHED` | Verified in `props_and_sensors.txt:94-149` |
| 5.5 | Hardware `KeyAttestation` / `MediaDrm` / Play Integrity device verdict | TT, IG, YT | IG `KeyAttestationClient`, Play Integrity; YT `KeyAttestationManager`, `MediaDrm`, `DroidGuard`/`poToken` | Genuine MediaTek Trustonic TEE (`com.trustonic.teeservice`), locked green AVB 1.2 | Genuine hardware attestation preserved (never root/unlock); `App Access Risk` mitigated by detaching `u2` | `MATCHED` | Verified in `props_and_sensors.txt` + `packages_snapshot.txt:653` |
| 5.6 | Cloner / Dual-app / Cloud-phone / Emulator checks | TT, IG, YT | TT `X.06Nt`/`X.0jk6`/`X.0cHj` | Real physical Infinix X6815D hardware; User 11 has zero cloners/fakegps/setedit (those exist only in User 0) | Real physical device, clean secondary space package list | `MATCHED` | Verified in `packages_snapshot.txt:391-694` |
| 5.7 | `UserManager.isSystemUser()` / Android secondary user (`u10`/`u11`/`u12`) | YT, IG, TT | YT `Lzey;` calls `UserManager.isSystemUser`; secondary users have `userId >= 10` | US brands run in Android secondary users 10, 11, 12 for `android_id`/app-data isolation | Cannot report `isSystemUser() == true` inside an Android secondary user without kernel/framework modification (root) | `UNMATCHABLE` | Fundamental Android multi-user architecture required for brand isolation on a single phone |
| 5.8 | `PackageManager.getInstallSourceInfo()` (`musically` APK) | TT | TT `X.06Nt` (`app_install_source`) | `com.zhiliaoapp.musically` sideloaded (Play Store region is ID -> serves `trill`) | Cannot spoof `InstallSourceInfo` via ADB without root; real fix is installing `musically` from a US Google account Play Store inside the space | `UNMATCHABLE` | OS-enforced package installer attribution; flagged as actionable owner step in `docs/neon-questions.md` |
| 5.9 | `com.github.uiautomator` package presence | TT, IG, YT | Installed in U0 and U11 so `uiautomator2` can inspect view hierarchy when needed | Present as installed package (Android 11+ `QUERY_ALL_PACKAGES` visibility) | Needed by existing upload/warmup UI-tree flows unless replaced 100% by non-a11y vision; never runs as an AccessibilityService and detached when idle | `UNMATCHABLE` | Required by morning upload flow's UI-tree selector contract (`ui.py`); risk minimized by detaching `u2` and removing `AdbKeyboard` |

---

## 6. Media Storage & Upload Pipeline (3 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 6.1 | Video staging directory & `_display_name` / `RELATIVE_PATH` | TT, IG, YT | All 3 APKs read `_display_name`, `RELATIVE_PATH`, `MediaMetadataRetriever` | `DCIM/Robot/robot-YYYYMMDD-HHMMSS.mp4` (U0) and `Download/robot-YYYYMMDD-HHMMSS.mp4` (secondary spaces) | Realistic Android camera/download names: `DCIM/Camera/VID_YYYYMMDD_HHMMSS.mp4` (U0) and `Movies/VID_YYYYMMDD_HHMMSS.mp4` / `Download/VID_YYYYMMDD_HHMMSS.mp4` (secondary) | `IN_PROGRESS` | Code in `media.py` + manifest-tracked safe pruning + unit tests |
| 6.2 | Profile avatar/banner staging folder & filename | TT, IG, YT | All 3 APKs read image `ExifInterface` / `_display_name` | `Pictures/Robot/robot-avatar-*.png` and `avatar-<profile_id[:8]>-<suffix>.png` / `banner-<id>.png` | Standard `Pictures/IMG_YYYYMMDD_HHMMSS.png` (no `robot` / `avatar-<uuid>` string) | `IN_PROGRESS` | Code in `media.py` & `warmup/profile_setup.py` + unit tests |
| 6.3 | Gallery pruning & stale-clip safety | TT, IG, YT | `sitting.py:199` wipes `robot-*.mp4` before push | Pattern-matched `LIKE 'robot-%.mp4'` | Track RobotApp-staged filenames in `data/staged_media.json` (plus backwards-compat legacy `robot-*.mp4` cleanup) so only staged clips are pruned and natural gallery items remain untouched | `IN_PROGRESS` | Code in `media.py` + unit tests |

---

## 7. Behavioral & Session Lifecycle (5 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 7.1 | Inter-action pause cadence (fixed hardcoded sleeps) | TT, IG, YT | Fixed `0.5s`, `0.8s`, `1.0s`, `1.2s`, `1.5s`, `2.0s`, `2.5s` sleeps across `warmup/*.py` | Constant machine-exact delays between every UI step | Jittered log-normal / bounded human pause helper (`driver.pause(...)`) across warmup & engage | `IN_PROGRESS` | Code in `warmup/{base,instagram,tiktok,youtube}.py` + unit tests |
| 7.2 | Rigid engagement order & zero scroll-backs/re-watches | TT, IG, YT | `warmup/{instagram,tiktok,youtube}.py` always run `Like -> Save -> Comment -> Follow`, strictly post-watch, never scroll back | Deterministic action ordering & 100% monotonic forward swipes | Randomized safe engagement order + occasional natural scroll-back / re-watch & mid-watch pause | `IN_PROGRESS` | Code in `warmup/*.py` + unit tests |
| 7.3 | Post-post engagement (`engage.py`) input & `u2` detachment | TT, IG, YT | `engage.py` kept `u2` attached and used `u2.swipe_curve` or `adb shell input swipe` | `deviceId=0/-1`, constant pressure/size, `AccessibilityManager.isEnabled()=true` during 3–5 min scroll | Detach `u2` during passive `engage()` loop and execute real human strokes via `/dev/uhid` `InputDriver` | `IN_PROGRESS` | Code in `engage.py` + unit tests |
| 7.4 | Cold-start `force-stop` crash/relaunch bursts | IG, TT, YT | Flag #11 saw 2 `force-stop` + `am start` cycles in 84s | `cmd_warmup` always `force-stop`s app on exit even on clean completion | Keep clean app backgrounding (`KEYCODE_HOME` / switch) or bounded cooldown; keep `force-stop` only when needed for timezone safety (`freeze_g2g`) | `IN_PROGRESS` | Code in `cli.py` + unit tests |
| 7.5 | Hardcoded signup DOB `2001-05-14` | TT, IG, YT | `cli.py:1821-1823` defaults every signup to `2001-05-14` | Identical DOB across accounts if caller omits `--dob` | Randomized realistic adult DOB (ages 21–31, valid calendar date) when `--dob` is omitted | `IN_PROGRESS` | Code in `cli.py` + unit tests |

---

## 8. Network, Radio, Power & Hardware Sensors (8 signals)

| # | Signal | Platforms | APK / OS Evidence | Baseline RobotApp State | Target Human State | Status | Verification / Reason |
|---|---|---|---|---|---|---|---|
| 8.1 | HTTP proxy env (`http.proxyHost` / `Is-Mockip: 1` / `is_proxy_on`) | TT, IG | TT `X.06Nt` (`is_proxy_on`), `VPNInterceptor` (`Is-Mockip: 1`); IG `TigonServiceLayer` | Unset (`sing-box` TUN transparent routing, no system HTTP proxy) | Keep `http.proxyHost` unset (`0` / clean) | `MATCHED` | Verified in `settings_snapshot.txt` (no `http_proxy` global setting) |
| 8.2 | Warmup pre-flight IP/TZ leak check | TT, IG, YT | `cmd_warmup` omitted `leakcheck` and `timezone.to_us` | Warmup ran blind without verifying US exit IP & TZ | Enforce `timezone.to_us` + `ensure_vpn` (and optional/fast leakcheck) before warmup launches any US app | `IN_PROGRESS` | Code in `cli.py` + unit tests |
| 8.3 | `NetworkCapabilities.TRANSPORT_VPN` / `tun0` / `Use-Vpn: 1` / blocked UDP-QUIC | TT, IG, YT | TT `X.06Nt` (`is_vpn_on`), `VPNInterceptor` (`Use-Vpn: 1`), `X.0jk6` (`tun0`); IG/YT QUIC fallback | `io.nekohasekai.sfa` creates Android `VpnService` `tun0` (`TRANSPORT_VPN=4`) and Proxy-Seller HTTP proxy blocks UDP/QUIC | Cannot hide `TRANSPORT_VPN` or `tun0` while using any unrooted Android `VpnService` app; requires router-level proxy/VPN (OpenWrt/GL.iNet per-VLAN Wi-Fi) + SOCKS5 UDP proxy | `UNMATCHABLE` | Fundamental Android `VpnService` OS architecture; architectural fix documented in `docs/neon-questions.md` |
| 8.4 | SIM card absence (`sim_count=0`, `has_sim_card=0`, `gsm.sim.state=ABSENT`) | TT, IG, YT | TT `X.06Nt`; IG/YT `TelephonyManager.getSimState()`, `getSimCountryIso()` | No physical SIM inserted (`ABSENT,ABSENT`) | Cannot spoof `TelephonyManager` SIM state on unrooted locked Android 13; requires physical US roaming SIM or US eSIM | `UNMATCHABLE` | Hardware/baseband enforced; inserting ID SIM would leak `ID` carrier to US spaces |
| 8.5 | Cell-tower `gsm.operator.iso-country=id` (`getNetworkCountryIso()`) | TT, IG, YT | `props_and_sensors.txt:5` `[gsm.operator.iso-country]: [id,]`; IG/YT `TelephonyManager.getNetworkCountryIso()` | Modem scans Indonesian towers even with no SIM (`airplane_mode_on=0`, `cell_on=1`) | Enabling airplane mode with Wi-Fi exempt (`airplane_mode_radios` excluding `wifi`) clears baseband scan, OR stays unmatchable if cell radio must remain on for User 0; verify safely without risking Wi-Fi ADB | `UNMATCHABLE` | Baseband-reported property on stock phone; will test non-destructively or document exact safe toggle in `docs/neon-questions.md` to protect 06:00 morning run Wi-Fi ADB |
| 8.6 | Hardware IMU / Accelerometer / Gyroscope (`FOAAccelerometerStats`, `SmartHARService`, tap impulse) | TT, IG | IG `FOAAccelerometerStats`; TT `SmartHARService`; `props_and_sensors.txt:337-369` shows flat desk phone (`z≈9.88`, static quaternion) | Phone lies flat on desk during automation; zero correlated tap micro-impulse | Android `SensorManager` reads directly from hardware MediaTek/STMicro `lsm6ds3trc` HAL; unrooted ADB cannot inject fake sensor events | `UNMATCHABLE` | Hardware sensor HAL cannot be spoofed on locked unrooted Android 13 (only physical tilt/vibration cradle can alter real sensor readings) |
| 8.7 | Battery charging state & temperature (`BatterySignalPlugin`: `Charging`, 45 °C) | TT, IG | IG `X.03jA` (`sta`, `lvl`); TT `X.06Nt` (`battery_pct`, `is_charge`) | Often plugged in at 100% / warm desk temperature | Cannot spoof `BatteryManager` charging state cleanly without `dumpsys battery unplug` (which hides real low-battery safety guard and risks bricking unattended morning run!) | `UNMATCHABLE` | Operational safety & physical power state; mitigated physically by running over Wi-Fi ADB unplugged or on a smart-plug schedule |
| 8.8 | Microphone ambient audio (`FOAAudioLevelSample`) | IG | IG DEX hit `FOAAudioLevelSample` | Passive scroll sessions do not record audio; mic hardware not software-injectable | Unrooted Android cannot inject virtual microphone PCM into other apps | `UNMATCHABLE` | Hardware AudioFlinger HAL boundary on stock unrooted Android 13 |

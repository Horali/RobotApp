# Master Stealth & Platform-Split Overhaul Plan (RobotApp + ClipMaker + Chameleon)

**Created:** 2026-12-07  
**Repos Touched:**
1. `C:\Users\child\PROJECTS\RobotApp` (primary — Android stealth, zero-`u2` vision, typing, media, engagement, network hygiene)
2. `C:\Users\child\PROJECTS\ClipMaker` (warmup presets, tiered 4d/14d recovery, YouTube Shorts Post-20 graduation pipeline, pre-post gates)
3. `C:\Users\child\PROJECTS\CustomBrowser\app` (Chameleon — `camoufox` package migration, `gost-relay` UDP/WebRTC hardening, persistent studio launch option)

**Evidence Corpus (Read First):**
- `docs/research/community-intelligence-2026.md` (10-track OS/SDK/vision/IME/media/behavior research)
- `docs/research/warmup-recipes-2026.md` (5-track TT/IG/YT warmup + Russian UBT + IP/VPN/recovery)
- `docs/research/desktop-vs-phone-hybrid-2026.md` (5-track desktop vs phone + Chameleon code audit + OpenWrt/TCO scaling)
- `docs/research/input-fidelity-eval.md` (completed live Infinix `mtk-tpd` 240 Hz proof)
- `docs/self-healing.md` (already-landed morning-run self-healing A1–D15)

---

## Baseline Already Completed on `main` (DO NOT REDO)

The following items are **already implemented, tested, and pushed** on `origin/main` — build cleanly on top of them:
- **`5fa43e4` / `4ef94d5`:** Infinix `mtk-tpd` 240 Hz bit-exact `/dev/uinput` hardware clone (`uhid_touch_arm64`, `sources=0x00001103`, `keyboardType=1`, `IsExternal=false`, zero hot-plug, `infinix_templates.json.gz`, `hardware_profile="infinix_mtk"`). Live adversary AUC `<= 0.498` (`raw_kernel`) / `<= 0.510` (`expand_all`).
- **`a6ec8d9`:** 1 login/account, 2 logins/day cap, CAPTCHA immediate halt, device lock.
- **`e3295bf`:** TikTok coordinate taps + pre-launch `InputDriver` wiring.
- **`eaf519c`:** TikTok W2 caps (no comments Days 1–2, max 5 follows/day).
- **`276f665` / `fdfed00`:** Heat cool-down, space cleanup, `fore_app` fallback, overlay popup, morning-run A1–D15 docs.

---

## Execution Order & Dependency Map

Execute **strictly in order Phase 1 -> Phase 2 -> Phase 3 -> Phase 4**. Every phase has hard unit-test and (where applicable) live Infinix verification gates. **Never skip a phase or move on while a gate is red.** Use a Flash ADB subagent for ALL `adb` calls on Infinix `192.168.1.52:38763` (`SM_S936B` `192.168.1.17` is strictly OFF-LIMITS!), always under `PhoneLock`, outside `06:00–10:00 WIB`, and NEVER press Post/Share/Upload in rehearsals.

---

## Phase 1 — P0 OS, Radio, Network, Timezone & Media Hygiene (`RobotApp`)

*Goal: Eliminate every high-weight OS/network/media leak confirmed to kill TikTok & trigger Android 13 detection.*

### 1.1 Upstream / Router Proxy Mode & Anti-`VpnService` Guard (`robotapp/vpn.py`, `robotapp/doctor.py`)
- Add a clean per-brand/per-space network mode in `robotapp/vpn.py`:
  - `mode="router_ssid"` (connects phone to a dedicated OpenWrt/PassWall2 Wi-Fi SSID bound to the brand's static residential IP — zero on-device `sing-box` `VpnService`, zero `tun0`, zero `TRANSPORT_VPN`, zero `Is-Mockip: 1`!).
  - `mode="tun"` (legacy on-device `sing-box` — retained ONLY for Spaces running YouTube/Instagram while hardware router is pending; emit a loud warning/guard when a TikTok job runs over `tun0`).
- **Hard Guard:** Never set `settings put global http_proxy` (causes `Is-Mockip: 1` + QUIC/DNS leaks). Add a `doctor` check verifying `global http_proxy` is unset/empty, IPv6 leak check, and reporting active `tun*` interfaces.
- **Keep exact 1-brand : 1-static-IP lock:** Refuse any proxy fallback that changes IP/city across sessions.

### 1.2 Radio, Timezone, Stay-On & Locale Hygiene (`robotapp/timezone.py`, `robotapp/spaces.py`, `robotapp/sitting.py`, `robotapp/doctor.py`)
- **`robotapp/timezone.py`:** Fix `to_us()` and `to_jakarta()` so ALL secondary brand Spaces (`10, 11, 12`) are cleanly stopped via `am stop-user -f <uid>` BEFORE changing `persist.sys.timezone` (eliminates twice-daily `ACTION_TIMEZONE_CHANGED` broadcasts leaking Indonesia/US jumps to TikTok/IG/YT!).
- **`robotapp/spaces.py`:**
  - Set `settings put --user <uid> system time_12_24 12` for US brand Spaces (matches US 12-hour clock).
  - Add radio-hygiene enforcement helper: **Airplane Mode ON + Wi-Fi ON** (`settings put global airplane_mode_on 1` + `cmd connectivity airplane-mode enable` -> `svc wifi enable`, wait Wi-Fi connected) so the cellular baseband cannot scan local Indonesia MCC `510` towers (`getNetworkCountryIso="id"`). Also verify `location_mode=0`, `wifi_scan_always_enabled=0`, `ble_scan_always_enabled=0`, and non-EN keyboards disabled.
- **`robotapp/sitting.py`:** Remove `svc power stayon true` (`stay_on_while_plugged_in != 0` is flagged by `Overt`/`freeRASP`!). Keep screen awake cleanly with short touch cadence or `screen_off_timeout` restored on exit, leaving `stay_on_while_plugged_in=0` ALWAYS.
- **`robotapp/doctor.py`:** Add wireless-only ADB hygiene check (`settings get global adb_enabled` vs `adb_wifi_enabled` — warn if USB `adb_enabled=1` while wireless TLS `adb_wifi_enabled=1` is active; document/support flipping `adb_enabled=0` safely without dropping Wi-Fi ADB!).

### 1.3 Android 13 `MediaProvider` Indexing & FFmpeg Anti-Fingerprint Gate (`robotapp/media.py`)
- Replace deprecated `ACTION_MEDIA_SCANNER_SCAN_FILE` broadcast (ignored on Android 13) with:
  - `adb shell content call --method scan_volume --uri content://media --arg external_primary` (per target `--user <uid>` where supported, falling back cleanly to `MediaScanner` only on `< API 30`).
  - Post-push `content query --user <uid> --uri content://media/external/video/media --projection _id:_display_name:date_added --where "_display_name='...'"` verification assert so apps NEVER open an empty gallery picker.
- Ensure ALL users (User 0 AND secondary Spaces `10/11/12`) stage clips into `/sdcard/DCIM/Camera/VID_YYYYMMDD_HHMMSS.mp4` (never `Download/`).
- Add an FFmpeg pre-push metadata sanitizer (`sanitize_video_for_upload`): `-fflags +bitexact -flags:v +bitexact -flags:a +bitexact -map_metadata -1`, strip `x264`/Lavf SEI encoder strings where supported, write a fresh plausible UTC `creation_time`, `-pix_fmt yuv420p`, `-movflags +faststart` (strictly optional/fast remux when already H.264 `yuv420p`, re-encode only when needed; cache result so no double-encoding).

### Phase 1 Gate (MUST PASS BEFORE PHASE 2)
- New unit tests in `tests/test_stealth_env.py` covering `timezone.py` (`am stop-user -f`), `spaces.py` (`time_12_24=12`, Airplane+Wi-Fi, no `http_proxy`), `sitting.py` (`stayon` never called), `vpn.py` (`router_ssid` vs `tun` TikTok warning), and `media.py` (`scan_volume` + `content query` + FFmpeg sanitize).
- Full `RobotApp` pytest suite green.
- Live non-destructive verification on Infinix `192.168.1.52:38763` (via Flash ADB worker under `PhoneLock`, outside `06:00–10:00 WIB`): verify `stay_on_while_plugged_in=0`, `scan_volume` + `content query` works on a temp test video (cleaned up after), `doctor` runs cleanly, phone left on User 0, `Asia/Jakarta`, lock free.

---

## Phase 2 — Warmup Presets, Recovery Policy & Behavioral Choreography (`ClipMaker` + `RobotApp`)

*Goal: Replace the actively harmful Instagram Day 1 burst preset, align TikTok & YouTube presets with 2024–2026 CN/RU/EN consensus, upgrade recovery to 4d/14d, and replace flat post-post swiping with realistic Upload Sandwich & 4-regime browsing.*

### 2.1 Replace Warmup Presets (`ClipMaker/presets/warmup/`)
- **Instagram (CRITICAL — replace `baseline_instagram_3day.json`):**
  - Create `instagram_mvp_6day.json` (default for fresh phone + static IP) and `instagram_safe_10day.json` (aged/high-value), and update `baseline_instagram_3day.json` (or point defaults cleanly without breaking existing schema callers) to eliminate the `68–118 writes/hr` Day 1 burst:
    - Day 1: 2x `10–12m`, `0–2` likes, `0` saves, `0` follows, `0` comments, `profile_setup: false`.
    - Staggered profile edits: **1 field/day max** (Avatar Day 2, Bio with NO links Day 3).
    - Enforce `saves <= floor(likes * 0.35)`, `<= 10–15 writes/session`, first Story Day 4–5, first Reel Day 6 (MVP) / Day 10 (Safe), `10–15m` post-upload browse.
- **TikTok (`baseline_tiktok_4day.json` -> `tiktok_lean_5day.json` & `tiktok_safe_7day.json`):**
  - Adopt the exact JSON schedules in `data/research_notes/11_warmup_tiktok_cn_en.md` (`tiktok_safe_7day.json` as default for automated Android phones): Day 1 `静置`/`отлежка` cool-in (`5–10m`, `0–2` likes, `0` follows, `0` profile), `2–3` split sessions (`>=3–4h` gap, US active windows), one-shot profile setup Day 2 (Lean) / Day 3 (Safe) + 14d edit freeze, **Like-Stick Check (`点赞留存测试`)**, **FYP `>=60%` niche gate**, and **10–15m pre/post Upload Sandwich**.
- **YouTube (`baseline_youtube_3day.json` -> `youtube_safe_7day.json` + safe posting ramp):**
  - Day 1 `0` likes / `0` subs / `0` comments / `0` profile edits + `10–15m` passive watch; `0` comments Days 1–4; staggered setup (Day 4 channel+avatar, Day 5 banner+US, Day 6 desc with zero links); add Google ecosystem notes/steps (Search/Maps/Gmail) for fresh accounts.
  - Fix posting-pace ceiling rules in ClipMaker: **Week 1 every 48h (max 1/day)**, **Week 2–3 max 1/day**, **Week 4+ max 2/day (`>=8–12h` apart)** — remove `3/day` Week 3 ramp on fresh channels!

### 2.2 Pre-Post Health Gates & Tiered `4d / 14d` Recovery (`ClipMaker` + `RobotApp/robotapp/warmup/`)
- Implement **Like-Stick Check** (`like_stick_check`: verify previous session's liked video remains liked -> if dropped, pause 24–48h and alert `action_blocked` instead of burning Post #1).
- Implement **Instagram `3-Reel 0-view` circuit breaker** (halt posting after 3 consecutive `0–5` view Reels -> trigger recovery instead of burning more clips).
- Upgrade ClipMaker's flat 4-day rest (`phone_posts.py` / `verdict`) to **Tiered Recovery**:
  - **Tier 1 (Soft throttle on clean env):** 4 days rest -> 1 fresh test post.
  - **Tier 2 (Hard flag: repeat 0–5 views after Tier 1, IP/VPN/CAPTCHA incident, or burst lock):** **14 days** (Days 1–7 strict blackout, Days 8–14 light browse only after env is marked clean, Day 15 single test post; if still 0–5 after 2–3 clean tests -> mark `retire_candidate` for Queen Hora).

### 2.3 Behavioral Engine & Upload Sandwich (`robotapp/engage.py`, `robotapp/sitting.py`, `robotapp/human.py`)
- Upgrade `engage.py` from uniform swipe+sleep to a **4-regime bimodal dwell model** (matching `docs/research/community-intelligence-2026.md` Track 8):
  1. Instant skip (`1.0–2.8s`, ~25–35%),
  2. Quick glance (`3.0–7.5s`, ~25%),
  3. Full watch (`10–35s`, ~30%),
  4. Rewatch / loop + optional hold-to-pause / comment-drawer open & scroll / occasional reverse-scroll back up 1 clip (`~10–15%`).
- Add deterministic **per-account behavioral persona seeds** (hand dominance / swipe origin bias, watch-speed personality, session jitter) stored per brand so all 3–4 accounts on the phone do NOT share identical statistical habits.
- Wire **Upload Sandwich** in `sitting.py` (configurable per platform/brand): `5–10m` pre-upload natural browse (optional/bounded inside the `06:00–10:00 WIB` window!) and `8–12m` post-publish stay-on-app browse (never force-closing immediately after upload completes!).

### Phase 2 Gate (MUST PASS BEFORE PHASE 3)
- Unit tests in both `ClipMaker` and `RobotApp` validating all new warmup JSON schemas, Instagram `writes/hr <= 15` & `saves <= 0.35 * likes` invariants, Like-Stick gate abort, Tiered `4d / 14d` recovery state transitions, and `engage.py` 4-regime distribution + Upload Sandwich timing.
- Both `ClipMaker` and `RobotApp` pytest suites green + `--fake` end-to-end sitting and warmup dry-run pass.

---

## Phase 3 — Zero-`uiautomator2` Pure-Vision Foreground Mode & Stealth Stock-Keyboard Typing (`RobotApp`)

*Goal: Eliminate the #1 unrooted Android automation detector (`u2.jar`/`atx-agent` on ports `9008`/`7912`, `UiAutomation` accessibility injection, `com.github.uiautomator*`, and `AdbKeyboard`) while keeping 100% compatibility with existing post/warmup flows via `robotapp/ui.py:Screen(Protocol)`.*

### 3.1 `VisionScreen(Screen)` Backend (`robotapp/vision_screen.py` + `robotapp/ui.py`)
- Implement `VisionScreen` conforming strictly to the existing `Screen(Protocol)` interface in `robotapp/ui.py` (selectable via config/env `ROBOTAPP_SCREEN_BACKEND=vision`, keeping `u2` only as an explicit fallback during transition until live-verified!):
  - **Fast capture pipeline:** `adb exec-out "screencap | gzip -1"` (raw RGBA/RGBX frame decoded directly with stdlib `zlib` + `numpy`/`cv2` — ~120–180ms vs ~700ms PNG!) with automatic fallback to `screencap -p`.
  - **Layered perception (zero-LLM hot path):**
    1. **Template matching (`OpenCV` `matchTemplate`)** for known icon/button crops (TikTok/IG/YT `+`, `Next`, `Post`, heart, comment, profile tabs) stored in `robotapp/data/templates/<platform>/`.
    2. **Local OCR (`RapidOCR` / `onnxruntime`, CPU ~150–300ms)** for text-bearing buttons (`exists_text`, `tap_text`, `wait_text`, `find_text_box`) with bounding-box center + Gaussian Fitts scatter routed straight through `InputDriver` (`mtk-tpd` `/dev/uinput`)!
    3. **dHash Stall / Loop Breaker:** Compute perceptual 64-bit dHash on consecutive frames; detect frozen screens, unexpected modals/popups, or retry loops immediately without hanging.
    4. **Optional VLM Fallback Hook:** Clean pluggable recovery interface when template + OCR both miss on an unknown screen layout.
- **Zero-`u2` Process & Package Cleanup (`robotapp/doctor.py` + `robotapp/spaces.py`):**
  - Add `clean_automation_traces(user_id)` that verifies/kills `atx-agent`, `u2.jar`, and `uiautomator` processes, checks `127.0.0.1:9008` and `127.0.0.1:7912` are NOT listening, and supports uninstalling `com.github.uiautomator`, `com.github.uiautomator.test`, and `com.android.adbkeyboard` per user once `VisionScreen` + `KeyboardTyper` pass live verification!

### 3.2 Stealth Stock-Keyboard Typing (`robotapp/keyboard.py` + `robotapp/input_driver.py`)
- Replace `AdbKeyboard` (`ime set com.android.adbkeyboard/.AdbIME`) and raw `input text` with **native `mtk-tpd` taps on the stock keyboard (`SimejiIME` / `Gboard`)**:
  - **One-time auto-calibration (`robot keyboard-calibrate`):** Opens a safe text input (e.g., Search or Notes), captures stock keyboard frame, runs `RapidOCR` to extract exact key center boxes for `a-z`, `0-9`, `space`, `backspace`, `shift`, `?123`, `enter/done`, and saves per-device layout JSON (`data/keyboard_layout_<model>.json`).
  - **Humanized key-by-key typing (`type_text`):** Uses `robotapp/human.py` inter-key timing (digraph speedup, shift transitions, rare realistic typo + backspace) routed strictly through `InputDriver.tap()` (`mtk-tpd` `/dev/uinput`)!
  - **Long-caption / emoji / hashtag fast path:** For long captions or emojis/non-ASCII, support safe clipboard injection via `cmd clipboard` / Gboard clipboard suggestion pill tap (zero `KEYCODE_PASTE` synthetic key event!) when needed, keeping short inputs (search queries, usernames, comments) 100% key-by-key.

### Phase 3 Gate (MUST PASS BEFORE PHASE 4)
- Unit tests in `tests/test_vision_screen.py` and `tests/test_keyboard.py` using saved real screenshots/synthetic fixtures (template match, OCR text lookup, dHash stall detection, key coordinate mapping, shift/symbol switching, zero-`u2` backend swap).
- Live non-destructive verification on Infinix `192.168.1.52:38763` (via Flash ADB worker under `PhoneLock`, outside `06:00–10:00 WIB`, NEVER pressing Post!):
  1. Run `VisionScreen` capture latency benchmark (`<350ms` capture+OCR) and confirm `tap_text` works on real Infinix UI with `atx-agent` / `u2.jar` STOPPED (`ss -tlnp` shows NO `9008`/`7912`, `accessibility_enabled=0`).
  2. Run `robot keyboard-calibrate` on stock IME and type a real test query cleanly via `mtk-tpd` `/dev/uinput` without `AdbKeyboard`!
  3. Run a full `--dry-run` sitting (no Post press!) end-to-end on `ROBOTAPP_SCREEN_BACKEND=vision` across TikTok, IG, and YT flows.

---

## Phase 4 — Platform-Split Graduation Pipeline & `Chameleon` Hardening (`ClipMaker` + `CustomBrowser`)

*Goal: Free up Queen Hora's single Infinix phone by graduating mature YouTube Shorts channels (Posts 21+) off the phone cleanly, fixing Chameleon's real technical gaps, and enforcing TikTok phone-only warmup.*

### 4.1 `Chameleon` (`CustomBrowser/app`) Hardening
- **Audit & fix `src/daemon/gost-relay.ts` + `src/daemon/launch_manager.ts`:**
  - Verify WebRTC leak posture (`block_webrtc: true` when using TCP-only HTTP CONNECT relay, OR add optional SOCKS5 `UDP ASSOCIATE` listener mode for UDP-capable residential proxies) + add automated leak test verifying zero host-IP exposure.
  - Add a **persistent-profile automation mode** (or `launchPersistentContext` bridge) for long-lived Creator Studio sessions so automated YouTube/IG runs stop booting freshly wiped ephemeral profiles (`pw` mode) missing IndexedDB/cache/BotGuard state.
  - Evaluate & plan/execute migration from archived `camoufox-js@0.10.2` to official `camoufox` npm package (verifying Node `>= 22.15` and pinning `playwright-core < 1.63` Juggler compatibility — only upgrade if all existing Chameleon tests pass!).

### 4.2 YouTube Shorts Post-20 Graduation & Platform-Split Routing (`ClipMaker`)
- Add a **Graduation Eligibility Gate** for YouTube channels in `ClipMaker`:
  - Eligible ONLY when: `published_phone_shorts >= 20`, `channel_age_days >= 25`, `advanced_features_enabled == true`, and last 5 consecutive Phone Shorts `views >= 300`.
- Implement **Graduated YouTube Data API v3 Uploader Path** (leveraging Google's Nov 2026 unverified-public unlock + `thumbnails.set` for Shorts):
  - Hard cap **`<= 1 Short/day`** (`>= 20h` spacing — respects Google Issue Tracker `573208191`!).
  - Upload as **`private`/`unlisted` -> poll `processingDetails.processingStatus` + wait `30–60 min` -> flip `public`** (never immediate-public, never buggy `publishAt`!).
  - Automatic **5-post graduation verifier & rollback**: if 2 consecutive graduated desktop/API Shorts hit `<50` views or `0` feed impressions -> pause desktop graduation, alert Queen Hora, and roll back cleanly to Phone App or manual Studio.
- **Enforce Platform-Split Warmup Rule in `ClipMaker`:**
  - **TikTok:** Route warmup strictly to **Phone (`RobotApp`)** — block Chameleon desktop warmup for TikTok brands (eliminates wasted effort & phone-login CAPTCHA shocks).
  - **Instagram:** Allow passive Chameleon warmup ONLY when laptop & phone share the exact same `proxy_id` AND enforce `>= 30–60m` non-overlap gap; keep Reels posting on Phone by default (optional opt-in test flag for Post-21 aged accounts only).
  - **YouTube:** Allow Chameleon desktop warmup (clean persistent profile + static residential IP) -> Phone Posts 1–20 -> Graduate Posts 21+ to Desktop API/Studio!

### Phase 4 Gate (FINAL ACCEPTANCE CRITERIA)
- All `CustomBrowser` tests + leak checks pass.
- All `ClipMaker` graduation gate, API `private -> wait -> public` flow, and TikTok phone-only warmup enforcement unit tests pass.
- All `RobotApp` unit tests + live non-destructive `VisionScreen` + stock-keyboard `mtk-tpd` verification on Infinix `192.168.1.52:38763` pass with `u2.jar`/`atx-agent`/`AdbKeyboard` inactive and phone left clean (`User 0`, `Asia/Jakarta`, `stay_on=0`, `PhoneLock` free).
- Every changed repo (`RobotApp`, `ClipMaker`, `CustomBrowser`) committed cleanly on `main` (account `Horali`, Conventional Commits, zero AI attribution, zero secrets/media/data) and pushed to `origin/main`!

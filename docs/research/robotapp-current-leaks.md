# RobotApp Detection Signal Audit & `@vtubersclips90` Checkpoint Reconstruction

- **Audit date:** 2026-12-07
- **Repository audited:** `C:\Users\child\PROJECTS\RobotApp` (read-only static + log audit)
- **Scope:** All five RobotApp systems — **Warmup**, **Signup**, **Account switch**, **Login**, and **Upload** — plus exact reconstruction of Flag #11 (`@vtubersclips90` Instagram `ChallengeActivity`) and the ClipMaker Morning Run (`06:00–10:00 WIB`) contract.

---

## 1. Exact Reconstruction of `@vtubersclips90` Checkpoint Incident (Flag #11)

### 1.1 Account, Space, Device & Network State
- **Device:** Infinix X6815D, Android 13 (SDK 33, XOS 13.0.0, locked bootloader, unrooted, patch `2023-06-05`, Wi-Fi ADB `192.168.1.8:5555` + USB `0953925324001286`, `gsm.sim.state=ABSENT,ABSENT`, `gsm.operator.iso-country=id,`).
- **Space & Brand:** Android secondary user **User 11 (`US 1`)**, brand **`vtubers Clips`** (`@vtubersclips90` IG, `@vtubersclips70` TT, `@HoraliCript` YT).
- **Proxy / Exit IP:** `us-ps-1-virginia` (`208.214.162.185:50100`, Proxy-Seller HTTP proxy, UDP/QUIC blocked, TCP/53 blocked, DoH `1.1.1.1:443`).
- **Prior Risk History:** Signed into User 11 on `2026-11-19`; posted 2 Reels on Nov 21–22 (including 4x duplicate Share presses from a pre-fix journal bug); dormant ~13 days (`2026-11-22` -> `2026-12-05`).

### 1.2 Chronological Timeline (`2026-12-05`, WIB = UTC+7)
- `15:39:01–15:40:24 WIB`: TikTok warmup in User 11 hit `thermal_pause: battery at 45.0 C` (`2026-12-05.log:951-956`).
- `15:47:55–15:48:59 WIB`: TikTok warmup retried on hot User 11; 11 consecutive refused SystemUI Home taps (`L959-970`).
- `15:50:00 WIB` (`03:50:00 AM EST`): Instagram warmup run #1 launched in `ROBOTAPP_BUILD_MODE=1`.
- `15:50:24 WIB`: Crashed 24s in with `NeedsHuman.__init__() got an unexpected keyword argument 'kind'` (`L973`); `finally` force-stopped IG, reset timezone to `Asia/Jakarta`, and left User 11.
- `15:51:24 WIB` (`08:51:24 UTC`, job `warmup-20261205-085124-499b269e`): Instagram warmup run #2 re-entered User 11 60s later, re-disabled `com.facebook.services`/`com.facebook.appmanager`, forced `screen_brightness=1`, cold-restarted IG -> **Meta presented `ChallengeActivity` (Flag #11)**.

### 1.3 Root-Cause Synthesis (7 Stacked Signals)
1. **12-Hour Geo/Timezone Contradiction (`CRITICAL BUG`):** `cmd_warmup` (`robotapp/cli.py:1558-1650`) **never calls `timezone.to_us(phone)`**, and `WarmupSpec` has no `time_zone`, yet `cmd_warmup`'s `finally` (`cli.py:1646-1647`) explicitly resets the phone to `Asia/Jakarta`. IG launched over Virginia IP (UTC-5) while Android reported `Asia/Jakarta` (UTC+7).
2. **Meta Companion Services Actively Disabled:** `spaces.py:39-40, 51` disabled `com.facebook.services` and `com.facebook.appmanager` on every `enter_space` (confirmed actively referenced across 16 DEX files in Instagram `base.apk`).
3. **Permanent `UiAutomation` / `ADBKeyboard` Footprint:** `U2Screen` has no `detach()`/`close()` method; `accessibility_enabled=1` stayed active on User 11, and `default_input_method` was `com.github.uiautomator/.AdbKeyboard`.
4. **Synthetic `MotionEvent`s & `ACTION_SET_TEXT` Typing:** `jsonrpc.click`/`swipePoints` (`deviceId=0`, constant `pressure=1.0`, `size=0.0`, `historySize=0`) and per-char `ACTION_SET_TEXT` loops.
5. **Headless Click-Farm OS Telemetry:** `screen_brightness=1`, `screen_brightness_mode=0`, `screen_off_timeout=1800000`, `stayon true`, `gsm.operator.iso-country=id` (Indonesian cell tower leaked with no SIM), 45 °C charging desk phone.
6. **VPN / Proxy Stack:** `sing-box` `tun0` (`TRANSPORT_VPN`), QUIC/UDP 80/443 hard-rejected, Cloudflare DoH `1.1.1.1`, ISP-range proxy `208.214.162.185`, no `leakcheck` in `cmd_warmup`.
7. **Cold-Start Crash Burst:** Two `force-stop` + `am start` cycles within 84s after 13 days of dormancy (plus `profile_setup` if enabled on Day 1).

---

## 2. Systemic Leaks Across All 5 Systems

1. **Input & Accessibility (`ui.py`, `adb.py`, `engage.py`, `warmup/*.py`, `post/*.py`, `login/*.py`):**
   - `U2Screen` never detaches `uiautomator2`; stays bound for entire sessions including post-post `engage()` and 30–40 min warmups.
   - All taps/swipes use `UiAutomation` (`jsonrpc.click` / `swipePoints`) or `adb shell input swipe/keyevent` (`deviceId=0/-1`, constant `pressure=1.0`, `size=0.0`, `touchMajor=0.0`, `historySize=0`, integer coordinates).
   - All typing uses `ACTION_SET_TEXT` loops (`ui.py:363-382`) or falls back to `com.github.uiautomator/.AdbKeyboard` (`ui.py:409,437,462`), leaving `default_input_method` hijacked on User 0 and User 11.
2. **OS & Device Settings (`spaces.py`, `cli.py`, `timezone.py`, `post/permissions.py`):**
   - `spaces.py:39-40, 51`: disables `com.facebook.services` and `com.facebook.appmanager`.
   - `spaces.py:54-55`: sets `screen_brightness_mode=0`, `screen_brightness=1`.
   - `spaces.py:108-109`: sets `screen_off_timeout=1800000`, `accelerometer_rotation=0`.
   - `spaces.py:122` vs `post/permissions.py:18`: `appops POST_NOTIFICATION ignore` contradicts repeated `pm grant POST_NOTIFICATIONS`.
   - `cli.py:1558-1650`: `cmd_warmup` omits `timezone.to_us(phone)` and `leakcheck`; `cmd_sitting` ignores `Sitting.time_zone`.
   - `gsm.operator.iso-country=id` leaks Indonesian cell towers into US spaces when baseband is on without a SIM.
   - `app.robotapp.keeper` installed in secondary spaces (only needed on User 0).
3. **Media & Filenames (`media.py`, `warmup/profile_setup.py`):**
   - `media.py:21, 71, 206`: literal `DCIM/Robot/`, `robot-YYYYMMDD-HHMMSS.mp4`, `robot-avatar-*.png`.
   - `warmup/profile_setup.py:227`: `avatar-<profile_id[:8]>-<suffix>.png`.
   - `sitting.py:199`: wipes gallery to a single freshly touched file.
4. **Lifecycle & Behavioral (`warmup/*.py`, `post/*.py`, `engage.py`, `login/*.py`):**
   - Repeated `am force-stop` + `am start -n` cold-launches instead of normal app resume/launcher entry.
   - Hardcoded fixed sleeps (`0.5s`, `0.8s`, `1.0s`, `1.2s`, `1.5s`, `2.0s`, `2.5s`, `6.0s`).
   - Rigid warmup order (`Profile -> search -> tiles[0] -> Reels`, engagements strictly post-watch in order `Like -> Save -> Comment -> Follow`, zero pauses/scroll-backs/re-watches).
   - Hardcoded default signup DOB `2001-05-14` (`cli.py:1821-1823`).
5. **Network (`vpn.py`, `leakcheck.py`):**
   - `sing-box` `tun0` (`TRANSPORT_VPN`), QUIC/UDP 80/443 rejected, IPv4-only + DoH `1.1.1.1`.
   - Speed (User 10) and Timmy (User 12) share `65.195.107.138` on the same physical phone.

---

## 3. Morning Run Contract (`06:00–10:00 WIB`) — Must Preserve 100%

- Entrypoint: `.\.venv\Scripts\python.exe -m robotapp.cli [--fake] [--json] <cmd>`
- Commands: `doctor`, `window`, `connect`, `lock`, `zone`, `vpn-check`, `vpn`, `leak`, `sitting`, `views`, `leave-space`, `status`, `incidents`, `warmup`, `account`.
- Exit codes (`cli.py:66`): `0` OK, `1` ERROR, `2` NEEDS, `3` OUTSIDE, `4` LOCKED.
- Contracts: `Sitting.from_json` (`proto: 1`), `WarmupSpec.from_json` (`proto: 1`), stdout JSONL events (`step`, `info`, `warning`, `error`, `leakcheck`, `vpn`, `needs`, `done`, `views`, `leave_space`, `warmup_done`, `engagement`, `search`, `profile_setup`), atomic `data/status.json`, `PhoneLock` (`%LOCALAPPDATA%\PhoneLock\phone.lock` + fallback), `WindowGuard` (`06:00-10:00` post / `00:00-05:00` warmup / `10:00-23:30` account), `Journal.claim_press()` (never press Post/Share/Upload twice), `hold()` + Rule 6.

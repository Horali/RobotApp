# Test T2: Widevine `deviceUniqueId` scope (User 0 vs User 10)

Run on **2026-12-07 18:29 WIB** (outside `00:00-05:00` and `06:00-10:00` WIB windows).
Answers **D2** from `07-opus-closing.md` with zero account risk and zero posts.

## 1. Device & stack
- **Phone:** Infinix X6815D (`192.168.1.52:38763`, Wi-Fi ADB; `SM_S936B` / `192.168.1.17` never touched)
- **OS / Build:** Android 13 (SDK 33), `X6815D-H777BC-T-GL-230714V199`
- **Widevine CDM:** Google Widevine `16.1.0`, `securityLevel=L1`, `systemId=27685`, HAL `android.hardware.drm@1.4::IDrmFactory` (`provisioningUniqueId` returns `ERROR_DRM_CANNOT_HANDLE`)

## 2. Exact method
1. Built two minimal, zero-permission signed Android `Instrumentation` probe APKs with separate ephemeral keystores:
   - `com.robotapp.wvprobe` (keystore `ks1`)
   - `com.robotapp.wvprobe2` (keystore `ks2`)
2. Held `PhoneLock(holder="test-t2")`, started User 10 (`am start-user -w 10`), and installed both APKs explicitly into `--user 0` and `--user 10` (`adb -s 192.168.1.52:38763 install -r -t --user <0|10>`).
3. Ran `am instrument --user <0|10> -w <pkg>/.WvProbeInstrumentation` for the full `2 users x 2 packages` matrix. Each run read:
   - `Process.myUid()` and `Process.myUserHandle()` (proves the process ran inside User 0 vs User 10)
   - `MediaDrm(WIDEVINE_UUID).getPropertyByteArray(MediaDrm.PROPERTY_DEVICE_UNIQUE_ID)` (32 bytes, hex + SHA-256)
   - Widevine metadata (`securityLevel`, `vendor`, `version`, `systemId`)
   - `Settings.Secure.ANDROID_ID` (6-char prefix + SHA-256)
4. Never opened TikTok, Instagram, or YouTube, and never changed timezone away from `Asia/Jakarta`.
5. Cleanup verified via ADB afterward: uninstalled `com.robotapp.wvprobe` and `com.robotapp.wvprobe2` from User 10 and User 0 (`pm list packages --user 0|10 wvprobe` empty), confirmed `current_user=0`, stopped User 10 (`am stop-user -f 10`, matching pre-state), confirmed `persist.sys.timezone=Asia/Jakarta`, `stay_on_while_plugged_in=0`, and `PhoneLock` free.

## 3. Results (`2 x 2` matrix)

| Probe | Package | Key | User | UID | `UserHandle` | Widevine DUID (32 B, masked hex) | Widevine DUID SHA-256 | `ANDROID_ID` SHA-256 |
|---|---|---|---|---|---|---|---|---|
| `u0_pkg1` | `com.robotapp.wvprobe` | `ks1` | `0` | `10265` | `UserHandle{0}` | `8d27d849…880a17bf` | `1f7598be8822e32167b680c472c02acbd1776c22b9687eb0730c3ace9ce3d3e5` | `ff47e6d5f44817152456ff440e3d38a386ff73f9f62fede9d3dd0c5dd56f9e0a` |
| `u10_pkg1` | `com.robotapp.wvprobe` | `ks1` | `10` | `1010265` | `UserHandle{10}` | `8d27d849…880a17bf` | `1f7598be8822e32167b680c472c02acbd1776c22b9687eb0730c3ace9ce3d3e5` | `ff47e6d5f44817152456ff440e3d38a386ff73f9f62fede9d3dd0c5dd56f9e0a` |
| `u0_pkg2` | `com.robotapp.wvprobe2` | `ks2` | `0` | `10269` | `UserHandle{0}` | `f4658d5f…3386c25b` | `ea5b1042f7f5d3d4ea7f84ed3d09a2486865653bddd82e8321126abce748070d` | `57fab6a8409b3d2a189a79768c9927847b634c042b77e82deac9f0c8206c3c08` |
| `u10_pkg2` | `com.robotapp.wvprobe2` | `ks2` | `10` | `1010269` | `UserHandle{10}` | `f4658d5f…3386c25b` | `ea5b1042f7f5d3d4ea7f84ed3d09a2486865653bddd82e8321126abce748070d` | `57fab6a8409b3d2a189a79768c9927847b634c042b77e82deac9f0c8206c3c08` |

### Exact comparisons
1. **Same package, User 0 vs User 10 (`u0_pkg1` vs `u10_pkg1`, and `u0_pkg2` vs `u10_pkg2`):** **IDENTICAL** (`32/32` raw bytes identical; identical SHA-256 in both pairs).
2. **Different package + signing key, same User (`u0_pkg1` vs `u0_pkg2`):** **DISTINCT** (`32` bytes differ completely; distinct SHA-256).
3. **Different package + signing key, across Users (`u0_pkg1` vs `u10_pkg2`):** **DISTINCT**.

## 4. Conclusion (D2)
- **Widevine `deviceUniqueId` IS shared across Android Users (Spaces) for the same app package.** On Infinix X6815D (Android 13, Widevine L1 v16.1.0), `deviceUniqueId` is scoped per **device + app identity (package / signing key)** and **ignores `userId`**.
- **What this means for our phone:**
  1. Every Space running `com.zhiliaoapp.musically` (Users 10, 11, 12) exposes the **exact same** 32-byte Widevine `deviceUniqueId` (same for `com.instagram.android` and `com.google.android.youtube` across Spaces).
  2. G2G in User 0 (`com.ss.android.ugc.trill`) and US Spaces (`com.zhiliaoapp.musically`) have different package names, so they receive **distinct** Widevine `deviceUniqueId` values. This matches `05-opus-reply.md` §1 (why G2G is not a clean control for cross-Space linking).
  3. **Secondary note (`ANDROID_ID`):** `Settings.Secure.ANDROID_ID` also returned identical hashes for the same package across User 0 and User 10 (and distinct hashes between `pkg1` and `pkg2`). Stock AOSP 8-13 scopes SSAID per user; whether Infinix XOS shares `SSAID_USER_KEY` across secondary users or this was a quirk of background `am start-user -w 10` (without foreground switch) was not separated here. It does not change the Widevine result, and can be re-checked with foreground `am switch-user 10` if ever needed.
- **Decision impact:**
  - **D2 hardware-leak question is answered: YES (identical across Spaces for the same APK).**
  - This still does **not** prove by itself that TikTok's anti-fraud read Widevine DUID to cap Timmy (existing APK static analysis in `04-neon-response.md` found `MediaDrm` calls in playback classes, not confirmed in login/upload anti-fraud).
  - Keeping the conservative **2-3 TikTok brands per physical phone** cap (do not stack 5+ TikTok Spaces on one Infinix) is directly backed by this measurement.
  - Next tests remain **T1** (on-phone VPN vs no-VPN upstream) and **T3** (desktop vs phone-only TikTok warmup) in Week 1 of the next fresh batch.

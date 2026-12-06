# Android 13 Input Pipeline Internals, Platform Integrity Telemetry, and Human Touchscreen Kinematics

**Scope & Verification Basis:** Stock, locked, unrooted Android 13 (API 33, Linux kernel 4.19.191+, SELinux enforcing, ADB `shell` UID 2000). Verified against AOSP Android 13 source (`InputDispatcher.cpp`, `EventHub.cpp`, `TouchInputMapper.cpp`, `InputTransport.cpp`, `shell.te`), Linux HID/UHID drivers, `scrcpy 3.3.3`, and behavioral biometrics literature (2013–2026).

## 1. Android 13 Unrooted Input Pipeline Internals (UID 2000 `shell`)

### 1.1 `app_process` + `InputManager.injectInputEvent`
- **Unconditional `deviceId` overwrite (AOSP commit `603a15d2`, Android 12+):** `InputDispatcher::injectInputEvent()` overwrites `deviceId` to `VIRTUAL_KEYBOARD_ID` (`-1`) unless `POLICY_FLAG_INPUTFILTER_TRUSTED` is set (and `ACCESSIBILITY_DEVICE_ID = -2` for Accessibility).
- **Preserved fields:** `source` (`SOURCE_TOUCHSCREEN`), `PointerProperties.toolType` (`TOOL_TYPE_FINGER`), all `PointerCoords` (`x`, `y`, `pressure`, `size`, `touchMajor`, `touchMinor`, `toolMajor`, `toolMinor`, `orientation`), `xPrecision`, `yPrecision`, `downTime`, `eventTime`, `displayId`.
- **Batching (`getHistorySize() > 0`):** `InputDispatcher::injectInputEvent()` unpacks `addBatch()` history into sequential `MotionEntry` items; `InputConsumer::consume()` batches consecutive `INJECT_INPUT_EVENT_MODE_ASYNC` `ACTION_MOVE` messages arriving between VSYNC frames into `getHistorySize() > 0` when sent at 120–240 Hz.
- **Flags & HMAC:** Does NOT set `FLAG_TAINTED` (`0x80000000`) or `FLAG_IS_ACCESSIBILITY_EVENT` (`0x800`). `InputManager.verifyInputEvent()` signs `ACTION_DOWN` and `ACTION_UP` and returns non-null, but `VerifiedMotionEvent.getDeviceId()` attests `-1`.

### 1.2 `/dev/uhid` Virtual HID Digitizer (UID 2000 `shell`, SELinux Enforcing)
- **Permissions:** `/dev/uhid` is `0660 uhid uhid`; `adbd` grants `shell` supplementary GID `3011(uhid)`; SELinux `private/shell.te` has `allow shell uhid_device:chr_file rw_file_perms`.
- **Infinix X6815D kernel reality (verified from `/proc/config.gz`):** `CONFIG_UHID=y`, `CONFIG_HID_GENERIC=y`, `# CONFIG_HID_MULTITOUCH is not set`.
- **Single-touch HID Digitizer via `hid-generic`:** A single-touch HID Digitizer descriptor (`Usage Page 0x0D`, `Usage 0x04 Touch Screen`, `Tip Switch`, `X`, `Y`, `Tip Pressure`, plus `BUS_VIRTUAL = 0x06`) binds via `hid-generic` (`hid-input.c`), sets `INPUT_PROP_DIRECT`, passes `EventHub::isExternalDeviceLocked() == false` (since bus is `BUS_VIRTUAL`, not USB/BT), associates with `VIEWPORT_INTERNAL`, enters `InputDispatcher::notifyMotion()` (no `POLICY_FLAG_INJECTED`), receives a **positive `deviceId > 0`** (also attested in `verifyInputEvent()`), `flags == 0`, and native `InputReader`/`InputConsumer` VSYNC batching. Trade-off: adds a second `SOURCE_TOUCHSCREEN` device in `InputManager.getInputDeviceIds()`. Must test live on X6815D to verify whether `hid-generic` exposes `pressure` + `size`/`touchMajor`.

### 1.3 `uiautomator2` / `UiAutomation` Footprint
- While attached: flips `AccessibilityManager.isEnabled() == true` (`STATE_FLAG_ACCESSIBILITY_ENABLED`) while `getEnabledAccessibilityServiceList()` is `[]` (detectable discrepancy), and can surface `UNKNOWN_CONTROLLING` in Play Integrity `App Access Risk`.
- When detached: reverts `AccessibilityManager.isEnabled()` to `false`.

## 2. Platform Telemetry & Public Datasets
- **Instagram (`ig4a`):** `ChallengeActivity`/Bloks UFAC, `MobileConfig`, `com.facebook.services`/`appmanager` (`family_device_id`), Play Integrity + Hardware `KeyAttestation`, `OnDeviceSignalsTouchListener`, `FOAAccelerometerStats`, `FOAAudioLevelSample`, `0Sxm` (`adb`/`usb`/`usb_adb`), `AccessibilityManager`.
- **TikTok (`musically`):** `libmetasec_ov.so` (`X-Argus` `envCode`/`actionRecord`/`secDeviceToken`, `msmodel_captcha.motion/touch`), `ms.bd.o.i3` (`[pressure, size, toolType, flags, deviceId]`), `SmartOHRServiceImpl` (`getHistorySize()` ML model), `SmartHARService` (IMU), `cs.bd.o.y0` (installed accessibility services), `VPNInterceptor` (`Use-Vpn`, `Is-Mockip`), `X.06Nt` / `X.0jk6`.
- **YouTube:** `DroidGuard` (`com.google.ccc.abuse.droidguard`) + `poToken`, Play Integrity `App Access Risk`, `MediaDrm`, `KeyAttestation`, `isRunningInUserTestHarness`, `UserManager.isSystemUser`, `AccessibilityManager`.
- **Public Real Human Android Datasets downloaded:** Touchalytics (41 users, 21,159 strokes) and BioIdent (71 users, 15,612 strokes) in `data/detect/datasets/`.
- **2022–2026 Human Touch Differentiation Factors:** Sigma-Lognormal velocity asymmetry (early peak ~30–45%), thumb CMC/MCP arc geometry, viscoelastic pressure/contact-area ramp asymmetry, pressure-velocity coupling, tap micro-drift (2–8 `ACTION_MOVE` samples, 0.5–6 px), 8–12 Hz physiological tremor, VSYNC batching (`getHistorySize() > 0`), initial touch-slop `dt_0` dwell (~40–46 ms), cross-modal accelerometer impulse on tap, and autocorrelated heavy-tailed session dwell rhythm.

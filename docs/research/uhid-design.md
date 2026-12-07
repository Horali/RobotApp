# UHID Virtual Touchscreen, TouchInject Fallback, and MotionProbe Design

**Target device baseline:** Infinix X6815D (Android 13, API 33, Linux kernel 4.19.191+, SELinux enforcing, unrooted ADB `shell` UID 2000).

## 1. Hardware and Kernel Constraints

Verified from `data/detect/phone_snapshot/`:

- **`/dev/uinput` AND `/dev/uhid` access:** On Infinix X6815D (Transsion Android 13), **both** `/dev/uinput` and `/dev/uhid` are labeled `u:object_r:uhid_device:s0` (`crw-rw---- uhid:uhid`). Because `shell` (UID 2000) holds supplementary GID `3011(uhid)` and SELinux `allow shell uhid_device:chr_file rw_file_perms` (which includes `ioctl`), `shell` can open `/dev/uinput` and register a full **Protocol B MultiTouch** virtual touchscreen (`--mode uinput`, `INPUT_PROP_DIRECT`, `name="mtk-tpd"`, `IsExternal: false`, `MultiTouchInputMapper`, dynamic `pressure`, dynamic `size`, separate elliptical `touchMajor`/`touchMinor`, zero `.idc` or `qwerty2` dependency) without root!
- **Kernel HID options (fallback `/dev/uhid` path):** `CONFIG_UHID=y`, `CONFIG_HID_GENERIC=y`, `# CONFIG_HID_MULTITOUCH is not set` (Linux 4.19.191 also compiles `HID_QUIRK_INCREMENT_USAGE_ON_DUPLICATE` for Saitek X52 `0x06a3:0x075c`, used by `--mode toolwidth`).
- **Hardware panel (`mtk-tpd`, `/dev/input/event2`):**
  - Display geometry: `1080x2460` (`ABS_MT_POSITION_X: 0..1079`, `ABS_MT_POSITION_Y: 0..2459`).
  - Pressure: `ABS_MT_PRESSURE: 0..1000` (`touch.pressure.calibration: physical`, `PressureScale: 0.001`).
  - Size: `ABS_MT_TOUCH_MAJOR/MINOR: 0..100` (`touch.size.calibration: GEOMETRIC`, `SizeScale: 0.010`).
  - Device flags: `INPUT_PROP_DIRECT`, `IsExternal: false`, `Viewport INTERNAL` (`displayId=0`).

## 2. Linux 4.19 `hid-input.c` Descriptor Mapping

Verified against `android-4.19-stable` `drivers/hid/hid-core.c` and `drivers/hid/hid-input.c`:

1. **No `HID_DG_CONTACTID` (`0x0D/0x51`):** `hid-core.c:791` sets `hid->group = HID_GROUP_MULTITOUCH` whenever `HID_DG_CONTACTID` appears in an input report. Because `CONFIG_HID_MULTITOUCH` is disabled on X6815D, the descriptor stays strictly single-touch so `hid-generic` binds cleanly.
2. **`Collection (Physical)` (`0xA1 0x00`) with `Usage (Finger 0x22)` is required for `InRange` (`0x32`):**
   - `hid-core.c:311` sets `field->physical = hid_lookup_collection(parser, HID_COLLECTION_PHYSICAL)`.
   - `hid-input.c:791-796` maps `HID_DG_INRANGE (0x32)` by switching on `field->physical & 0xff`:
     - `0x21` -> `BTN_TOOL_MOUSE`
     - `0x22` -> `BTN_TOOL_FINGER`
     - `default` -> `BTN_TOOL_PEN`
   - Placing `InRange` inside `Collection (Logical)` leaves `field->physical == 0`, which maps to `BTN_TOOL_PEN` and forces `TOOL_TYPE_STYLUS` in Android. Wrapping the report fields in `Usage (Finger 0x22)` + `Collection (Physical)` guarantees `BTN_TOOL_FINGER` -> `TOOL_TYPE_FINGER`.
3. **`TipSwitch` (`0x42`) before `TipPressure` (`0x30`):**
   - `hid-input.c:782-789` sets `HID_QUIRK_NOTOUCH` if `TipPressure` is parsed before `BTN_TOUCH` is registered. Emitting `TipSwitch (0x42)` first registers `BTN_TOUCH` cleanly and maps `TipPressure (0x30)` to `ABS_PRESSURE` (`0..1000`).
4. **`HID_DG_WIDTH` (`0x48`) vs `ABS_TOOL_WIDTH`:**
   - Vanilla Android 4.19 `hid-input.c` does not have a `case 0x48:` under `HID_UP_DIGITIZER` and never maps any HID usage to `ABS_TOOL_WIDTH` (`0x1c`). Unhandled digitizer usages fall through to `unknown:` -> `map_abs(ABS_MISC)` (`0x28`).
   - `uhid_touch` keeps `default` free of spurious `ABS_MISC` axes and provides `--mode width` to test on live hardware whether MediaTek's 4.19 kernel patched `0x48` to `ABS_TOOL_WIDTH`.
5. **Sub-pixel coordinate resolution:**
   - `X` (`0x01/0x30`) and `Y` (`0x01/0x31`) use 16-bit unsigned report fields with 4-byte HID `Logical Maximum` items (`0x27`) so maxima `>= 32768` never sign-extend negative.
   - Default `1080x2460` at `--scale 10` declares `X: 0..10799` and `Y: 0..24599`. Android computes `getRawWidth() = max - min + 1 = 10800` -> `mXScale = 1080 / 10800 = 0.1` (`mXPrecision = 10.0`), delivering continuous `0.1 px` float coordinates.

### Device Modes (`--mode`)

| Mode | Kernel Device | Bus / Props / Layout | Linux `evdev` & Android Mapper |
| --- | --- | --- | --- |
| **`uinput` (default)** | **`/dev/uinput`** | `bus=0x0000`, `name="mtk-tpd"`, `scale=1`, `pressure_max=1000`, `size_max=100`, `TrackingId=0..10`, `INPUT_PROP_DIRECT`, `KEY_WAKEUP` bit, Protocol B MT (`SLOT`, `TRACKING_ID`, `X`, `Y`, `PRESSURE`, `TOUCH_MAJOR`, `TOUCH_MINOR`) | **`MultiTouchInputMapper`**, `DeviceType: TOUCH_SCREEN`, `IsExternal: false`, `isVirtual: false`, `sources=0x00001103`, `keyboardType=1` (`NON_ALPHABETIC`), `Viewport INTERNAL`, `xPrecision=1.0`, `SizeScale=0.010`, `GeometricScale=1.000`, `8` exact hardware `MotionRange`s, anti-compression 240 Hz timing floor, zero `.idc` / `qwerty2` leak |
| `toolwidth` | `/dev/uhid` | `BUS_USB` (`0x06a3:0x075c` Saitek X52 `HID_QUIRK_INCREMENT_USAGE_ON_DUPLICATE`), 26B report (`17` dummy `0..0` `Simulation/Brake` + 18th 16-bit `0..1000` -> `ABS_TOOL_WIDTH`) | `SingleTouchInputMapper` (needs `qwerty2.idc`), `IsExternal: true`, `Viewport INTERNAL`, dynamic `pressure` + `size` + `touchMajor` (`GEOMETRIC` calibration) |
| `default` | `/dev/uhid` | `BUS_VIRTUAL`, 7B: `[Tip\|InRange\|pad6] X(u16) Y(u16) Pressure(u16)` | `SingleTouchInputMapper` (`qwerty2.idc`), `IsExternal: false`, dynamic `pressure`, `size=0` on 4.19 |
| `width` | `/dev/uhid` | 9B: `default` + `Width(u16, 0x0D/0x48)` | `default` + `ABS_MISC` (diagnostic mode) |
| `compat` | `/dev/uhid` | 5B: `[Tip\|pad7] X(u16) Y(u16)` | `BTN_TOUCH`, `ABS_X`, `ABS_Y` only (minimal fallback) |
| `pen_direct` | `/dev/uhid` | `App Usage 0x02` Pen + `Physical 0x22` Finger, 7B | Sets `INPUT_PROP_DIRECT` on 5.x/GKI `hid-input.c`, while `InRange` still maps to `BTN_TOOL_FINGER` |

> **Linux `evdev` duplicate-packet anti-suppression:** Both `/dev/uinput` and `/dev/uhid` track the last emitted raw tuple `(raw_x, raw_y, raw_p, raw_maj, raw_min)` and nudge `raw_p` by `±1` (`0.001`) if an active human `ACTION_MOVE` frame repeats identical raw coordinates and pressure. This prevents Linux `input_handle_abs_event()` from silently dropping stationary human dwell frames (`zero_move_frac` and terminal `up_same_xy` stay faithful without moving `(x, y)`). Also enforces `>= 1.5 ms` separation before explicit release so Android's `InputReader` never coalesces the last `MOVE` into `ACTION_UP`.

## 3. AOSP Android 13 `EventHub` and `SingleTouchInputMapper` Behavior

Verified against `android13-qpr1-release` `EventHub.cpp`, `SingleTouchInputMapper.cpp`, `TouchButtonAccumulator.cpp`, and `TouchInputMapper.cpp`:

- **Internal classification (`BUS_VIRTUAL = 0x06`):** `EventHub::Device::isExternalDeviceLocked()` (`EventHub.cpp:503-511`) returns `bus == BUS_USB || bus == BUS_BLUETOOTH`, so `BUS_VIRTUAL` produces `IsExternal: false`, binds to `VIEWPORT_INTERNAL`, stays absent from `UsbManager.getDeviceList()`, receives a positive `deviceId > 0`, reports `isVirtual() == false`, sets `flags == 0`, and passes `InputManager.verifyInputEvent()` with that positive `deviceId`.
- **Mapper selection (`EventHub.cpp:2065-2100`):** `BTN_TOUCH` (`0x14a`) and `BTN_TOOL_FINGER` (`0x145`) both sit inside `[BTN_DIGI, BTN_WHEEL)`, so `haveKeyboardKeys` and `haveGamepadButtons` are both `false`. `EventHub` assigns only `InputDeviceClass::TOUCH` and attaches `SingleTouchInputMapper`.
- **Non-zero pressure while touching (`SingleTouchInputMapper.cpp:43-46`):**
  ```cpp
  bool isHovering = mTouchButtonAccumulator.getToolType() != AMOTION_EVENT_TOOL_TYPE_MOUSE &&
          (mTouchButtonAccumulator.isHovering() ||
           (mRawPointerAxes.pressure.valid &&
            mSingleTouchMotionAccumulator.getAbsolutePressure() <= 0));
  ```
  When `ABS_PRESSURE` exists, any report with raw pressure `<= 0` degrades `ACTION_DOWN`/`ACTION_MOVE` to hovering. `uhid_touch` clamps active touch reports to `1..pressure_max` and emits `0` only on release.
- **Critical `INPUT_PROP_DIRECT` vs `.idc` behavior on Linux 4.19 (`TouchInputMapper.cpp:436-468`):**
  - `TouchInputMapper::configureParameters()` sets `DeviceType::TOUCH_SCREEN` (`DeviceMode::DIRECT`, `SOURCE_TOUCHSCREEN`) only if `INPUT_PROP_DIRECT` is set **or** a matching `.idc` file sets `touch.deviceType = touchScreen`. Otherwise it falls back to `DeviceType::POINTER` (indirect trackpad cursor, `SOURCE_MOUSE`).
  - Vanilla Linux 4.19 `hid-input.c` does **not** set `INPUT_PROP_DIRECT`. Even Android 5.10 `hid-input.c:804-805` sets `INPUT_PROP_DIRECT` only when `(field->application & 0xff) == 0x02` (`Pen`), not `0x04` (`Touch Screen`).
  - **Live test escalation order on X6815D:**
    1. Start with default `--mode default --name touch_hid` and inspect `dumpsys input` for `DeviceType: TOUCH_SCREEN` vs `POINTER`.
    2. If `POINTER`, test `--mode pen_direct` (checks if MediaTek/Google backported `0x02 -> INPUT_PROP_DIRECT` to 4.19.191 while keeping `BTN_TOOL_FINGER`).
    3. If still `POINTER`, check `/system/usr/idc` and `/vendor/usr/idc` for any touch `.idc` file and match its name/VID/PID via `--name`/`--vendor`/`--product`. Stock AOSP `frameworks/base/data/keyboards/keyboards.mk` installs `/system/usr/idc/qwerty2.idc` (`touch.deviceType = touchScreen`, `touch.orientationAware = 1`). Because `uhid_touch` exposes no keyboard keys, `KeyboardInputMapper` is never attached. Note that `qwerty`/`qwerty2` are emulator names, so prefer an OEM `.idc` if one exists on the phone.

## 4. `uhid_touch` Wire Protocol and Lifecycle

Binary: `tools/uhid_touch/uhid_touch_arm64` (Android 13 API 33 arm64 PIE ELF).

### Startup and Event Handling

- Opens `/dev/uhid` with `O_RDWR | O_CLOEXEC | O_NONBLOCK`, sends `UHID_CREATE2`, and polls up to `--wait-ms` (default `250 ms`) for `UHID_START` and `UHID_OPEN`.
- Startup diagnostics go strictly to `stderr`; `stdout` emits exactly one flushed response line per command.
- Uses `poll()` over both `STDIN_FILENO` and `uhid_fd` with a raw line buffer (avoiding `stdio`/`poll` deadlock) and drains kernel UHID events, replying `EIO` to any `UHID_GET_REPORT`/`UHID_SET_REPORT` so the kernel never stalls.
- Installs non-restarting handlers for `SIGTERM`, `SIGINT`, `SIGHUP`, and `SIGPIPE`. On signal, `QUIT`, or stdin EOF, releases any active contact, writes `UHID_DESTROY`, and closes `/dev/uhid`.

### Commands

| Command (stdin) | Response (stdout) | Behavior |
| --- | --- | --- |
| `PING` | `PONG <device_name>` | Confirms daemon liveness and active device name. |
| `DOWN <x> <y> <p> [s]` | `OK` | Emits active touch report immediately (`p` clamped to `>= 1` raw). |
| `MOVE <x> <y> <p> [s]` | `OK` | Emits updated active touch report immediately. |
| `UP` | `OK` | Emits release (`TipSwitch=0`, `InRange=0`, `pressure=0`) at last `(x, y)`. |
| `STROKE <n>` + `<n>` lines of `<dt_ms> <x> <y> <p> [s]` | `OK` | Buffers all `n` samples (`1..4096`), then executes in C using `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, ...)` accumulating `dt_ms`. If the final sample has `p <= 0`, emits release at that timestamp; otherwise emits active reports `0..n-1` followed by release at `(x_{n-1}, y_{n-1})`. |
| `QUIT` | `OK` | Releases active touch, sends `UHID_DESTROY`, exits `0`. |

## 5. `TouchInject` Fallback (`touch_tools.dex`)

Launch command:
```sh
CLASSPATH=/data/local/tmp/touch_tools.dex app_process / TouchInject [--display 0] [--size-px 100] [--name TouchInject]
```

- Implements the identical `PING`, `DOWN`, `MOVE`, `UP`, `STROKE <n>`, `QUIT` stdin/stdout protocol so Python drivers can switch backends without protocol changes.
- Resolves `InputManagerGlobal.getInstance()` (Android 14+) with fallback to `InputManager.getInstance()` (Android 13 and earlier) and invokes `injectInputEvent(ev, INJECT_INPUT_EVENT_MODE_ASYNC)`.
- Populates `PointerProperties(id=0, toolType=TOOL_TYPE_FINGER)` and `PointerCoords(x, y, pressure, size, touchMajor, touchMinor, toolMajor, toolMinor, orientation)` with `SOURCE_TOUCHSCREEN` and `SystemClock.uptimeMillis()` timestamps.
- Accepts optional trailing columns `touchMajor touchMinor orientation` on `DOWN`/`MOVE`/`STROKE` lines; when omitted, derives `touchMajor = size * sizePx` and `touchMinor = 0.85 * touchMajor`.
- Known Android 12+ limitation (AOSP commit `603a15d2`): `InputDispatcher::injectInputEvent()` overwrites `deviceId` to `-1` (`VIRTUAL_KEYBOARD_ID`), which `verifyInputEvent()` also attests. Use `uhid_touch_arm64` whenever `/dev/uhid` is available.

## 6. `MotionProbe` Telemetry APK (`MotionProbe.apk`)

Package: `com.robotapp.motionprobe` (`minSdk 26`, `targetSdk 33`, debug-signed).

- Launch (optionally truncating prior log, or in interactive 5-minute Human Feed Mode for recording real human touches):
  ```sh
  # Blank automated verification canvas
  adb shell am start -n com.robotapp.motionprobe/.MotionProbeActivity --ez clear true
  # Interactive 5-minute Human Feed Mode (vertical cards, Like/Save/Comment, countdown, accel/gyro)
  adb shell am start -n com.robotapp.motionprobe/.MotionProbeActivity --ez feed_mode true --ez clear true --ei duration_sec 300
  ```
  Or run `python tools/record_human_session.py --duration 300` from Windows to acquire `PhoneLock`, launch Feed Mode, wait until DONE/00:00, pull `data/detect/human_infinix_5min.jsonl`, and print hardware/stroke stats.
- Edge gesture exclusion (`setSystemGestureExclusionRects` on API >= 29) prevents Android back-edge gestures from intercepting near-edge test swipes.
- Record types additionally include `"type": "sensor"` (touch-gated 50 Hz accel/gyro in Feed Mode) and `"type": "session_end"` (when DONE or countdown finishes); touches on the top HUD bar are tagged `"hudTouch": true` and ignored by `from_live_motion_probe()`.
- Output sinks (identical JSONL records, flushed immediately):
  1. `/sdcard/Android/data/com.robotapp.motionprobe/files/events.jsonl` (app-external directory, no storage permissions required).
  2. Logcat tag `MotionProbe` (`adb logcat -d -s MotionProbe:I`).
- Record types:
  - `"type": "snapshot"` (emitted on launch and clear): display metrics, full list of connected `InputDevice` entries (with `motionRanges`), and `AccessibilityManager` state.
  - `"type": "motion"` (emitted in `dispatchTouchEvent` with `"channel": "touch"` and `dispatchGenericMotionEvent` with `"channel": "generic"`): sequence number, action, `deviceId`, `source`, `flags`, `toolType`, `x`, `y`, `rawX`, `rawY`, `pressure`, `size`, `touchMajor`, `touchMinor`, `toolMajor`, `toolMinor`, `orientation`, `xPrecision`, `yPrecision`, `downTime`, `eventTime`, `historySize`, and full `"history"` array of batched historical samples.
  - On `ACTION_DOWN`, `ACTION_UP`, and `ACTION_CANCEL`, additionally embeds:
    - `"inputDevice"`: `id`, `name`, `descriptor`, `isVirtual`, `isExternal`, `sources`, `keyboardType`, `vendorId`, `productId`, `motionRanges`.
    - `"verification"`: `InputManager.verifyInputEvent(ev)` result (`verified`, `verifiedDeviceId`, `verifiedSource`, `verifiedFlags`, `verifiedActionMasked`, `verifiedRawX`, `verifiedRawY`, `verifiedDownTimeNanos`, `verifiedEventTimeNanos`).
    - `"accessibility"`: `isEnabled`, `isTouchExplorationEnabled`, `enabledServicesCount`.

## 7. Reproducible Local Build

Run from Windows PowerShell:
```powershell
powershell -ExecutionPolicy Bypass -File tools/uhid_touch/build.ps1
```

Outputs in `tools/uhid_touch/`:
- `uhid_touch_arm64` — AArch64 PIE ELF (Android 13 API 33 bionic)
- `touch_tools.dex` — Dalvik DEX (min API 26) containing `TouchInject`
- `MotionProbe.apk` — zipaligned, v1+v2+v3 debug-signed APK (`com.robotapp.motionprobe`)

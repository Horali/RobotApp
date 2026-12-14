# User 11 sing-box VPN diagnosis

## Finding

Android stopped User 11 in each of the four retained SFA exits. Each record reports reason `11 (USER STOPPED)`, subreason `21 (FORCE STOP)`, and `stop user 11 due to finish user`.

None of those records matched the logged failure at 11:16 WIB. The historical in-run trigger remains unproved. The live foreground service kept the same PID at every checkpoint from 30 to 150 seconds. The process filter missed the phone's output, and the connectivity probe did not confirm the tunnel. These gaps leave both a historical probe false negative and another historical exit cause open.

The saved run logs show a mismatch in the signals that the guard uses. On December 14, User 11's `yt2.log` had `sfa_alive=false` and `up=false` at 11:16:46. It reported the tunnel locked and SFA alive at 11:20:03. The Instagram and TikTok warmup logs show recovery attempts followed by `vpn_dropped`. The S7 YouTube log shows the same mismatch at 10:35:28 while the connectivity dump still listed `VPN CONNECTED`. The logs do not contain the process exit records for those checks.

## Live device evidence

### Before the switch

The preflight ran at 00:15 WIB. ADB identified the Infinix X6815D as connected. The foreground user was 0. The battery was at 100% and 35.1-35.2 C.

| Probe | Result |
| --- | --- |
| User 11 secure settings | `always_on_vpn_app=io.nekohasekai.sfa`, `always_on_vpn_lockdown=1` |
| User 11 standby bucket | `5` (exempt). [AOSP standby constants](https://android.googlesource.com/platform/frameworks/base/%2B/master/core/java/android/app/usage/UsageStatsManager.java) |
| Doze allowlist | `user,io.nekohasekai.sfa,10238`. Android stores the app ID in this list. [AOSP DeviceIdleController](https://android.googlesource.com/platform/frameworks/base/%2B/5d2d778/services/core/java/com/android/server/DeviceIdleController.java) |
| User 11 SFA app ops | VPN and background operations reported allowed. |
| XOS | `com.transsion.phonemaster` installed. The queried settings had no matching keys. |
| User 11 SFA process and VPN | No matching process or service in the filtered preflight output. No confirmed User 11 VPN entry. |

### User 11 observation

- The installed package was sing-box `1.14.4` (version code `746`). The package UID was `1110238`. The allowlist app ID `10238` matches the app portion of this UID.
- App ops reported `ACTIVATE_VPN: allow`, `RUN_ANY_IN_BACKGROUND: allow`, `START_FOREGROUND: allow`, and `ESTABLISH_VPN_SERVICE: allow`.
- SFA's VPN service was absent at the initial sample. At 30, 60, 90, 120, and 150 seconds, its PID was `29917` and the service reported `isForeground=true`.
- The `ps -A -o UID,PID,RSS,NAME,ARGS` filter did not match the phone's output. The five-second samples and the drop-triggered logcat capture therefore produced no usable rows. This capture cannot validate the production parser.
- The connectivity output did not establish a User 11 VPN owner or connection. The service checkpoints establish that a foreground service existed. They do not establish end-to-end VPN connectivity, or the service state between samples.
- The service was enabled and `exported=false`, with permission `android.permission.BIND_VPN_SERVICE`. The command `cmd vpn_management help` returned `No shell command implementation.` The installed build offered no verified shell restart. No headless restart or recovery timing was verified.

### Exit records captured before cleanup

Source: `dumpsys activity exit-info io.nekohasekai.sfa`, filtered to User 11. The table uses the times printed on the phone. The capture did not establish the phone's UTC offset.

| December 14, device time | PID | Reason | Subreason | PSS | RSS |
| --- | ---: | --- | --- | ---: | ---: |
| 21:52:51.547 | 29391 | 11 (USER STOPPED) | 21 (FORCE STOP) | 56 MB | 119 MB |
| 21:39:52.798 | 26143 | 11 (USER STOPPED) | 21 (FORCE STOP) | 100 MB | 133 MB |
| 21:31:20.188 | 27333 | 11 (USER STOPPED) | 21 (FORCE STOP) | 48 MB | 111 MB |
| 21:24:18.773 | 26209 | 11 (USER STOPPED) | 21 (FORCE STOP) | 102 MB | 139 MB |

All four descriptions were `stop user 11 due to finish user`. The capture did not retain the exact status or importance fields. It did not contain the 11:16-11:20 WIB window. These exits establish the Android shutdown mechanism. They do not identify which caller initiated the shutdown or whether it occurred during a run.

The diagnostic did not link PhoneMaster, DuraSpeed, low memory, a service memory cap, or the stored profile to an exit. The live standby exemption is evidence against current Android standby throttling.

### Media session format

On this Android 13 phone, `dumpsys media_session` included a section labeled `Record for full_user=11`. The capture did not establish whether that section held a session or expose a playback state. A playback fixture still needs the session package and state for the same user.

## What the current guard checks

- `sfa_alive()` tries `ps -A -o UID,ARGS` and falls back to `USER,ARGS`. The parser checks the first field for a numeric Android UID or a `u11_` name. It checks the entire row for the SFA package text.
- `vpn_state()` prefers the connectivity owner UID. It can also use UID ranges, and its compatibility path accepts lines with no ownership data. It forces `up=false` if the configured SFA process probe reports false.
- `cmd_sitting` puts SFA and the session apps in the active bucket. The setup and warmup entry points skip that call. User 11's exempt bucket during preflight already meets the Android standby requirement. Doze and a vendor process killer use separate policy.
- `ensure_vpn` already tries to open SFA and reuse the stored profile. Its slower fallback can rebuild the profile. Warmup checks at most once per 60 seconds and can cut off the session after recovery fails. Its restore helper starts the original app without force-stopping it.

## Fix blueprint

### Prevent an unexpected user stop

The proved shutdown ends the entire User 11 session. A Doze or standby change cannot keep the service running after Android stops that user.

1. Keep the shared `PhoneLock` from the User 11 switch until the warmup or sitting run and its recovery have finished. Run user teardown only in the lock owner's final cleanup. Audit all `stop-user` and user-switch paths for the same ownership rule.
2. If the VPN fails, verify the current user and User 11's started state under the lock. Report a user interruption if the session already lost User 11. Do not treat that case as an SFA restart.
3. Before any teardown or rebuild, record the failure in host UTC with the device epoch, service PID, package UID, and latest exit record. Capture matching Android activity and kill events. Use the timestamp and PID to distinguish a real in-run exit from final cleanup.
4. If a later failure captures a different exit reason, address the corresponding trigger. The observed standby and app ops do not justify changing vendor power settings or the profile.

### `robotapp/vpn.py`

1. Read the package UID for the selected user. Match the exact package or colon-suffixed process with that UID. Match the first token of the `ARGS` column. Use a user-scoped service record when the command field is truncated. Use the VPN service process when the service record identifies it. Keep the app UI process distinct from the process that owns the VPN.
2. Scope connectivity to the selected user's VPN. Use owner UID or an unambiguous user-scoped VPN service or network record. Do not count a different user's VPN or an ownerless entry as confirmed up.
3. Treat failed, empty, unsupported, or ambiguous probes as unknown. A valid process table that lacks the expected process can report it absent. Confirm a single absent process observation against the user-scoped service state before treating the tunnel as down.
4. Keep always-on and lockdown in the readiness check. Accept the stored settings as intent and check effective framework state when the device exposes it. Reuse the existing app start path for the stored profile. Keep `reset_sfa` in explicit repair or provisioning. An in-run call must preserve app data and the stored profile.

### `robotapp/cli.py`

1. Check User 11 protections at setup and before warmup or sitting. Use a common startup check along each entry point. Keep the existing Doze allowlist. Use `keep_active(phone, user, (SFA_PACKAGE,))` only when a valid bucket read returns a value above `10`. Leave bucket `5` alone. Keep sitting's existing protection for its other packages.
2. Give `ensure_vpn` an in-run path with a monotonic deadline shared with foreground restore. Allow approximately two seconds for automatic restart. Give each ADB call a timeout bounded by the remaining time.
3. If the tunnel stays down, use the fastest verified stored-profile start. Reuse the installed SFA launcher with `am start -W --user 11 -n <component>` and `_tap_start_if_present` when the device needs the UI. Tap only when the page clearly shows the start control. Leave lockdown enabled throughout.
4. Poll the same readiness check until it confirms a healthy tunnel or reaches the deadline. Report elapsed time, observed service state, and whether SFA took the foreground. Stop at ten seconds, including foreground restore. Return the last confirmed state and the failed phase. Reserve rebuild and import for explicit repair. On failure, log the last service PID, VPN owner, and exit record before any explicit repair can replace the evidence.

### `robotapp/warmup/base.py`

1. Pause app actions at the first failed or indeterminate VPN check. Use the fast recovery path before deciding to end the session. Keep the normal environment check interval. Check the VPN at action boundaries, with a lightweight probe at least every five seconds during active automation. Use full probes during recovery.
2. If recovery moved the foreground, close the notification shade with `cmd statusbar collapse` and restore the original app for the same user. Use the existing `_resume_app_after_vpn` path. Preserve the target app task and current session state. Verify the resumed package and user. Dismiss only overlays that this recovery opened. [Android 13 status bar command](https://raw.githubusercontent.com/aosp-mirror/platform_frameworks_base/android-13.0.0_r1/services/core/java/com/android/server/statusbar/StatusBarShellCommand.java)
3. Resume app actions only after VPN readiness and foreground checks both pass. Keep a bounded retry within the deadline. Raise `SessionCutoff("vpn_dropped", ...)` only when the VPN remains down or unverified at the deadline. Report a distinct failure if the tunnel recovered and the app could not regain focus.

## Verification plan

- Unit tests. Replay sanitized phone output through `_parse_sfa_alive` and `vpn_state` for User 11 and an unrelated user. Cover numeric and named rows, the colon-suffixed service, a missing UI process, and truncated or unavailable process output. Verify that a stale VPN entry cannot mask a confirmed service failure.
- Recovery tests. Use a fake clock and recorded shell output for an always-on restart, the stored-profile start, a shade or foreground change, an unknown probe that resolves, and a deadline. Assert that lockdown and profile data stay intact. Assert that no recovery command clears data, force-stops a healthy service, or imports a profile.
- Live stability. Acquire `PhoneLock` and use User 11 on the Infinix. Record the VPN service PID, VPN owner, lockdown, and temperature once every five seconds for five minutes after SFA leaves the foreground. Require zero unexplained service exits or tunnel drops. Compare exit records before and after the test. Repeat under an approved representative workload before calling the in-run failure fixed.
- Live recovery. Use a separate authorized test of a controlled disconnect with the stored profile intact. Measure from the first failed check to verified VPN readiness and restored foreground. Target five seconds and require no more than ten. Verify that the stored profile and lockdown stayed in place. Restore User 0, stop User 11, and release the lock in cleanup.

Android documents the system's always-on start and the different exit reasons. A generic signal exit needs matching evidence before it identifies a killer. [Android VPN guide](https://developer.android.com/develop/connectivity/vpn), [ApplicationExitInfo](https://developer.android.com/reference/android/app/ApplicationExitInfo).

## Cleanup

The final check confirmed User 0 in the foreground and User 11 stopped. Battery temperature was 36.5 C. The parent lock process exited with `VPN_DIAG_LOCK_RELEASED`.

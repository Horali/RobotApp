# NSF2 Robustness Findings: Run-Killing Infrastructure Failures

Date: 2026-12-16
Branch: `explore/nsf2-robustness` (worktree `C:\Users\child\PROJECTS\RobotApp-robust`)
Scope: Root causes from all 2026-12-15/16 live probe runs across `RobotApp-nsf2`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`, `RobotApp` (`60` runs total), plus ClipMaker open problem `#10`.

## Summary of Failure Types

| # | Failure type | Live evidence | Primary root cause | Target files |
|---|---|---|---|---|
| 1 | `RemoteDisconnected` / `u2` & ADB drops + mDNS rotation | `pm_tt_stream_1912` (USB, event 58, 635 s) | Upstream `uiautomator2` does not catch `http.client.RemoteDisconnected`; `U2Screen._sync_serial` skips same-serial rebind and poisons `self.serial` on attach failure; `_ensure_attached` runs outside retry loop; `reconnect.py` `forbidden_ips` bans our own offline IP; `nichebench.py` misses `u2`/`adbutils` exceptions | `robotapp/ui.py`, `robotapp/adb.py`, `robotapp/reconnect.py`, `robotapp/warmup/probe_device.py`, `robotapp/warmup/nichebench.py` |
| 2 | VPN drops, false drops, focus-loss aborts, & `start_app` races (incl. ClipMaker #10) | `nsf2_tt_seed3`, `pm_ig_seed_1819`, `pm_tt_seed_1849`, `nd_ig_2`, `yt_fx_2`, `yt_fx_6`, `nd_ig_1`, `nd_yt_1`, `sfa start failed` | 1.5 s `vpn_state` deadline falls back to expired 0 s probes; `0.5 s` `am get-current-user` (`cli.py:1826`) and `0.6 s` `recovery_foreground` (`base.py:831`, `vpn.py:666`) time out on Windows ADB; `_tap_start_if_present` fast path skips dialogs and non-deadline refocus has `tuple.lower()` bug (`cli.py:893`); `adb.py:start_app` swallows `AdbError` into fake "not installed" | `robotapp/vpn.py`, `robotapp/cli.py`, `robotapp/adb.py`, `robotapp/recovery.py`, `robotapp/warmup/nichebench.py` |
| 3 | Cleanup errors, stranded User 11, & lock theft/release | `pm_tt_seed_1849` (4 `cleanup_error` events), `pm_tt_seed_1722` (`WinError 5`), `nd_ig_3` (bogus `search_guard`), `docs/vpn-user11-root-cause.md` | `recover_probe_cleanup` exits after 8 short polls (~10.5 s of 25 s) and poisons `ok` on dead `u2.detach()`; `cleanup_probe` stops User 11 even when User 0 failed; `AdbPhone.current_user()` returns `0` on junk output; `PhoneLock._pid_alive` treats `ERROR_ACCESS_DENIED` as dead (lock theft); `cli.main` leaks lock or strands `status.json` on `OSError`; `sitting.py`/`g2g.py` run teardown outside `guard.cleanup()` | `robotapp/warmup/probe_recovery.py`, `robotapp/warmup/nichebench.py`, `robotapp/window.py`, `robotapp/adb.py`, `robotapp/cli.py`, `robotapp/sitting.py`, `robotapp/g2g.py` |
| 4 | `account_guard` false failures | `pm_tt_stream_1753` (TT), `fx_a2_tt_2` (TT), `nsf2_yt_pre4` (YT) | TikTok `PROFILE` matches `"Following"` on For You, then reads floating pendant `id/r6y` `desc="@2131829834"` as the handle; User 11 TikTok uses singular `"Follower"` and `"Edit"`; `probe_device.py` has no dedicated TikTok identity reader; YT `_read_youtube_identity_only` checks stale `current` inside OCR lambda (`probe_device.py:1069`); IG identity reader has no retry/dialog-clear/OCR fallback | `robotapp/warmup/probe_device.py`, `robotapp/post/tiktok.py` (minimal/safe) |
| 5 | System ANR dialog stalling 90 s & startup `device_guard` blink | `fx_a4_ig` (`Process system isn't responding` for 90 s), `fx_b5_tt_10_2` (single-shot `adb devices -l`) | `popups.py:_DIRECT_ADB_TAP_RULE_IDS` excludes Android ANR/crash dialogs so virtual `u2`/UHID taps on `Wait` are rejected on Android 13; `discover_pinned_transport_serial` fails on a single-shot mDNS blink | `robotapp/popups.py`, `robotapp/warmup/probe_device.py` |

---

## Detailed Forensic Root Causes

### 1. `RemoteDisconnected`, `u2` Binding Drops, and ADB / mDNS Reconnect

#### Live evidence
- `20261215-191215-111607-tiktok-pm_tt_stream_1912`: `transport_kind="usb"`, ran `635 s` (`8` verified watches, `96.5%` niche share), stopped at `EV[58]` with `reason="RemoteDisconnected"`, `detail="Remote end closed connection without response"`.

#### Root causes in code
1. **Upstream `uiautomator2/core.py` (`L97-166, 328-336`)**:
   - `uiautomator2` v3 uses `http.client.HTTPConnection` over `adbutils` sockets.
   - `_http_request()` only catches `requests.Timeout` and `requests.RequestException`. It does not catch `http.client.RemoteDisconnected`, `http.client.HTTPException`, `ConnectionResetError`, `BrokenPipeError`, `TimeoutError`, or `socket.timeout`.
   - `BasicUiautomatorServer.jsonrpc_call()` only restarts `u2.jar` on `(HTTPError, UiAutomationNotConnectedError)`. Any mid-request socket reset bypasses `u2` recovery and raises straight into `U2Screen`.
2. **`robotapp/ui.py` (`U2Screen`, `L298-950`)**:
   - `_sync_serial()` (`L301`): skips rebinding when `live == self.serial`. A same-serial `RemoteDisconnected` or mDNS alias port rotation leaves `self.device` broken.
   - `_sync_serial()` (`L303, 316-324`): mutates `self.serial = live` before `_attach()` succeeds. A single transient rebind failure permanently poisons `self.serial == live`, so later calls never rebind.
   - `_ensure_attached()` (`L376-384`): runs at `L423` outside `_read_elements_once()`'s `try/except` loop (`L427-444`), with no relink or retry. Because watch loops call `detach()`, any drop while detached crashes on the next `elements()` call.
   - `_read_elements_once()` (`L427-449`): calls `phone._relink()` once instead of `_relink_rounds()`, and never forces a fresh `u2` attach on the same serial.
   - `size()` (`L942-948`), `tap_xy()` (`L515-529`), `long_press()` (`L558-560`), `press_back()` (`L846-849`), `swipe_curve()` (`L880-890`), `screenshot()` (`L936-940`), `type_text` / `set_text` / `clear_field` (`L693-844`): zero relink, zero `u2` rebind, and zero retry on transient `u2`/`adbutils`/`http.client` errors.
3. **`robotapp/reconnect.py` (`switch_transport`, `L672-786`)**:
   - **Critical self-ban bug (`L721-726`)**: `forbidden_ips` adds the IP of every Wi-Fi row in `adb devices -l` where `_matches_this_phone()` returns `False`. Because `_matches_this_phone()` returns `False` for `state == "offline"`, our own phone's dead `ip:old_port` offline row adds our own IP to `forbidden_ips`. Step 4 then skips all mDNS candidates on our own IP (the rotated TLS port and `:5555`), and Step 4b skips our IP on LAN scan.
   - **Step 2 (`L695-702`)**: after `reconnect_offline()`, checks only `other_candidates`, ignoring `failed_serial` when an mDNS alias (`adb-..._adb-tls-connect._tcp`) comes back online.
   - **Step 3 (`L710-711`)**: skips known Wi-Fi alternatives currently listed as `offline` in `long_devs` because `_allowed()` returns `False` on `offline`.
   - **Step 5 (`L762-767`)**: runs `adb disconnect` + `adb connect` on `_adb-tls-connect._tcp` mDNS aliases (which fails; mDNS aliases must re-resolve via `mdns_candidates()` / `reconnect_offline()`).
   - Missing `ensure_server()` when `adb devices` is empty.
4. **`robotapp/adb.py`**:
   - `_link_lost()` (`L135-146`) misses unquoted `"device not found"`, `"broken pipe"`, `"connection reset"`, `"daemon not running"`, `"cannot connect to daemon"`, `"remote end closed"`.
   - `_run_bytes()` (`L871-883`, used by `screencap_bytes`) has zero relink/retry.
   - `_shell_via_socket()` (`L562`) calls `_relink()` once instead of `_relink_rounds()`.
   - `_relink_rounds()` (`L670-682`) has no backoff between rounds, burning all 3 rounds in <3 s during a 5-10 s mDNS rotation.
   - `_relink()` (`L697-704`) returns `False` immediately for a bare USB serial (`has_fallback=False`) even when USB momentarily flickered.
5. **`robotapp/warmup/nichebench.py:2354` & `robotapp/sitting.py:435-545`**:
   - `nichebench.py:2354` catches only `(RuntimeError, OSError, ValueError, subprocess.SubprocessError, NeedsHuman)`. `uiautomator2.exceptions.*` and `adbutils.errors.*` inherit directly from `Exception`, so they bypass `except`, skip writing `events.json`/`report.json`, and crash `main()`.
   - `sitting.py:_run_posts` does not propagate a rebound `screen` from one post to the next post in the same sitting, and `L487-504` catches only `AdbLinkLostError`, not transient `AdbError`.

---

### 2. VPN Drops, False Drops, Focus-Loss Aborts, `start_app` Races, and ClipMaker #10

#### Live evidence
- `pm_ig_seed_1819` (`EV[16-17]`), `pm_tt_seed_1849` (`EV[29-30]`), `yt_fx_6` (`EV[17-18]`): `vpn_dropped` immediately followed `0.38-0.53 s` later by `vpn ok`.
- `nsf2_tt_seed3` (`EV[28-31]`): `vpn_dropped` -> `vpn ok` (`0.62 s`) -> `probe_stopped reason="vpn_resume_failed" detail="space 11 VPN recovered but com.zhiliaoapp.musically lost focus"`, while `screen-0136..0140.json` prove TikTok never lost focus.
- `nd_ig_2` (`EV[2-5]`): `EV[3] vpn recovering` printed `up=true, sfa_alive=true, always_on_app="io.nekohasekai.sfa", lockdown=true, VPN CONNECTED`, yet `EV[4]` failed at `10.02 s` with `snapshot.current_user=null`, `service.present=null`, `connectivity=""`.
- `yt_fx_2` (`EV[0-2]`): `vpn ok` -> immediate `vpn_dropped` ("User 11 VPN unavailable after startup wait").
- `nd_ig_1`, `nd_yt_1`, and 8+ runs with `sfa start failed`: `RuntimeError: <pkg> is not installed in user 11` for packages that are installed in User 11.
- ClipMaker `docs/handoff.md` open problem `#10`: Speed and Timmy spaces drop VPN mid-sitting; rebuild needs Chameleon open and reliable SFA UI recovery.

#### Root causes in code
1. **1.5 s `vpn_state` deadline causes false drops (`vpn.py:568-572`, `warmup/base.py:801`)**:
   - `vpn_state(..., deadline=...)` runs 5 shell probes in `batch_shell` with `timeout = min(2.0, deadline - time.monotonic())`.
   - If `batch_shell` exceeds `1.5 s` on a busy phone, fallback runs 5 `_probe_shell()` calls with `remaining <= 0`, returning `""` for all 5 -> `up=False, sfa_alive=None, lockdown=False`.
   - No single re-probe happens inside `vpn_state()` when all shell probes come back empty/indeterminate.
2. **Sub-second ADB timeouts on Windows cause false recovery and focus failures (`cli.py:1826`, `vpn.py:666, 676-679`, `cli.py:821, 831, 841`)**:
   - `cli.py:1826`: `foreground_user_matches()` runs `phone.shell("am get-current-user", timeout=min(0.5, remaining))`. Spawning `adb.exe` over Windows mDNS frequently takes `0.55-1.2 s`, causing `TimeoutExpired` -> `False` even when `vpn_ready(state)` is `True` (exact cause of `nd_ig_2`).
   - `vpn.py:666` + `base.py:831`: `recovery_foreground()` runs full `dumpsys window | grep -m1 mCurrentFocus` with `timeout=0.6 s` — timing out on every poll and killing runs with `vpn_resume_failed` even when the target app is in focus (exact cause of `nsf2_tt_seed3`).
   - `vpn.py:676-679`: `vpn_failure_snapshot()` runs 4 separate `0.4-0.5 s` ADB commands instead of one `batch_shell`, so every field returns `null`/`""`.
3. **In-run VPN recovery & `_tap_start_if_present` bugs (`cli.py:789-904, 1591-1609, 1807-1943`, `recovery.py:431-450`)**:
   - `cli.py:893`: `fore = (phone.fore_app() or "").lower()` fails with `AttributeError` because `fore_app()` returns `tuple[str, int]`, making SFA refocus dead code in production.
   - `cli.py:797-843`: deadline fast-path in `_tap_start_if_present()` skips overlay dialogs, VPN `"Connection request"` OK dialogs, stale import dialogs, and the `"Dashboard"` tab, and checks `recovery_foreground` with a `0.6 s` timeout.
   - `cli.py:1850-1870`: `_recover_vpn_in_run` launches SFA and taps Start only once before polling on a stopped tunnel until deadline; never retries SFA launch/Start tap if SFA was slow to render, and has only a 10 s ceiling (starving `_resume_app_after_vpn` when `base.py` shares the 10 s clock).
   - `cli.py:1596` (`_ensure_vpn_up`): returns silently when `always_on_app != SFA_PACKAGE` even if VPN is down.
   - `recovery.py:445-446` (`stage_2d`): sets `repaired = True` even when `ensure_vpn()` returns `False`, and does not refocus the target app.
   - `nichebench.py:2256-2275`: startup `ensure_vpn` passes `screen=None` and does not retry a transient post-startup `vpn_state` glitch (`yt_fx_2`); `recover_vpn` increments `result.vpn_drops` before confirming VPN is actually down and uses `guarded_sleep` (burning extra `verify()` ADB round-trips on every recovery poll).
4. **`adb.py:start_app()` turns transient ADB errors into fake "not installed" (`adb.py:1071-1146`)**:
   - `_try_resolve`, `dumpsys package`, and `am start` all swallow `AdbError` as `""` and fall through to `raise RuntimeError(f"{package} is not installed in user {user}")`.
   - Does not check `pm list packages --user {user} {package}` or relink before declaring an installed package missing.
   - At `L1128-1129`, if `component` resolved in `user` and `am start` failed with `AdbError` (`out == ""`), it silently returns `""` instead of retrying.

---

### 3. Cleanup Failures, Stranded User 11, and Lock Reliability

#### Live evidence
- `20261215-184944-747031-tiktok-pm_tt_seed_1849` (`EV[37-40]`): all 4 cleanup actions (`restore screen timeout`, `return to User 0`, `stop User 11`, `restore Jakarta time`) failed with `transport_unavailable` / `user0_unverified`.
- `pm-live-log.md` (`17:22:23`): `[WinError 5] Access is denied` on `out.mkdir` exited with code `2` and no report.
- `20261215-220504-886114-instagram-nd_ig_3`: `LockHeld` before ledger snapshot caused a bogus `17`-search `search_guard` error.
- `docs/vpn-user11-root-cause.md`: all 4 retained SFA exits were `USER STOPPED / FORCE STOP (stop user 11 due to finish user)`.

#### Root causes in code
1. **`robotapp/window.py` (`PhoneLock`, `L377-548`)**:
   - `_pid_alive()` (`L387-389`): `OpenProcess` returning `0` with `GetLastError() == 5` (`ERROR_ACCESS_DENIED`, e.g., Low-integrity `.venv` checking a Medium-integrity holder) returns `False`, allowing active lock theft and concurrent `stop-user 11`.
   - `release()` (`L539-548`): catches only `FileNotFoundError`, not `PermissionError`/`OSError` (`WinError 5`/`32`). A transient lock/AV error aborts release and skips remaining candidate paths.
2. **`robotapp/adb.py:909-911` (`current_user`)**:
   - `return int(out) if out.isdigit() else 0` falsely reports User `0` on empty/garbled output, causing `cli.leave_space()` to skip `switch_user(0)`.
3. **`robotapp/cli.py`**:
   - `leave_space()` (`L343-371`): still runs `stop_user(uid)` even when `switch_user(0)` failed (`owner_front=False`).
   - `_cleanup_space()` (`L396-426`): skips all teardown if `link_dead_exceeded()` without attempting one bounded relink (for non-upload flows), runs `to_jakarta()` even when `leave_space()` returned `False`, and never calls `phone.close()`.
   - `main()` (`L2808-2841`): `write_status("running")` runs before `try:` (leaks lock on `OSError`); `lock.release()` and `write_status("idle")` in `finally:` are unprotected; `needs_lock` omits `vpn-check`, `setup-next`, `release`.
4. **`robotapp/warmup/probe_recovery.py` (`recover_probe_cleanup`, `L40-413`)**:
   - `DEFAULT_RECOVERY_ATTEMPTS = 8` with `poll_s = 1.5` cuts off after ~`10.5 s` even though `DEFAULT_RECOVERY_WAIT_S = 25.0`.
   - Calls `screen.detach()` before the recovery loop and records any dead-`u2` error as a fatal `cleanup_error` (`ok=False`) even when timeout, User 0, User 11, and Jakarta TZ all recover cleanly. Also omits `screen.close()` (UHID leak).
   - Marks `user11_stopped = True` immediately after one `stop_user(11)` call without verifying User 11 actually stopped before switching timezone to Jakarta.
   - Inner `except` (`L365`) only catches `(RuntimeError, OSError, SubprocessError)`.
5. **`robotapp/warmup/nichebench.py` (`cleanup_probe` `L1765-1794`, `run_live` `L2113-2475`)**:
   - `cleanup_probe()` calls `stop_user(11)` and `timezone.set_zone(JAKARTA)` even when `return_owner` failed, swallows `restore_screen_timeout` errors, omits `screen.close()`, and skips blackout checks.
   - `run_live()` has an interrupt gap between `lock.acquire()` and `locked = True`, fails to retry transient `WinError 5` on `out.mkdir`/report writes, skips report writing on non-`RuntimeError` exceptions (`u2`/`adbutils`), and runs `feed_only` `search_guard` even when `LockHeld` stopped before `_snapshot_ledger_state()`.
6. **`robotapp/sitting.py:316, 338` & `robotapp/g2g.py:90-120`**:
   - `restore_screen_timeout` and `_dnd_restore`/`force_stop` run outside `phone.guard.cleanup()`, so ending past 10:00 WIB raises `OutsideWindow` (silently swallowed), stranding 5-min screen timeout or Do Not Disturb.

---

### 4. `account_guard` Verification Failures

#### Live evidence
- `20261215-175303-428944-tiktok-pm_tt_stream_1753` (`screen-0001..0006.json`) and `20261215-223758-862646-tiktok-fx_a2_tt_2` (`screen-0001..0007.json`): stopped with `account_guard: could not verify the exact vtubers account`. Both stayed on the TikTok For You feed.
- `20261215-155038-637142-youtube-nsf2_yt_pre4` (`screen-0001..0012.json`): reached `You` tab and `View channel` (`VTubers Clips`, `screen-0011-ocr.json` had `@vtubersclips905`), stopped with `account_guard`.

#### Root causes in code
1. **TikTok (`post/tiktok.py:159, 749-820` + `probe_device.py:1171-1177`)**:
   - `PROFILE` includes `"Following"` without excluding `"For You"`, so `wait_for(screen, PROFILE, 20)` immediately matched For You's top tab `"Following"` before navigation completed.
   - On For You, TikTok's floating reward pendant (`com.zhiliaoapp.musically:id/r6y`) exposes `desc="@2131829834"` (an integer resource ID). `_handle_from_tree()` returned `"@2131829834"` as the handle, skipping OCR and failing `account_guard`.
   - User 11 `@vtubersclips70` has 1 follower, so its real Profile tree shows singular `"Follower"` and `"Edit"` (not `"Followers"` / `"Edit profile"`).
   - `probe_device.py` had no dedicated `_read_tiktok_identity_only()` helper with profile-tree verification, `@<digits>` rejection, Profile-tap retries, popup clearing, and RapidOCR (`force_ocr=True`) fallback.
2. **YouTube (`probe_device.py:1003-1096`)**:
   - `L1069` checks `any(e.says("Edit channel") for e in current)` (stale pre-OCR list) instead of checking `els` inside the OCR lambda.
   - Breaks out of the You-tab loop on first sight of `"View channel"` before `@handle` hydrates, does not verify Back returned to You tab, has no 1-restart retry on blank You tab, does not fold spaces/lookalikes in OCR handles (`@ vtubersclips90`), and does not check the read-only `Accounts` sheet (`:id/channel_handle`) as a last fallback.
3. **Instagram (`probe_device.py:958-1000`)**:
   - Single `_tap_nav("Profile")` attempt with no popup clear or retry if swallowed during feed load.
   - No settle re-read when `_HANDLE_PROFILE` matches before `action_bar_title` hydrates, no `strip_bidi()`, fallback requires leading `@` (IG renders handles without `@`), and no `force_ocr=True` fallback.

---

### 5. Additional Infra Faults Found in Live Logs

1. **Android System ANR dialog stalling 90 s (`fx_a4_ig`)**:
   - `screen-0001..0010.json` all showed `android:id/alertTitle = "Process system isn't responding"` (`aerr_wait = "Wait"`).
   - `popups.py:41-43` `_DIRECT_ADB_TAP_RULE_IDS` omits `android_anr`, `android_xos_anr`, `android_bg_anr`, and `android_app_crash`. Virtual `u2`/UHID taps on Android 13 system ANR dialogs are rejected, while `adb shell input tap` dismisses them immediately.
2. **Single-shot `discover_pinned_transport_serial` fails on transient mDNS blink (`fx_b5_tt_10_2`)**:
   - When the Infinix mDNS entry briefly disappeared while Queen Hora's Samsung was plugged in, single-shot `adb devices -l` immediately failed with `device_guard`. Adding a short bounded retry (still strictly fail-closed on foreign/Samsung devices and never running `adb connect`) survives brief mDNS re-announce blinks without weakening the anti-Samsung guard.

---

## Fix Plan (Respecting Thread Ownership Boundaries)

Owned infrastructure files only (no edits to watch, feed, niche, or app runner logic in `warmup/{tiktok,instagram,youtube,creators,niche_extract,feed_enrich,organic_feed,search_stream,seed_steer,playback_proof}.py`):

1. **ADB, mDNS, & `u2` reconnect (`robotapp/adb.py`, `robotapp/reconnect.py`, `robotapp/ui.py`, `robotapp/popups.py`)**:
   - Fix `reconnect.py` `forbidden_ips` self-ban on offline rows, Step 2 `failed_serial` re-check, Step 3 offline-alternative connect, Step 5 mDNS alias re-resolve, and `ensure_server()` on empty devices.
   - Harden `adb.py` (`_link_lost`, `_run_bytes` relink, `_shell_via_socket` `_relink_rounds`, round backoff, bare USB self-relink, `current_user` safe read, `start_app` `AdbError` handling + `pm list packages` fallback).
   - Harden `U2Screen` (`robotapp/ui.py`): atomic `_sync_serial` + `_rebind_u2(force=...)` with full ADB relink + mDNS re-resolve + fresh `u2` attach + `input_driver` resync; move `_ensure_attached` inside retry; wrap every `u2` RPC (`elements`, `size`, `tap_xy`, `long_press`, `press_back`, `swipe_curve`, `screenshot`, `type_text`/`set_text`/`clear_field`) in transient-error reconnect + retry without touching control-stop guards (`OutsideWindow`, `LockHeld`, `NeedsHuman`, `NonRecoverableStop`, `SessionCutoff`, `AdbLinkLostError`).
   - Add ANR/crash rule IDs to `_DIRECT_ADB_TAP_RULE_IDS` in `robotapp/popups.py`.
2. **VPN drop prevention & recovery (`robotapp/vpn.py`, `robotapp/cli.py`, `robotapp/recovery.py`)**:
   - Harden `vpn_state()` against tight deadline starvation (bounded retry on all-empty/indeterminate read + wall-clock sanity).
   - Fix sub-second Windows ADB timeouts: `cli.py:1826` (`foreground_user_matches`), `vpn.py:666` (`recovery_foreground` fast command + `fore_app` fallback + sane timeout floor), `vpn.py:673-685` (`vpn_failure_snapshot` via `batch_shell`).
   - Fix `_tap_start_if_present`: fix `fore_app()` tuple bug (`cli.py:893`), add dialog/overlay/VPN-permission/Dashboard handling to the deadline fast path, retry SFA start + tap inside `_recover_vpn_in_run`, and fix `_ensure_vpn_up` (`cli.py:1596`), `recovery.py:stage_2d`, and `setup_vpn`/`sfa_import` transient `u2` recovery.
   - Keep hard safety boundaries intact (never clear lockdown during warmup/in-run; never double-press Post; never force-stop `unsure_after_post` uploads).
3. **Cleanup, Lock, & Account Verify (`robotapp/window.py`, `robotapp/warmup/probe_recovery.py`, `robotapp/warmup/probe_device.py`, `robotapp/warmup/nichebench.py`, `robotapp/cli.py`, `robotapp/sitting.py`, `robotapp/g2g.py`)**:
   - Fix `PhoneLock._pid_alive` (`ERROR_ACCESS_DENIED` -> alive) and `PhoneLock.release` (retry transient `PermissionError`, check all candidate paths).
   - Fix `cli.py` `leave_space` (never stop active user when User 0 unverified), `_cleanup_space` (bounded relink for non-upload flows, gate `to_jakarta` on `leave_space`, close phone), `main` (`write_status` inside `try`, guarded `finally`, lock `vpn-check`/`setup-next`/`release`).
   - Fix `sitting.py` & `g2g.py` teardown inside `phone.guard.cleanup()`, and propagate rebound `screen` across posts in `sitting.py:_run_posts`.
   - Harden `probe_recovery.py`: full bounded recovery window, optional non-destructive `adb reconnect offline` for offline pinned mDNS, verify User 11 stopped before Jakarta TZ, never poison `ok` when dead `u2.detach()` fails if device state restored cleanly, close UHID driver, widen exception catch.
   - Harden `nichebench.py`: safe `cleanup_probe`, lock-acquire interrupt safety, `WinError 5` retries on dir/report writes, widen `run_live` `except` to catch `u2`/`adbutils`/XML errors, fix `LockHeld` bogus `search_guard`, retry transient post-startup `vpn_state` glitch, pass `screen` when available, confirm drop before counting `vpn_drops`.
   - Harden `account_guard` in `probe_device.py`: dedicated `_read_tiktok_identity_only()` (strict profile detection incl. singular `"Follower"`/`"Edit"`, reject `@<digits>` resource IDs like `@2131829834`, clickable Profile tap + retry + popup clear + RapidOCR fallback), fix `_read_youtube_identity_only` (fix stale `current` OCR bug, hydrate wait, Back verify, blank-tab restart, OCR lookalike/space handling, read-only Accounts sheet fallback), and harden `_read_instagram_identity_only` (Profile tap retry + dialog clear + settle re-read + `strip_bidi` + bare/OCR handle fallback).


---

## Implemented Fixes & Verification Matrix

Branch `explore/nsf2-robustness` (strictly infrastructure/doc/test scope — zero edits to watch, feed, niche, or app-runner logic owned by sibling branches):

| Failure Type | Commits | Key Code Changes | Targeted Unit Tests |
|---|---|---|---|
| **1. `RemoteDisconnected`, `u2` rebind, mDNS rotation, `start_app`, ANR** | `e2c7aaa`, `444fdee` | `robotapp/ui.py` (atomic `_rebind_u2` + `_run_u2_op` + pre-dispatch attach with `retries=0` on touch dispatch so `Post`/`Share`/`Upload` can never double-tap + `_is_fatal_guard_error` propagation + `_ocr_elements` guard & `screencap_bytes`); `robotapp/input_driver.py` (never retry/fallback a stroke after stdin flush); `robotapp/adb.py` (`_link_lost`, `_relink_rounds`, persistent socket post-dispatch guard, `TimeoutExpired` dead-link timer, `start_app` `AdbError`/cold-user/LAUNCHER fallback, `AdbLinkLostError` propagation in `fore_app`/`focused_window`/`package_version`); `robotapp/reconnect.py` (fixed `forbidden_ips` self-ban, explicit Samsung denylist before `adb connect`, normalized model comparison, mDNS alias recovery); `robotapp/popups.py` (direct ADB tap for OS ANR/crash dialogs with system-dialog resource-ID guard). | `tests/test_nsf2_robust_adb_u2.py` (17 tests) + `tests/test_reconnect.py` |
| **2. VPN false drops, sub-second timeouts, & ClipMaker #10 recovery** | `b8e93bc`, `fca5395` | `robotapp/vpn.py` (bounded `vpn_state` retry on tight deadlines, `recovery_foreground` `2.5 s` Windows floor + `topResumedActivity` + strict shade handling, batched `vpn_failure_snapshot`, `start_recovery_app` LAUNCHER fallback, `sfa_import` transient read & ANR/deep-link recovery, fatal guard propagation); `robotapp/cli.py` (Windows-safe `am get-current-user` timeout + deadline clamping, cleared sticky `user_not_in_foreground` lockout, `_tap_start_if_present` dialog/Dashboard/null-user fix, `_ensure_vpn_up` + `ensure_vpn` SFA wake/mid-retry, `setup_vpn` transport catch preserving `ValueError`/fatal guards); `robotapp/recovery.py` (`guard_transport`/`stage_2d` `_relink_rounds` + app refocus + fatal guard propagation). | `tests/test_nsf2_robust_vpn.py` (10 tests) |
| **3. Cleanup, User 0 verification, `PhoneLock`, & report writes** | `a1709da`, `31b0d89`, `fca5395`, `7029c2e` | `robotapp/window.py` (`_pid_alive` `ERROR_ACCESS_DENIED` + `GetExitCodeProcess` fail-safe, `PhoneLock.release` retry across all candidate paths); `robotapp/cli.py` (verified User 0 in `leave_space`, `_cleanup_space` Jakarta TZ gating & `phone.close()` across `provision`/`leak`/`login`/`account`/`post`, lock coverage + guarded `finally:` in `main`); `robotapp/sitting.py` & `robotapp/g2g.py` (cleanup guard context, rebound screen propagation, `_safe_force_stop` in `g2g`, fatal guard propagation); `robotapp/warmup/probe_recovery.py` (`20` attempts / `35 s` window, `_stop_user11_verified`, dead-`u2` `cleanup_warning`, immediate abort on hardware mismatch/forbidden device); `robotapp/warmup/nichebench.py` (safe `cleanup_probe`, `WinError 5` retries, `LockHeld` `search_guard` fix, `OutsideWindow` propagation, `phone.close()` in `finally:`). | `tests/test_nsf2_robust_cleanup_lock.py` (10 tests) + `tests/test_nsf2_cleanup_loss.py` |
| **4. `account_guard` stability (TT / IG / YT)** | `4d4e159`, `31b0d89`, `7029c2e` | `robotapp/post/tiktok.py` (`PROFILE` excludes `For You` & bare `Edit` substring, rejects `@<digits>` resource IDs like `@2131829834`, `_is_profile_tree` handles singular `Follower` + exact `Edit` with context, `_dismiss_keyboard` guards against `EDITOR`, clickable `_tap_nav` + retry); `robotapp/warmup/probe_device.py` (`relink_max_attempts=10`, dedicated `_read_tiktok_identity_only` with Profile retry & OCR, hardened `_read_instagram_identity_only` with settle + `strip_bidi` + OCR, fixed `_read_youtube_identity_only` stale-OCR bug + Back verify + active-only `Accounts` sheet fallback + skip Back on fatal guards). | `tests/test_nsf2_robust_account_guard.py` (7 tests) |

### Preserved Safety Contracts
- `AdbPhone._run_bytes` (`screencap_bytes`) stays single-shot without internal relinking (`test_nsf2_capture_safety.py`).
- Bare USB `AdbPhone._relink()` returns `False` when `has_fallback=False` (`test_adb_relink.py`).
- `open_pinned_probe_phone()` stays strict single-shot `adb devices -l` fail-closed (`test_nsf2_pinned_transport.py`).
- `U2Screen.tap_xy()` and `InputDriver.execute_stroke()` never re-dispatch a touch after bytes/RPC have been sent (protects `Post`/`Share`/`Upload` and `publish_latch`).
- In-run VPN recovery never calls `force_stop`, `pm clear`, or clears always-on lockdown (`test_vpn_user11_recovery.py`).
- `OutsideWindow`, `LockHeld`, `NeedsHuman`, `NonRecoverableStop`, `AdbLinkLostError`, `SessionCutoff`, and `KeyboardInterrupt` propagate without being swallowed by retry loops.

### Integration Review (`docs/nsf2-review.md`) Items Addressed
- `C1`, `C10`, `H3` (`444fdee`), `H4`, `H12`, `H14`, `H26` (`483c4d6`), `M19` (`probe_device.py` fail-closed `am get-current-user` on `AdbPhone`, `nichebench.py` cleanup exception report-preservation), and pre-existing Section 5 `#2`, `#3`, `#5` (`_tap_start_if_present`), `#7` (`_cleanup_space`).
- `yt_fx_12` USB-plug-in-during-`verified_mdns` cleanup failure (`709c4c0`): `select_pinned_transport_serial()` now supports `prefer_transport` when re-verifying an already-pinned `verified_mdns` transport in `_PinnedTransportAdbPhone._relink` and `probe_recovery._verify_exact_transport_and_hardware`, so plugging in the same Infinix phone's USB cable mid-run no longer triggers false `transport_unavailable` cleanup errors (still fail-closed on foreign/wrong-model/conflicting USB rows).
- Full-suite verification (`709c4c0`): scoped `_AdbCommandDispatchedError` to mutating shell commands (keeping zero-spawn persistent socket self-healing on idle EOF), preserved `FakePhone` no-VPN behavior in `_ensure_vpn_up`, kept mid-run `OutsideWindow` report-writing while propagating pre-switch `OutsideWindow`, and added missing `fake_guard()` in `test_step_runner_perf.py` and `test_youtube_you_tab.py`.

---

## Live Verification Evidence (Infinix X6815D, User 11 `vtubers`)

- **Run:** `20261216-100432-694879-tiktok-robust_tt_3` (`tools/nichebench.py --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 5 --minutes 4 --label robust_tt_3`, `1m 47s`, exit `0`, commit `3ee2cec`).
- **Transport:** `verified_mdns` (`adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`, Samsung untouched).
- **VPN recovery (live proof):** Startup detected dead SFA (`sfa dead, restarting` on User 11), restarted SFA, and confirmed `vpn ok` with `vpn_drops: 0` across the entire run.
- **`account_guard` (live proof):** Verified `@vtubersclips70` cleanly (`gate_guard_pass: 1/1`) and returned to TikTok's organic For You feed (no `@2131829834` or `"Following"` false match, unlike `pm_tt_stream_1753`, `fx_a2_tt_2`, and `nd2_tt_2`).
- **`u2` / popup / swipe resilience:** Auto-closed TikTok Play sheet (`play sheet closed: 1`), sampled `5` feed positions (`3` unique clips, `1/3` VTuber hit `houshou marine【hololive】`), recovered `1/1` stuck swipe (`swipes_retry_recovered: 1`), `0` `RemoteDisconnected` errors.
- **Cleanup & post-run hardware verification:** `0` `cleanup_error`s; independent read-only post-run check confirmed `PhoneLock` released (all 3 paths absent), `am get-current-user == 0` (`Owner` running, User 11 stopped), `persist.sys.timezone == Asia/Jakarta`, battery `78%`, temperature `41.4 C`.
- **Startup thermal guard proof:** Earlier pre-blackout attempts `robust_tt_1` (`05:02`, `43.8 C`) and `robust_tt_2` (`05:22`, `44.5 C`) stopped cleanly at `startup_limits` (`< 43 C`) with `0` cleanup errors and released `PhoneLock`.

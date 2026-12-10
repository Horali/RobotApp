# Morning run fixes (2026-12-10)

Status: waiting
Needs user: Decide what to do with the Private G2G YouTube Short (`a8778a67b7194e45aa821801f5c3a587`, clip `ZFmz5r6hGmc|201`, uploaded at 07:32 with the old layout): delete and re-upload the 09:12 re-render, or publish the Private copy as-is?
Updated: 2026-12-10 12:10
Agent: T3 Code, gemini-4-neon, thread 15e1bed4-9323-4d67-b99e-ece7760b72bb
Touches: ../ClipMaker

## Goal and why
Finish all 6 items from `docs/briefs/fix-dec10-transport-vpn.md`: resilient multi-transport ADB + passwordless Wi-Fi sync + 2-minute link-loss clean stop, Timmy Space 12 VPN speed check fix, read-only G2G YouTube check, live verification of the 09:18 fixes, fair per-sitting time budgets, and Remotion render auto-retries with real error logging.

## Current state
- **Section 1 (ADB transport + Wi-Fi sync + 2m stop):** Done and proven live (`b91ad98`, `b5819ce`). `robot connect` found `192.168.1.8:5555` (`Infinix_X6815D`, skipped S25+ `192.168.1.17`), wrote `data/transports.json`. `robot doctor` moved phone Wi-Fi from `Kos gk atas` to laptop's `Pribadi` (`192.168.1.52`) without passwords and switched ADB in `0.6s`. 28 transport/reconnect tests pass.
- **Section 2 (Timmy Space 12 VPN speed check):** Done and proven live (`9a8546f`). Root cause: lockscreen (`NotificationShade u0`) blocked Chrome on attempt 1, then an unrelated 09:04 `popups.json` crash during `setup_vpn()` left Space 12 wiped with `lockdown=false`. Fixed keyguard unlock, unreadable-probe retry before rebuild, fail-closed lockdown restoration, and `/proc/net/dev` fallback (44 tests pass). Rebuilt Space 12 live: `up=true`, `lockdown=true`, US exit `65.195.107.138` (`loc=US`), upload speed `93.1 KB/s` (>= 60 KB/s floor).
- **Section 3 (G2G YouTube row `a8778a67b7194e45aa821801f5c3a587`):** Read-only check done. Not public on `@faizchess/shorts`; no active upload notification. In User 0 YouTube (`Faiz Chess` -> `Your videos`), the Short finished uploading and sits as **Private, 0 views** (shot: `data/shots/g2g_yt_check_20261210.png`). Untouched; waiting for Queen Hora.
- **Section 4 (09:18 morning-run fixes):** Already live-verified earlier on 2026-12-10 (`5763fea`, `ee0ef2d`).
- **Section 5 (Per-sitting budgets & due-first ordering):** Done and tested (ClipMaker `942fddc`, RobotApp `34facfc`; 65 + 24 tests pass). Keeps the 12-20 min inter-brand gap.
- **Section 6 (Remotion render retries & error logs):** Done and tested (ClipMaker `290e936`). Strips ANSI codes before filtering stack traces, logs full errors to `data/logs/remotion_errors.log`, and retries up to 2 times with concurrency step-down (`6 -> 3 -> 2`).
- **Phone state:** User 0, zero running secondary spaces, `Asia/Jakarta`, `stay_on_while_plugged_in=0`, `phone.lock=free`, Wi-Fi `Pribadi` (`192.168.1.52`).

## Next steps
1. Wait for Queen Hora's choice on the Private G2G YouTube Short (`a8778a67b7194e45aa821801f5c3a587`):
   - If delete + re-upload: delete the Private Short in User 0 YouTube, clear the UNSURE note on the ClipMaker DB row, and leave the 09:12 re-render queued for the next `06:00-10:00 WIB` window.
   - If publish as-is: change its visibility to Public, read its URL, and mark the row `posted` in ClipMaker's DB.
2. Once settled, delete this handoff file and remove its `Active tasks` line from `HANDOFF.md`.

## Open problems
- None in code; only awaiting Queen Hora's decision on the Private G2G YouTube Short.

## Decisions and lessons (keep)
- Infinix Android 13 `cmd wifi` lacks passwordless `connect-network`; `robotapp/wifi_sync.py` switches saved SSIDs through `android.settings.WIFI_SETTINGS` UI so zero passwords enter code.
- Persist working transports + `device_model` in `data/transports.json` and use identity-verified LAN `:5555` discovery (`devices -l`, skipping other mDNS phones like S25+) so DHCP shifts survive mDNS sleep.
- `setup_vpn()` must always re-apply `always_on()` lockdown in `finally` if a rebuild aborts (fail-closed).
- `ensure_vpn_speed()` unlocks and retries an unreadable (`None`) probe once before running a destructive `pm clear` SFA rebuild.

## Where to look
- Brief: `docs/briefs/fix-dec10-transport-vpn.md`
- Transport & Wi-Fi sync: `robotapp/reconnect.py`, `robotapp/wifi_sync.py`, `robotapp/adb.py`, `tests/test_transport_resilience.py`
- VPN speed & lockscreen: `robotapp/vpn.py`, `robotapp/spaces.py`, `robotapp/cli.py`, `tests/test_vpn_speed.py`
- Budgets & Remotion: `../ClipMaker/tools/phone_robot.py`, `../ClipMaker/tools/make_clip.py`, `robotapp/sitting.py`
- G2G YouTube screenshot: `data/shots/g2g_yt_check_20261210.png`

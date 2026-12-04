Status: active
Needs user: no
Updated: 2026-12-05 03:49
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run all three active brands (`8` total posts) cleanly during the `06:00-10:00 WIB` morning window across shaky proxies and recover without duplicate posts.

## Current state
- RobotApp `654397d` & `6acddd3` pushed (`Horali`); ClipMaker `7de99f2`, `6cc3f02` (`allow_closed_campaign`), `1124f57` (`skip_daily_limit_until`) pushed (`Horali`).
- Live morning queue (`8` posts across all `3` brands):
  1. Speed (`a271b3cb`, Space 10, Virginia `7d8a1a48`): `#302` YT `b27cbfc6` (`18.98 MiB` `41.65s`) + `#303` (`Kyv61l2vF6M_303`, `19.71 MiB` `50.6s`) on TT `ce811361` & IG `20b3d3fd`; `#302` IG/TT marked `posted`.
  2. Timmy (`42637bcb`, Space 12, NY `dbe4201d`, `allow_closed_campaign: true`): `2943400511|1` (`16.7 MiB`) on YT `3e9f70c7`, TT `0cbb0a75`, IG `26ac722f` (`ce28ed05` views=`53`).
  3. G2G (`f3a1aa5a`, User 0, `trill`): `2948508483|18` (`7.1 MiB`, `29.4s`) on YT `82b8b5f5` & TT `6e4c1f21` (`0895eb2a` views=`106`).
- `phone_robot.json` sets `"skip_24h_check_until"` and `"skip_daily_limit_until"` to `"2026-12-05T10:05:00+07:00"`.
- Both Space `10` & Space `12` `urltest` VPNs rebuilt live (`up=true`, `lockdown=true`, `io.nekohasekai.sfa` Doze-whitelisted); `ClipMaker app` restarted (`200 OK`).

## Next steps
1. Verify all `8` morning posts across `Speed` (`3`), `Timmy` (`3`), and `G2G` (`2`) settle to `posted` after `06:00-10:00 WIB` (`warmup.db` + Content Rewards `submit_status`).
2. Review whether to keep or remove `allow_closed_campaign` on Timmy (`42637bcb`) after the morning run.

## Open problems
- Timmy's `$2,500 SkiiMaskTimmy Streamer Campaign` is `paused` on Whop/CR (`submit_status` may log a rejection after upload, per user instruction to upload and log regardless).

## Decisions and lessons (keep)
- Pick distinct lengths for multiple clips in one brand sitting (`#302` `41.65s`, `#303` `50.6s`) so RobotApp's `+-2s` gallery duration matcher selects each clip uniquely.
- Use `skip_daily_limit_until` as an auto-expiring override on `phone_posts.pace(..., robot=True)` instead of permanent threshold changes.
- Raised `MAX_TEMP_C` from `42.0 °C` to `45.0 °C` (`adb.py`/`doctor.py`/`recovery.py`), and set Windows AC standby timeout to `0` (`powercfg /change standby-timeout-ac 0`) to prevent Modern Standby before `06:00 WIB`.

## Where to look
- Spec `docs/self-healing.md` | Watch `../ClipMaker/tools/robot_watch.py` | Robot log `../ClipMaker/data/logs/robot_watch.log`

Status: active
Needs user: no
Updated: 2026-12-05 03:14
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run all three active brands cleanly during the `06:00-10:00 WIB` morning window across shaky proxies and recover without duplicate posts.

## Current state
- RobotApp `654397d` & `6acddd3` pushed (`Horali`); ClipMaker `7de99f2` & `6cc3f02` (`allow_closed_campaign`) pushed (`Horali`).
- Live morning queue (`6` posts across all `3` brands):
  1. Speed (`a271b3cb`, Space 10, Virginia `7d8a1a48`): `#302` YT `b27cbfc6` (`18.98 MiB` `.robot.mp4`); IG/TT marked `posted`.
  2. Timmy (`42637bcb`, Space 12, NY `dbe4201d`, `allow_closed_campaign: true`): `2943400511|1` (`16.7 MiB` `.robot.mp4`) on YT `3e9f70c7`, TT `0cbb0a75`, IG `26ac722f` (`ce28ed05` views=`53`).
  3. G2G (`f3a1aa5a`, User 0, `trill`): `2948508483|18` (`7.1 MiB`, rendered hook/punch edit) on YT `82b8b5f5` & TT `6e4c1f21` (`0895eb2a` views=`106`).
- `phone_robot.json` sets `"skip_24h_check_until": "2026-12-05T10:05:00+07:00"`.
- Both Space `10` & Space `12` `urltest` VPNs rebuilt live (`up=true`, `lockdown=true`, `io.nekohasekai.sfa` Doze-whitelisted); `ClipMaker app` restarted (`200 OK`).

## Next steps
1. Verify all `6` morning posts across `Speed`, `Timmy`, and `G2G` settle to `posted` after `06:00-10:00 WIB` (`warmup.db` + Content Rewards `submit_status`).
2. Review whether to keep or remove `allow_closed_campaign` on Timmy (`42637bcb`) after the morning run.

## Open problems
- Timmy's `$2,500 SkiiMaskTimmy Streamer Campaign` is `paused` on Whop/CR (`submit_status` may log a rejection after upload, per user instruction to upload and log regardless).

## Decisions and lessons (keep)
- Opted-in closed-campaign upload uses `allow_closed_campaign` in `data/phone_robot.json` so `cp.offers` + `cp.gate` pass while logging `status='posted'` and letting `UploadWorker` attempt CR submit.
- Wake screen + `wm dismiss-keyguard` inside `cmd_vpn`/`setup_vpn`; check `sfa_alive` only on secondary users (`user != 0`).

## Where to look
- Spec `docs/self-healing.md` | Watch `../ClipMaker/tools/robot_watch.py` | Robot log `../ClipMaker/data/logs/robot_watch.log`

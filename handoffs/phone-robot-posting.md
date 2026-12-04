Status: active
Needs user: no
Updated: 2026-12-05 02:52
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Keep the 06:00-10:00 WIB phone-robot runs reliable across shaky US proxies and recover cleanly without duplicate posts.

## Current state
- RobotApp `654397d` & `6acddd3` pushed on `Horali`: `build_config` dual-protocol `urltest` (`http` + `socks5` failover), `io.nekohasekai.sfa` Doze whitelist (`always_on` + `reset_sfa`), `sfa_alive` check + fast SFA restart in `ensure_vpn`, `leave-space` CLI command, wake+dismiss-keyguard in `cmd_vpn`/`setup_vpn`, `30s` mid-upload + hold VPN heal and app foreground restore.
- ClipMaker `7de99f2` pushed on `Horali`: `--crf=23` renders, `<24 MiB` `.robot.mp4` compaction (`compact_for_robot`), `youtube_link_from_channel` + `36h` unsure reconcile, `recover_unpressed_timeouts` + `2`-try `failed_before_post` cap, `robot_skip_for_telegram` in `approve.phone_tick`, window-aware `robot_watch.py` VPN checks + `leave-space`.
- Live DB & clip prep: Speed `a271b3cb` proxy moved to Virginia `7d8a1a48`; `#302` IG (`8e23f194`) & TT (`65bf05fc`) marked `posted`; `#302` YT (`b27cbfc6`) re-queued (`18.98 MiB` `.robot.mp4`); G2G `0895eb2a` saved `views_24h=106`; `twitch_2948508483` judged `0` kept.
- Live phone: Space 10 `urltest` Virginia VPN rebuilt (`up=true`, `lockdown=true`, `io.nekohasekai.sfa` Doze-whitelisted); `ClipMaker app` restarted (`200 OK`); `robot_watch.py --dry` passed 6/6 (`1 of 1` Speed due `06:05 WIB`); phone left on User 0, `Asia/Jakarta`, `lock=free`, secondary spaces stopped.

## Next steps
1. Check `06:05 WIB` automated Speed `#302` YouTube sitting outcome via `robotapp status` / `robot_watch`.
2. Verify `urltest` keeps Space 10 uploads alive and confirm `b27cbfc6` reaches `posted`.

## Open problems
- G2G has `0` kept clips from `twitch_2948508483` (`judge.json` all `keep=False`); G2G YT stays idle until a new clip is accepted/queued.
- No Speed `#303+` Shorts queued beyond `#302` YouTube yet.

## Decisions and lessons (keep)
- Wake screen + `wm dismiss-keyguard` inside `cmd_vpn`/`setup_vpn` so `uiautomator2` never reads empty XML when a space VPN rebuild runs from sleep.
- Only run `sfa_alive` check on secondary users (`user != 0`): G2G User 0 leak checks rely on seeing any tunnel regardless of app/user.
- Keep default `hold(..., vpn_every_s=60.0)` and pass `30.0` from `sitting.run`/`_stop_sitting`.
- Exclude `.robot.mp4` from `ui.py` `older` list alongside `.phone.mp4`.

## Where to look
- Spec `docs/self-healing.md` | Watch `../ClipMaker/tools/robot_watch.py` | Robot log `../ClipMaker/data/logs/robot_watch.log`

# HANDOFF — RobotApp

RobotApp drives a real Android phone (Infinix X6815D, Android 13) over adb + uiautomator2. It
posts clips through the phone's own Instagram / TikTok / YouTube apps (no web APIs) and reads
back post links. ClipMaker owns the schedule and hands RobotApp a JSON "sitting" job.
Repo: github.com/Horali/RobotApp, branch `main`.

## Entry points
- `.\.venv\Scripts\python.exe -m robotapp.cli <cmd>` (add `--fake` to run against the fake phone).
- Sandboxed harness: venv python can hit `0xC0000142`; run base Python 3.12 with `PYTHONPATH` set
  to the repo + `.venv\Lib\site-packages`, and `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
- Read `PLAN.md` first (Progress section = current state), then the task file.

## Hard rules
- Post only 06:00–10:00 WIB. `ROBOTAPP_BUILD_MODE=1` only for build/inspection, never posting.
- Never press Post/Share/Upload twice (journal enforces one claim per upload).
- Never touch User 0, except G2G (f3a1aa5a): the user allowed User 0 for G2G only (2026-12-02).
  Brand work in Users 10/11/12. Leave phone on User 0, Asia/Jakarta, lock=free.
- No rehearsal (dry run) inside 06:00-10:00: it takes the phone from the live run.
- Never solve CAPTCHAs: pause (NeedsHuman) and let Queen Hora type on the phone.
- GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce`) is off-limits.
- Git: account Horali, Conventional Commits, no AI attribution, never commit data/ .env media .venv.

## Current state (2026-12-05 02:52)
- Live morning runs post from ClipMaker's tick (`tools/phone_robot.py`); rehearsals use ClipMaker
  `tools/robot_rehearsal.py <brand> --requeue` (fake 06:05, Post disabled).
- Active brands: G2G (`f3a1aa5a`, User 0, `trill`, `no_laptop: true`, YT on phone too) and Speed
  (`a271b3cb`, Space 10, `musically 48.0.4`, Virginia proxy `7d8a1a48`). Timmy (`42637bcb`) paused.
- Morning queue (2026-12-05 06:05 WIB):
  - Speed `#302` YT (`b27cbfc6`) re-queued (`Kyv61l2vF6M_302@a271b3cb.robot.mp4`, `18.98 MiB`).
  - Speed `#302` IG (`8e23f194`, `Dghho2VSPbA`) & TT (`65bf05fc`, `7715451940989144333`) marked
    `posted` (`submit_status='skipped'`); never re-queue.
  - G2G YT (`0895eb2a`, `jgIehoHL4Cc`) saved `views_24h=106`; `twitch_2948508483` judged `0` kept.
- Hardening pushed:
  - RobotApp (`654397d`, `6acddd3`): `urltest` HTTP+SOCKS5 failover in `build_config`, Doze
    whitelist for `io.nekohasekai.sfa` (`10238`), `sfa_alive` check + fast SFA restart in
    `ensure_vpn`, `cmd_leave_space`, wake+keyguard in `cmd_vpn`/`setup_vpn`, `30s` mid-upload & hold
    VPN heal + foreground app restore.
  - ClipMaker (`7de99f2`): `--crf=23` renders, `<24 MiB` `.robot.mp4` auto-compaction, 36h unsure +
    YT channel link recovery, journal-checked unpressed timeout retry (`2`-try cap), Telegram skip for
    opted-in robot brands, `robot_watch.py` window-aware VPN + `leave-space` recovery.
- Verified clean: Space 10 live Virginia `urltest` VPN rebuilt & Doze-whitelisted (`up=true`,
  `lockdown=true`); `robot_watch.py --dry` passed 6/6; `ClipMaker app` restarted (`200 OK`); phone
  left on User 0, `Asia/Jakarta`, `79%` battery (`38.5 C`), `lock=free`, secondary spaces stopped.
- Phone: Wi-Fi `192.168.1.8:5555` (`PHONE_SERIAL` in `.env`); USB `0953925324001286` fallback.
## Linked projects
- ClipMaker (`../ClipMaker`, API http://localhost:8765) runs RobotApp as a subprocess and owns the
  schedule. It has a `--fake` mode for tests. It reads RobotApp `data/status.json` — keep that contract.
- Chameleon (`C:\Users\child\PROJECTS\CustomBrowser\app`, API http://127.0.0.1:38100) stores proxies
  and credentials. Unset `ELECTRON_RUN_AS_NODE` before launching Electron.

## Active tasks
- Phone uploader reliability and the morning posts: `handoffs/phone-robot-posting.md` (touches ClipMaker).

## Where to look
- `PLAN.md` — source of truth (Progress section first).
- `README.md` — commands, layout, tests.
- Old handoffs (kept for history, read newest first):
  - `docs/handoff-2026-11-24.md`
  - `docs/handoff-2026-11-23.md`
  - `docs/handoff-2026-11-21.md`
  - `docs/handoff-prompt.md`
  - `docs/proxy-udp-handoff-prompt.md`

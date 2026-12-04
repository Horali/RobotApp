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

## Current state (2026-12-05 03:35)
- Live morning runs post from ClipMaker's tick (`tools/phone_robot.py`); rehearsals use ClipMaker
  `tools/robot_rehearsal.py <brand> --requeue` (fake 06:05, Post disabled).
- Active brands & `06:05 WIB` queue (**8 posts** across all 3 brands, ordered by `queued_at`):
  1. Speed (`a271b3cb`, Space 10, Virginia `7d8a1a48`): `#302` YT `b27cbfc6` (`18.98 MiB` `41.65s`) +
     `#303` (`Kyv61l2vF6M_303`, `19.71 MiB` `50.6s`) on TT (`ce811361`) & IG (`20b3d3fd`); `#302`
     IG (`8e23f194`) & TT (`65bf05fc`) remain `posted`.
  2. Timmy (`42637bcb`, Space 12, NY `dbe4201d`, `allow_closed_campaign: true`): `2943400511|1`
     (`16.7 MiB` `.robot.mp4`) on YT (`3e9f70c7`), TT (`0cbb0a75`), IG (`26ac722f`); `ce28ed05`
     views=`53` saved. CR campaign is paused; upload + submit attempt log normally.
  3. G2G (`f3a1aa5a`, User 0, `trill`, `no_laptop: true`): `2948508483|18` (`7.1 MiB`) on YT
     (`82b8b5f5`) & TT (`6e4c1f21`); `0895eb2a` views=`106` saved.
- Temporary `data/phone_robot.json` switches expire `2026-12-05T10:05:00+07:00`:
  `skip_24h_check_until` & `skip_daily_limit_until` (allowing 8 morning posts while keeping 5/week).
- Hardening pushed: RobotApp `654397d`, `6acddd3` (`urltest` failover, Doze whitelist, `sfa_alive`,
  wake+keyguard on VPN setup, `leave-space`, `30s` heal/restore); ClipMaker `7de99f2`, `6cc3f02`,
  `1124f57` (`--crf=23`, `<24 MiB` compaction, 36h unsure + YT channel recovery, 2-try prepost cap,
  `allow_closed_campaign`, `skip_daily_limit_until`).
- Live checks: Spaces `10` & `12` `urltest` VPNs rebuilt (`up=true`, `lockdown=true`);
  `ClipMaker app` restarted (`200 OK`); phone left on User 0, `Asia/Jakarta`, `lock=free`.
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

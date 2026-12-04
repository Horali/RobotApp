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

## Current state (2026-12-04 22:12)
- Live morning runs post from ClipMaker's tick (`tools/phone_robot.py`); rehearsals use ClipMaker
  `tools/robot_rehearsal.py <brand> --requeue` (fake 06:05, Post disabled).
- Active brands: G2G (`f3a1aa5a`, User 0, `trill`, `no_laptop: true`, YT on phone too) and Speed
  (`a271b3cb`, Space 10, `musically 48.0.4`). Timmy (`42637bcb`) is paused (CR campaign full).
- 2026-12-04 morning run: 1 of 4 posted. G2G TT `a2ec1216` posted 06:44:43 WIB and CR-submitted
  06:51:11 WIB. Speed YT `b27cbfc6` failed before Post; Speed TT `65bf05fc` and IG `8e23f194` never
  went public (ClipMaker lost the sitting on a stdout `[Errno 22]` at 06:07:12).
- ClipMaker fixes: stdout crash (`2fa5447`), `ui_background.py` running via Task Scheduler, Rule 6
  (`a68c296`), `ROBOT_PY` env override (`45cadef`).
- Step 2 findings: Space 10 VPN stayed up; Android SIGKILLed `io.nekohasekai.sfa` at 06:43:47 under
  low memory (not whitelisted). Space 10 US proxy 399-411 KB/s, 5 MB upload -> HTTP 502.
  Speed `#302` 40.86 MiB vs G2G `#203` 16.05 MiB: longer clip + more motion, same Remotion settings.
- `docs/self-healing.md` Commits 1-7 pushed (`e6ac3b0`..`116ea58`), plus 6 real-phone fixes:
  `247e127` (wake before `leakcheck` + `read_trace` timeout), `63c8383` (stop spaces in
  `leave_space`), `ceae942` (prune `robot-*.mp4` + per-tile duration pick), `bfd1afb` (drop
  screen-off wait in space + silence bloatware in `user != 0`), `d7443f7` (MediaStore clip
  staging before Chrome fallback), `a11d45e` (dim space backlight + owner-parked dry-run cooling).
- Rehearsals complete: G2G **3/3 CLEAN in a row** (`17:29`, `17:36`, `17:44 WIB`; 0 incidents) and
  Speed **3/3 CLEAN in a row** (`21:40`, `21:59`, `22:09 WIB`; 0 incidents). Phone left on User 0,
  `Asia/Jakarta`, `90%` battery, `39.4 C`, `lock=free`, secondary spaces stopped.
- G2G YT `0895eb2a` (`jgIehoHL4Cc`) 24 h gate is open (106 views at 09:10 WIB); `views_24h` waits for
  the user's entry. Speed `#302` re-queue also awaits user approval.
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

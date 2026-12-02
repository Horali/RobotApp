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

## Current state (2026-12-02 08:20)
- Live morning runs post from ClipMaker's tick (`tools/phone_robot.py`); rehearsals use ClipMaker
  `tools/robot_rehearsal.py <brand> --requeue` (fake 06:05, Post disabled).
- 2026-12-02 run: Timmy IG posted (robot could not read the link), Timmy TT posted, Timmy YT failed on a
  15 s trim screen (not fixed: tapping Done would cut the clip). G2G TT (trill, User 0) passed rehearsals;
  G2G YT goes by ClipMaker's API this morning (`youtube_by_phone` false for G2G).
- Phone: Wi-Fi adb `192.168.1.52:5555` (`adb tcpip 5555` after each phone restart); USB is a fallback.
## Linked projects
- ClipMaker (`../ClipMaker`, API http://localhost:8765) runs RobotApp as a subprocess and owns the
  schedule. It has a `--fake` mode for tests. It reads RobotApp `data/status.json` — keep that contract.
- Chameleon (`C:\Users\child\PROJECTS\CustomBrowser\app`, API http://127.0.0.1:38100) stores proxies
  and credentials. Unset `ELECTRON_RUN_AS_NODE` before launching Electron.

## Active tasks
- Phone uploader reliability: task file in ClipMaker, `../ClipMaker/handoffs/phone-robot-posting.md`
  (Touches RobotApp; owner: the "Make the phone uploader reliable" session).

## Where to look
- `PLAN.md` — source of truth (Progress section first).
- `README.md` — commands, layout, tests.
- Old handoffs (kept for history, read newest first):
  - `docs/handoff-2026-11-24.md`
  - `docs/handoff-2026-11-23.md`
  - `docs/handoff-2026-11-21.md`
  - `docs/handoff-prompt.md`
  - `docs/proxy-udp-handoff-prompt.md`

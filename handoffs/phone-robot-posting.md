Status: active
Needs user: no (G2G YT 24 h views of `jgIehoHL4Cc` = 106, waiting for the user's entry; ClipMaker stdout fix next)
Updated: 2026-12-04 10:15
Agent: T3 Code (Antigravity, Orchestrator Neon)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run the 2026-12-04 06:00-10:00 WIB uploads for Speed and G2G cleanly (no posting-code edits inside the
window), then implement `docs/self-healing.md` Commit 1+ after 10:00 WIB.

## Current state
- 2026-12-04 morning run: 1 of 4 posted and submitted to Content Rewards.
  - G2G TT `a2ec1216` posted 06:44:43 WIB (`https://www.tiktok.com/@gtwogchannelclips/video/7715227922621074696`),
    rescued with `pp.mark_posted` 06:49:02 WIB, CR `submitted` 06:51:11 WIB (`df955cbb-d55c-47a0-b5e7-d3fc2f0ae54f`).
  - Speed YT `b27cbfc6` `failed_before_post` 06:07:11 WIB (`waited 120s for 'youtube details'`).
  - Speed TT `65bf05fc` `post_pressed` 06:09:18, `unsure_after_post` 06:14:21; no video on `@speedexpediacli`.
  - Speed IG `8e23f194` `post_pressed` 06:14:59, `posted` with no link 06:22:43; no reel on `@speedexpediacli90`.
  - Yesterday's stuck `3ff4535a` landed at 03:26:40 WIB during the dry run (`Dgf_C9CSb--`); ignored, not reused.
- G2G YT `0895eb2a` (`jgIehoHL4Cc`) 24 h gate opened after 09:07 WIB: 106 public views at 09:10 WIB,
  `views_24h` still NULL. No newer G2G clip rendered or queued (`renderer/out` has no `#204+`).
- `docs/self-healing.md` Commit 1 pushed on `Horali/RobotApp` main: `robotapp/popups.json` (17 rules),
  `robotapp/popups.py`, `robotapp/ui.py` (`clear_blockers` delegates), `tests/test_popups.py`.

## Next steps
1. Fix ClipMaker `tools/phone_robot.py` stdout crash (safe encoding in `collect()`, line ~592), then
   re-queue Speed `#302` (`b27cbfc6`, `65bf05fc`, `8e23f194`) and check Space 10 VPN stability.
2. Record G2G YT `0895eb2a` 24 h views (106) when the user approves.
3. Continue `docs/self-healing.md` Commit 2 (`robotapp/incidents.py`, `new_popups.jsonl`, XML loader,
   `robotapp.cli incidents`).

## Open problems
- Space 10 VPN dropped during the Speed sitting; the watchdog rebuilt it at 06:55 WIB. All 3 Speed
  failures happened inside that drop.
- ClipMaker lost the sitting at 06:07:12 WIB: `stdout unavailable while emitting ...: [Errno 22]` on every
  event after YouTube's failure text, which ended with `…`. `expire_out()` then failed all 3 Speed rows
  after 20 min with `UNSURE: claimed over 20 min ago`.
- `06:41:36 ERROR the phone is locked by robotapp (pid 51956, until 10:00 WIB)`: a second process tried
  the phone while Speed's hold still ran. The G2G sitting started fine at 06:42:53.
- Phone heat while plugged in: 42.8 C 05:50, 44.5 C 07:00-07:05, 42.4 C 07:15, 42.0-42.3 C 07:30,
  42.0 C 08:25, 42.8 C 09:55. 10:00 WIB ok, 81 %, idle.

## Decisions and lessons (keep)
- Keep `ROBOT_ORDER` YouTube -> TikTok -> Instagram: Instagram's upload keeps the space awake for
  `hold()`, and its slow proxy upload starved YouTube's details screen twice (2026-12-03, 2026-12-04).
- Use Android SDK `adb.exe` and base Python 3.12 with `PYTHONPATH`; the `.venv` Python breaks `adb.exe`.
- Never bypass the 24 h view checks and never edit posting code during 06:00-10:00 WIB.
- Rescue rule that worked: a `queued` row with `sent_at` set and a brand-new live public post is safe to
  `pp.mark_posted`; a row already `failed` needs a reset to `queued` first.

## Where to look
- Spec `docs/self-healing.md` | Popups `docs/popups.md` | Rehearsals `../ClipMaker/data/logs/robot_rehearsal.log`
- Robot log `data/logs/2026-12-04.log` | Status `data/status.json` | Watch `../ClipMaker/data/logs/robot_watch.log`

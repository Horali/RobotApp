Status: active
Needs user: no
Updated: 2026-12-05 13:12
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run all three active brands (`Speed`, `Timmy`, `G2G`) cleanly during `06:00-10:00 WIB` across shaky proxies and auto-recover from UI/session failures without double-posting.

## Current state
- `2026-12-05` morning result (**7/8 posted**, **5/5 active CR submitted**):
  - Speed (Space 10): YT `b27cbfc6`, TT `ce811361`, IG `20b3d3fd` all `posted` + CR `submitted`.
  - G2G (User 0): TT `6e4c1f21` `posted` + CR `submitted`; YT `82b8b5f5` fixed `Private -> Public` (`https://youtube.com/shorts/qImQY7t9ddE`) + `posted` + CR `submitted` (`d03b48a4`).
  - Timmy (Space 12, `allow_closed_campaign: true`): YT `3e9f70c7` & TT `0cbb0a75` `posted` (CR HTTP 422 paused campaign); IG `26ac722f` (`@timmyclips92`) relogged in Space 12, passed live `--dry-run`, waits `queued` (`robot_pause.json == {}`) for `06:05 WIB` tomorrow.
- Mathematical humanizer added (`robotapp/human.py`) and wired into `ui.py`, `engage.py`, `adb.py`, and all three posters:
  - Swipes: cubic Bezier thumb arcs + normalized sigmoid velocity easing + micro-jitter (`swipePoints` with `segmentSteps` timed for 5 ms/step and Android 13 edge-gesture clamping).
  - Taps: Fitts's Law prep pause + Gaussian target scatter + `35-115 ms` press hold + log-normal post-tap settle.
  - Dwell & typing: log-normal watch dwell (`14 %` quick-skips) + Gaussian progressive `setText` streaming with `50 %` digraph speedup, thinking/word pauses, and safe prose-only typos (never on `#tags`, `@handles`, URLs, OTPs, or passwords).
  - Verified with `152` passing tests across `14` RobotApp suites, live Space `12` `--dry-run`, and live YouTube Shorts `swipePoints` check.

## Next steps
1. Let `26ac722f` (Timmy IG `@timmyclips92`) and next queued clips run at `06:05 WIB` tomorrow and confirm clean `posted` outcomes.
2. Decide whether to turn off `allow_closed_campaign` on Timmy (`42637bcb`) once the SkiiMaskTimmy campaign pause status is reviewed.

## Open problems
- Timmy's Whop/CR campaign returns HTTP 422 `"Campaign is not active"` on CR submit (`allow_closed_campaign: true` remains enabled per user request).

## Decisions and lessons (keep)
- On Android 13, SystemUI status-bar icons expose `"<App> notification: ..."` with empty `resource_id`: filter SystemUI notifications from poster text/progress heuristics.
- YouTube `Edit video` (v21.47) renders Visibility (`row 0`) and Audience (`row 1`) as unlabelled Litho `ViewGroup`s, `Set visibility` renders `Public` as `row 1`, and `Save` (`upload_menu_button`) is `enabled=True, clickable=False`.
- Never use `cmd_login --email @handle` when Chameleon holds the account's Gmail: omit `--email` so Chameleon resolves `login_identity`.

## Where to look
- Spec `docs/self-healing.md` | Watch `../ClipMaker/tools/robot_watch.py` | Robot log `../ClipMaker/data/logs/robot_watch.log`

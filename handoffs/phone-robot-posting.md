Status: active
Needs user: no
Updated: 2026-12-05 10:20
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run all three active brands (`Speed`, `Timmy`, `G2G`) cleanly during `06:00-10:00 WIB` across shaky proxies and auto-recover from UI/session failures without double-posting.

## Current state
- `2026-12-05` morning result (**7/8 posted**, **5/5 active CR submitted**):
  - Speed (Space 10): YT `b27cbfc6`, TT `ce811361`, IG `20b3d3fd` all `posted` + CR `submitted`.
  - G2G (User 0): TT `6e4c1f21` `posted` + CR `submitted`; YT `82b8b5f5` fixed `Private -> Public` (`https://youtube.com/shorts/qImQY7t9ddE`) + `posted` + CR `submitted` (`d03b48a4`).
  - Timmy (Space 12, `allow_closed_campaign: true`): YT `3e9f70c7` & TT `0cbb0a75` `posted` (CR HTTP 422 paused campaign); IG `26ac722f` (`@timmyclips92`) relogged in Space 12, passed live `--dry-run`, waits `queued` (`robot_pause.json == {}`) for `06:05 WIB` tomorrow.
- Auto-healing fixes added today:
  - SystemUI notification isolation (`_is_systemui` / `" notification:"` filtering): ignores `YouTube notification: Uploading 1 video` bleed in TT and `Google Play services notification` bleed in IG `_is_play_install_sheet`.
  - YT `_wait_uploaded` waits for uploading banner to clear + `_publish_if_private` auto-publishes stuck `Private` Shorts (`Edit video` Litho row 0 -> `Set visibility` row 1 `Public` -> `Got it` -> `Save`) before `Share -> Copy link`.
  - IG saved-profile chooser (`Continue` -> spinner), mid-run `auto_login` via `Chameleon.login_identity` (`sitting.py` + `PostSpec.profile_id` + `phone_robot._sitting_json`), and `InstagramLogin` `"Use another profile"` + `"Save"` + `logged_in=True`.
  - `recovery.stage_2c` verifies target screen + foreground package; `ABORT_TEMP_C = 46.5 °C` (`1.5 °C` cooling hysteresis above `MAX_TEMP_C = 45.0 °C`).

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

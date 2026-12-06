Status: active
Needs user: no
Updated: 2026-12-06 12:45
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run all three active brands (`Speed`, `Timmy`, `G2G`) cleanly during `06:00-10:00 WIB` across shaky proxies and auto-recover from UI/session failures without double-posting.

## Current state
- `2026-12-06` manual override run (Queen Hora's one-off override, run at ~12:00-12:30 WIB with `ClipMaker/tools/robot_now.py --anytime <brand id>`, which sets `ROBOTAPP_BUILD_MODE=1` for that process only and skips the queue gates; no change to `data/phone_robot.json`, its switches had expired 2026-12-05 10:05). 4 posts, all `posted`, CR result: G2G YT + TT `submitted` (after the Chameleon fix below); Speed YT `failed` HTTP 409 max_age (30-min window had passed); Timmy IG `failed` HTTP 422 campaign not active (paused):
  - Timmy IG `26ac722f`: https://www.instagram.com/reel/DgmCy2zOEYW/ (CR window ended 12:31 UTC+7-equiv 05:31Z; campaign is paused anyway)
  - Speed YT `c26d460a` (queued today as a test, clip `Kyv61l2vF6M|303`): https://youtube.com/shorts/runtM6Ws1VI
  - G2G YT `d66d1f17` (test clip `twitch_2948508483|202`, drafted + accepted today): https://youtube.com/shorts/L1hn8ra_ucA (was published Private; robot switched it to Public; yt-dlp shows `public`)
  - G2G TT `0285afa6`: https://www.tiktok.com/@gtwogchannelclips/video/7716056729947114804
  - Phone ended on User 0 (Chrome in front), lock free.
- Why nothing posted in the morning: the only queued row (Timmy IG) waited on "type the last post's views after 24 h"; Speed and G2G had no queued rows at all (nobody queued a clip).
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
Found in the 2026-12-06 run. Each one needs a self-healing fix so it cannot happen again (see `docs/self-healing.md`):
- B1 (ROOT CAUSE FOUND) The Chameleon daemon (port 38100) was DOWN from the run start. `robot_watch` showed `ok Chameleon daemon` at 05:05Z, then it died and nothing noticed; `robot_watch.log` has no line after 10:05 WIB, so the watcher did not run while it was down. Running `robot_watch.check_chameleon(rep, True)` by hand restarted it, and the bridge then submitted the G2G posts within a minute. Needed: the watcher must run every 5 min all day (not only 05:45-10:05 WIB) and `robot_now`/`tick` must refuse to post (or alert) when 38100 is down, because every post then misses its 30-min CR window. Details of the symptom: NO CR SUBMIT for any of the 4 posts: `submit_status` stayed NULL for 25+ min after each post, so the 30-minute Content Rewards window passed. `bridge/uploads.py` `run_once()` -> `cp.phone_to_submit()` -> `_submit()` never ran or never saved a result. At the same time `robot_now` printed "Content Rewards link check skipped (ConnectError: All connection attempts failed); posting anyway" (the `cr_links` check), and `http://127.0.0.1:38100/` (Chameleon API) gave no answer from the laptop shell (electron.exe processes were running; the port may differ). Probable cause: the Chameleon daemon / Content Rewards profile session was unreachable. Fix: the submit step must log a visible reason, retry inside the window, and alert (Telegram) when a robot post has no submit result after 5 minutes. Also `robot_watch.log` has no line after 10:05 WIB today: check why the watcher stopped writing.
- B2 WRONG LINK in the `done` event: the TikTok `done` event carried the YouTube URL of the same sitting (`https://youtube.com/shorts/L1hn8ra_ucA`), so `_mark()` refused it ("isn't a TikTok post link"). `_profile_link(..., platform='tiktok')` found nothing 3 times, but `yt-dlp --flat-playlist https://www.tiktok.com/@gtwogchannelclips` showed the new post (id `7716056729947114804`) at once. Fix: the poster must not reuse the previous poster's URL, and the TikTok profile fallback should also try yt-dlp.
- B3 Instagram `done` URL was a `https://www.instagram.com/share/...` link: `_mark()` refuses it. The profile fallback (`_profile_link`) found the real reel, so this self-healed only when run by hand. Fix: call the profile fallback automatically in `robot_now.py` and in `settle` when the URL is a `/share/` link (it only runs in `tick` for a post that is "out").
- B4 G2G YouTube was published `Private` (`published_private_short`). The poster switched it to Public, but `phone_robot.is_live()` still said not live (YouTube needs time; yt-dlp later said `public`). Make `is_live` retry for a few minutes before it reports a problem.
- B5 `tools/robot_now.py` does not write the CR link check result nor call `settle` for CR submit retries: use the same path as `tick`, so a manual run self-heals like a normal one.
- B6 The 12-06 morning gap: no alert told Queen Hora that the only queued post was waiting on a manual 24 h views number from 06:00 to 10:00. Fix: send one Telegram alert at 06:05 when every due post waits on a human input.
- B7 G2G had no postable clip: all 4 accepted clips were already on both accounts, and the oldest VOD (`twitch_2927231086`) had expired on Twitch (`HD download failed`). Fix: warn the evening before when a robot brand has no unposted accepted clip.
- BUG (found 2026-12-06): after a YouTube post, the `engage` step ("swipe N of 232 s") ran on the channel's own Shorts tab ("Speed Travel Fan"), not the Shorts feed. A channel page does not scroll to new videos, so the swipes do nothing useful. See `robotapp/engage.py` (`engage()` scrolls "the current feed") and the YouTube poster's step 12. Fix idea: before `engage`, leave the channel page (tap the Shorts tab / Home) so the feed is on screen; check IG and TikTok too. Also check the `Drafts` tile on that channel: a draft may be left over from a run.
- Timmy's Whop/CR campaign returns HTTP 422 `"Campaign is not active"` on CR submit (`allow_closed_campaign: true` remains enabled per user request).

## Decisions and lessons (keep)
- On Android 13, SystemUI status-bar icons expose `"<App> notification: ..."` with empty `resource_id`: filter SystemUI notifications from poster text/progress heuristics.
- YouTube `Edit video` (v21.47) renders Visibility (`row 0`) and Audience (`row 1`) as unlabelled Litho `ViewGroup`s, `Set visibility` renders `Public` as `row 1`, and `Save` (`upload_menu_button`) is `enabled=True, clickable=False`.
- Never use `cmd_login --email @handle` when Chameleon holds the account's Gmail: omit `--email` so Chameleon resolves `login_identity`.

## Where to look
- Spec `docs/self-healing.md` | Watch `../ClipMaker/tools/robot_watch.py` | Robot log `../ClipMaker/data/logs/robot_watch.log`

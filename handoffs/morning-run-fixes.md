Status: waiting
Needs user: no
Updated: 2026-12-07 12:10
Agent: Claude Code desktop, Opus, morning-run session (handing off to a new session)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Fix ALL items A-E in ONE session, without the user. The next batch (4 brands, laptop Chameleon warmup, robot posts
in the Infinix spaces) must post every morning alone and not get limited (0-5 views). Agreed by the user 2026-12-07.
Done = every item has code + a test, both suites pass, one dry sitting passes, this file says what changed.

## Read first (the evidence; do not redo it)
- `docs/morning-run-2026-12-07.md` (problems P1-P11), `docs/research/tiktok-outcome-evidence.md` (13 factors, warmup).
- `../ClipMaker/docs/account-status-2026-12-07.md`; `../ClipMaker/docs/account-trust-lessons.md` section 5 (MUST rules).
- `docs/self-healing.md` (old spec from `handoffs/phone-robot-posting.md`): extend it, do not write a second spec.

## Work beside other sessions (Gemini "Neon" in T3 Code works in this repo at the same time)
- Neon owns the input stack: `robotapp/input_driver.py`, `robotapp/touch_model.py`, `robotapp/data/touch_*`,
  `tools/uhid_touch/*`, `tools/*input_fidelity*`, `tools/record_human_session.py`, `tools/build_touch_templates.py`,
  `tools/verify_live_input.py`, `tests/test_input_driver.py`, `tests/test_touch_model.py`, `docs/neon-*`,
  `docs/research/{signal-matrix,uhid-design,input-fidelity-eval}.md`. Read them; never edit them. Use Neon's InputDriver.
- The login task owns `robotapp/login/*`, `cmd_account` in `cli.py`, `tests/test_account_flows.py`, space 11.
- Shared files (`cli.py`, `ui.py`, `sitting.py`): small edits only, never in the InputDriver code of `ui.py`.
- Never edit another task file. Put requests for Neon under "Needs from Neon" below and tell the user.
- Git: `git pull --rebase` before each commit; `git commit -- <your paths>`; never `add -A`, stash, reset or force-push.
  If a rebase conflicts in a file you do not own, stop and keep their side.
- Phone: take the robot lock for every adb step; never break another holder's lock; adb work goes to `haiku-runner`.

## Next steps (in this order; a test for each fix)
A. Posting self-healing (RobotApp + ClipMaker `tools/phone_robot.py`, `phone_posts.py`)
1. P1 (proven: a paused upload goes on only when its space is in front again): after Post, wait for "upload done"
   (in-app bar or notification) before `engage`, the next app and `leave-space`. Extend the hold while bytes move.
2. Never re-queue an account whose post of the day is "unsure": first bring its space to the front, let it finish.
3. Measure the space's VPN upload speed at the sitting start; below a floor, rebuild once, then skip the brand + alert.
4. P2/P8/P11: read post links and TikTok views on the laptop (yt-dlp, as YouTube does). yt-dlp gives NO Instagram
   views: fix the phone IG reader (failed 3 of 3) or read IG in the laptop Chameleon session. Fix the stale URL in `done` events.
5. P3: an unsure row blocks only its own account (`phone_posts._out`); search for its link for 3 h.
6. P5 heat check before each app; P6 Chameleon daemon dies at night; P7 `leave-space` in a `finally`; P9 `adb.fore_app`
   crash, `screen` lock clash, TikTok overlay popup.
B. Views gate (ClipMaker `phone_posts.verdict`)
7. P11: judge on the latest 2 posts, not the best post ever. A failed views read = unknown (alert), never "cleared".
C. Warmup (ClipMaker `warmup_worker*.py`, `warmup_db.py`, `campaign_posts.py`, `tools/phone_warmup.py`)
8. W1: one login on the Infinix space at warmup start; the last warmup day and light days 4-7 run on the phone.
9. W2 TikTok: no comments on days 1-2, max 5 follows a day.
10. W3: the posting gate checks each day's real actions (Speed IG graduated after 1 of 3 days, 0 actions).
11. W4: `profile_setup` failed 14 of 22: retry it; block the first post until the profile is complete.
12. W5: one proxy from warmup to posting: refuse a sitting or VPN rebuild when `warmup_profiles.proxy_id` differs from
    the space's proxy. Then set Speed's `proxy_id` to its space's New York proxy (it still says Virginia).
13. Night warmup: 4 vtubers runs ended "robot doctor --warmup failed before launch" with no reason. Store the reason
    in `scheduler_runs.detail`. Find why the light warmup never qualified an account.
D. Detection rules (RobotApp)
14. Logins: one per account, max 2 tries a day, stop on a CAPTCHA, never move an account between devices.
15. TikTok posts must go through Neon's InputDriver when it is on. Check the wiring and add a test; if it needs a change
    in Neon's files, write it under "Needs from Neon". File names are already fixed (`DCIM/Camera/VID_*.mp4`, media.py).
E. Run both full suites; one dry sitting outside 06:00-10:00 WIB (no Post press). Update this file; commit and push.

## The batch TikTok test (no code; record results here)
Brand 1's TikTok gets all fixes from day 1. Judge its first 3 posts (24 h views). All > 5: spaces work. All 0-5:
stop TikTok in the spaces; brand 2's TikTok goes to the owner user of the old phone. YT/IG stay in spaces.

## Open problems
- Timmy TikTok and Speed TikTok/Instagram are limited now (notes only; do not try to fix the accounts).
- vtubers is paused until 2026-12-14 05:00 WIB (`../ClipMaker/data/robot_pause.json`).

## Needs from Neon
- (none yet)

## Decisions and lessons (keep)
- Never re-post a clip after an unsure post; a late upload can still go live (Timmy IG 2.5 h late).
- Skip switches (`skip_24h_check_until`) are for test brands only. Never press Post outside 06:00-10:00 WIB.

## Where to look
- `robotapp/sitting.py` (`hold`), `engage.py`, `post/*`, `adb.py`, `media.py`; incidents `data/incidents/2026-12-07/`
- `../ClipMaker/tools/phone_robot.py` (`settle`, `HOLD_MINUTES`), `phone_posts.py` (`_out`, `verdict`), `data/ui_console.log`

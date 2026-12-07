Status: waiting
Needs user: no
Updated: 2026-12-07 11:30
Agent: Claude Code desktop, Opus, morning-run session (handing off to a new session)
Touches: ClipMaker (../ClipMaker)

## Goal and why
The next serious batch (4 new brands, laptop Chameleon warmup, posting by the robot in the Infinix spaces) must post
every morning without a human and must not get its accounts limited (0-5 views). The test batch taught us why both
failed. Fix the code so neither can happen again. The user agreed to every item below on 2026-12-07.

## Read first (the evidence; do not redo it)
- `docs/morning-run-2026-12-07.md`: the 2026-12-07 run, problems P1-P11 with facts.
- `docs/research/tiktok-outcome-evidence.md`: the 13 factors that may have killed TikTok, warmup findings, the batch test.
- `../ClipMaker/docs/account-status-2026-12-07.md`: every account's low-view phases. `../ClipMaker/docs/account-trust-lessons.md` section 5: the MUST rules.
- Many factors added up. Never blame or fix only one thing.

## Next steps (in this order; a test for each fix)
A. Posting self-healing (RobotApp + ClipMaker `tools/phone_robot.py`, `phone_posts.py`)
1. P1 (proven 2026-12-07: a paused upload goes on only when its space is in front again): after Post, wait for
   "upload done" (in-app bar or notification) before `engage`, before the next app and before `leave-space`. Extend the hold while bytes move.
2. Never re-queue an account whose post of the day is "unsure": first bring its space to the front and let the upload finish.
3. Measure the space's VPN upload speed at the sitting start; below a floor, rebuild once, then skip the brand and alert.
4. P2/P8/P11: read post links and TikTok views on the laptop (yt-dlp; YouTube already works this way). yt-dlp gives
   NO Instagram view counts (NA), so fix the phone IG reader (it failed 3 of 3 on 2026-12-07) or read IG on the laptop
   Chameleon session. Fix the stale URL in `done` events (B2; it hit TikTok and Timmy on 2026-12-07).
5. P3: an unsure row blocks only its own account (`phone_posts._out`), and its link is searched for 3 h.
6. P5 heat check before each app; P6 Chameleon daemon dies at night; P7 `leave-space` in a `finally`; P9 `adb.fore_app` crash, `screen` lock clash, TikTok overlay popup.
B. Views gate (ClipMaker `phone_posts.verdict`)
7. P11: judge on the latest posts, not the best post ever. A failed views read = unknown (alert), never "cleared".
C. Warmup (ClipMaker `warmup_worker*.py`, `warmup_db.py`, `campaign_posts.py`, `tools/phone_warmup.py`)
8. W1: one login on the Infinix space at warmup start; the last warmup day and the light days 4-7 run on the phone.
9. W2 TikTok: no comments on days 1-2, max 5 follows a day.
10. W3: the posting gate checks each day's real actions (Speed IG graduated after 1 of 3 days, 0 actions).
11. W4: `profile_setup` failed 14 of 22: retry it and block the first post until the profile is complete (rule 9).
12a. Night warmup 2026-12-07 00:02-00:30: 4 vtubers runs ended "robot doctor --warmup failed before launch" with no
   reason stored (`scheduler_runs.detail`). Store the doctor's reason. The light warmup has never run (no account qualified).
12. W5: one proxy from warmup to posting: refuse a sitting or VPN rebuild when `warmup_profiles.proxy_id` differs from the space's proxy.
D. Detection rules for the batch (RobotApp)
13. Logins: one per account, max 2 tries a day, stop on a CAPTCHA. Never move an account between devices.
14. TikTok posts only with the new input stack (humanizer + uhid touch), normal file names (not `robot-*.mp4`).
E. Then: run the full RobotApp and ClipMaker suites; one dry sitting outside 06:00-10:00 WIB.

## The batch TikTok test (no code; record results here)
Brand 1's TikTok gets all fixes from day 1. Judge its first 3 posts (24 h views). All > 5: spaces work. All 0-5:
stop TikTok in the spaces; brand 2's TikTok goes to the owner user of the old phone to confirm. YT/IG stay in spaces.

## Open problems
- Timmy TikTok and Speed TikTok/Instagram are limited now. Timmy has 2 YT + 2 TT posts on 2026-12-07 (late uploads).
- Speed's `warmup_profiles.proxy_id` is still Virginia (its space was built on New York).
- vtubers is paused until 2026-12-14 05:00 WIB (`../ClipMaker/data/robot_pause.json`): space 11 is the account-script lab.

## Decisions and lessons (keep)
- Never re-post the same clip after an unsure post; a late upload can still go live (Timmy IG 2.5 h late).
- The skip switches (`skip_24h_check_until`) are for test brands only.
- Do not edit `robotapp/login/*` or `cmd_account`: `handoffs/android-account-login.md` owns them.

## Where to look
- `robotapp/sitting.py` (`hold`), `robotapp/engage.py`, `robotapp/post/*`, `robotapp/adb.py`; `docs/research/signal-matrix.md`
- `../ClipMaker/tools/phone_robot.py` (`settle`, `_profile_link`, `HOLD_MINUTES`), `../ClipMaker/phone_posts.py` (`_out`, `verdict`)
- Incidents `data/incidents/2026-12-07/`; log `../ClipMaker/data/ui_console.log`

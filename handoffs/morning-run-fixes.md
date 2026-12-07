Status: waiting
Needs user: no
Updated: 2026-12-07 09:15
Agent: Claude Code desktop, Opus, morning-run session
Touches: ClipMaker (../ClipMaker)

## Goal and why
Make the morning posting self-healing so all accounts post without a human. On 2026-12-07, 4 of 8 first tries froze
after Post inside the VPN spaces. The 06:00-10:00 window is too short to lose an hour on that.

## Current state
- Full write-up with timeline, facts and causes: `docs/morning-run-2026-12-07.md` (P1-P10).
- Nothing is fixed yet. The run's own fixes were manual: new clips, a re-queue on different clips, `robot_now` for Speed TikTok.

## Next steps
1. P1: after Post, wait for "upload done" in the app or the notification before `engage`, before the next app and before
   `leave-space`. Prove the cause first: one dry test in space 10 with a 20 MB clip, with and without `engage`.
2. P1: measure the space's VPN upload speed at the sitting start. Below a floor: rebuild the VPN once, then skip the brand and alert.
3. P2 and P8: read post links and TikTok/IG views on the laptop (yt-dlp, public profile), not on the phone.
   Fix the stale URL in TikTok `done` events (B2).
4. P3: an unsure row blocks only its own account. Keep looking for its link for 3 h.
5. P4: extend the hold while the upload moves. P5: heat checks before each app.
6. P6, P7, P9 and P10 as written in the doc.
7. Write a test for each fix. Run the full RobotApp and ClipMaker suites. Do a dry sitting outside 06:00-10:00 only.

8. P11: the 24 h check must use the latest posts and treat a failed views read as unknown, not cleared. Timmy TikTok
   looks shadowbanned (0-1 views on every post since Nov 30); the user decides what to do with that account.

## Open problems
- P1 is partly proven: a paused upload continues when its space opens again (Timmy TT went live 09:12). The low VPN speed may add to it.

## Decisions and lessons (keep)
- Never re-post the same clip after an unsure post. Use a different clip: a late upload can still go live (Timmy IG went live 2.5 h late).
- User 0 (no VPN) posted cleanly. The failures are in the VPN spaces.

## Where to look
- `robotapp/sitting.py` (`hold`), `robotapp/engage.py`, `robotapp/post/*`, `robotapp/adb.py` (`fore_app`)
- `../ClipMaker/tools/phone_robot.py` (`settle`, `_profile_link`, `HOLD_MINUTES`), `../ClipMaker/phone_posts.py` (`_out`, `UNSURE_TIMEOUT`)
- Incidents: `data/incidents/2026-12-07/`. Log: `../ClipMaker/data/ui_console.log`.

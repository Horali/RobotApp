# Warmup fix S6: recovery, posting pace and environment (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Session 6 of 8 in the warmup fix plan. S1 and S2 are done. S3 (search, on a branch) and S5 (posting browse) run at the
same time.

## Read first (in this order)
1. `C:\Users\child\PROJECTS\ClipMaker\AGENTS.md`, `docs/handoff.md`; `C:\Users\child\PROJECTS\RobotApp\HANDOFF.md`.
2. `RobotApp/handoffs/warmup-research-gaps.md`: owner decisions (final) and the S1 and S2 done notes.
3. `RobotApp/docs/research/gap-map/README.md`, then the rows for your gap ids (mostly `gap-map/youtube-and-shared.md`,
   also `instagram.md` and `tiktok.md`).
4. `RobotApp/docs/research/warmup-recipes-2026.md`: recovery tiers and posting pace (only the lines your ids cite).
5. `ClipMaker/docs/decisions.md` (S1 lessons, the 0-5 views rule) and `ClipMaker/docs/account-trust-lessons.md`.
6. Code: `ClipMaker/phone_posts.py` (zero-view breaker, streaks, pacing), the recovery and pause parts of
   `ClipMaker/warmup_db.py`, `ClipMaker/tools/phone_robot.py` (pacing and the waiver read), `data/phone_robot.json` (read only).

## Goal
After warmup, the accounts post at the research pace, and a bad sign (0 views, action block, IP change) starts the
right recovery tier, with proof before the clock starts.

## Your gap ids
ALL-REC-1..10, IG-POST-1..6, TT-POST-1..5, YT-POST-1..9, ALL-ENV-1..2, TT-ENV-1..4.

## Owner rules that stay (deliberate deviations, do not change)
- The every-morning waiver for Speed (a271b3cb), Timmy (42637bcb) and G2G (`waiver_every_morning` in
  `data/phone_robot.json`, owner order 2026-12-12: "post all 8 accounts every morning until told to stop").
- 0-5 views = 4-day rest; light likes on IG days 1-2; the balanced browse routine.
- Old accounts keep their behavior. New rules apply to accounts on stamped plans (S1: `plan_version` set) and new brands.
For open owner questions (README items 8 and 9), choose the safest option for NEW brands only, and write it in
`ClipMaker/docs/decisions.md` as "S6 default, owner can change".

## Work (in this order; commit and push after each step)
1. Posting pace per platform for stamped plans: week 1, weeks 2-3, week 4+ (IG-POST, TT-POST, YT-POST research
   numbers), min gap between posts, weekly cap. Put the numbers in one file with research line citations.
2. Recovery tiers (ALL-REC-1..5): soft stall rest, Tier 2 blackout + light rewarm, retire after 2-3 failed tests.
   The Tier 2 clock starts only after an environment check is recorded (ALL-REC-2, README item 9).
3. Action block / reverted like / IP or geo change (ALL-REC-4): stop writes and uploads 48 h, then 50% caps.
   Feed a flag that the robot runners can read (do not edit RobotApp runners; write the flag contract in your task file).
4. Login limits (ALL-REC-6): one automatic login per account, max two tries a day, stop on CAPTCHA.
5. Environment for new brands (ALL-ENV, TT-ENV): one device and one IP region per account; check it before
   warmup and before posting; a mismatch pauses (NeedsHuman), never auto-fixes.
6. Tests for each rule. Run the ClipMaker tests for the files you touched (S1 found these already failing before its
   work: `test_upload.py`, `test_balanced_scheduler`, `test_persona_queries`, `test_phone_robot_rule6`,
   `test_phone_robot_stdout`; do not count them as yours, but do not make more fail). One full run hung: run test
   files one by one with a time limit.

## Files you own
ClipMaker: `phone_posts.py`, the recovery/pause/pace parts of `warmup_db.py`, a new pace/recovery numbers file,
`tools/phone_robot.py` (pacing and recovery reads only), their tests.
Do NOT edit: RobotApp code (S3, S5 and the never-fail posting session work there), the plan/enroll parts of
`warmup_db.py` (S1 work, done), `presets/warmup/*` except a new numbers file, the browser workers (S8).

## Hard rules
- No phone use, no adb, no live run. Code, data and tests only.
- `warmup.db` and `data/phone_robot.json` are live. Back up `warmup.db` before any write. Never change rows of old
  accounts. GTA 6 Clips (`a71775cd...`) is off-limits. Morning posts run 06:00-10:00 WIB from this checkout:
  do not push between 05:30 and 10:00 WIB, and never push code that breaks the posting scheduler import.
- Never read or print secrets, `.env`, tokens or passwords.
- Git: commit and push small steps to `main`. Stage by name, always `git commit -- <paths>` (sessions share one index).
  Conventional Commits. No AI attribution of any kind in commits (no Co-Authored-By line).
- Write to the owner in ASD-STE100 style (short, simple sentences). Address the owner as "Queen Hora".

## Handoff
Make `ClipMaker/handoffs/warmup-fix-s6-recovery.md` (<= 60 lines, header format in RobotApp `HANDOFF.md`) and add one
line for it under `## Active tasks` in `ClipMaker/docs/handoff.md`. Update it after each step. When done: lessons to
`ClipMaker/docs/decisions.md`, delete your task file and its line, and add a short "S6 done" note (commits, the flag
contract for the runners, what is left) under "Session plan" in `RobotApp/handoffs/warmup-research-gaps.md`.

## Done means
All 6 steps are done or have a written reason. Tests pass (except the known old failures). Each gap id has a status in
your final report: fixed (commit), deliberate deviation, or left (why). Pushed to `main`.

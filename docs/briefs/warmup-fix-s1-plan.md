# Warmup fix S1: plan foundation (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Session 1 of 8 in the warmup fix plan. S2 (watch and actions) runs at the same time in the same checkouts.

## Read first (in this order)
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`) and `HANDOFF.md`: hard rules.
2. `C:\Users\child\PROJECTS\ClipMaker\AGENTS.md` and `docs/handoff.md`.
3. `RobotApp/handoffs/warmup-research-gaps.md`: owner decisions and the 8-session plan. The decisions there are final.
4. `RobotApp/docs/research/gap-map/README.md`, then the rows for your gap ids in
   `gap-map/instagram.md`, `gap-map/tiktok.md`, `gap-map/youtube-and-shared.md`.
5. `RobotApp/docs/research/warmup-recipes-2026.md`: the research target (only the parts your ids cite).
6. `ClipMaker/handoffs/phone-warmup-fixes.md`: an older warmup task. Do not redo its finished work.

## Goal
New enrollments get the current research plans, and the plan facts reach the phone. Old accounts keep their rows.

## Your gap ids
ALL-DB-1..2, IG-PLAN-1..6, TT-PLAN-1..5, YT-PLAN-1..2, IG-PROFILE-1..7, TT-PROFILE-1..3, YT-SETUP-1..3,
YT-GOOGLE-1..3, ALL-TIME-1..4, IG-SESSION-1..4, TT-TIME-1..3.

## Work (in this order; commit and push after each step)
1. Enrollment: a NEW enrollment copies the current preset. Store the preset version on the profile
   (for example `plan_version`). Give plans names that show what they are (the `baseline_*_3day` names now hold
   5/6-day content). Keep old names readable so old rows still load. Old accounts keep their old rows (owner decision).
2. First post: the first post opens on the day marked `post: true` in the plan (TT-PLAN-2, IG-PLAN-5), not after all days.
3. One warmup session per day (owner decision: no 2-3 split). Enforce it: at most one session per profile per WIB day,
   a cap of about 40 min per session. Mark ALL-TIME / IG-SESSION / TT-TIME split items as "deliberate deviation".
4. Drop from the plans: YouTube Google Search/Maps/Gmail steps (YT-GOOGLE-1..3) and IG Story, Highlights and grid
   photo (IG-PROFILE-5..6). Remove the steps from the presets so no code waits for them.
5. IG post-login settle (IG-PLAN-4): no IG plan actions until 12-24 h after the first login is recorded.
6. One profile field per day (IG-PROFILE-1/4/7, TT-PROFILE-*, YT-SETUP-1): the day plan names the field, and
   `RobotApp/robotapp/warmup/profile_setup.py` edits only that field. No Creator switch during setup.
7. Re-enroll the vtubers brand (`a3fbbea9...`, test brand) on the new plans. First read
   `RobotApp/handoffs/never-fail-posting.md`: a live session posts on vtubers. If the re-enroll would block its posts,
   do not run it. Instead write a ready script plus the exact command in your task file, and stop that step.
8. Tests: add or update tests for each step (`warmup_db` enroll, resolve, first-post day, one-session rule,
   one-field rule). Run the ClipMaker and RobotApp test suites for the files you touched.

## Files you own
ClipMaker: `warmup_db.py`, `presets/warmup/*.json`, `bridge/brands.py`, `tools/phone_warmup.py` (session cap only),
their tests. RobotApp: `robotapp/warmup/profile_setup.py` and its call site.
Do NOT edit S2's files: `robotapp/warmup/plan.py`, `robotapp/warmup/base.py`, the watch/engage code in the runners
(`robotapp/warmup/instagram.py`, `tiktok.py`, `youtube.py`), `robotapp/engage.py`. If you must touch one line there,
keep it tiny, commit it at once, and write it in your task file.

## Hard rules
- Do not use the phone (no adb). The NFP session owns it. This session is code, data and tests only.
- `warmup.db` is live. Back it up (`data/warmup.db.bak-s1-<date>`) before any write. Never change rows of
  Speed (a271b3cb), Timmy (42637bcb), G2G or any graduated account. GTA 6 Clips (`a71775cd...`) is off-limits.
- Morning posts run 06:00-10:00 WIB from the ClipMaker main checkout. Do not leave it broken: run the tests before you push.
- Never read or print secrets, `.env`, tokens or passwords.
- Git: commit and push small steps to `main`. Stage by name, always `git commit -- <paths>` (sessions share one index).
  Conventional Commits. No AI attribution of any kind in commits (no Co-Authored-By line).
- Write to the owner in ASD-STE100 style (short, simple sentences). Address the owner as "Queen Hora".

## Handoff
Make `RobotApp/handoffs/warmup-fix-s1-plan.md` (<= 60 lines, the header format in HANDOFF.md) and add one line for it
under `## Active tasks` in `RobotApp/HANDOFF.md`. Update it after each step. When done: move lasting lessons to
`RobotApp/docs/decisions.md` or `ClipMaker/docs/decisions.md`, delete your task file and its line, and add a short
"S1 done" note (commits, what is left) under "Session plan" in `RobotApp/handoffs/warmup-research-gaps.md`.

## Done means
All 8 steps are done or have a written reason. Tests pass. Each of your gap ids has a status in your final report:
fixed (commit), deliberate deviation, dropped (owner), or left (why). Pushed to `main`.

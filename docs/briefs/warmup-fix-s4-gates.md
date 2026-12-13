# Warmup fix S4: first-post gates (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Session 4 of 8 in the warmup fix plan. S1, S2, S5, S6 and S8 are done. S3 (phone search, Neon) is doing a LIVE phone
run on vtubers right now on branch `explore/warmup-seed-steer` (draft PR #12): it owns the phone tonight.

## Read first (in this order)
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`), `HANDOFF.md`; `C:\Users\child\PROJECTS\ClipMaker\AGENTS.md`, `docs/handoff.md`.
2. `RobotApp/handoffs/warmup-research-gaps.md` (owner decisions, final) and `RobotApp/docs/research/gap-map/fix-sessions.md` (every done note).
3. `RobotApp/docs/research/gap-map/README.md` theme 6, then the rows for your gap ids in the 3 gap-map files.
4. `RobotApp/docs/research/warmup-recipes-2026.md`: the gate lines your ids cite.
5. Code: ClipMaker graduation and first-post path (`warmup_db.py` graduation/launch parts, `phone_posts.py` posting gate,
   `tools/phone_robot.py`), the laptop gate hooks in `ClipMaker/laptop_session.py` (S8: `ig_like_stick`, `ig_niche_feed`,
   `ig_account_status`, `tt_like_stick`, `tt_fyp_niche`, `tt_account_check`, `yt_feed_niche`, all `not_checked` now),
   RobotApp FYP / Like-Stick checks in `robotapp/warmup/*`, and the S3 measure idea (`robotapp/warmup/seedbench.py` on the
   S3 branch: next-20 feed niche % with `creators.is_niche`). Read the branch with `git show explore/warmup-seed-steer:<path>`.

## Goal
No new account makes its first post until its gates pass. A failed gate blocks the first post. A gate the robot
cannot read asks the owner on Telegram (NeedsHuman), never passes silently.

## Your gap ids
IG-GATE-1..5, TT-GATE-1..6, YT-GATE-1..3, TT-NICHE-5 (repeat a warmup day: scheduler gate), plus the S8 laptop hooks.

## Work (in this order; commit and push after each step)
1. One gate module in ClipMaker: each gate returns pass / fail / unreadable with evidence and a time. A first post
   (the plan's first `post: true` day) needs every gate for that platform = pass, recorded within the last 24 h.
2. Gates (research numbers): IG Like-Stick, IG niche-feed 70%, IG Account Status; TT Account Check, TT FYP niche with a
   minimum sample size (no pass with no data), TT Like-Stick needs data; YT feed niche 70%. Feed niche % = next 20 feed
   items judged by the same `is_niche` logic (one shared function; do not fork it).
3. Phone side (RobotApp, on `main`, not the S3 branch): small read-only checks the runner can call at the end of a
   warmup session (read the feed, the Account Status page, Like-Stick); write the result where ClipMaker reads it.
   Do not edit the S3 search files (`seed_steer.py`, `seedbench.py`, search parts of the runners); if you need S3's
   feed sampler, write the contract in your task file and a small adapter.
4. Laptop side: fill S8's hooks where the web shows the data; else `unreadable`.
5. Failure paths: fail = block the first post and add one extra warmup day (TT-NICHE-5), unreadable = NeedsHuman message
   on Telegram (use the existing notify path; never print tokens). Old accounts (no `plan_version`) are not gated.
6. Tests for each gate and path (no data, fail, unreadable, pass, stale > 24 h, old account). Run the touched test files
   one by one with a time limit. Known old ClipMaker failures (not yours): `test_upload.py`, `test_balanced_scheduler`,
   `test_persona_queries`, `test_phone_robot_rule6`, `test_phone_robot_stdout`. RobotApp: `test_keyboard` (lock held).

## Hard rules
- NO phone use and no adb: S3 owns the phone tonight. No live laptop runs. Code, data reads and tests only; S7 proves live.
- The bridge and morning posts run ClipMaker and RobotApp `main` live. Run the tests before every push. Push nothing
  between 05:30 and 10:00 WIB. Never restart Chameleon or the bridge; write "restart needed" in your done note.
- `warmup.db` is live: back it up before any schema change; never change old accounts' rows. GTA 6 Clips (`a71775cd...`) is off-limits.
- Never read or print secrets, `.env`, tokens, passwords.
- Git: small commits to `main`, stage by name, always `git commit -- <paths>`. Conventional Commits. No AI attribution.
- Write to the owner in ASD-STE100 style (short, simple sentences). Address the owner as "Queen Hora".

## Handoff
Make `ClipMaker/handoffs/warmup-fix-s4-gates.md` (<= 60 lines) with one line in `ClipMaker/docs/handoff.md` Active tasks.
When done: lessons to `docs/decisions.md`, delete the task file and its line, and add an "S4 done" note to
`RobotApp/docs/research/gap-map/fix-sessions.md` (commits, gate names, where results are stored, restart needed, left).

## Done means
All 6 steps done or have a written reason. Tests pass (except the known old failures). Each gap id has a status:
fixed (commit), deliberate deviation, or left (why). Pushed to `main`.

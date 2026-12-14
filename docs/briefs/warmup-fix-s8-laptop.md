# Warmup fix S8: laptop parity (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Session 8 of 8 in the warmup fix plan. S1, S2, S5 and S6 are done. S3 (phone search) runs on a branch. S4 (first-post
gates) starts later: you connect gates in the laptop workers only after S4, so leave clear hooks for them.

## Read first (in this order)
1. `C:\Users\child\PROJECTS\ClipMaker\AGENTS.md`, `docs/handoff.md`; `C:\Users\child\PROJECTS\RobotApp\HANDOFF.md`.
2. `RobotApp/handoffs/warmup-research-gaps.md`: owner decisions (final) and the S1, S2, S5 and S6 done notes.
3. `RobotApp/docs/research/gap-map/README.md`, then the rows for your gap ids in the 3 gap-map files.
4. `RobotApp/docs/decisions.md` and `ClipMaker/docs/decisions.md` (S1, S2, S6 rules).
5. Phone rules to copy: `RobotApp/robotapp/warmup/rules.py`, `creators.py`, `base.py` (`can_write`).
6. Laptop code: `ClipMaker/warmup_worker*.py` (Instagram, TikTok, YouTube browser workers, Playwright through the
   Chameleon browser `CustomBrowser\app`, API http://127.0.0.1:38100), their callers in `bridge/`.

## Goal
The laptop browser warmup follows the same rules as the phone. The numbers come from one place.

## Your gap ids
IG-DESKTOP-1..5, TT-BROWSER-1..4, YT-FEED-3, plus every item the S1, S2, S5 and S6 done notes left "for S8"
(browser worker 40-min cap, one profile field per day, no Creator switch, checkpoint calm, stacked fields).

## Work (in this order; commit and push after each step)
1. One source of numbers: the laptop reads the same watch, skip and write numbers as `rules.py` (import it, or
   generate a JSON from it with a test that fails when they differ). No second copy edited by hand.
2. Watch and skip: off-niche quick-skip 30-40%, niche full watch and rewatch, watch % from real video playback
   (the browser can read `currentTime`/`duration`), writes only after 70-80% watched (same per-app numbers as the phone).
3. Caps: 15 writes per session, 1 comment per session, delays between actions, the day plan target, the lower wins.
4. Niche and seeds: use the same creator list and `is_niche` logic as `creators.py`. The laptop IG worker already
   has seed reel + DEEP_DIVE_REELS (3,4) + OFF_STREAK_SEARCH 6: keep it, add creator-name search (names work,
   phrases fail: "IShowSpeed travel" gave No results), same 6 searches/app/day limit as S3.
5. Plan rules (S1): one session per profile per WIB day with a 40 min cap, one profile field per day, no Creator
   switch, no edits during a checkpoint calm.
6. Recovery (S6): read the flag file `%LOCALAPPDATA%\PhoneLock\recovery_flags.json` (contract in the S6 note): no
   writes or uploads before `*_blocked_until`, caps times `cap_factor`, no work when `needs_human`.
7. Gate hooks: one function per gate the web can show (left empty or "not checked" until S4), so S4 can fill them.
8. Tests for each rule. Run the ClipMaker tests for the files you touched. Known old failures (not yours):
   `test_upload.py`, `test_balanced_scheduler`, `test_persona_queries`, `test_phone_robot_rule6`, `test_phone_robot_stdout`.
   Run test files one by one with a time limit (a full run hung before).

## Files you own
ClipMaker: `warmup_worker*.py`, a laptop rules loader, their tests, the worker parts of `bridge/` if a call changes.
Do NOT edit: RobotApp code (read only), `phone_posts.py`, `warmup_recovery.py`, the plan/enroll/recovery parts of
`warmup_db.py`. If you must touch one line there, keep it tiny, commit it at once, and write it in your task file.

## Hard rules
- No live browser warmup run and no phone use. Prove the rules with unit tests and a fake page (a local HTML video
  page is fine). S7 does the live laptop dry run.
- The Chameleon bridge runs this ClipMaker code live (restarted 2026-12-13 21:55). Run the tests before every push. Do
  not push between 05:30 and 10:00 WIB. Never restart Chameleon or the bridge yourself; write "restart needed" in
  your done note instead.
- Never read or print secrets, `.env`, tokens, proxy passwords. GTA 6 Clips (`a71775cd...`) is off-limits.
- Git: commit and push small steps to `main`. Stage by name, always `git commit -- <paths>` (sessions share one index).
  Conventional Commits. No AI attribution of any kind in commits (no Co-Authored-By line).
- Write to the owner in ASD-STE100 style (short, simple sentences). Address the owner as "Queen Hora".

## Handoff
Make `ClipMaker/handoffs/warmup-fix-s8-laptop.md` (<= 60 lines, header format in RobotApp `HANDOFF.md`) and add one
line for it under `## Active tasks` in `ClipMaker/docs/handoff.md`. Update it after each step. When done: lessons to
`ClipMaker/docs/decisions.md`, delete your task file and its line, and add a short "S8 done" note (commits, the gate
hook names for S4, "restart needed" if so, what is left) under "Session plan" in `RobotApp/handoffs/warmup-research-gaps.md`.

## Done means
All 8 steps are done or have a written reason. Tests pass (except the known old failures). Each gap id has a status in
your final report: fixed (commit), deliberate deviation, or left (why). Pushed to `main`.

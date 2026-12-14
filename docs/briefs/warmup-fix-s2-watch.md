# Warmup fix S2: watch and actions (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Session 2 of 8 in the warmup fix plan. S1 (plan foundation) runs at the same time in the same checkouts.
S3 (search, seed and steer) starts after you and uses your creator list and skip rules: make them easy to reuse.

## Read first (in this order)
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`) and `HANDOFF.md`: hard rules.
2. `RobotApp/handoffs/warmup-research-gaps.md`: owner decisions and the 8-session plan. The decisions there are final.
3. `RobotApp/docs/research/gap-map/README.md`, then the rows for your gap ids in
   `gap-map/instagram.md`, `gap-map/tiktok.md`, `gap-map/youtube-and-shared.md`.
4. `RobotApp/docs/research/warmup-recipes-2026.md`: the research target (only the parts your ids cite).
5. Code: `robotapp/warmup/plan.py`, `robotapp/warmup/base.py`, `robotapp/warmup/instagram.py`, `tiktok.py`, `youtube.py`.

## Goal
On the phone, the robot watches like a real fan of the niche: it watches niche videos long, skips off-niche fast,
and writes (like, save, follow, comment) only after it watched most of the video, within safe caps.

## Your gap ids
IG-WATCH-*, TT-WATCH-*, YT-WATCH-*, IG-NICHE-*, TT-NICHE-*, YT-NICHE-*, IG-WRITE-*, TT-WRITE-*, YT-WRITE-*, ALL-WRITE-1.
(Search items IG/TT/YT-SEARCH belong to S3. Laptop browser workers belong to S8. Gates belong to S4.)

## Work (in this order; commit and push after each step)
1. One place for the numbers: put all watch, skip and write numbers in one module or JSON (for example
   `robotapp/warmup/rules.py`) with the research line cited next to each number. S8 will copy it to the laptop.
2. Off-niche skip: quick-skip 1.5-4.5 s on 30-40% of off-niche videos (now 20% and a 15% session cap in
   `plan.py plan_short_watch_s`). Keep "never two skips in a row" only if the research allows it.
3. Niche videos: full watch 60-70% of the time, rewatch 15-25% (research numbers; check the file).
4. Niche detection: match the caption and creator text against a per-brand creator list (main streamer handle,
   2-3 clip/fan pages, related creators) plus keywords. Build the list from `ClipMaker/presets/streamers/*.json` and
   `ClipMaker/presets/warmup/personas.json`. Expose one function S3 can call (for example `is_niche(text, brand)`)
   and one function that returns the seed creators of a brand.
5. Watch-% estimate: native apps show no progress bar for short videos. Estimate the length (UI text if shown, else
   a typical length per app) and track the watched %. Write it in the session log.
6. Write gate: like or save only after 70-80% of the video was watched (owner: "make a check of the 70 or 80%").
7. Caps: at most 15 writes per session (likes + saves + follows + comments), at most 1 comment per session, random
   delays between actions (research numbers). The day plan targets still apply and the lower number wins.
8. Tests: unit tests for each rule (skip rate over many draws, write gate, caps, niche match). Run the RobotApp suite.

## Files you own
RobotApp: `robotapp/warmup/plan.py`, `robotapp/warmup/base.py`, the new rules module, the watch/engage code in
`robotapp/warmup/instagram.py`, `tiktok.py`, `youtube.py`, their tests.
Do NOT edit: the search code in the runners (S3 later), `robotapp/warmup/profile_setup.py` (S1),
`robotapp/sitting.py` and `robotapp/engage.py` (posting browse, S5 later), anything in ClipMaker except a read.
If you must touch one line outside your files, keep it tiny, commit it at once, and write it in your task file.

## Hard rules
- Do not use the phone (no adb, no live run). The NFP session owns the phone now. Prove the rules with unit tests and a
  fake (offline) run. S3 and S7 do the live runs.
- The morning posts at 06:00-10:00 WIB use RobotApp code from the main checkout. Run the tests before you push.
- Never read or print secrets, `.env`, tokens or passwords. GTA 6 Clips (`a71775cd...`) is off-limits.
- Git: commit and push small steps to `main`. Stage by name, always `git commit -- <paths>` (sessions share one index).
  Conventional Commits. No AI attribution of any kind in commits (no Co-Authored-By line).
- Write to the owner in ASD-STE100 style (short, simple sentences). Address the owner as "Queen Hora".

## Handoff
Make `RobotApp/handoffs/warmup-fix-s2-watch.md` (<= 60 lines, the header format in HANDOFF.md) and add one line for it
under `## Active tasks` in `RobotApp/HANDOFF.md`. Update it after each step. When done: move lasting lessons to
`RobotApp/docs/decisions.md`, delete your task file and its line, and add a short "S2 done" note (commits, the names of
the niche and seed functions for S3, what is left) under "Session plan" in `RobotApp/handoffs/warmup-research-gaps.md`.

## Done means
All 8 steps are done or have a written reason. Tests pass. Each of your gap ids has a status in your final report:
fixed (commit), deliberate deviation, or left (why). Pushed to `main`.

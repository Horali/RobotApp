# Warmup fix S5: posting browse (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Session 5 of 8 in the warmup fix plan. S2 is done (watch rules). S1 (plan, ClipMaker warmup_db) and S3 (search, on a
branch) run at the same time.

## Read first (in this order)
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`) and `HANDOFF.md`: hard rules.
2. `RobotApp/handoffs/warmup-research-gaps.md`: owner decisions (final) and the S2 done note.
3. `RobotApp/docs/research/gap-map/README.md` theme 10, then the rows for your gap ids in the 3 gap-map files.
4. `RobotApp/docs/debate/05-opus-reply.md` section 4: the "balanced routine" (owner decision, keep it).
5. `RobotApp/handoffs/never-fail-posting.md`: a live session works on posting (branch `explore/never-fail-posting`).
6. Code: `robotapp/sitting.py` (pre_browse about line 555-654, post_stay), `robotapp/engage.py` (`engage_detailed`),
   `robotapp/post/instagram.py` `_back_to_feed` (goes to HOME), the TikTok and YouTube posters' `_back_to_feed`,
   `robotapp/warmup/rules.py` and `robotapp/warmup/creators.py` (S2: `is_niche`, skip numbers).

## Goal
The browse before and after each post (the "upload sandwich") looks like a niche fan, not a Home-feed scroller.

## Your gap ids
IG-FEED-1..2, TT-FEED-1..3, YT-FEED-2..3 (only the posting-browse part; YT-FEED-1 search is S3), YT-NICHE-3.

## Work (in this order; commit and push after each step)
1. Instagram: the pre-browse and post-stay go to the Reels tab (owner decision), not Home. Make a new helper for
   "go to the browse surface". Do not change `_back_to_feed`, because the post flow uses it.
2. TikTok: confirm the For You tab is selected before the browse (not Following, not LIVE).
3. YouTube: browse on the Shorts tab.
4. Niche skip in the browse: use S2's `is_niche` and skip numbers (off-niche quick-skip, niche watched longer).
   Keep the browse writes light (the browse may like, but obeys S2's write gate and caps).
5. Keep the times: pre-browse 3-5 min for the first app, 2-4 min for later apps, post-stay 3-5 min (owner).
6. Safety switch: put the new surface behind a setting (for example `browse_surface: reels|home` per platform),
   default the OLD behavior until step 7 passes. A broken browse must never stop a post: on any error, fall back
   to the old Home browse and log it.
7. Proof: unit tests and a fake (`--fake`) sitting. Then, if the phone lock is free, one dry-run rehearsal on
   vtubers (User 11) outside 05:30-10:00 WIB, no Post press. If it passes on all 3 apps, switch the default to the
   new surface and write the result in your task file. If the phone is not free, leave the default OLD and write
   the exact command for S7.

## Files you own
RobotApp: `robotapp/sitting.py` (browse parts only), `robotapp/engage.py`, a new browse-surface helper, their tests.
Do NOT edit: `robotapp/post/*` posting flow (the NFP session works there), `robotapp/warmup/*` (S1, S3),
ClipMaker files except `tools/phone_robot.py` upload_sandwich config if the switch needs it.

## Hard rules
- Phone: only vtubers in Android User 11. Never User 0 (except G2G), never another brand. GTA 6 Clips (`a71775cd...`) is
  off-limits. Take the robot phone lock (`robotapp lock`, AppData\LocalLow\PhoneLock); if it is held, wait, never break it.
  All adb work goes to a cheap subagent (Haiku) with a self-contained brief; the main model plans and writes code.
- No phone use and no dry run in 05:30-10:00 WIB. Never press Post/Share/Upload. Never solve a CAPTCHA (pause, NeedsHuman).
  Stop at 45 C phone heat.
- The morning posts at 06:00-10:00 WIB use this code from the main checkout. Run the full pytest before every push.
- Never read or print secrets, `.env`, tokens or passwords.
- Git: commit and push small steps to `main`. Stage by name, always `git commit -- <paths>` (sessions share one index).
  Conventional Commits. No AI attribution of any kind in commits (no Co-Authored-By line).
- Write to the owner in ASD-STE100 style (short, simple sentences). Address the owner as "Queen Hora".

## Handoff
Make `RobotApp/handoffs/warmup-fix-s5-browse.md` (<= 60 lines, the header format in HANDOFF.md) and add one line for it
under `## Active tasks` in `RobotApp/HANDOFF.md`. Update it after each step. When done: move lasting lessons to
`RobotApp/docs/decisions.md`, delete your task file and its line, and add a short "S5 done" note (commits, the switch
name and its default, what is left) under "Session plan" in `RobotApp/handoffs/warmup-research-gaps.md`.

## Done means
All 7 steps are done or have a written reason. Tests pass. Each gap id has a status in your final report:
fixed (commit), deliberate deviation, or left (why). Pushed to `main`.

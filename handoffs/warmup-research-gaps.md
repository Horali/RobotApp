# Warmup vs research gaps
Status: waiting
Needs user: confirm 3 open points (below), then ask for the S1 prompt
Updated: 2026-12-13 15:10
Agent: T3 Code, Claude Opus 5.5 (parent)
Touches: ClipMaker

## Goal and why
Make the warmup match Neon's research (`docs/research/warmup-recipes-2026.md`) before the new batch of brands.
Gap map: `docs/research/gap-map/README.md` (180 findings, ids like IG-SEARCH-2).

## Owner decisions (2026-12-13)
- New plans are for the NEW brand batch only. Old accounts keep their old rows (intended). vtubers = test brand
  for dry runs and warmup tests.
- One warmup session per day only (no 2-3 split). Treat ALL-TIME / IG-SESSION / TT-TIME as deliberate deviation.
- Fix: off-niche skip rate, 70-80% watched before like/save, all first-post gates, one profile field per day,
  search on all apps.
- Drop: YouTube Google Search/Maps/Gmail steps (YT-GOOGLE-1..3).

## Session plan (prompts not written yet; owner asks for them one by one)
- S1 Plan foundation (ClipMaker warmup_db + presets, RobotApp profile_setup.py): new enrollments get the current
  preset with a version stamp; clear plan names; first post on the `post: true` day (TT-PLAN-2); one session/day
  rule; drop Google steps; IG post-login settle (IG-PLAN-4); one profile field per day reaches the phone
  (IG-PROFILE-1/4/7, YT-SETUP-1); re-enroll vtubers on the new plan.
- S2 Watch and actions (RobotApp warmup/plan.py, base.py, runner engage code): skip 30-40% off-niche, rewatch,
  creator-list niche detection, watch-% estimate, 70-80% before like/save, 15 writes/session cap, 1 comment/session,
  delays between actions.
- S3 Search (RobotApp runners search code + ClipMaker personas): IG creator name -> profile -> Reels; TikTok
  search fix + creator path; YouTube long-form share. Live proof on vtubers.
- S4 Gates (RobotApp + ClipMaker graduation/launch): IG Like-Stick, niche-feed, Account Status; TT Account Check,
  FYP min samples, Like-Stick needs data; YT feed 70%. Fail blocks the first post; unreadable asks on Telegram.
- S5 Posting browse (RobotApp sitting.py, engage.py): IG Reels tab + niche skip, TT For You check. Keep 3-5 min.
- S6 Recovery, cadence, environment (ClipMaker phone_posts.py, warmup_db recovery): ALL-REC, IG/TT/YT-POST,
  ALL-ENV / TT-ENV for new brands.
- S7 Final proof: full fake run, live vtubers dry runs, a fresh Sol re-audit of every gap id, update the gap map.
- Order: S1 + S2 in parallel -> S3 (+ S5 and S6 in parallel) -> S4 -> S7.

## Open points for the owner
1. Instagram Stories / Highlights / grid photo: drop them too?
2. Instagram posting browse: Reels tab (planned) or Home?
3. New brands warm up on the phone only? (Then the Chameleon browser worker gaps IG-DESKTOP / TT-BROWSER are out of scope.)

## Decisions and lessons (keep)
- Preset edits do not reach enrolled accounts: `warmup_days` rows are copied at enrollment
  (`ClipMaker/warmup_db.py enroll_profile/resolve_day_targets`).
- Posting browse (`sitting.py` + `engage.py`) is separate from nightly warmup (`robotapp/warmup/*`).
- Native apps do not show playback progress for short videos: "watched %" on the phone is an estimate.

## Where to look
- Brief: `docs/briefs/warmup-gap-map-brief.md`. Map: `docs/research/gap-map/README.md`.

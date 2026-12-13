# Warmup vs research gaps
Status: active
Needs user: no
Updated: 2026-12-13 18:15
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
- Drop: YouTube Google Search/Maps/Gmail steps (YT-GOOGLE-1..3) and IG Stories / Highlights / grid photo (IG-PROFILE-5/6).
- IG posting browse uses the Reels tab with niche skips.
- Scope is BOTH phone (RobotApp) and laptop (Chameleon browser workers in ClipMaker); dry runs cover both.
- Search method (research gives only counts: TT 1-2 searches/day watch top 3-5; IG 1/day; it is silent on how):
  "seed and steer". Seeds per brand = main streamer handle + 2-3 clip/fan pages + related creators (from
  ClipMaker presets/streamers/*.json + persona). Seed: search the creator NAME, open the profile, watch 3-5 of its
  videos in full (no writes on day 1). Steer: go to Reels/FYP/Shorts, watch niche in full and engage per day plan,
  quick-skip off-niche. Re-seed after about 5 off-niche in a row. The laptop IG worker already does a version
  (seed reel + DEEP_DIVE_REELS 3-4 + OFF_STREAK_SEARCH 6); the phone has no profile path yet.

## Session plan (owner 17:20: start them; normal = Sonnet high, high importance = Opus medium, S3 = Neon orchestrator + /delusional)
- Wave 1 started 2026-12-13 17:25: S1 + S2 (Opus medium). Briefs: `docs/briefs/warmup-fix-s1-plan.md`, `warmup-fix-s2-watch.md`.
  The parent thread starts Wave 2 (S3 Neon, S5 + S6 Sonnet high) when both report done.
  Wave 2a started after S2 done: S3 (Neon orchestrator, /goal) + S5 (Sonnet high, brief `docs/briefs/warmup-fix-s5-browse.md`).
  S6 started after S1 done (Sonnet high, brief `docs/briefs/warmup-fix-s6-recovery.md`). S3 prompt: `docs/briefs/warmup-fix-s3-goal-prompt.md` (Neon orchestrator, branch explore/warmup-seed-steer, tag [SST]).
- S1 Plan foundation (ClipMaker warmup_db + presets, RobotApp profile_setup.py): new enrollments get the current
  preset with a version stamp; clear plan names; first post on the `post: true` day (TT-PLAN-2); one session/day
  rule; drop Google steps; IG post-login settle (IG-PLAN-4); one profile field per day reaches the phone
  (IG-PROFILE-1/4/7, YT-SETUP-1); re-enroll vtubers on the new plan.
- S2 Watch and actions (RobotApp warmup/plan.py, base.py, runner engage code): skip 30-40% off-niche, rewatch,
  creator-list niche detection, watch-% estimate, 70-80% before like/save, 15 writes/session cap, 1 comment/session,
  delays between actions.
- S3 Search, phone (RobotApp runners search code + ClipMaker personas/seeds): seed-and-steer on IG, TikTok
  (fix the search button) and YouTube (more long-form). Seed list per brand. Live proof on vtubers.
- S4 Gates (RobotApp + ClipMaker graduation/launch): IG Like-Stick, niche-feed, Account Status; TT Account Check,
  FYP min samples, Like-Stick needs data; YT feed 70%. Fail blocks the first post; unreadable asks on Telegram.
- S5 Posting browse (RobotApp sitting.py, engage.py): IG Reels tab + niche skip, TT For You check. Keep 3-5 min.
- S6 Recovery, cadence, environment (ClipMaker phone_posts.py, warmup_db recovery): ALL-REC, IG/TT/YT-POST,
  ALL-ENV / TT-ENV for new brands.
- S8 Laptop parity (ClipMaker warmup_worker*.py, Chameleon): same rules as S1-S4 in the browser workers
  (IG-DESKTOP, TT-BROWSER, YouTube worker): skip rate, watch-% from real playback, write caps, seed-and-steer,
  one field per day, gates where the web shows them. Shared numbers come from one place.
- S7 Final proof: full fake run, live vtubers dry runs on phone AND laptop, a fresh Sol re-audit of every gap id,
  update the gap map.
- S2 done (2026-12-13): commits `5656323` `8e180c3` `e306a1c` `c223cbe` `1e11386`. For S3: `robotapp.warmup.is_niche(text, brand)`,
  `niche_terms(brand)`, `seed_creators(brand)` (`creators.py`; brand = id, 8-hex key or name), numbers in `warmup/rules.py`,
  write gate `WarmupSessionDriver.can_write()`. Fan-page handles empty: S3 fills them after a traced live search.
  Left: preset day totals (S1), YT long-form video count (S3), off-niche top-up/re-seed (S3), TT copy-link/LIVE and
  YT Watch Later (new UI, no offline proof), posting browse (S5), laptop workers (S8). Lessons: `docs/decisions.md`.
- S1 done (2026-12-13): ClipMaker `718243c` `9e35fd8` `5cd499a` `c43652e` `4a3ba36` `ea144aa` `bd31c35`, RobotApp `b49f905`. Stamped plans (`plan_name` =
  preset id, `plan_version`); first post on the first `post: true` day; one session per WIB day (40 min phone cap);
  IG settle 12-24 h after `first_login_at`; one profile field a night (`phone_warmup.plan_setup_field`, robot
  `max_fields`); Google/Story/grid/Creator steps dropped; preset days fit 15 writes + 1 comment. New rules apply to
  stamped plans only. vtubers re-planned (IG mvp 6d, TT lean 5d, YT aged 5d; IG still paused on checkpoint #11).
  Left: browser worker 40-min cap + one field + calm (S8),
  YT channel creation/country/banner by hand, no 14-day edit freeze code. Lessons: ClipMaker `docs/decisions.md`.
  RESTART NEEDED: the Chameleon bridge and ClipMaker `ui_background.py` still run the old code (started 12-13
  01:59/06:19); restart them before 2026-12-15 00:00 WIB (vtubers day 2, first profile field).
- S3 partial (offline done, live pending charger, 2026-12-13): Draft PR `#12` (`explore/warmup-seed-steer`, `30f6499`..`ae9d02c`), full pytest pass (`834` tests), `seedbench --n 20` `79.5-82.5%` niche, `9/9` replays, `--mode build|live|history`, OCR fallback, 2 YT long-form + 2 Shorts; live targets await Infinix charger (`192.168.1.8:5555`, `0%`, IG `#11` paused).
- Order: S1 + S2 in parallel -> S3 + S5 + S6 in parallel -> S4 + S8 in parallel -> S7. Total 8 sessions.

## Decisions and lessons (keep)
- Preset edits do not reach enrolled accounts: `warmup_days` rows are copied at enrollment
  (`ClipMaker/warmup_db.py enroll_profile/resolve_day_targets`).
- Posting browse (`sitting.py` + `engage.py`) is separate from nightly warmup (`robotapp/warmup/*`).
- Native apps do not show playback progress for short videos: "watched %" on the phone is an estimate.

## Where to look
- Brief: `docs/briefs/warmup-gap-map-brief.md`. Map: `docs/research/gap-map/README.md`.

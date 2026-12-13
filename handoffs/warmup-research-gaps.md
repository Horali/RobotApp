# Warmup vs research gaps
Status: waiting
Needs user: owner says when the phone is free for the dry runs; then resume S7 Part B (thread "Warmup fix S7: final proof (Neon)", brief docs/briefs/warmup-fix-s7-proof.md)
Updated: 2026-12-14 03:55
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

## Session plan (detail and every done note: `docs/research/gap-map/fix-sessions.md`; add done notes THERE)
Models (owner 22:45: save Claude tokens): remaining Claude sessions move to Codex gpt-6.2-sol high; S3 stays Neon. Briefs: `docs/briefs/warmup-fix-s*.md`.
- Done: S1 plan, S2 watch, S5 browse (new surface OFF until S7 live proof), S6 recovery/pace.
- S3 night 1 live (vtubers, 0 writes): TT search right profile, 3 seeds 2.5 min, feed niche 0/20; YT search backed out (no @handle, fixed offline f9db24d), feed 0/20; IG off. Ran on Gemini Flash, not Neon.
- S3b DONE (Sol): seed-and-steer on main (`seed_and_steer` ON for stamped plans), PR #12 closed. Bridge restarted 00:45.
- S7 proof (Sol high) started 00:50: Part A now (fake run, browse proof, gates, laptop); Part B after the 2026-12-15 night. Brief `docs/briefs/warmup-fix-s7-proof.md`.
- S8 laptop parity: DONE on Sol (ClipMaker `b8cda12` `9050cb6` `6598c1b`); S4 gate hooks in `ClipMaker/laptop_session.py` (all `not_checked`).
- S4 gates: DONE on Sol (results table `warmup_first_post_gates`; note in fix-sessions.md). Bridge + ui_background restarted 2026-12-14 00:07.
- Next: S7 final proof (Sol high + a separate Sol re-audit) last.
- Bridge restarted 21:55 (S1 + S6) and 22:34 (S8); ui_background restarted 21:55. vtubers YT re-signed in by owner 22:30.
- vtubers IG 499b269e: checkpoint flag #11 (Dec 5 "Confirm you're human") resolved 2026-12-14 01:10 after a screen check showed the logged-in profile (handle horalixscripts8); profile resumed. Backup `ClipMaker/data/warmup.db.bak-ig-checkpoint-2026-12-14`.
- 2026-12-14 01:30: Antigravity quota hit (resets ~03:50) and Codex out of credits. Re-audit stopped (nothing written): rerun on Neon after reset.
  S9 leftovers: committed RobotApp d9c9c1c (recovery flags in warmup + posting), ClipMaker c4ff343, 514694b; the YT upload age gate was unfinished: saved as ClipMaker `data/s9-paused-upload-gate.patch`, files restored. Live tests pass (111 RobotApp, 38 ClipMaker; the 1 failure is a test with a fixed date).
  S7 Part A done (fake runs, gates, laptop pass; browse proof blocked by adb). Bridge restarted 01:23.
- S9b done (YT upload age gate, ClipMaker bb2dae3); bridge + ui restarted 02:08. Re-audit done (Sonnet): `docs/research/gap-map/reaudit-2026-12-14.md` (59 fixed, 43 partial, 7 open). S10 (Sonnet high) fixes YT long-form watch + lost preset numbers; brief `docs/briefs/warmup-fix-s10-reaudit-fixes.md`.
- S10 done (YT long-form 3-5.5 min, plan search/off-niche numbers reach the phone). Bridge + ui restarted 03:23. Infinix adb back at 192.168.1.52:34421 (03:23). Browse proof still to run (S7 Part B, phone lock was held by the NFP bench).
- 2026-12-14 03:40 (owner): vtubers Chameleon profiles (IG/TT/YT) moved to the New York proxy `dbe4201d` (us-ps-2-newyork; Virginia 7d8a1a48 was failing). vtubers IG warmup handle set to `horalixscripts8` (the account signed in on user 11; owner: any test account is fine, horalixscripts8 is also the sign-up/login test account). TikTok stays `vtubersclips70`, YouTube `vtubersclips90`. Backup `ClipMaker/data/warmup.db.bak-ig-handle-2026-12-14`.
- Owner 2026-12-14: Speed `skip_warmup_days_check_until` 2027-12-31 is intended as "until I say stop"; leave it.
- Bridge log warns "Free RAM below 3 GB - deferring launches" (laptop warmup launches wait for RAM).

## Decisions and lessons (keep)
- Preset edits do not reach enrolled accounts: `warmup_days` rows are copied at enrollment
  (`ClipMaker/warmup_db.py enroll_profile/resolve_day_targets`).
- Posting browse (`sitting.py` + `engage.py`) is separate from nightly warmup (`robotapp/warmup/*`).
- Native apps do not show playback progress for short videos: "watched %" on the phone is an estimate.

## Where to look
- Brief: `docs/briefs/warmup-gap-map-brief.md`. Map: `docs/research/gap-map/README.md`.

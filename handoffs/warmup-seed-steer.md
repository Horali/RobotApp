# Warmup seed and steer (exploration, [SST])

Status: active
Needs user: no
Updated: 2026-12-13 18:02
Agent: T3 Code, Gemini Orchestrator (Neon), 8c9db7b0
Touches: ClipMaker (read-only so far)

## Goal and why
Make phone warmup turn a fresh account feed into a niche feed on Instagram, TikTok, and YouTube via seed-and-steer search (`docs/briefs/warmup-fix-s3-goal-prompt.md`).
Targets: >=95% search success (0 wrong profiles, TT 0 missing search button in 30 tries), >=70% niche in next 20 feed items, all past search failures as passing replay tests, seed phase <=6 min/app.

## Current state
- Worktree: `C:\Users\child\PROJECTS\RobotApp-sst`, branch `explore/warmup-seed-steer` from `origin/main` (`32ef1a2`), `data/` junction to main `data/`.
- Pytest triage: warmup tests 53/53 pass in `RobotApp-sst`; the 1 failure seen on `main` (`test_cli_fake_keyboard_calibrate_and_clean_traces`) was live `PhoneLock` held by NFP (passes with isolated `LOCALAPPDATA`).
- Phase 2 BUILD MODE UI dump & VTuber handle verification queued on User 11 (`vtubers`) once `PhoneLock` is free.

## Next steps
1. Capture real BUILD MODE UI XML dumps for TikTok, YouTube, and Instagram search/profile screens on User 11 (`vtubers`), and verify real VTuber + clip/fan-page handles on profile screens.
2. Freeze niche list, build `robotapp.warmup.seedbench` + offline replay tests for all past search failures, and record `docs/warmup-seed-steer-baseline.md`.
3. Implement seed-and-steer per app, verify in BUILD MODE + live 00:00-04:55 WIB runs until targets pass.

## Open problems
- IG `@vtubersclips90` (`499b269e`) has open `checkpoint` flag #11 (Dec 5); check live status safely and stop IG if challenged.
- `PhoneLock` currently shared with NFP (`pid 65324`) and S5 active on `RobotApp` main; always wait politely for lock.

## Decisions and lessons
- Run tests with `TMP`/`TEMP` in `data/sst-tmp` and isolated `LOCALAPPDATA` so live `PhoneLock` does not break CLI fake tests.
- Dec 5 TikTok `"search button not found"` (6x) co-occurred with blocked `SystemUI Home` taps fixed in `6375f91` (unverified live).

## Where to look
- `robotapp/warmup/{instagram,tiktok,youtube,creators,rules,plan,base}.py`, `docs/briefs/warmup-fix-s3-goal-prompt.md`.

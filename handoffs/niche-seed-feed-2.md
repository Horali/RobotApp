# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 14:47 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main `8d37d0a` (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers build probes are allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `ebb9e4a`. Local HEAD is `9b6a069`; `c507a2b` and `9b6a069` are local only.
- Baseline `7e4d9a3` (Gemini Neon ultra) built whole-session replay and baseline. Numbers are simulator estimates, never observed live. 46 folders (17 niche + 2 main_nichebench + 27 S11 failures/guards) and 9 separate legacy cases. 19 reports: recorded `t=step name=search` 6/6/6 (IG/TT/YT); event full watches 11/5/0; partial 0/1/0; YT `r2_yt` missed result. No motion evidence.
- Red regressions `1b71c8f` (Gemini Neon _3): 4 tests. Fixes `7bd8dd4` + `510bf2c` (OpenCode DeepSeek high) are 38 green.
- Launcher checks (OpenCode DeepSeek high): 8 guard checks pass. ClipMaker warmup gates: 22 pass.
- Guard change `8af1a55` (Gemini Hydrogen _2). Revision `_2` pending: keep main read-only, worktree ledger, deadline after account verification, no searches on feed-only.
- Audits: OpenCode Luna counted 19 reports. OpenCode DeepSeek transition audit found wrong-row, query, filter and feed-state risks.
- Playback proof `ebb9e4a` (Gemini Neon _2): 17 playback + 37 score tests green. Crop hash fix `c507a2b` (OpenCode DeepSeek high): 2 failed -> 19 pass.
- Playback review (Astra codex_pro3 medium): blocked on 3 items: guard stop swallowed, raw temp capture, missing app checks. Fix pending (Gemini Neon ultra).
- TikTok `9b6a069` (Gemini Neon ultra): third watch cut at 18.32 s -> 3 x 38 s full watches. Simulated 10 watches per 1 search. 209 related tests pass.
- IG regression fix is green in progress (uncommitted). Both YT regressions are still red.
- No live proof yet. Phone preflight at 14:22 WIB (Luna): USB, Infinix User 0, battery 55%, 36.4 C, lock released. No live probe ran.

## Next steps
1. Finish and commit the IG regression fix. Then fix both YT regressions red -> green.
2. Apply guard revision `_2`: main read-only, worktree ledger, deadline after account verification, no searches on feed-only.
3. Fix the 3 review items: playback guard stop, raw temp capture, missing app checks.
4. Re-run replay and tests. Do not treat simulated metrics as live.
5. Run live diagnostics with active safeguards. Log every search. Then seek live 3/3 proof per app with 2+ creators, verified playback, >= 90% share and >= 10 niche watches per search.
6. Define the nightly eligible organic feed metric. Keep ClipMaker read-only and first-post checks separate.

## Open problems / coverage risks
- No motion evidence yet. Playback proof is not proven on the phone.
- Both YouTube regressions are still red. IG fix is uncommitted.
- Two S11 dirs are empty. S11 has only 3 PNG. No TikTok postland capture. YT captures are thin. S11 DBs have 0 rows. Loose `.log` files sit outside run dirs.
- Raw temp capture and swallowed guard stop are open review blockers.

## Decisions and lessons
- Simulated metrics are never live evidence.
- Measure first.
- Keep active safeguards, phone heat, posting window and other hard guards.
- Keep main and ClipMaker untouched.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `docs/niche-seed-feed-2-report.md`, `docs/niche-seed-feed-2-baseline.md`
- `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tests/test_nsf2_metrics.py`, `tests/test_nsf2_playback_proof.py`, `tests/test_nsf2_probe_controls.py`

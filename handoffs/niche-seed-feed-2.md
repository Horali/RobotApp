# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 15:30 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers build probes are allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `9c02b48`. Local HEAD is `c5e4b59` (replay counters, unpushed). No push or merge now. Old doc revision `7a249a1` is superseded; actual baseline `7e4d9a3` data is preserved.
- Baseline `7e4d9a3` (Gemini Neon ultra): simulator estimates only, never live. Actual baseline: 46 folders (17 niche + 2 main_nichebench + 27 S11 failures/guards), 9 separate legacy cases. 19 reports: recorded `t=step name=search` 6/6/6 (IG/TT/YT); event full watches 11/5/0; partial 0/1/0; YT `r2_yt` missed result. No motion evidence.
- Earlier wins: red regressions `1b71c8f`; fixes `7bd8dd4` + `510bf2c` 38 green; launcher 8 guard checks pass; 22 ClipMaker warmup gates pass; metric `2044cde` + `2be0e2f` 37 green; playback `ebb9e4a` 17 + 37 green; crop hash `c507a2b` 2 failed -> 19 pass; TikTok timing `9b6a069` 3 x 38 s, simulated 10 watches/1 search, 209 related pass.
- Guard change `8af1a55` revision `_2` landed in `f93d637` (Gemini Neon _2): worktree ledger, feed-only, opt-in long sessions, deadline after account verification, no searches on feed-only. Controls 4 failed -> 71 passed. Read-only main status `RobotApp/data/status.json` is the correct path (`ClipMaker/tools/phone_robot.py:45`).
- IG `90f41ad` (Gemini Neon _3): `for_you` red -> Accounts, short-list miss green, exact-handle query, opt-in long session. 11 focused, 69 related, 8 replay pass. Simulated 1 search: 10+ reels 1 profile or 6+4. Simulated only.
- Playback privacy `41120a1` (Gemini Neon ultra): guards capture in memory, TT stable IDs. 17 red -> 85 green + 15 transport pass.
- YT fix `a09c9ea` (Gemini Neon _3): 2 YT red -> 2 pass; 35 pass incl all 4 regressions; 40 related. 84 s video-card decision and duplicate unlabeled Litho geometry guarded. Offline synthetic: 10+ exact creator Shorts on one search. GuardedScreen rejects unlabeled tiles in real probe; visible channel-first route kept. Simulated only.
- USB pin `26f1384` (Gemini Neon ultra): USB pin/identity module. 24 new + 15 existing = 39 pass. Integration pending.
- Playback credit `9c02b48` (Gemini Neon _2): missing/late events, ledger and stable IDs, `nsf2_verified_count` read-only callback. 10 red -> 113 pass.
- Docs `2107d9b` (OpenCode). Reviews (Astra codex_pro3): `f93d637` flagged TT feed return before exact handle check, possible wireless retry, missing zero-search assertion. `41120a1` flagged missing midpoint identity, crop destination + User 11/app, unguarded capture retry, stable ID.
- No live claim: phone preflight at 14:22 WIB (OpenCode Luna) USB, Infinix User 0, 55%, 36.4 C, lock released. No live probe ran. Plan Day 4 unconfirmed. Nightly audit: ClipMaker omits `--sample-feed-niche`.

## Next steps
1. Finish USB pin integration and re-run tests and replay after all fixes.
2. Run live diagnostics with safeguards. Log every search. Seek 3 consecutive scored attempts per app with 2+ creators, verified playback, >= 90% share, >= 10 niche watches per search.
3. Keep search-free diagnostics separate from scored attempts. Count unique verified playback after actual ledger reservation.
4. Define nightly eligible organic feed metric with source and date. Keep ClipMaker read-only and first-post checks separate.

## Open problems / coverage risks
- No live proof and no motion evidence yet. Playback proof is not proven on the phone.
- USB pin module integration pending. Open review items remain open.
- Two S11 dirs are empty. S11 has only 3 PNG. No TikTok postland capture. YT captures are thin. S11 DBs have 0 rows. Loose `.log` files sit outside run dirs.

## Decisions and lessons
- Simulated metrics are never live evidence. Keep actual baseline `7e4d9a3` numbers unchanged.
- Keep actual evidence, every failure, stop conditions, and all hard guards. Agent quota unavailable.
- Keep main and ClipMaker untouched. Old `7a249a1` doc revision is superseded.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `docs/niche-seed-feed-2-report.md`, `docs/niche-seed-feed-2-baseline.md`
- `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tools/nsf2_replay.py`, `tests/test_nsf2_*.py`

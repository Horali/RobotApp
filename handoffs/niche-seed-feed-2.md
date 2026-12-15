# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 14:53 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers build probes are allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `41120a1`. Local HEAD is `41120a1`. No push or merge now. Old doc revision `7a249a1` is superseded; actual baseline `7e4d9a3` data is preserved.
- Baseline `7e4d9a3` (Gemini Neon ultra): simulator estimates only, never live. Actual baseline: 46 folders (17 niche + 2 main_nichebench + 27 S11 failures/guards), 9 separate legacy cases. 19 reports: recorded `t=step name=search` 6/6/6 (IG/TT/YT); event full watches 11/5/0; partial 0/1/0; YT `r2_yt` missed result. No motion evidence.
- Earlier wins: red regressions `1b71c8f`; fixes `7bd8dd4` + `510bf2c` 38 green; launcher 8 guard checks pass; 22 ClipMaker warmup gates pass; metric `2044cde` + `2be0e2f` 37 green; playback `ebb9e4a` 17 + 37 green; crop hash `c507a2b` 2 failed -> 19 pass; TikTok timing `9b6a069` 3 x 38 s, simulated 10 watches/1 search, 209 related pass.
- Guard change `8af1a55` revision `_2` landed in `f93d637` (Gemini Neon _2): worktree ledger, feed-only, opt-in long sessions, deadline after account verification, no searches on feed-only. Controls 4 failed -> 71 passed. Read-only main status `RobotApp/data/status.json` is the correct path (`ClipMaker/tools/phone_robot.py:45`).
- IG `90f41ad` (Gemini Neon _3): `for_you` red -> Accounts, short-list miss green, exact-handle query, opt-in long session. 11 focused, 69 related, 8 replay pass. Simulated 1 search: 10+ reels 1 profile or 6+4. Simulated only.
- Playback privacy `41120a1` (Gemini Neon ultra): guards capture in memory, TT stable IDs. 17 red -> 85 green + 15 transport pass.
- Reviews (Astra codex_pro3): static re-review of `f93d637` flagged TT returns to feed before exact handle check, possible wireless retry, missing actual zero-search assertion. Review of `41120a1` flagged missing midpoint identity, enforce crop destination and User 11/app, no unguarded capture retry, stable ID need.
- Pending fixes are split between Gemini accounts on distinct files (`youtube.py`, `search_stream.py`, `nsf2_replay.py`, new `tests/test_nsf2_recorded.py`). Uncommitted; no verified test output yet. Both YT regressions stay red until they land.
- No live claim: phone preflight at 14:22 WIB (OpenCode Luna) USB, Infinix User 0, 55%, 36.4 C, lock released. No live probe ran. Nightly audit: ClipMaker omits `--sample-feed-niche`; plan measures eligible distinct organic feed items already read.

## Next steps
1. Land pending YT/replay fixes on distinct Gemini account files. Record rework and test output.
2. Fix review items: TT exact handle check before feed return, actual zero-search assertion, wireless retry, midpoint identity, crop destination + User 11/app enforcement, no unguarded capture retry, stable IDs.
3. Re-run tests and replay after fixes. Do not treat simulated metrics as live.
4. Run live diagnostics with safeguards. Log every search. Seek live 3/3 proof per app with 2+ creators, verified playback, >= 90% share, >= 10 niche watches per search.
5. Define nightly eligible organic feed metric. Keep ClipMaker read-only and first-post checks separate.

## Open problems / coverage risks
- No live proof and no motion evidence yet. Playback proof is not proven on the phone.
- Both YT regressions remain red. Pending fixes are uncommitted.
- Open review items: TT feed return before exact handle check, possible wireless retry, zero-search assertion, midpoint identity, crop destination + User11/app, unguarded capture retry, stable ID.
- Two S11 dirs are empty. S11 has only 3 PNG. No TikTok postland capture. YT captures are thin. S11 DBs have 0 rows. Loose `.log` files sit outside run dirs.

## Decisions and lessons
- Simulated metrics are never live evidence. Keep actual baseline `7e4d9a3` numbers unchanged.
- Measure first. Keep active safeguards, phone heat, posting window and other hard guards.
- Keep main and ClipMaker untouched.
- Agent quota is unavailable; no quota telemetry. Old `7a249a1` doc revision is superseded.
- Discard the obsolete static audit policy conclusion; use the new directive.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `docs/niche-seed-feed-2-report.md`, `docs/niche-seed-feed-2-baseline.md`
- `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tests/test_nsf2_metrics.py`, `tests/test_nsf2_playback_proof.py`, `tests/test_nsf2_probe_controls.py`, `tests/test_nsf2_instagram.py`, `tests/test_nsf2_capture_safety.py`

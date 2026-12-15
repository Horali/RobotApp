# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 15:40 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers build probes are allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `733ae6a`. Local HEAD is `4c6e5da` (nightly organic feed, unpushed). No push or merge now. Old doc revision `7a249a1` is superseded.
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc. Original tables preserved. Correction `c5e4b59`: 23 observed + 23 hybrid + 9 modeled = 55. All replay numbers are estimates, never live.
- Recorded counters `c5e4b59` (OpenCode DeepSeek high): 5 red -> 13 green. 19 runs: recorded search attempts 6/6/6 IG/TT/YT; full logged watches IG 11, TT 5, YT 0; partial TT 1. Zero motion-verifiable. No invented S11 credit.
- Guarded proof `733ae6a` (Gemini Neon _3): 12 failed + 93 passed -> 106 pass. 3-point player checks incl midpoint. Local data/nichebench only. No recapture retry after USB drop. User 11 and package guards.
- Interim full suite on mixed revision: 9 failed, 1389 passed, 0 skipped in 1026 s. Log: `C:\Users\child\PROJECTS\RobotApp-nsf2\data\nsf2-suite-first.txt` (ignored). 2 original YT, 3 old watch-screen fakes, 4 old probe fixtures; related focused suites passed later; full stable rerun required.
- Plan dates (OpenCode DeepSeek high, read-only immutable SQLite, vtubers filter): first pending IG Day 2, TT Day 1, YT Day 2. All Day 4 pending unscheduled. No WAL guarantee.
- Routes worth testing from old profile evidence: `r3_ig` `kobokanaeru` 3 logged; `r4_ig` `moonahoshinova` 3 logged; `r2_tt` `suisei_hosimati_hololive` 3 but window cutoff; `r5_tt` `hololive_official` 2 + partial; `r3_yt` `hololiveenglish` `write_guard` only; `r3b_yt` `ahoyvtuber` profile only, no watches.
- Earlier wins: red regressions `1b71c8f`; fixes `7bd8dd4` + `510bf2c` 38 green; guard checks 8 + 22 ClipMaker gates; metric `2044cde` + `2be0e2f` 37 green; playback `ebb9e4a` 17 + 37; crop hash `c507a2b` 2 failed -> 19 pass; TikTok `9b6a069` 3 x 38 s, 209 related; guard `f93d637` 4 failed -> 71 pass; IG `90f41ad` 11 + 69 + 8 pass; privacy `41120a1` 17 -> 85 + 15; YT `a09c9ea` 2 red -> 2 pass, 35 + 40 related; USB pin `26f1384` 39 pass (integration pending); playback credit `9c02b48` 10 red -> 113 pass.
- Reviews (Astra codex_pro3): open items include TT feed return before exact handle check, possible wireless retry, missing zero-search assertion, midpoint identity, crop destination + User 11/app, unguarded capture retry, stable ID. USB pin integration pending.
- No live claim: phone preflight only (USB, Infinix User 0, 55%, 36.4 C, lock released). No live NSF2 probe ran. Plan Day 4 pending. Nightly audit: ClipMaker omits `--sample-feed-niche`.

## Next steps
1. Run a full stable test suite rerun after all fixes and explain the 9 failures in `data/nsf2-suite-first.txt`.
2. Finish USB pin integration and close open review items.
3. Run live diagnostics with safeguards. Log every search. Seek 3 consecutive scored attempts per app with 2+ creators, verified playback, >= 90% share, >= 10 niche watches per search. Test the old routes above.
4. Keep search-free diagnostics separate from scored attempts. Define nightly eligible organic feed metric with source and date. Keep ClipMaker read-only.

## Open problems / coverage risks
- No live NSF2 proof and no motion-verifiable watch yet. Playback proof is not proven on the phone.
- Interim suite is on a mixed revision; 9 failures remain to rerun on a stable tree.
- Two S11 dirs empty. S11 has only 3 PNG, no TikTok postland capture, thin YT captures, DBs with 0 rows. Loose `.log` files sit outside run dirs.

## Decisions and lessons
- Simulated and hybrid metrics are never live evidence. Keep actual baseline `7e4d9a3` numbers and correction clear.
- Keep actual evidence, every failure, stop conditions, and all hard guards. Agent quota unavailable.
- Keep main and ClipMaker untouched. Never invent S11 credit.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `docs/niche-seed-feed-2-report.md`, `docs/niche-seed-feed-2-baseline.md`
- `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tools/nsf2_replay.py`, `tests/test_nsf2_*.py`
- Ignored suite log: `data/nsf2-suite-first.txt`

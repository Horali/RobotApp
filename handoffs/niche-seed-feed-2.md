# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 15:20 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers build probes allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `4c60d7a`. No push or merge now. Old doc revision `7a249a1` is superseded.
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc. Original tables preserved. Correction `c5e4b59`: 23 observed + 23 hybrid + 9 modeled = 55. All replay numbers are estimates, never live.
- Strict replay audit at isolated `f482498` snapshot (OpenCode DeepSeek high): exit 1, 14/55 pass (9/9 modeled pass; 41/46 real cases fail; seed_ok IG 2/12, TT 0/6, YT 0/11 incl hybrid prefixes; S11 24/27 fail). Historical 19 runs have zero motion verification. Sanitized summary `data/nsf2-audit/replay-audit-summary.json` (ignored). Snapshot is docs-only over `c5e4b59`; later code needs rerun.
- Recorded counters `c5e4b59` (OpenCode DeepSeek high): 5 red -> 13 green. 19 runs: recorded search attempts 6/6/6 IG/TT/YT; full logged watches IG 11, TT 5, YT 0; partial TT 1. Zero motion-verifiable. No invented S11 credit.
- Guarded proof `733ae6a` (Gemini Neon _3): 12 failed + 93 passed -> 106 pass. 3-point player checks incl midpoint. Local data/nichebench only. No recapture retry after USB drop. User 11 and package guards.
- Passive organic sample `4c6e5da` (Gemini Neon ultra): 129 pass. Nightly organic sample is not deployed.
- Live entry integration `ebbbcd5` (Gemini Neon _2): 18 red; DeepSeek fixture fix `c019bc8`: 4 fixture reds -> 130 green. Independent review `Neon _3` at `ebbbcd5` allowed both diagnostics at hashes `722b166`, `0b9384d`.
- YouTube guarded route `e75affd` (Gemini Neon ultra): 39 pass. `r3_yt` screen0030 allowed View Channel and blocked Subscribe; 0038 OCR hololiveEnglish; 0052 six safe Shorts tiles but no later player. `postland_yt_stream` screen0028 blank guard remains; helper pending integration.
- Local captures `4c60d7a` (Sonnet 5.5 high _3): 68 pass. New local captures are included automatically alongside history.
- Transition tests `98f45ef` (DeepSeek): 10 transition tests red, 1 positive. Verified continuation `0b71fdf`: 3 failed, 9 pass, 8 credits from 10. Fixes pending.
- Evidence auditor `710c932` (Sonnet 5.5 high ultra): 59 passed after 15 failures. Run `python tools/nsf2_evidence.py --strict`. VPN drops need a separate check.
- Independent selection experiment (Sonnet high _2, fresh history): no verified count calls in 18 simulations.
- Interim full suite on mixed revision: 9 failed, 1389 passed, 0 skipped in 1026 s. Log `data/nsf2-suite-first.txt` (ignored). 2 original YT, 3 old watch-screen fakes, 4 old probe fixtures. Related focused suites passed later; full stable rerun required.
- Plan dates (DeepSeek high, read-only immutable SQLite, vtubers filter): first pending IG Day 2, TT Day 1, YT Day 2. All Day 4 pending unscheduled. No WAL guarantee.
- Routes worth testing from old profile evidence: `r3_ig` `kobokanaeru` 3 logged; `r4_ig` `moonahoshinova` 3 logged; `r2_tt` `suisei_hosimati_hololive` 3 but window cutoff; `r5_tt` `hololive_official` 2 + partial; `r3_yt` `hololiveenglish` `write_guard` only; `r3b_yt` `ahoyvtuber` profile only, no watches.
- Earlier wins: red regressions `1b71c8f`; fixes `7bd8dd4` + `510bf2c` 38 green; guard checks 8 + 22 ClipMaker gates; metric `2044cde` + `2be0e2f` 37 green; playback `ebb9e4a` 17 + 37; crop hash `c507a2b` 2 failed -> 19 pass; TikTok `9b6a069` 3 x 38 s, 209 related; guard `f93d637` 4 failed -> 71 pass; IG `90f41ad` 11 + 69 + 8 pass; privacy `41120a1` 17 -> 85 + 15; YT `a09c9ea` 2 red -> 2 pass, 35 + 40 related; USB pin `26f1384` 39 pass; playback credit `9c02b48` 10 red -> 113 pass.
- Reviews (Astra codex_pro3) open items: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion, midpoint identity, crop destination + User 11/app, unguarded capture retry, stable ID.
- Live status: TT probe `nsf2_tt_pre1` at 15:08 WIB (Gemini Hydrogen _2) failed before lock with WinError5 on output folder; no phone or searches. New operator assigned. No live NSF2 probe ran. Plan Day 4 pending. Nightly audit: ClipMaker omits `--sample-feed-niche`.
- Antigravity Main Sonnet high quota stopped the replay unit. Gemini Neon ultra continues changes; uncommitted worktree edits exist. Two preexisting orphan IG ledger entries (14:00/14:20) in `data/sst-tmp/live_search_ledger.json` remain unresolved; preserve them.

## Next steps
1. Rerun strict replay audit on current code after Neon ultra changes. Fix real-case blockers: IG seed 2/12, TT 0/6, YT 0/11, S11 24/27 fail. Keep 9/9 modeled green.
2. Review and integrate YouTube route helper `e75affd`. Keep `postland_yt_stream` screen0028 blank guard. Capture a later player after screen0052 Shorts tiles.
3. Fix transition and verified continuation failures (`98f45ef`, `0b71fdf`); close open review items; explain the 9 failures in `data/nsf2-suite-first.txt`; run a full stable suite rerun.
4. Review and deploy passive organic sample `4c6e5da`; run `python tools/nsf2_evidence.py --strict`; check VPN drops separately.
5. Run live diagnostics with safeguards and new TT operator. Log every search. Seek 3 consecutive scored attempts per app with 2+ creators, verified playback, >= 90% share, >= 10 niche watches per search. Keep search-free diagnostics separate. Keep ClipMaker read-only.

## Open problems / coverage risks
- No live NSF2 proof and no motion-verifiable watch yet. Live entry is unproven. TT `nsf2_tt_pre1` failed before lock.
- Strict audit at `f482498`: 41/46 real fail, 14/55 pass; snapshot older than current code; rerun needed.
- YouTube route helper pending integration; 0052 six safe Shorts tiles have no later player; 0028 blank guard remains.
- Transition fixes pending: `98f45ef` 10 red + 1 positive; `0b71fdf` 3 failed, 9 pass (8 credits from 10).
- Two orphan IG ledger entries at 14:00/14:20 preexist this work; unresolved; preserve them.
- Organic sample `4c6e5da` is not deployed; VPN drops need a separate check. Interim suite is on a mixed revision; 9 failures remain to rerun on a stable tree.
- Two S11 dirs empty. S11 has only 3 PNG, no TikTok postland capture, thin YT captures, DBs with 0 rows. Loose `.log` files sit outside run dirs.

## Decisions and lessons
- Simulated and hybrid metrics are never live evidence. Keep actual baseline `7e4d9a3` numbers and correction clear.
- Keep actual evidence, every failure, stop conditions, all hard guards, prior evidence and ledger entries. Agent quota unavailable.
- Keep main and ClipMaker untouched. Never invent S11 credit. Never claim success before evidence.
- Orchestrator switched to Pro2. Use Sonnet high via Antigravity for moderate work, Neon for safety reviews, and a single final Astra review only. Antigravity Main quota stopped the replay unit; Neon ultra continuing changes.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`; `docs/niche-seed-feed-2-report.md`, `docs/niche-seed-feed-2-baseline.md`; `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tools/nsf2_replay.py`, `tools/nsf2_evidence.py`, `tools/nsf2_local.py`, `tests/test_nsf2_*.py`
- Ignored summary `data/nsf2-audit/replay-audit-summary.json`; ignored suite log `data/nsf2-suite-first.txt`

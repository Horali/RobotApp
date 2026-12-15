# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 14:30 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main `50fb3ab` (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers only build probes are allowed now. Any number and any duration. No daily search caps and no cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other guards.
- Build measurement first. No fixes before baseline replay. Live diagnostics are not final 3/3 proof.
- Inventory `a39f69d` (OpenCode DeepSeek high) recorded all 3 capture roots and schemas. No report yet. No live results yet. No PR.
- Metric `2044cde` (Hydrogen _2) added `tools/nsf2_metrics.py` and 26 passing tests in 0.13 s. Metric edge rework is pending OpenCode DeepSeek high.
- Phone preflight at 14:22 WIB (OpenCode Luna): USB, Infinix User 0, normal initial state, idle battery 55%, 36.4 C, lock released, no app used. No live probe has run.
- Static audit (Luna) found a shared ledger and a 6-minute code cap. It used obsolete round 1 scope. Discard its policy conclusion.
- Interim report: `docs/niche-seed-feed-2-report.md`.

## Next steps
1. Finish the whole-session fake-phone replay and baseline in `docs/niche-seed-feed-2-baseline.md` (pending Ultra Neon).
2. Add 4 red-then-green regression tests (pending Neon _3).
3. Add controls for replay scoring and metrics (pending Hydrogen _2).
4. Rework metric edge cases (pending OpenCode DeepSeek high).
5. Run live vtubers build probes only after the full replay passes. Log every search. Record every live step.
6. Seek final live 3/3 proof per app only with 2+ seed creators, verified playback and >= 90% niche watch share.

## Open problems / coverage risks
- Matching metadata through sleep alone cannot prove playback. Playback evidence is still missing.
- Two S11 dirs are empty (`tt-health-baseline`, `tt-health-ocr-s11d`).
- No screenshots in either nichebench root. Only 3 PNG in s11.
- Postland covers only IG and YT. No TikTok postland capture.
- YT has the fewest nichebench runs, and per-app coverage is uneven.
- S11 DBs have no job or journal rows. Loose `.log` files sit outside run dirs.

## Decisions and lessons
- Measure first: no code fixes before baseline replay numbers exist.
- Live diagnostics are separate from final 3/3 proof.
- Discard round 1 policy limits for vtubers probes. Keep phone heat, posting window and other hard guards.
- Keep main and ClipMaker untouched.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `docs/niche-seed-feed-2-report.md`
- `../../../PROJECTS/RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tests/test_nsf2_metrics.py`

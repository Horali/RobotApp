# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 14:31 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main `8d37d0a` (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, and `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: live diagnostics are now allowed with active safeguards. vtubers only build probes are allowed now, any number and any duration. No daily search caps and no cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other guards.
- Build measurement first. No fixes before baseline replay. Live diagnostics are not final 3/3 proof.
- Inventory `a39f69d` (OpenCode DeepSeek high) recorded all 3 capture roots and schemas. No live results yet.
- Draft PR https://github.com/Horali/RobotApp/pull/13 at head `2be0e2f`.
- Metric `2044cde` (Hydrogen _2) added `tools/nsf2_metrics.py` with 26 passing tests. Edge rework `2be0e2f` (OpenCode DeepSeek high) fixed pre-search duplicates, conflicting labels and exact threshold. 37 metric tests green after 11 failed.
- Guard change `8af1a55` (Gemini Hydrogen _2): 49 targeted passed, 4 integration failures (2 idle status fixtures + 2 CLI compatibility) in concurrent work pending.
- Guard review (Astra codex_pro3 medium): blocked pending main status recheck before setup actions, account-scoped extension, safe cutoff/cleanup tests.
- Status path: `ClipMaker/tools/phone_robot.py:45` confirms `RobotApp/data/status.json` is correct.
- Nightly audit (OpenCode Luna): no code change. ClipMaker caller omits `--sample-feed-niche`. Plan: measure eligible distinct organic feed items already read. Keep first-post checks separate and ClipMaker read-only.
- Current playback proof work: Gemini Neon _2. Baseline and red tests pending.
- Phone preflight at 14:22 WIB (OpenCode Luna): USB, Infinix User 0, normal initial state, idle battery 55%, 36.4 C, lock released, no app used. No live probe has run.
- Static audit (Luna) found a shared ledger and a 6-minute code cap. It used obsolete round 1 scope. Discard its policy conclusion.
- Interim report: `docs/niche-seed-feed-2-report.md`.

## Next steps
1. Finish whole-session fake-phone playback proof, baseline and red-then-green tests (Gemini Neon _2).
2. Resolve the 4 guard integration failures and the three review items before live setup actions.
3. Add live diagnostics only with active safeguards and recorded steps. Log every search.
4. Seek final live 3/3 proof per app only after the full replay passes, with 2+ seed creators, verified playback and >= 90% niche watch share.
5. Define the nightly eligible organic feed metric without changing ClipMaker or mixing first-post checks.

## Open problems / coverage risks
- Matching metadata through sleep alone cannot prove playback. Playback evidence is still missing.
- Two S11 dirs are empty (`tt-health-baseline`, `tt-health-ocr-s11d`). S11 has only 3 PNG, so OCR and geometry replay is thin for empty Litho trees.
- Postland covers only IG and YT. No TikTok postland capture.
- YT has the fewest nichebench runs, and per-app coverage is uneven.
- S11 DBs have no job or journal rows. Loose `.log` files sit outside run dirs.

## Decisions and lessons
- Measure first: no code fixes before baseline replay numbers exist.
- Live diagnostics are separate from final 3/3 proof after replay.
- Discard round 1 policy limits for vtubers probes. Keep active safeguards, phone heat, posting window and other hard guards.
- Keep main and ClipMaker untouched.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `docs/niche-seed-feed-2-report.md`
- `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tests/test_nsf2_metrics.py`, `tests/test_nsf2_probe_controls.py`

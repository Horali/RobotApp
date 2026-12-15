# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 14:22 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main `50fb3ab` (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches: `seed_ok` 100% offline on every capture, live 3/3 passes per app (2+ creators), `niche_watches_per_search` >= 10 live at >= 90% niche watch share, feed_niche printed nightly toward >= 70% by Day 4. Measure first, fixes later.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2` at base `48338a2` (`48338a2fd892c4d9a5d01ee11b93d509a0240084`). Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`.
- Assignment: Gemini Ultra Neon builds first whole-session replay and baseline; Gemini _2 Hydrogen works on scoring. No fixes before the measure; no live probes before the full replay passes.
- Read-only inventory (safe names/schema only, values not read):
  - `RobotApp-niche\data\nichebench`: 17 runs, 1,144 files = 1,110 screen JSON (IG 6 runs/321 screens, TT 6/506, YT 5/283) + 17 `events.json` + 17 `report.json`. Node keys: bounds, checked, clickable, desc, enabled, resource_id, selected, text. Screens numbered screen-0001..N, no gaps.
  - `RobotApp\data\nichebench`: 2 runs, 118 files = 114 screen JSON (IG postland_ig_rot 58, YT postland_yt_stream 56, TT 0) + 2 `events.json` + 2 `report.json`; same 8-key node schema.
  - `RobotApp\data\s11-2026-12-14`: 27 dirs, 2 empty (`tt-health-baseline`, `tt-health-ocr-s11d`), 25 with `probe.db`; 184 in-dir files = 156 JSON (152 UI-node lists in a11y 8-key and OCR 6-key schemas, 3 bare-string JSON, 1 `entries` ledger dict) + 25 `probe.db` + 3 PNG; plus 26 loose `.log`. All 25 `probe.db` have jobs/journal/sqlite_sequence tables with 0 rows.

## Next steps
1. Extend `tools/nichebench.py` / `robotapp/warmup/nichebench.py` into a whole-session fake phone (search -> results -> seed -> watches -> feed) from all 3 capture roots; add `niche_watches_per_search`.
2. Run baseline and save to `docs/niche-seed-feed-2-baseline.md` before any fix.
3. Add red-then-green tests for 4 known bugs: IG Accounts tab not selected; YT Litho 2x2 grid unclickable/empty labels; YT Videos-only `_video_cards == []`; TT 5-min budget cutting 3rd seed watch.
4. Reach 100% offline `seed_ok` without loosening gates or `is_niche`; no ads/placeholders/dupes/chrome counted; playback verified.
5. Only after full replay passes, run live vtubers probes per guard rules: User 11, return to User 0, no Post/Share/Upload/CAPTCHA, 05:30-10:00 WIB off, heat < 42 C start / stop 45 C, lock respected, searches in ledger.

## Open problems / coverage risks
- No screenshots in either nichebench root, so OCR/geometry for empty Litho trees (YT grid, clickable=False labels) cannot replay from pixels; s11 has 3 PNG total.
- Postland covers only IG + YT; no TikTok postland capture.
- YT has fewest nichebench runs (5); thin runs exist (`r1_ig` 2 screens, `r2_yt` 18), so per-app coverage is uneven.
- S11 dumps are frozen historical captures, not ordered screen sequences; role mapping is manual in `nichebench.CASES`; 2 dirs empty and 25 DBs have no job/journal rows. Loose `.log` files sit outside run dirs.
- Captures mix accessibility and OCR node schemas; replay loader must accept both.

## Decisions and lessons
- Measure first: no code fixes before baseline replay numbers exist.
- S11 DBs are empty shells for replay; screens and logs carry the evidence.
- Keep main (`50fb3ab`) and ClipMaker untouched; vtubers live risk is accepted, but phone heat and 05:30-10:00 WIB posting window remain hard limits.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`
- `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nichebench.py`, `robotapp/warmup/nichebench.py`, `robotapp/warmup/replay_screen.py`

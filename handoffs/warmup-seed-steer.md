# Warmup seed and steer (exploration, [SST])

Status: active
Needs user: no
Updated: 2026-12-13 18:22
Agent: T3 Code, Gemini Orchestrator (Neon), 8c9db7b0
Touches: ClipMaker (read-only so far)

## Goal and why
Turn a fresh `vtubers` (`a3fbbea9`, User 11) feed into >=70% niche feed via never-failing seed-and-steer search (`docs/briefs/warmup-fix-s3-goal-prompt.md`).
Targets: >=95% search success over multiple days (0 wrong profiles; TT 0 missing search btn in 30 tries), >=70% niche in next 20 feed items, all past search failures as passing replay tests, seed phase <=6 min/app.

## Safety rules (Parent amendment 2026-12-13)
- Max **6 live searches per app per WIB day** on `vtubers` (BUILD MODE inspection included), **>=20 min apart**; iterate offline via XML replay between live checks. Budget ledger: `data/sst-tmp/live_search_ledger.json` (today 2026-12-13: TT `1/6` at 18:11 WIB, YT `0/6`, IG `0/6`).
- **One full warmup session per account per night**, coordinated with ClipMaker S1 (`warmup.db` `warmup_sessions` / `phone_warmup.py`); never 2 full sessions in 1 night; never touch other brands.
- `vtubers` plans (S1, activated `2026-12-13 18:06 WIB`): IG `instagram_mvp_6day` (**paused checkpoint #11 — NO IG full sessions while paused**), TT `tiktok_lean_5day` (Day 1 open), YT `youtube_aged_5day` (Day 1 open). **Day 1 = 0 writes.**

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-sst` (`explore/warmup-seed-steer` from `32ef1a2`), `data/` junctioned to main `data/`.
- `search_budget.py` + tests enforce 6/day & 20m gap (`ui_probe.py` defaults: 1 search/app, `--ig-status-only`).
- Captured 6 TT XMLs (`tests/fixtures/warmup_search/`): confirmed own TT `@vtubersclips70`, Search icon `:id/kfv`, input `:id/i3_`, clear `:id/d39`, Users rows `tv_username` (strip Unicode `Cf` bidi) avoiding `ufr` Follow, verified `@suisei_hosimati_hololive`.
- Live YT/IG probes paused at `18:14 WIB`: phone `battery=24%` (discharging), `temp=44.4C` (`>=44C`).

## Next steps
1. Wait for phone charge (`>=26%`) & cool (`<44C`); capture 1 YT + 1 IG-status-only BUILD MODE dump (`<=1` search/app).
2. Freeze niche keyword list (`creators.py`), build `robotapp.warmup.seedbench` + offline replay tests for all Dec 5 search failures, measure baseline (`docs/warmup-seed-steer-baseline.md`).
3. Implement creator-route seed-and-steer per app (`tiktok.py`, `youtube.py`, `instagram.py`), verify via replay + rate-limited live checks.

## Open problems
- IG `499b269e` paused on `checkpoint` #11 (`ChallengeActivity` Dec 5); Space 11 UI note vs DB (`horalixscripts8` vs `vtubersclips90`).
- TT `idx=1` `device.send_keys` timed out (30s) in `ui_probe.py`; TT `tiktok.py` uses `set_text` (`allow_typos=True`) and missing `:id/kfv`.
- Phone uncharged (`24%`) / hot (`44.4C`).

## Decisions and lessons
- Run tests with `TMP`/`TEMP`, `PYTHONPYCACHEPREFIX`, and `LOCALAPPDATA` under `data/sst-tmp` (Low-integrity `.venv` `WinError 5` outside `data/`, and avoids NFP `PhoneLock`).
- TT `Users` row 0 starts at `y=408` (`0.174*h`), below `0.22*h`; strip Unicode `Cf` chars from `tv_username`; tap left side (`x<0.70*w`) away from Follow `ufr`.

## Where to look
- `handoffs/warmup-seed-steer.md`, `robotapp/warmup/{search_budget,ui_probe,tiktok,youtube,instagram,creators}.py`, `tests/fixtures/warmup_search/`.

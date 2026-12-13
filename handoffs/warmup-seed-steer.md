# Warmup seed and steer (exploration, [SST])

Status: active
Needs user: no
Updated: 2026-12-13 21:53
Agent: T3 Code, Gemini Orchestrator (Neon), 8c9db7b0
Touches: ClipMaker (read-only)

## Goal and why
Turn a fresh `vtubers` (`a3fbbea9`, User 11) feed into >=70% niche feed via never-failing seed-and-steer (`docs/briefs/warmup-fix-s3-goal-prompt.md`).
Targets: >=95% search success over multi-day live runs (0 wrong profiles; TT 0 btn misses in 30 tries), >=70% niche in next 20 items (live only), all failures replayed (`9/9`), seed <=6 min/app (live only).

## Safety rules (Parent amendment & review 2026-12-13)
- Max **6 live searches/app/WIB day** on `vtubers` (BUILD included), **>=20 min apart**. Ledger `data/sst-tmp/live_search_ledger.json`: `2026-12-13` TT `1/6`, YT `0/6`, IG `0/6`.
- **One full warmup session/account/night**: backed up `warmup.db` to `data/sst-tmp/warmup.db.bak-20261213-pre-sst` (798,720 bytes). Direct `warmup.db` write hit readonly ACL, and `scheduler._phone_excluded_profiles` (checked `00:30..04:30 WIB`) proves `ClipMaker/data/robot_pause.json` ALREADY pauses `vtubers` until `2026-12-14T05:00:00+07:00`, so `bridge` and `phone_warmup.tick()` will NOT launch `vtubers` tonight (`0` `warmup.db` edits needed; `seedbench --mode live` is the only session tonight).
- `vtubers` plans (S1): IG `instagram_mvp_6day` (**paused checkpoint #11 — keep OFF**), TT `tiktok_lean_5day` (Day 1: `1080s`, `0` writes), YT `youtube_aged_5day` (Day 1: `900s`, `0` writes). Stop all phone use by `04:55 WIB`.
- Never touch other brands, posting code, or Samsung `192.168.1.67` (`SM_*`). Keep Infinix `192.168.1.8:36377` `<42.0C` and `>60%` before live runs.

## Current state
- Worktree `RobotApp-sst` (`explore/warmup-seed-steer` from `32ef1a2`), `data/` junctioned to main `data/`. Draft PR: `https://github.com/Horali/RobotApp/pull/12` (do not merge).
- Commits (`RobotApp-sst`): `30f6499`, `9ddeb8b`, `fe345e6`, `a0cfac4`, `8a53621`, `a0d627f`, `ae9d02c`, `834dbdf`. Main `RobotApp`: `767486f`, `57fde11`, `634640f`, `6cc777f`, plus this update.
- Offline checks PASS (`Targets 1, 2, 4 marked offline only`): full pytest `834` dots (`a0d627f`), targeted `99` passed (`834dbdf`), `seedbench --n 20` (`20261213-191635`) IG `100%/79.5%/2.24m`, TT `100%/82.5%/2.39m`, YT `100%/81.0%/2.65m`, `9/9` replays.
- Infinix `192.168.1.8:36377` charging (`46%`, `43.6C` at `21:50 WIB`); NFP holds `PhoneLock` until `22:15 WIB`.

## Next steps (00:10-04:55 WIB tonight)
1. Wake at `00:10 WIB`; wait until Infinix `192.168.1.8:36377` is `>60%` & `<42.0C` and `PhoneLock` is free.
2. Run 1 Day-1 live TikTok session (`seedbench --app tt --mode live --n 1`), let Infinix cool `<42.0C`, run 1 Day-1 live YouTube session (`seedbench --app yt --mode live --n 1`). Stop phone use by `04:55 WIB`.
3. Run `seedbench --app all --mode history`, save real captions/XMLs/metrics into `docs/warmup-seed-steer-report.md`, push branch + PR #12 + handoffs.

## Open problems
- IG `499b269e` paused on checkpoint `#11`; keep IG off tonight.
- Targets 2 & 4 (`feed niche %` & `seed min`) await live numbers tonight; `14/20` offline XMLs are reconstructed.

## Decisions and lessons
- NEVER override `LOCALAPPDATA` during live/build phone runs: keep real `C:\Users\child\AppData\Local` so `PhoneLock` shares `AppData\LocalLow\PhoneLock\phone.lock` with NFP; only set `TMP`, `TEMP`, `PYTHONPYCACHEPREFIX` under `data/sst-tmp`.
- `.venv` Low-integrity needs `TMP`/`TEMP`/`PYTHONPYCACHEPREFIX` under `data/sst-tmp` + `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`; `RobotApp\.venv` cannot write `ClipMaker\data\warmup.db`.
- `engage.is_live_overlay_text` line 99 false-triggered `"live_room"` on `"hololive"` + `"Read or add comments"`; bypassed in `tiktok.py` via `_tiktok_live_kind`.

## Where to look
- `docs/warmup-seed-steer-report.md`, `robotapp/warmup/{seedbench,seed_steer,tiktok,youtube,instagram,replay_screen,search_budget}.py`, `tests/fixtures/warmup_search/`.

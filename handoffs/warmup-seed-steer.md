# Warmup seed and steer (exploration, [SST])

Status: waiting
Needs user: plug in phone charger (battery 0%, 45.1C) to resume live/BUILD checks; IG #11 stays paused
Updated: 2026-12-13 19:08
Agent: T3 Code, Gemini Orchestrator (Neon), 8c9db7b0
Touches: ClipMaker (read-only)

## Goal and why
Turn a fresh `vtubers` (`a3fbbea9`, User 11) feed into >=70% niche feed via creator-profile seed-and-steer (`docs/briefs/warmup-fix-s3-goal-prompt.md`).
Targets: >=95% search success across multi-day live runs (0 wrong profiles; TT 0 btn misses in 30 tries), >=70% niche in next 20 items, all past failures replayed, seed <=6 min/app.

## Safety rules (Parent amendment 2026-12-13)
- Max **6 live searches/app/WIB day** on `vtubers` (BUILD included), **>=20 min apart**. Ledger `data/sst-tmp/live_search_ledger.json`: `2026-12-13` TT `1/6` (18:11 WIB), YT `0/6`, IG `0/6`.
- **One full warmup session/account/night** via ClipMaker `warmup.db`; never 2 full sessions/night; never touch other brands or posting code.
- `vtubers` plans (S1): IG `instagram_mvp_6day` (**paused checkpoint #11 — NO IG full runs**), TT `tiktok_lean_5day` (Day 1 open), YT `youtube_aged_5day` (Day 1 open). **Day 1 = 0 writes.**

## Current state
- Worktree `RobotApp-sst` (`explore/warmup-seed-steer` from `32ef1a2`), `data/` junctioned to main `data/`. Draft Exploration PR: `https://github.com/Horali/RobotApp/pull/12` (do not merge).
- Commits (`RobotApp-sst`): `30f6499`, `9ddeb8b`, `fe345e6`, `a0cfac4`, `8a53621`. Main `RobotApp`: `767486f`, `57fde11`, plus this update.
- Offline proof PASS: full `pytest -q` exit `0` (`822` tests); `8` warmup test files `89 passed`; `seedbench --n 20` (`20261213-185323`, frozen `sha256:cb07e085`) IG `100%/79.5%/2.24m` (`2/2`), TT `100%/82.5%/2.39m` (`6/6`, `0/30` miss), YT `100%/81.0%/3.32m` (`1/1`).
- Live blocked: phone drained (`0%`, `45.1C`, unplugged); TT `1/6` real XMLs captured; YT/IG live BUILD XMLs + live `00:00-04:55 WIB` runs pending charger.

## Next steps (once phone charged & <44C)
1. Take `robotapp lock`, verify thermal `<44C`, capture 1 YT BUILD XML + 1 read-only IG `#11` status check (`<=1` search/app).
2. Run 1 coordinated Day-1 TT/YT warmup (`00:00-04:55 WIB`), verify `seedbench` live multi-day until 20/app, capture real `vtubers` fan-page handles from profiles.
3. Re-measure; if live targets hold, split PR `#12` into `~300`-line PRs in a fresh session.

## Open problems
- Hardware blocker: charger unplugged (`0%`, `45.1C`).
- IG `499b269e` paused on checkpoint `#11` (`ChallengeActivity`); Space 11 UI vs DB note (`horalixscripts8` vs `vtubersclips90`).
- Live YT/IG search/menu XMLs absent (`14` failure fixtures are reconstructed); `"Not interested"` tap deferred until live menu XMLs exist.

## Decisions and lessons
- `.venv` Low-integrity needs `LOCALAPPDATA`/`TMP`/`TEMP`/`PYTHONPYCACHEPREFIX` under `data/sst-tmp`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
- TT live APK: `:id/kfv` Search, `:id/i3_` input, `:id/d39` Clear (avoids `send_keys` `30s` timeout), `type_text(..., allow_typos=False)`, `Users` row 0 `y=408` (`0.174*h`), strip `Cf` bidi marks, tap `<0.70*w` (avoid `ufr`), verify `:id/ta5`.
- `engage.is_live_overlay_text` line 99 triggered false `"live_room"` on `"hololive"` + `"Read or add comments"`; fixed via `_tiktok_live_kind` in `tiktok.py` without editing `engage.py`.
- YT `_return_to_home()` avoids channel header sticky-tab trap; `deeplink` disabled by default; `fan_pages=[]` until verified live.

## Where to look
- `docs/warmup-seed-steer-report.md`, `docs/warmup-seed-steer-baseline.md`, `robotapp/warmup/{seed_steer,seedbench,replay_screen,search_budget,tiktok,youtube,instagram,creators}.py`, `tests/fixtures/warmup_search/`.

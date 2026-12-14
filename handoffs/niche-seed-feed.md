# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 02:21 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `db29760`)

- **Wave 3 committed (`db29760`)**: repaired IG/TT/YT seed-steer, replay-phone ledger guard, Shorts-first YouTube channel watch order, and `WatchEvidence` player/metadata checks.
- **Offline verification (`2026-12-15 02:19 WIB`)**:
  - 16 core warmup/seed/nichebench test files: all pass (`PYTEST_RC=0`, `321` tests).
  - Previously verified on disk before final 4-file replay/YT tweak: 76 Batch 2 files, `test_instagram_flow.py` (`20/20`), `test_youtube_flow.py` (`20/20`).
  - `ClipMaker`: `tests/test_warmup_gates.py` + `tests/test_phone_warmup_niche_log.py` pass (`40/40`).
  - `nichebench` offline (`27/27` S11, `9/9` legacy, `RC=0`): `IG 1/6 (32.7%, feed 0/29, 5/8)`, `TT 6/6 (90.1%, feed 3/20)`, `YT 1/6 (9.0%, feed 1/5)`, legacy `9/9 PASS`.
- **Phone & budget state**: Infinix `0953925324001286` at `User 0`, `91%`, `35.2C`, `PhoneLock=None`; live search ledger `0/6` on `2026-12-15` for IG, TT, YT.
- **Active helpers**: none (starting Round 1 live probes now).

## Next steps

1. Run Round 1 guarded `--live` 6-min probes (`ig` -> `tt` -> `yt`, `>= 20m` per-app spacing, `< 42C` start, `45C` stop).
2. Triage any live failure from `data/nichebench/*/events.json` + `screen-*.json`, add offline replay test first, fix via `codex_pro2` (`gpt-6.2-sol`) or direct edit, verify & commit.
3. Repeat interleaved rounds until `3/3` live passes per app (`>= 2` creators, `>= 80%` niche watch share, `0` unrecovered VPN drops).
4. Stop all phone use by `05:30 WIB` (User 0, U11 stopped, Jakarta TZ, lock free); write `docs/niche-seed-feed-report.md` & push by `05:45 WIB`.

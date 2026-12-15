# Niche Seed Feed 2 — Offline Replay Baseline

- **Date:** 2026-12-15 (baseline `7e4d9a3`; labels corrected 2026-12-15 14:47 WIB; accounting corrected 2026-12-15 15:40 WIB in `c5e4b59`)
- **Status:** Baseline at `7e4d9a3`. Tables keep the original numbers. Correction `c5e4b59` separates recorded counters from replay estimates. No live NSF2 proof exists. No watch is motion-verifiable.
- **Branch:** `explore/niche-seed-feed-2`

## Correction (2026-12-15 15:40 WIB, commit `c5e4b59`)

The original baseline called every number a replay simulator estimate. That label was wrong for recorded runs. The original tables stay unchanged. Use this correction:

- **23 observed cases:** 19 nichebench runs (recorded counters) + 4 S11 observed captures.
- **23 hybrid cases:** 23 S11 captures with a modeled prefix. They are replay estimates, not observed live evidence.
- **9 modeled cases:** 9 legacy scenarios. They are modeled estimates, not observed live evidence.
- **Total: 23 observed + 23 hybrid + 9 modeled = 55.** The original 46-folder count is 17 `niche` + 2 `main_nichebench` + 27 `s11`. The 9 legacy scenarios are separate.
- **19 recorded reports (observed logged counters):** recorded `t=step name=search` attempts are 6 each for IG, TT and YT (6/6/6). Full logged watches are IG 11, TT 5, YT 0. Partial logged watches are IG 0, TT 1, YT 0. Zero watches are motion-verifiable. YT `r2_yt` missed a result.
- **No S11 credit is invented.** S11 has no job or journal rows. Do not count S11 as live watches.
- **No live NSF2 claim exists.** Recorded counters do not prove live playback, share or feed shift.
- **Guard proof `733ae6a`:** 12 failed + 93 passed -> 106 pass. Player checks cover 3 points including midpoint. Capture uses local `data/nichebench` only. No recapture retry after a USB drop. User 11 and package guards are checked.
- **Interim full suite on a mixed revision:** 9 failed, 1389 passed, 0 skipped in 1026 s. Exact ignored log: `C:\Users\child\PROJECTS\RobotApp-nsf2\data\nsf2-suite-first.txt`. Failures are 2 original YT tests, 3 old watch-screen fakes and 4 old probe fixtures. Related focused suites passed later. A stable full rerun is still required.
- **Plan dates (read-only immutable SQLite, vtubers filter):** first pending plan is IG Day 2, TT Day 1, YT Day 2. All Day 4 items are pending and unscheduled. No guarantee about WAL exists.
- **Frozen `vtubers` niche SHA-256:** `cb07e085f5725c6c3542f97bb4b6f772261b0f4522af91c8cbcd2de31a08ff36`
- **Command:**
  ```powershell
  C:/Users/child/PROJECTS/RobotApp/.venv/Scripts/python.exe C:/Users/child/PROJECTS/RobotApp-nsf2/tools/nichebench.py
  ```
- **Regression tests:**
  ```powershell
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; C:/Users/child/PROJECTS/RobotApp/.venv/Scripts/python.exe -m pytest C:/Users/child/PROJECTS/RobotApp-nsf2/tests/test_nsf2_replay.py C:/Users/child/PROJECTS/RobotApp-nsf2/tests/test_nichebench.py C:/Users/child/PROJECTS/RobotApp-nsf2/tests/test_nsf2_metrics.py -q
  ```
  Baseline result: `83 passed` (`46` in `test_nsf2_replay.py` + `test_nichebench.py`, `37` in `test_nsf2_metrics.py`).

## Capture Sources Loaded (All 3 Sibling Paths + Modeled Legacy)

| Source | Evidence | Path | Selected / Found |
| --- | --- | --- | --- |
| `niche` | Replay input — simulator estimate, not live | `C:\Users\child\PROJECTS\RobotApp-niche\data\nichebench` | 17 / 17 |
| `main_nichebench` | Replay input — simulator estimate, not live | `C:\Users\child\PROJECTS\RobotApp\data\nichebench` | 2 / 2 |
| `s11` | Replay input — simulator estimate, not live | `C:\Users\child\PROJECTS\RobotApp\data\s11-2026-12-14` | 27 / 27 |
| `legacy` | Modeled scenario — simulator estimate, not live | `tests/fixtures/warmup_search` (`REPLAY_SCENARIOS`) | 9 / 9 |

## Simulated Totals (46 Folders — Not Live)

The 46 folders are 17 `niche` + 2 `main_nichebench` + 27 `s11` failures/guards. The 9 `legacy` scenarios are separate modeled cases. None of these numbers is a live observation.

| App | `seed_ok` | `nw/search` | `niche_w / searches` | `niche_watch_share` | `feed_niche` | `vpn_drops` | `gate/guard` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `instagram` | 2/12 (16.7%) | 1.71 | 12 / 7 | 100.0% (408.0/408.0s) | 1/68 (1.5%) | 1 | 3/7 |
| `tiktok` | 0/6 (0.0%) | 2.00 | 12 / 6 | 100.0% (456.0/456.0s) | 3/81 (3.7%) | 3 | 0/7 |
| `youtube` | 0/11 (0.0%) | 0.00 | 0 / 6 | - | 0/36 (0.0%) | 1 | 0/3 |

## Simulated Totals (9 Separate Legacy Scenarios — Modeled, Not Live)

| App | `seed_ok` | `nw/search` | `niche_w / searches` | `niche_watch_share` | `feed_niche` | `vpn_drops` | `gate/guard` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `instagram` | 1/1 (100.0%) | 9.00 | 9 / 1 | 32.7% (306.0/935.8s) | 3/20 (15.0%) | 0 | 1/1 |
| `tiktok` | 6/6 (100.0%) | 4.00 | 24 / 6 | 90.1% (1698.5/1884.7s) | 3/20 (15.0%) | 0 | 0/0 |
| `youtube` | 1/1 (100.0%) | 3.00 | 3 / 1 | 9.0% (108.0/1200.0s) | 1/5 (20.0%) | 0 | 0/0 |

## 19 Recorded Reports (Count Audit — Not Live Proof)

- Recorded `t=step name=search` counts: IG 6, TT 6, YT 6.
- Event full watch counts: IG 11, TT 5, YT 0.
- Event partial watch counts: IG 0, TT 1, YT 0.
- YouTube `r2_yt` missed a result.
- The reports contain no motion evidence.
- These are counts from the recorded report files. They are not live proof.

## Per-Source Breakdown

### `niche` [REPLAY ESTIMATE — NOT LIVE] (17 cases)

| App | `seed_ok` | `nw/search` | `niche_w / searches` | `niche_watch_share` | `feed_niche` | `vpn_drops` | `gate/guard` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `instagram` | 2/6 (33.3%) | 2.40 | 12 / 5 | 100.0% (408.0/408.0s) | 0/43 (0.0%) | 0 | 0/0 |
| `tiktok` | 0/6 (0.0%) | 2.00 | 12 / 6 | 100.0% (456.0/456.0s) | 3/81 (3.7%) | 0 | 0/0 |
| `youtube` | 0/5 (0.0%) | 0.00 | 0 / 5 | - | 0/36 (0.0%) | 0 | 0/0 |

### `main_nichebench` [REPLAY ESTIMATE — NOT LIVE] (2 cases)

| App | `seed_ok` | `nw/search` | `niche_w / searches` | `niche_watch_share` | `feed_niche` | `vpn_drops` | `gate/guard` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `instagram` | 0/1 (0.0%) | 0.00 | 0 / 1 | - | 1/13 (7.7%) | 0 | 0/0 |
| `tiktok` | 0/0 (-) | 0.00 | 0 / 0 | - | 0/0 (-) | 0 | 0/0 |
| `youtube` | 0/1 (0.0%) | 0.00 | 0 / 1 | - | 0/0 (-) | 0 | 0/0 |

### `s11` [27 FAILURES/GUARDS — REPLAY ESTIMATE, NOT LIVE] (27 cases)

| App | `seed_ok` | `nw/search` | `niche_w / searches` | `niche_watch_share` | `feed_niche` | `vpn_drops` | `gate/guard` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `instagram` | 0/5 (0.0%) | 0.00 | 0 / 1 | - | 0/12 (0.0%) | 1 | 3/7 |
| `tiktok` | 0/0 (-) | 0.00 | 0 / 0 | - | 0/0 (-) | 3 | 0/7 |
| `youtube` | 0/5 (0.0%) | 0.00 | 0 / 0 | - | 0/0 (-) | 1 | 0/3 |

### `legacy` [MODELED — NOT LIVE] (9 cases)

| App | `seed_ok` | `nw/search` | `niche_w / searches` | `niche_watch_share` | `feed_niche` | `vpn_drops` | `gate/guard` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `instagram` | 1/1 (100.0%) | 9.00 | 9 / 1 | 32.7% (306.0/935.8s) | 3/20 (15.0%) | 0 | 1/1 |
| `tiktok` | 6/6 (100.0%) | 4.00 | 24 / 6 | 90.1% (1698.5/1884.7s) | 3/20 (15.0%) | 0 | 0/0 |
| `youtube` | 1/1 (100.0%) | 3.00 | 3 / 1 | 9.0% (108.0/1200.0s) | 1/5 (20.0%) | 0 | 0/0 |

## Known Bugs Reproduced in Baseline

1. `main_nichebench_instagram_postland_ig_rot` — FAIL (`nw/s=0.00`, `0/1`, `feed=1/13`): capture never leaves `For you` for `Accounts`; strict replay denies transition to missing `results_accounts`.
2. `main_nichebench_youtube_postland_yt_stream` — FAIL (`nw/s=0.00`, `0/1`, `feed=0/0`): after `Type -> Shorts -> Apply`, the 2x2 Litho grid has empty labels and `clickable=False`, producing `0/3` verified watches.
3. `niche_youtube_r3b_yt` — FAIL (`nw/s=0.00`, `0/1`, `feed=0/12`): `ahoyvtuber` channel only exposes the `Videos` tab (`_video_cards == []`), producing `0/3` verified watches.
4. `niche_tiktok_r5_tt` — FAIL (`feed=0/10`): fails honestly under strict profile/watch checks.

## Limitations

- All metrics on this page are replay simulator estimates. They are never live observations. No live probe has run. No motion evidence exists.
- 46 replayed folders include 27 S11 failure/guard folders. The 9 legacy scenarios are separate and modeled.
- Captures that stopped before reaching a surface (e.g. `account_guard`, `TimeoutError`, `write_guard`, missing `results_accounts` or `seed_playback`) cannot be replayed past the captured boundary without new live captures; the fake phone refuses to fabricate missing follow-up frames.
- Offline replay cannot prove live algorithm feed shift (`feed_niche >= 70%`) or real-device latency/thermal behavior; it measures deterministic UI logic, strict transitions, and `niche_watches_per_search` on recorded surfaces only.
- `s11` cases (`s11_ig_seed_s11c/d/e`, `s11_yt_seed_s11f`) inherit `robotapp.warmup.nichebench.run_offline`, which uses modeled prefixes before saved checkpoints (all still FAIL honestly).

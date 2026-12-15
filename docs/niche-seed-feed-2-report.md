# Niche seed feed 2 — interim report (2026-12-15)

Status: interim (updated 2026-12-15 14:47 WIB). Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `ebb9e4a`. Local HEAD is `9b6a069`. No live proof yet. Targets are pending.

## Goal
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ seed creators, `niche_watches_per_search` >= 10 at >= 90% niche watch share, and nightly feed_niche rising toward >= 70% by Day 4.

## Owner directive
- Live diagnostics are allowed with active safeguards. Keep diagnostics distinct from final 3/3 proof after replay.
- vtubers only build probes are allowed now: any number and any duration.
- No daily search caps and no cooldown on vtubers probes.
- Log every search in `data/sst-tmp/live_search_ledger.json`.
- Keep all other guards: User 11 only and return to User 0, no Post/Share/Upload/CAPTCHA, no phone use 05:30-10:00 WIB, heat limits, lock rules, no window_override.json.
- Build measurement first. Live diagnostics are not final 3/3 proof.

## Evidence so far
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc `docs/niche-seed-feed-2-baseline.md`.
  - Numbers are simulator estimates, never observed live. Labels were corrected on 2026-12-15 14:47 WIB. The original numbers are intact.
  - 46 folders: 17 `niche` + 2 `main_nichebench` + 27 S11 failures/guards. The 9 legacy cases are separate modeled scenarios.
  - 19 reports (17 `niche` + 2 `main_nichebench`): recorded `t=step name=search` counts 6/6/6 for IG/TT/YT; event full watches 11/5/0; partial watches 0/1/0; YT `r2_yt` missed a result. No motion evidence.
- Inventory `a39f69d` (OpenCode DeepSeek high): 3 capture roots mapped with safe schemas and counts.
  - `RobotApp-niche\data\nichebench`: 17 runs, 1,110 screen JSON (IG 6, TT 6, YT 5).
  - `RobotApp\data\nichebench`: 2 runs, 114 screen JSON (IG 58, YT 56, TT 0).
  - `RobotApp\data\s11-2026-12-14`: 27 dirs, 2 empty, 25 `probe.db` with 0 rows, 3 PNG.
- Metric `2044cde` (Gemini Hydrogen _2) + edge rework `2be0e2f` (OpenCode DeepSeek high): `tools/nsf2_metrics.py` adds session `niche_watches_per_search` and share scorer. 37 score tests green after 11 failed.
- 4 red regressions `1b71c8f` (Gemini Neon _3): red tests for the known live bugs.
- Fixes `7bd8dd4` + `510bf2c` (OpenCode DeepSeek high): idle status fixture and in-process nichebench CLI fix. 38 green. This resolves the 4 integration failures from `8af1a55`.
- Guard change `8af1a55` (Gemini Hydrogen _2): strict vtubers build-probe live controls. Launcher check (OpenCode DeepSeek high): 8 guard checks pass. ClipMaker warmup gates: 22 pass.
- Guard review (Astra codex_pro3 medium): blocked. Items: main status recheck before setup actions, account-scoped extension, safe cutoff/cleanup tests.
- Guard revision `_2` (pending): keep main read-only, worktree ledger, deadline after account verification, no searches on feed-only.
- Status path: `ClipMaker/tools/phone_robot.py:45` confirms `RobotApp/data/status.json` is correct.
- Nightly audit (OpenCode Luna): no code change. ClipMaker caller omits `--sample-feed-niche`. Plan: measure eligible distinct organic feed items already read. Keep first-post checks separate and ClipMaker read-only.
- Observed count audit (OpenCode Luna): counted 19 reports. Recorded `t=step name=search` 6/6/6 (IG/TT/YT); event full watches 11/5/0; partial watches 0/1/0; YT `r2_yt` missed a result. No motion evidence.
- Transition audit (OpenCode DeepSeek high): found wrong-row, query, filter and feed-state risks.
- Playback proof `ebb9e4a` (Gemini Neon _2): 17 playback tests + 37 score tests green.
- Crop hash fix `c507a2b` (OpenCode DeepSeek high): saved crop analysis uses canonical color pixels. 2 tests failed -> 19 pass.
- Playback review (Astra codex_pro3 medium): blocked. Issues: playback guard stop swallowed, raw temp capture, missing app checks. Fix pending (Gemini Neon ultra).
- TikTok timing fix `9b6a069` (Gemini Neon ultra): third watch cut at 18.32 s -> 3 x 38 s full watches. Simulated 10 watches from 1 search. 209 related tests pass.
- IG regression fix: green in progress (uncommitted worktree changes). Both YT regressions are still red.
- Phone preflight at 14:22 WIB (OpenCode Luna): USB transport, Infinix X6815D, User 0, normal initial state, idle battery 55%, 36.4 C, lock released, no app used. No live probe has run.
- Static audit (OpenCode Luna) found a shared ledger and a 6-minute code cap. It used obsolete round 1 scope. Discard its policy conclusion. Use the new directive above.
- No live baseline numbers yet. No final live proof yet.

## Unit table
Quota is unknown where no telemetry is available. T3 `task_status` was inspected and has no quota field.

| Unit / task | Model / account | Rework rounds | Quota used |
| --- | --- | --- | --- |
| Baseline replay + baseline doc `7e4d9a3` | Gemini Neon ultra | 0 | unknown (no telemetry) |
| 4 red regression tests `1b71c8f` | Gemini Neon _3 | 0 | unknown (no telemetry) |
| Fake status + in-process CLI fixes `7bd8dd4` + `510bf2c` | OpenCode DeepSeek high | 1 rework (4 integration failures fixed); 38 green | unknown (no telemetry) |
| Launcher guard checks + ClipMaker warmup gates | OpenCode DeepSeek high | 0; 8 guard checks + 22 gates pass | unknown (no telemetry) |
| Guard change `8af1a55` / live controls | Gemini Hydrogen _2 | revision `_2` pending: main read-only, worktree ledger, deadline after account verification, no searches on feed-only | unknown (no telemetry) |
| Guard review | Astra codex_pro3 medium | blocked on 3 items | unknown (no telemetry) |
| Session metric `2044cde` + rework `2be0e2f` | Gemini Hydrogen _2; OpenCode DeepSeek high | 1 rework; 37 green after 11 failed | unknown (no telemetry) |
| Capture inventory `a39f69d` | OpenCode DeepSeek high | 0 | unknown (no telemetry) |
| Observed count audit | OpenCode Luna | 0; 19 reports counted | unknown (no telemetry) |
| Transition audit | OpenCode DeepSeek high | 0; found wrong-row, query, filter and feed-state risks | unknown (no telemetry) |
| Playback proof `ebb9e4a` | Gemini Neon _2 | 0; 17 playback + 37 score green | unknown (no telemetry) |
| Crop hash fix `c507a2b` | OpenCode DeepSeek high | 1 rework; 2 failed -> 19 pass | unknown (no telemetry) |
| Playback review | Astra codex_pro3 medium | blocked on 3 items; fix pending Gemini Neon ultra | unknown (no telemetry) |
| TikTok timing fix `9b6a069` | Gemini Neon ultra | 0; 3 x 38 s after 18.32 s third cut; simulated 10 watches/1 search; 209 related tests pass | unknown (no telemetry) |
| IG regression fix | in progress (uncommitted) | pending; both YT still red | unknown (no telemetry) |
| Phone preflight + static audit + nightly audit | OpenCode Luna | 0 | unknown (no telemetry) |

## Target status
| Target | Status | Evidence |
| --- | --- | --- |
| 1. Offline seed_ok 100% on all captures | pending | baseline simulator only; 4 red tests committed; IG fix green in progress; both YT regressions red; playback review blocked |
| 2. Live 3/3 per app, 0 wasted searches | pending | preflight only; no live probe ran; live diagnostics allowed with active safeguards |
| 3. niche_watches_per_search >= 10 live, >= 90% share | pending | 37 score tests green; TikTok 10 watches/1 search is simulated only; no live data |
| 4. feed_niche nightly toward >= 70% Day 4, VPN drops 0 | pending | no live data; nightly audit plan only |
| Measure first (`nichebench.py` whole session + baseline) | done (baseline `7e4d9a3`, simulator only) | baseline labels corrected; numbers are simulator estimates, never live; replay/test updates in progress |

## Unresolved evidence gaps
- No motion evidence yet. Playback proof is not proven live.
- Two S11 dirs are empty (`tt-health-baseline`, `tt-health-ocr-s11d`).
- No screenshots in either nichebench root. Only 3 PNG exist in s11, so OCR and geometry replay is thin for empty Litho trees.
- Postland covers IG and YT only. No TikTok postland capture.
- YT has 5 nichebench runs, the fewest. Some runs are thin (`r1_ig` 2 screens, `r2_yt` 18).
- S11 dumps are frozen historical captures with no screen order. Their DBs have no job or journal rows.
- Loose `.log` files in s11 sit outside run dirs.
- Raw temp capture and swallowed guard stop are open review blockers.

## PRs and failed work
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `ebb9e4a`. Local HEAD is `9b6a069`; `c507a2b` and `9b6a069` are local only.
- Metric rework: 11 failed before fixes (pre-search duplicates, conflicting labels, exact threshold); 37 green now.
- Guard controls: 4 integration failures in `8af1a55` were fixed by `7bd8dd4` + `510bf2c`; 38 green now.
- Crop hash: 2 failed before `c507a2b`; 19 pass now.
- Playback review blocked: guard stop swallowed, raw temp capture, missing app checks. Fix pending (Gemini Neon ultra).
- IG regression fix is green in progress and uncommitted. Both YT regressions are still red.
- No live probe has run. No live proof yet.

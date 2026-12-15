# Niche seed feed 2 — interim report (2026-12-15)

Status: interim (updated 2026-12-15 14:53 WIB). Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `41120a1`. Local HEAD is `41120a1`. Old doc revision `7a249a1` is superseded by this refresh. No live proof yet. Targets are pending.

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
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc `docs/niche-seed-feed-2-baseline.md`. Numbers are simulator estimates, never observed live. The actual baseline is unchanged: 46 folders (17 `niche` + 2 `main_nichebench` + 27 S11 failures/guards) and 9 separate legacy modeled scenarios. Of 19 reports (17 `niche` + 2 `main_nichebench`): recorded `t=step name=search` counts 6/6/6 for IG/TT/YT; event full watches 11/5/0; partial watches 0/1/0; YT `r2_yt` missed a result. No motion evidence.
- Inventory `a39f69d` (OpenCode DeepSeek high): 3 capture roots mapped with safe schemas and counts.
  - `RobotApp-niche\data\nichebench`: 17 runs, 1,110 screen JSON (IG 6, TT 6, YT 5).
  - `RobotApp\data\nichebench`: 2 runs, 114 screen JSON (IG 58, YT 56, TT 0).
  - `RobotApp\data\s11-2026-12-14`: 27 dirs, 2 empty, 25 `probe.db` with 0 rows, 3 PNG.
- Metric `2044cde` (Gemini Hydrogen _2) + edge rework `2be0e2f` (OpenCode DeepSeek high): `tools/nsf2_metrics.py` adds session `niche_watches_per_search` and share scorer. 37 score tests green after 11 failed.
- 4 red regressions `1b71c8f` (Gemini Neon _3): red tests for the known live bugs.
- Fixes `7bd8dd4` + `510bf2c` (OpenCode DeepSeek high): idle status fixture and in-process nichebench CLI fix. 38 green. This resolves the 4 integration failures from `8af1a55`.
- Guard change `8af1a55` (Gemini Hydrogen _2): strict vtubers build-probe live controls. Launcher check (OpenCode DeepSeek high): 8 guard checks pass. ClipMaker warmup gates: 22 pass.
- Guard review (Astra codex_pro3 medium): blocked. Items: main status recheck before setup actions, account-scoped extension, safe cutoff/cleanup tests.
- Guard revision `_2` landed in `f93d637` (Gemini Neon _2): keeps main read-only, uses the worktree ledger, checks the deadline after account verification, and does no searches on feed-only. Controls went 4 failed -> 71 passed. Adds worktree ledger, feed-only mode, and opt-in long sessions.
- Status path: `ClipMaker/tools/phone_robot.py:45` confirms read-only main `RobotApp/data/status.json` is the correct path.
- Nightly audit (OpenCode Luna): no code change. ClipMaker caller omits `--sample-feed-niche`. Plan: measure eligible distinct organic feed items already read. Keep first-post checks separate and ClipMaker read-only.
- Observed count audit (OpenCode Luna): counted 19 reports. Recorded `t=step name=search` 6/6/6 (IG/TT/YT); event full watches 11/5/0; partial watches 0/1/0; YT `r2_yt` missed a result. No motion evidence.
- Transition audit (OpenCode DeepSeek high): found wrong-row, query, filter and feed-state risks.
- Playback proof `ebb9e4a` (Gemini Neon _2): 17 playback tests + 37 score tests green.
- Crop hash fix `c507a2b` (OpenCode DeepSeek high): saved crop analysis uses canonical color pixels. 2 tests failed -> 19 pass.
- Playback review (Astra codex_pro3 medium): blocked on 3 items: playback guard stop swallowed, raw temp capture, missing app checks.
- TikTok timing fix `9b6a069` (Gemini Neon ultra): third watch cut at 18.32 s -> 3 x 38 s full watches. Simulated 10 watches from 1 search. 209 related tests pass.
- IG Accounts fix `90f41ad` (Gemini Neon _3): `for_you` red test now selects Accounts, and the short-list miss is green. Adds exact-handle query and opt-in long session. 11 focused tests, 69 related tests, and 8 replay tests pass. Simulated single search: 10+ reels with 1 profile or 6+4. This is simulated only, never live.
- Playback privacy fix `41120a1` (Gemini Neon ultra): guards playback capture in memory and stabilizes TT IDs. 17 red -> 85 green; 15 transport tests pass.
- Static re-review of `f93d637` (Astra codex_pro3): flagged TT returns to feed before the exact handle check, a possible wireless retry, and the need for an actual zero-search assertion.
- Review of `41120a1`: flagged missing midpoint identity, the need to enforce crop destination and User 11/app, no unguarded capture retry, and a stable ID need.
- Pending fixes are split between Gemini accounts on distinct files (`robotapp/warmup/youtube.py`, `robotapp/warmup/search_stream.py`, `tools/nsf2_replay.py`, and new `tests/test_nsf2_recorded.py`). They are uncommitted with no verified test output yet. Both YT regressions remain red until they land.
- Phone preflight at 14:22 WIB (OpenCode Luna): USB transport, Infinix X6815D, User 0, normal initial state, idle battery 55%, 36.4 C, lock released, no app used. No live probe has run. No live claim.
- Static audit (OpenCode Luna) found a shared ledger and a 6-minute code cap. It used obsolete round 1 scope. Discard its policy conclusion. Use the new directive above.
- No live baseline numbers yet. No final live proof yet.

## Unit table
Agent quota is unavailable; T3 `task_status` has no quota field. Every row records `unavailable (no telemetry)`.

| Unit / task | Model / account | Rework rounds | Quota used |
| --- | --- | --- | --- |
| Baseline replay + baseline doc `7e4d9a3` | Gemini Neon ultra | 0 | unavailable (no telemetry) |
| 4 red regression tests `1b71c8f` | Gemini Neon _3 | 0 | unavailable (no telemetry) |
| Fake status + in-process CLI fixes `7bd8dd4` + `510bf2c` | OpenCode DeepSeek high | 1 rework (4 integration failures fixed); 38 green | unavailable (no telemetry) |
| Launcher guard checks + ClipMaker warmup gates | OpenCode DeepSeek high | 0; 8 guard checks + 22 gates pass | unavailable (no telemetry) |
| Guard change `8af1a55` / live controls | Gemini Hydrogen _2 | revision `_2` landed in `f93d637` | unavailable (no telemetry) |
| Guard review of `8af1a55` | Astra codex_pro3 medium | blocked on 3 items | unavailable (no telemetry) |
| Session metric `2044cde` + rework `2be0e2f` | Gemini Hydrogen _2; OpenCode DeepSeek high | 1 rework; 37 green after 11 failed | unavailable (no telemetry) |
| Capture inventory `a39f69d` | OpenCode DeepSeek high | 0 | unavailable (no telemetry) |
| Observed count audit | OpenCode Luna | 0; 19 reports counted | unavailable (no telemetry) |
| Transition audit | OpenCode DeepSeek high | 0; found wrong-row, query, filter and feed-state risks | unavailable (no telemetry) |
| Playback proof `ebb9e4a` | Gemini Neon _2 | 0; 17 playback + 37 score green | unavailable (no telemetry) |
| Crop hash fix `c507a2b` | OpenCode DeepSeek high | 1 rework; 2 failed -> 19 pass | unavailable (no telemetry) |
| Playback review of `ebb9e4a` | Astra codex_pro3 medium | blocked on 3 items | unavailable (no telemetry) |
| TikTok timing fix `9b6a069` | Gemini Neon ultra | 0; 3 x 38 s after 18.32 s third cut; simulated 10 watches/1 search; 209 related tests pass | unavailable (no telemetry) |
| IG Accounts + exact-handle query + opt-in long session `90f41ad` | Gemini Neon _3 | 1 rework (`for_you` red -> Accounts, short-list miss green); 11 focused + 69 related + 8 replay pass; simulated 10+ reels/1 profile or 6+4 | unavailable (no telemetry) |
| Guard harden `f93d637` | Gemini Neon _2 | 1 rework (4 failed -> 71 passed); worktree ledger, feed-only, opt-in long sessions; main status path correct | unavailable (no telemetry) |
| Static re-review of `f93d637` | Astra codex_pro3 | flagged TT feed return before exact handle check, possible wireless retry, missing zero-search assertion | unavailable (no telemetry) |
| Playback privacy + TT stable ID `41120a1` | Gemini Neon ultra | 1 rework (17 red -> 85 green + 15 transport) | unavailable (no telemetry) |
| Review of `41120a1` | Astra codex_pro3 | flagged midpoint identity, crop destination + User 11/app enforcement, unguarded capture retry, stable ID need | unavailable (no telemetry) |
| Pending YT/replay fixes (uncommitted, split) | Gemini accounts, distinct files | pending; `youtube.py`, `search_stream.py`, `nsf2_replay.py`, `test_nsf2_recorded.py`; no verified output yet | unavailable (no telemetry) |
| Phone preflight + static audit + nightly audit | OpenCode Luna | 0 | unavailable (no telemetry) |
| Old doc revision `7a249a1` | prior revision | superseded by this refresh; baseline data unchanged | unavailable (no telemetry) |

## Target status
| Target | Status | Evidence |
| --- | --- | --- |
| 1. Offline seed_ok 100% on all captures | pending | baseline simulator only; IG `90f41ad` green (11 focused + 69 related + 8 replay); playback `41120a1` green (85 + 15 transport); both YT regressions red; review items and pending fixes open |
| 2. Live 3/3 per app, 0 wasted searches | pending | preflight only; no live probe ran; live diagnostics allowed with active safeguards; no live claim |
| 3. niche_watches_per_search >= 10 live, >= 90% share | pending | 37 score tests green; `90f41ad` 10+ reels/1 profile or 6+4 simulated only; TikTok 10 watches/1 search simulated only; no live data |
| 4. feed_niche nightly toward >= 70% Day 4, VPN drops 0 | pending | no live data; nightly audit plan only |
| Measure first (`nichebench.py` whole session + baseline) | done (baseline `7e4d9a3`, simulator only) | baseline labels and numbers preserved; simulator estimates, never live |

## Unresolved evidence gaps
- No motion evidence yet. Playback proof is not proven live.
- Two S11 dirs are empty (`tt-health-baseline`, `tt-health-ocr-s11d`).
- No screenshots in either nichebench root. Only 3 PNG exist in s11, so OCR and geometry replay is thin for empty Litho trees.
- Postland covers IG and YT only. No TikTok postland capture.
- YT has 5 nichebench runs, the fewest. Some runs are thin (`r1_ig` 2 screens, `r2_yt` 18).
- S11 dumps are frozen historical captures with no screen order. Their DBs have no job or journal rows.
- Loose `.log` files in s11 sit outside run dirs.
- Open review items: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion, missing midpoint identity, crop destination + User 11/app enforcement, unguarded capture retry, stable ID need. Both YT regressions are still red.

## PRs and failed work
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `41120a1`. Local HEAD is `41120a1`. Never merge or push to main.
- Old doc revision `7a249a1` is superseded by this refresh; actual baseline `7e4d9a3` data is preserved.
- Metric rework: 11 failed before fixes (pre-search duplicates, conflicting labels, exact threshold); 37 green now.
- Guard controls: 4 integration failures in `8af1a55` were fixed by `7bd8dd4` + `510bf2c`; 38 green now. Later `f93d637` went 4 failed -> 71 passed.
- Crop hash: 2 failed before `c507a2b`; 19 pass now.
- IG Accounts: `90f41ad` fixed the `for_you` red test and short-list miss; 11 focused, 69 related, 8 replay pass. Simulated only.
- Playback privacy: `41120a1` fixed 17 red tests to 85 green plus 15 transport pass.
- Reviews flagged open items. `41120a1` review: midpoint identity, crop destination and User 11/app, unguarded capture retry, stable ID. `f93d637` static re-review: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion.
- Pending fixes are split between Gemini accounts on distinct files and remain uncommitted. Both YT regressions are still red until those land.
- No live probe has run. No live proof yet.

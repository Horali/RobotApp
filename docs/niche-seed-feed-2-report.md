# Niche seed feed 2 — interim report (2026-12-15)

Status: interim. Draft PR https://github.com/Horali/RobotApp/pull/13 head `2be0e2f`. No live results. Targets are pending.

## Goal
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ seed creators, `niche_watches_per_search` >= 10 at >= 90% niche watch share, and nightly feed_niche rising toward >= 70% by Day 4.

## Owner directive
- Live diagnostics are now allowed with active safeguards. Keep diagnostics distinct from final 3/3 proof after replay.
- vtubers only build probes are allowed now: any number and any duration.
- No daily search caps and no cooldown on vtubers probes.
- Log every search in `data/sst-tmp/live_search_ledger.json`.
- Keep all other guards: User 11 only and return to User 0, no Post/Share/Upload/CAPTCHA, no phone use 05:30-10:00 WIB, heat limits, lock rules, no window_override.json.
- Build measurement first. Live diagnostics are not final 3/3 proof.

## Evidence so far
- Inventory `a39f69d` (OpenCode DeepSeek high): 3 capture roots mapped with safe schemas and counts.
  - `RobotApp-niche\data\nichebench`: 17 runs, 1,110 screen JSON (IG 6, TT 6, YT 5).
  - `RobotApp\data\nichebench`: 2 runs, 114 screen JSON (IG 58, YT 56, TT 0).
  - `RobotApp\data\s11-2026-12-14`: 27 dirs, 2 empty, 25 `probe.db` with 0 rows, 3 PNG.
- Metric `2044cde` (Hydrogen _2): `tools/nsf2_metrics.py` adds the session `niche_watches_per_search` and share scorer, with 26 passing tests. Edge rework `2be0e2f` (OpenCode DeepSeek high) fixed pre-search duplicates, conflicting labels and exact threshold. 37 metric tests are green after 11 failed. Draft PR #13 is at head `2be0e2f`.
- Guard change `8af1a55` (Gemini Hydrogen _2) adds strict vtubers build-probe live controls. 49 targeted passed, 4 integration failures (2 idle status fixtures + 2 CLI compatibility) in concurrent work pending.
- Guard review (Astra codex_pro3 medium): blocked pending main status recheck before setup actions, account-scoped extension, safe cutoff/cleanup tests.
- Status path: `ClipMaker/tools/phone_robot.py:45` confirms `RobotApp/data/status.json` is correct.
- Nightly audit (OpenCode Luna): no code change. ClipMaker caller omits `--sample-feed-niche`. Plan: measure eligible distinct organic feed items already read. Keep first-post checks separate and ClipMaker read-only.
- Current playback proof work: Gemini Neon _2. Baseline and red tests pending.
- Phone preflight at 14:22 WIB (OpenCode Luna): USB transport, Infinix X6815D, User 0, normal initial state, idle battery 55%, 36.4 C, lock released, no app used. No live probe has run.
- Static audit (OpenCode Luna) found a shared ledger and a 6-minute code cap. It used obsolete round 1 scope. Discard its policy conclusion. Use the new directive above.
- No baseline numbers yet. No final live proof yet.

## Unit table
Quota is unknown where no telemetry is available. T3 `task_status` was inspected and has no quota field.

| Unit / task | Model / account | Rework rounds | Quota used |
| --- | --- | --- | --- |
| Baseline replay and playback proof | Gemini Neon _2 | 0 (in progress) | unknown (no telemetry) |
| Regression red tests (4 bugs) | Gemini Neon _3 | red tests committed `1b71c8f`; green pending | unknown (no telemetry) |
| Guard change `8af1a55` / live controls | Gemini Hydrogen _2 | 49 targeted passed; 4 integration failures pending | unknown (no telemetry) |
| Guard review | Astra codex_pro3 medium | blocked on 3 items | unknown (no telemetry) |
| Session metric `2044cde` + rework `2be0e2f` | Gemini Hydrogen _2; OpenCode DeepSeek high | 1 rework; 37 green after 11 failed | unknown (no telemetry) |
| Capture inventory `a39f69d` | OpenCode DeepSeek high | 0 | unknown (no telemetry) |
| Phone preflight + static audit + nightly audit | OpenCode Luna | 0 | unknown (no telemetry) |

## Target status
| Target | Status | Evidence |
| --- | --- | --- |
| 1. Offline seed_ok 100% on all captures | pending | baseline not built; 4 red tests committed, green pending |
| 2. Live 3/3 per app, 0 wasted searches | pending | preflight only; live diagnostics allowed with active safeguards |
| 3. niche_watches_per_search >= 10 live, >= 90% share | pending | metric scorer 37 green; no live data |
| 4. feed_niche nightly toward >= 70% Day 4, VPN drops 0 | pending | no live data; nightly audit plan only |
| Measure first (`nichebench.py` whole session + baseline) | pending | inventory done; baseline pending Gemini Neon _2 |

## Unresolved evidence gaps
- Matching metadata through sleep alone cannot prove playback. Playback evidence is missing.
- Two S11 dirs are empty (`tt-health-baseline`, `tt-health-ocr-s11d`).
- No screenshots in either nichebench root. Only 3 PNG exist in s11, so OCR and geometry replay is thin for empty Litho trees.
- Postland covers IG and YT only. No TikTok postland capture.
- YT has 5 nichebench runs, the fewest. Some runs are thin (`r1_ig` 2 screens, `r2_yt` 18).
- S11 dumps are frozen historical captures with no screen order. Their DBs have no job or journal rows.
- Loose `.log` files in s11 sit outside run dirs.

## PRs and failed work
- Draft PR https://github.com/Horali/RobotApp/pull/13 at head `2be0e2f`.
- Metric rework: 11 failed before fixes (pre-search duplicates, conflicting labels, exact threshold); 37 green now.
- Guard controls: 4 integration failures (2 idle status fixtures + 2 CLI compatibility) in concurrent work pending.
- Guard review blocked: main status recheck before setup actions, account-scoped extension, safe cutoff/cleanup tests.
- Nightly audit changed no code; ClipMaker caller omits `--sample-feed-niche`. Plan measures eligible distinct organic feed items already read, keeps first-post checks separate and ClipMaker read-only.
- No live probe has run. No failed live run recorded yet.

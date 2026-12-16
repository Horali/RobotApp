# Niche seed feed 2 — interim report (2026-12-15)

Status: interim (updated 2026-12-15 16:30 WIB). Handed over to Orchestrator Neon (T3 Code) with OpenCode DeepSeek V4.1 Flash (`high`) and OpenCode GPT-6 Luna (`none`) workers per the 16:00 WIB quota update; one final Astra review only. Draft PR https://github.com/Horali/RobotApp/pull/13 has audit coverage through `79c99e9` (Gemini Hydrogen _2, 75 green); branch work continues after it. Old doc revision `7a249a1` is superseded by this refresh. Live organic feed samples exist for TT and IG as diagnostics only; `nsf2_yt_pre5` read 10 YT Shorts positions with 0/0 items due to blank-Litho `reel_watch_player` nodes. STILL 0 scored seed proof (`nsf2_evidence.py`: 0/3 per app). No live NSF2 claim exists. Targets are pending. Plan Day 4 is pending and unscheduled.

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
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc `docs/niche-seed-feed-2-baseline.md`. The original tables are preserved. Correction `c5e4b59`: totals are 23 observed + 23 hybrid + 9 modeled = 55. All replay numbers are estimates, never live.
- Recorded counters `c5e4b59` (OpenCode DeepSeek high): 5 red -> 13 green. Of 19 runs, recorded `t=step name=search` attempts are 6/6/6 for IG/TT/YT. Full logged watches are IG 11, TT 5, YT 0. Partial watches: TT 1. Zero watches are motion-verifiable. S11 credit is not invented. YT `r2_yt` missed a result.
- Corrected baseline accounting: 23 observed cases (19 nichebench runs + 4 S11) + 23 hybrid cases (S11 with modeled prefix) + 9 modeled legacy scenarios = 55. The original 46-folder count is 17 `niche` + 2 `main_nichebench` + 27 `s11`; the 9 legacy scenarios are separate. Correction recorded in the baseline doc.
- Guarded proof `733ae6a` (Gemini Neon _3): 12 failed + 93 passed -> 106 pass. Player checks cover 3 points including midpoint. Capture is limited to local `data/nichebench`. No recapture retry after a USB drop. User 11 and package guards are checked.
- Interim full suite on a mixed revision: 9 failed, 1389 passed, 0 skipped in 1026 s (17:06). Exact ignored log: `C:\Users\child\PROJECTS\RobotApp-nsf2\data\nsf2-suite-first.txt` (ignored by `.gitignore` `data/` rule). The 9 failures are 2 original YT tests, 3 old watch-screen fakes and 4 old probe fixtures. Related focused suites passed later. A full stable rerun is required before any all-green claim.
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
- YT video-card/Litho fix `a09c9ea` (Gemini Neon _3): both YT red regressions -> 2 pass. 35 pass including all 4 regressions; 40 related pass. Guards 84 s video-card decision and duplicate unlabeled Litho geometry. Offline synthetic: 10+ exact creator Shorts on one search. GuardedScreen rejects unlabeled tiles in a real probe; visible channel-first route kept. Simulated only, never live.
- USB pin/identity module `26f1384` (Gemini Neon ultra): 24 new + 15 existing = 39 pass. Integration pending.
- Missing/late events, ledger and stable IDs `9c02b48` (Gemini Neon _2): adds `nsf2_verified_count` read-only callback. 10 red -> 113 pass.
- Docs `2107d9b` (OpenCode): records guard reviews and Instagram proof.
- Phone preflight at 14:22 WIB (OpenCode Luna): USB transport, Infinix X6815D, User 0, normal initial state, idle battery 55%, 36.4 C, lock released, no app used. No live probe has run. No live claim.
- Static audit (OpenCode Luna) found a shared ledger and a 6-minute code cap. It used obsolete round 1 scope. Discard its policy conclusion. Use the new directive above.
- Plan-date audit (OpenCode DeepSeek high): read-only immutable SQLite filtered for vtubers. First pending plan is IG Day 2, TT Day 1, YT Day 2. All Day 4 items are pending and unscheduled. No guarantee about WAL.
- Routes worth testing from old profile evidence:

| Route | Logged evidence | Note |
| --- | --- | --- |
| `r3_ig` `kobokanaeru` | 3 logged | Short IG profile route |
| `r4_ig` `moonahoshinova` | 3 logged | Short IG profile route |
| `r2_tt` `suisei_hosimati_hololive` | 3 logged | Window cutoff cut the run |
| `r5_tt` `hololive_official` | 2 logged + partial | Partial watch only |
| `r3_yt` `hololiveenglish` | `write_guard` only | No watch evidence |
| `r3b_yt` `ahoyvtuber` | Profile only | No watches logged |

- Passive organic sample `4c6e5da` (Gemini Neon ultra): 129 pass. Nightly passive organic sample is not deployed.
- Live entry integration `ebbbcd5` (Gemini Neon _2): USB and identity integration 18 red, then 4 failures left on old two-frame fixtures. DeepSeek fixture correction `c019bc8`: 4 fixture reds -> 130 green.
- Independent review `Neon _3` at `ebbbcd5`: allowed both diagnostics at hashes `722b166` and `0b9384d`.
- Strict offline replay audit at isolated `f482498` snapshot (OpenCode DeepSeek high): `python tools/nichebench.py --json --strict` exits 1; 14/55 pass, including 9/9 modeled legacy cases passing. 41/46 real capture cases fail: IG seed_ok 2/12, TT 0/6, YT 0/11 including hybrid prefixes; S11 24/27 fail. Historical 19 recorded runs have zero motion verification. Sanitized summary: `data/nsf2-audit/replay-audit-summary.json` (ignored). Snapshot is docs-only over `c5e4b59`; audit notes replay, benchmark and warmup code changed after the snapshot, so rerun is required.
- YouTube guarded route `e75affd` (Gemini Neon ultra): 39 pass. `r3_yt` capture screen-0030 allowed View Channel and blocked Subscribe; screen-0038 OCR `hololiveEnglish`; screen-0052 found six safe Shorts tiles but no later player. `postland_yt_stream` screen-0028 blank guard remains.
- YouTube integration `069e088` (Gemini Neon _3): 5 red -> 104 green. Actual integration of View Channel vs Subscribe, plus guarded blank-grid fallback. Live player proof is still missing.
- Local captures `4c60d7a` (Sonnet 5.5 high _3): 68 pass. New local worktree captures are included automatically alongside history.
- Antigravity Main Sonnet high quota stopped the replay unit. Ultra auditor and _2 ledger isolation also hit the 5h third-party quota; work moved to Gemini. Paired transport validation landed in `ea98d73`; independent read-only review `Neon _3` returned ALLOW. Stable snapshot suite at `1c4d7dc` is pending.
- TikTok probe `nsf2_tt_pre1` at 15:08 WIB (Gemini Hydrogen _2): WinError5 on output folder before lock. No phone use and no searches. New operator assigned. Never claim success before evidence.
- Verified-count continuation fix `a09785b` (Gemini Neon _3): 3 failed + 9 passed -> 94 green. Verified-count continuation across IG, TT and YT. 5 attempts zero-yield bound. Single search.
- TikTok probe `nsf2_tt_pre2` at 2026-12-15 15:16:52 WIB (OpenCode DeepSeek high): host status idle, lock cleanly released, only Infinix wireless mDNS alias available with no pinned USB, `device_guard` checked before the phone command, no positions, no measurable feed, ledger delta 0 with two preexisting entries preserved, IG/YT unstarted. Base Python 3.12 `-B` with nsf2 and main venv site-packages worked around the prior write failure. No device interaction. No WiFi sync.
- Host paired-transport probe (OpenCode DeepSeek high), 15:23 WIB: exact 1 active paired alias, USB absent. 15:25 WIB read-only serial matched exactly, but the literal model property differed from the adb inventory. No app activity. This check did not touch the phone UI.
- Paired transport validation `ea98d73` (Gemini Neon _2): opt-in `--verified-mdns`. It checks exact serial, properties and model, with exact space vs underscore allowed as the only difference. It does not sync Wi-Fi and does not reconnect to a new alias. USB stays the default. 144 tests passed. Independent read-only review `Neon _3`: ALLOW at `ea98d73`, with hashes nichebench `de1744b` and probe_device `efe5d56`; feed-only and creator routes allowed. Permanent link loss may prevent User 0 cleanup; never rebind.
- Paired identity check at 15:34 WIB (OpenCode DeepSeek high): confirmed exact property Infinix X6815D with space and exact serial; lock released. Host/app untouched.
- Ledger provenance `bae625a` (Gemini Hydrogen _3): 50 green. Reproduced the orphan IG 14:00/14:20 entries from an earlier fake using only SHARED_DATA patched with the new WORKTREE_DATA routing. Exact original process remains uncertain; ledger preserved hashes unchanged.
- Live CLI for feed-only probe: base Python 3.12 `-B` with `PYTHONPATH` set to nsf2 and main venv site-packages and `ROBOTAPP_BUILD_MODE=1`: `-m robotapp.warmup.nichebench --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 5 --label UNIQUE`.
- pre3 feed-only probes returned samples; see "Live organic feed samples, pre3" below. Diagnostic only, no live claim.
- Quota: Sonnet high Main replay, ultra auditor and _2 ledger isolation hit the 5h third-party quota. Work moved to Gemini.
- Stable snapshot suite at `1c4d7dc` is pending.
- Two preexisting orphan IG ledger entries at 14:00 and 14:20 in `data/sst-tmp/live_search_ledger.json` have provenance reproduced at `bae625a`; exact original process uncertain, hashes remain unchanged. Preserve them.
- Transition tests `98f45ef` (OpenCode DeepSeek): 10 transition tests red, 1 positive; all 10 now pass in `9b14a7f`.
- Verified continuation `0b71fdf` (OpenCode DeepSeek): 3 failed, 9 pass, 8 credits from 10.
- Replay transition fix `9b14a7f` (Gemini Neon ultra): the 10 original red transition cases now pass; 92 total tests green. Historical `--no-local --strict` replay still exits 1 on 55 cases (23 observed, 23 hybrid, 9 modeled). Observed replay `seed_ok`: IG 2/7, TT 0/6, YT 0/6. Hybrid replay `seed_ok`: IG 0/5, TT 0/0, YT 0/5. Historical missing transitions and stops still fail. No live motion evidence.
- Evidence auditor `710c932` (Sonnet 5.5 high ultra): 59 passed after 15 failures. Run `python tools/nsf2_evidence.py --strict`. VPN drops need a separate check.
- Independent selection experiment (Sonnet high _2, fresh history): confirmed no verified count calls in 18 simulations.
- Orchestrator switched to Pro2. Use Sonnet high via Antigravity for moderate work, Neon for safety reviews, and a single final Astra review only.
- Full-session playback proof tests `8ce3c2c`, S11 order/evidence roles `5427e17`, and verified owner recovery in probe cleanup `3551fbe` landed before the Orchestrator Neon handover.
- IG/TT search-results tap-stay guard + TikTok `end_item()` after `_follow_seed_profile()` `fa9acd2` (OpenCode DeepSeek high): 90 passed.
- YT OCR handle stat-merge fix `27e5a0e` (OpenCode DeepSeek high): `@vtubersclips905` + `5 videos` -> `@vtubersclips90`; `_safe_channel_row_target` right-side Subscribe trim; `test_nsf2_playback_proof.py` mock fix; 164 passed; legacy YouTube restored to 1/1 -> 9/9 legacy green.
- IG long-session niche-matching seed handle prioritization, non-niche pre-watch skip, and explicit ledger-dir seed history isolation `4beebc2` (OpenCode DeepSeek high): 135 passed; default behavior unchanged.
- Handoff update `65c1b3f` (OpenCode DeepSeek high): 59 lines.
- YouTube diagnostic `nsf2_yt_pre4` at 15:50:38 WIB: stopped on `account_guard` on `@vtubersclips905` (OCR merged `@vtubersclips90` + `5 videos`). No scored attempt.
- YouTube diagnostic `nsf2_yt_pre5` at 16:17:33 WIB (`--feed-only`): `verify_probe_account` PASSED live; 0 searches, 0 VPN drops, 0 cleanup errors, 36.7-38.1 C, User 0 restored; read 10 Shorts positions with 0/0 items due to blank-Litho `reel_watch_player` nodes. Diagnostic only, not seed proof.
- Orchestrator handover (16:30 WIB): Orchestrator Neon with OpenCode DeepSeek V4.1 Flash (`high`) and OpenCode GPT-6 Luna (`none`) per the 16:00 WIB quota update.
- STILL 0 scored seed proof (`nsf2_evidence.py`: 0/3 per app). No live seed proof yet. No final live proof yet. No live NSF2 claims.

### Live organic feed samples, pre3, and diagnostics pre4/pre5 (diagnostic only, 2026-12-15)
Three feed-only build probes ran on vtubers User 11 after the paired identity check. They are organic feed samples. They are not seed proof, not seed-watch proof, not nightly `feed_niche` and not Day 4 evidence. Reports and UI dumps stay in the ignored run dirs. This audit printed no raw text. `nsf2_yt_pre4` (non-feed probe, stopped on `account_guard`) and `nsf2_yt_pre5` (feed-only) are live diagnostics only.

| Run dir under `data/nichebench/` | App | Start WIB | Feed niche | Positions | Unique ids | Peak C | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `20261215-153521-863294-tiktok-nsf2_tt_pre3` | TT | 15:35:21 | 1/6 | 10 | 6 | 38.7 (start 38.3) | sampled |
| `20261215-153746-027548-instagram-nsf2_ig_pre3` | IG | 15:37:46 | 0/8 | 10 | 8 | 41.7 (start 41.1) | sampled |
| `20261215-153936-672535-youtube-nsf2_yt_pre3` | YT | 15:39:36 | 0/0 | 0 | 0 | none in report | `startup_limits` |
| `nsf2_yt_pre4` | YT | 15:50:38 | not measured | 0 | 0 | not reported | `account_guard` on `@vtubersclips905` (OCR handle + stat merge) |
| `nsf2_yt_pre5` | YT | 16:17:33 | 0/0 | 10 | 0 | 36.7-38.1 | `verify_probe_account` PASSED live; 0 searches, 0 VPN drops, 0 cleanup errors, User 0 restored; 0/0 items due to blank-Litho `reel_watch_player` nodes |

- TT: organic feed confirmed, guard 1/1. 9 swipes, 1 not moved and 1 retry recovered. 3 ad frames excluded. 29 dumps with 7 byte-identical duplicates, 0 empty or unreadable. Searches 0, ledger delta 0, VPN drops 0.
- IG: organic feed confirmed, guard 1/1. 26 dumps, 1 byte-identical duplicate, 0 ads, 0 empty or unreadable. 11 pre-feed frames carried only app-chrome labels (`instagram home feed`, `edit profile`), with no search UI residue. Searches 0, ledger delta 0, VPN drops 0.
- YT: stopped before any app interaction with `startup_limits`; detail "requires under 42 C and at least 26% battery". 0 positions, 0 dumps, guard 0/1. No numeric temperature or battery value is in the report.
- Ledger `data/sst-tmp/live_search_ledger.json`: 2 entries, both preexisting orphan IG 14:00/14:20. Delta 0. SHA256 `82dec425206b010769f1d987acd36d9f77878654dbd710b3915fd2f8b005e636` preserved.
- Cleanup: no `cleanup_error` event in the three `events.json` files.
- Limits: no seed, no watch and no motion evidence, so `niche_watch_share` is 0/0 and these samples support no target. IG 41.7 C is close to the 42 C start bound. YT produced no sample.

## Agent setup
Agent quota is unavailable; T3 `task_status` has no quota field. Every row records `unavailable (no telemetry)`.
Routing: Pro2 orchestrator; Sonnet high via Antigravity for moderate work; Neon for safety reviews; single final Astra review only.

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
| YT video-card + Litho fix `a09c9ea` | Gemini Neon _3 | 2 YT red -> 2 pass; 35 pass incl all 4 regressions; 40 related; simulated 10+ exact creator Shorts/1 search | unavailable (no telemetry) |
| USB pin/identity module `26f1384` | Gemini Neon ultra | 24 new + 15 existing = 39 pass; integration pending | unavailable (no telemetry) |
| Playback credit + ledger + stable IDs `9c02b48` | Gemini Neon _2 | 10 red -> 113 pass; `nsf2_verified_count` read-only callback | unavailable (no telemetry) |
| Docs `2107d9b` | OpenCode | 0 | unavailable (no telemetry) |
| Phone preflight + static audit + nightly audit | OpenCode Luna | 0 | unavailable (no telemetry) |
| Recorded counters + corrected baseline `c5e4b59` | OpenCode DeepSeek high | 5 red -> 13 green; 23 observed + 23 hybrid + 9 modeled = 55; no invented S11 credit | unavailable (no telemetry) |
| Guarded playback proof `733ae6a` | Gemini Neon _3 | 12 failed + 93 passed -> 106 pass; 3-point checks incl midpoint; local data only; no USB-drop recapture retry; User 11 + package guards | unavailable (no telemetry) |
| Plan dates + routes audit (read-only SQLite) | OpenCode DeepSeek high | 0; first pending IG Day 2, TT Day 1, YT Day 2; all Day 4 pending unscheduled; no WAL guarantee | unavailable (no telemetry) |
| Interim full suite on mixed revision | local test run | 9 failed, 1389 passed, 0 skipped, 1026 s; log `data/nsf2-suite-first.txt`; focused suites passed later; stable rerun required | unavailable (no telemetry) |
| Passive organic feed sample `4c6e5da` | Gemini Neon ultra | 0; 129 pass; not deployed | unavailable (no telemetry) |
| Live entry USB/identity integration `ebbbcd5` + fixture fix `c019bc8` | Gemini Neon _2; OpenCode DeepSeek | 18 red -> 4 old two-frame fixture failures left; `c019bc8` corrected fixtures -> 130 pass | unavailable (no telemetry) |
| Independent review at `ebbbcd5` | Gemini Neon _3 | 0; allowed both diagnostics at hashes `722b166`, `0b9384d` | unavailable (no telemetry) |
| Transition tests `98f45ef` + verified continuation `0b71fdf` | OpenCode DeepSeek | 10 transition tests red + 1 positive; continuation 3 failed, 9 pass, 8 credits from 10; fixes pending | unavailable (no telemetry) |
| Evidence auditor `710c932` | Sonnet 5.5 high ultra | 15 failures -> 59 passed; `python tools/nsf2_evidence.py --strict`; VPN drops need separate check | unavailable (no telemetry) |
| Independent selection experiment | Sonnet high _2 (fresh history) | 0; no verified count calls in 18 simulations | unavailable (no telemetry) |
| TikTok probe `nsf2_tt_pre1` (15:08 WIB) | Gemini Hydrogen _2 | failed before lock: WinError5 on output folder; no phone or searches; new operator assigned | unavailable (no telemetry) |
| Strict replay audit at `f482498` | OpenCode DeepSeek high | 0; exit 1; 14/55 pass (9/9 modeled, 41/46 real fail; IG 2/12, TT 0/6, YT 0/11; S11 24/27 fail); zero motion verification in 19 runs | unavailable (no telemetry) |
| YouTube guarded route `e75affd` | Gemini Neon ultra | 0; 39 pass; 0030 View Channel allowed / Subscribe blocked; 0038 OCR hololiveEnglish; 0052 six safe Shorts tiles, no later player; 0028 blank guard remains | unavailable (no telemetry) |
| YouTube integration `069e088` | Gemini Neon _3 | 5 red -> 104 green; actual View Channel vs Subscribe integration; guarded blank-grid fallback; missing live player proof | unavailable (no telemetry) |
| Ledger provenance `bae625a` | Gemini Hydrogen _3 | 50 green; reproduced orphan IG 14:00/14:20 from earlier fake using only SHARED_DATA patched with new WORKTREE_DATA routing; exact original process uncertain; preserved hashes unchanged | unavailable (no telemetry) |
| DeepSeek 15:34 WIB paired identity check | OpenCode DeepSeek high | exact Infinix X6815D property with space and serial confirmed; lock released; no app activity | unavailable (no telemetry) |
| pre3 feed-only probes TT/IG/YT | OpenCode DeepSeek (probe + audit) | audit: TT 1/6, IG 0/8 organic feed at 10 positions each, YT `startup_limits`; no seed, no watch; no live claim | unavailable (no telemetry) |
| PR13 audit through `79c99e9` | Gemini Hydrogen _2 | 75 green | unavailable (no telemetry) |
| Cleanup helper `d928fac` | Gemini Neon _3 | 16 red -> 99 green; integration pending | unavailable (no telemetry) |
| S11 audit | OpenCode DeepSeek high | 10 seeds, 5 guards, 3 feed, 2 negative_feed, 7 health; no full seed chain | unavailable (no telemetry) |
| Local capture inclusion `4c60d7a` | Sonnet 5.5 high _3 | 0; 68 pass; new local captures included automatically | unavailable (no telemetry) |
| Replay unit (stopped) | Antigravity Main Sonnet high | stopped on quota; no result | unavailable (no telemetry); stopped on quota |
| Continuing changes | Gemini Neon ultra / _2 / _3 | 9b14a7f, ea98d73, bae625a and 069e088 landed; PR13 pushed through 069e088 | unavailable (no telemetry); moved from Sonnet quota |
| Verified-count continuation `a09785b` | Gemini Neon _3 | 3 failed + 9 passed -> 94 green; verified-count continuation across IG, TT, YT; 5 attempts zero-yield bound; single search | unavailable (no telemetry) |
| TikTok probe `nsf2_tt_pre2` (15:16:52 WIB) | OpenCode DeepSeek high | host status idle, lock cleanly released; Infinix wireless mDNS alias only, no pinned USB; `device_guard` before phone command; no positions; no measurable feed; ledger delta 0 with 2 preexisting entries; IG/YT unstarted; no device interaction; no WiFi sync; base Python 3.12 `-B` with nsf2 + main venv site-packages worked around prior write failure | unavailable (no telemetry) |
| Replay transition fix `9b14a7f` | Gemini Neon ultra | 10 original red transition cases now pass; 92 total green; historical `--no-local --strict` exit 1 on 55 cases | unavailable (no telemetry) |
| Host paired-transport probe 15:23/15:25 WIB | OpenCode DeepSeek high | exact 1 active paired alias, USB absent; read-only serial exact, literal model property differed from adb inventory; no app activity | unavailable (no telemetry) |
| Paired transport validation `ea98d73` | Gemini Neon _2 | opt-in `--verified-mdns`; exact serial/props/model check; no Wi-Fi sync or new-alias reconnect; USB default; 144 tests passed | unavailable (no telemetry) |
| First review of `ea98d73` | Gemini Neon ultra | stopped on quota; `_3` assigned | quota hit |
| Independent read-only review of `ea98d73` | Gemini Neon _3 | ALLOW at `ea98d73`; hashes nichebench `de1744b`, probe_device `efe5d56`; feed-only and creator allowed; permanent link loss may prevent User 0 cleanup, never rebind | unavailable (no telemetry) |
| Sonnet high Main replay / ultra auditor / _2 ledger isolation | Antigravity Sonnet high | hit 5h third-party quota; moved to Gemini | quota hit |
| Stable snapshot suite at `1c4d7dc` | pending | not run yet | unavailable (no telemetry) |
| Old doc revision `7a249a1` | prior revision | superseded by this refresh; baseline data unchanged | unavailable (no telemetry) |
| Handover units — Luna audits | OpenCode GPT-6 Luna (`none`) | Orchestrator Neon handover per 16:00 WIB quota update | unavailable (no telemetry) |
| Handover units — DeepSeek replay/evidence/thermal checks | OpenCode DeepSeek V4.1 Flash (`high`) | Orchestrator Neon handover per 16:00 WIB quota update | unavailable (no telemetry) |
| Full-session playback proof `8ce3c2c` / S11 order+evidence `5427e17` / verified owner recovery in probe cleanup `3551fbe` | OpenCode DeepSeek V4.1 Flash (`high`) | landed before handover; `3551fbe` integrates verified owner recovery from `d928fac` | unavailable (no telemetry) |
| IG/TT tap-stay guard + TT `end_item()` `fa9acd2` | OpenCode DeepSeek V4.1 Flash (`high`) | 0; 90 passed | unavailable (no telemetry) |
| YT OCR handle stat-merge + Subscribe trim + playback mock `27e5a0e` | OpenCode DeepSeek V4.1 Flash (`high`) | 0; 164 passed; legacy YouTube 1/1 -> 9/9 green | unavailable (no telemetry) |
| IG long-session niche-handle seed priority `4beebc2` | OpenCode DeepSeek V4.1 Flash (`high`) | 0; 135 passed; default behavior unchanged | unavailable (no telemetry) |
| Handoff update `65c1b3f` | OpenCode DeepSeek V4.1 Flash (`high`) | 0; 59 lines | unavailable (no telemetry) |
| YouTube diagnostics `nsf2_yt_pre4` / `nsf2_yt_pre5` | OpenCode DeepSeek V4.1 Flash (`high`) | pre4 stopped on `account_guard` (`@vtubersclips905`); pre5 `verify_probe_account` PASSED live, 0 searches, 0 VPN drops, 0 cleanup errors, 36.7-38.1 C, User 0 restored, 10 positions with 0/0 items (blank-Litho `reel_watch_player`); diagnostic only | unavailable (no telemetry) |

## Target status
| Target | Status | Evidence |
| --- | --- | --- |
| 1. Offline seed_ok 100% on all captures | pending | Strict audit at isolated `f482498`: exit 1, 14/55 pass (9/9 modeled pass; 41/46 real fail; seed_ok IG 2/12, TT 0/6, YT 0/11 incl hybrid prefixes; S11 24/27 fail). `9b14a7f` (Neon ultra): 10 original red transition cases now pass, 92 total green; historical `--no-local --strict` still exits 1 on 55 cases (23 observed, 23 hybrid, 9 modeled); observed seed_ok IG 2/7, TT 0/6, YT 0/6; hybrid IG 0/5, TT 0/0, YT 0/5; missing transitions and stops still fail. `e75affd` YT route 39 pass; integration `069e088` (Neon _3) 5 red -> 104 green with actual View Channel vs Subscribe and guarded blank-grid fallback, but live player proof missing and screen-0028 blank guard remains; `bae625a` ledger provenance 50 green; `a09785b` verified-count continuation 3 failed + 9 passed -> 94 green. `ea98d73` transport validation 144 tests pass, independent Neon _3 read-only review ALLOW at hashes nichebench `de1744b`, probe_device `efe5d56`. Interim full suite on mixed revision has 9 failures; stable snapshot suite at `1c4d7dc` pending. |
| 2. Live 3/3 per app, 0 wasted searches | pending | TT `nsf2_tt_pre1` at 15:08 WIB failed before lock (WinError5 output folder). TT `nsf2_tt_pre2` at 15:16:52 WIB: host status idle, lock cleanly released, Infinix wireless mDNS alias only, no pinned USB, `device_guard` before phone command, no positions, no measurable feed, ledger delta 0, IG/YT unstarted, no device interaction, no WiFi sync. DeepSeek 15:34 WIB paired identity check: exact Infinix X6815D property with space and serial confirmed, lock released, no app activity. pre3 feed-only diagnostics: TT 15:35:21 WIB organic feed 1/6 at 10 positions, IG 15:37:46 WIB 0/8 at 10 positions, YT 15:39:36 WIB `startup_limits` before app interaction. No seed pass, no scored attempt, no live NSF2 claim. Old routes are candidates only. |
| 3. niche_watches_per_search >= 10 live, >= 90% share | pending | Strict replay at `f482498`: 41/46 real fail, YT 0/11 seed_ok, zero motion verification across historical 19 runs; recorded searches 6 each. `a09785b` 94 green verified-count continuation across IG/TT/YT with 5 attempts zero-yield bound, single search (offline only). Simulated routes are not live. pre3 feed-only samples had 0 searches and 0 watches, so `niche_watch_share` is 0/0 and no watch metric exists yet. |
| 4. feed_niche nightly toward >= 70% Day 4, VPN drops 0 | pending | Plan first pending IG Day 2, TT Day 1, YT Day 2. All Day 4 pending unscheduled. Passive organic sample `4c6e5da` 129 pass but not deployed. pre3 daytime diagnostic organic samples (TT 1/6, IG 0/8, YT not sampled) are not nightly `feed_niche` and support no Day 4 claim. VPN drops were 0 in the three pre3 reports; nightly VPN drops need a separate check. |
| Measure first (`nichebench.py` whole session + baseline) | done (baseline `7e4d9a3`, corrected `c5e4b59`) | Original baseline preserved with correction: 23 observed + 23 hybrid + 9 modeled = 55; simulator estimates, never live. |

## Unresolved evidence gaps
- Strict audit at isolated `f482498` snapshot: exit 1, 14/55 pass (9/9 modeled pass, 41/46 real fail; IG 2/12, TT 0/6, YT 0/11; S11 24/27 fail). Historical 19 runs have zero motion verification.
- Current historical `--no-local --strict` replay (`9b14a7f`): exit 1 on 55 cases (23 observed, 23 hybrid, 9 modeled). Observed seed_ok IG 2/7, TT 0/6, YT 0/6; hybrid seed_ok IG 0/5, TT 0/0, YT 0/5. Historical missing transitions and stops still fail. The 10 original red transition cases now pass; 92 total green.
- No live motion evidence yet. Playback proof is not proven live. TT `nsf2_tt_pre1` failed before lock (WinError5 output folder; no phone or searches); new operator assigned.
- YouTube integration `069e088` landed (5 red -> 104 green) with actual View Channel vs Subscribe and guarded blank-grid fallback. `r3_yt` screen-0052 has six safe Shorts tiles but no later player; live player proof is still missing. `postland_yt_stream` screen-0028 blank guard remains.
- Continuation fix `0b71fdf` status: 3 failed, 9 pass (8 credits from 10). Transition fix landed in `9b14a7f`.
- Host paired-transport probe at 15:23 WIB: exact 1 active paired alias, USB absent. 15:25 read-only serial matched exactly, but literal model property differed from adb inventory. No app activity.
- Paired transport validation `ea98d73` (Neon _2): 144 tests passed. Independent read-only review `Neon _3`: ALLOW at `ea98d73`, hashes nichebench `de1744b`, probe_device `efe5d56`; feed-only and creator allowed; permanent link loss may prevent User 0 cleanup, never rebind. Ultra Neon quota stopped the first review.
- Antigravity Main Sonnet high quota stopped the replay unit. Ultra auditor and _2 ledger isolation also hit the 5h third-party quota; work moved to Gemini. Stable snapshot suite at `1c4d7dc` is pending.
- Two preexisting orphan IG ledger entries at 14:00 and 14:20 have provenance reproduced at `bae625a`: 50 green, earlier fake used only SHARED_DATA patched with new WORKTREE_DATA routing; exact original process uncertain, ledger preserved hashes unchanged; preserve them.
- pre3 feed-only probes produced samples, not proof: TT 1/6 and IG 0/8 organic feed at 10 positions each, YT `startup_limits` before app interaction. No seed, no watch, no motion evidence. Use base Python 3.12 `-B` with nsf2 + main venv site-packages and `ROBOTAPP_BUILD_MODE=1 -m robotapp.warmup.nichebench --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 5 --label UNIQUE`.
- Passive organic sample `4c6e5da` is not deployed. VPN drops need a separate check from `python tools/nsf2_evidence.py --strict`.
- Full suite on a stable revision is not rerun yet. The 9 failures in `data/nsf2-suite-first.txt` need a stable rerun.
- Two S11 dirs are empty (`tt-health-baseline`, `tt-health-ocr-s11d`).
- No screenshots in either nichebench root. Only 3 PNG exist in s11, so OCR and geometry replay is thin for empty Litho trees.
- Postland covers IG and YT only. No TikTok postland capture.
- YT has 5 nichebench runs, the fewest. Some runs are thin (`r1_ig` 2 screens, `r2_yt` 18).
- S11 dumps are frozen historical captures with no screen order. Their DBs have no job or journal rows.
- Loose `.log` files in s11 sit outside run dirs.
- Plan-date read used immutable SQLite on a filtered vtubers view. No guarantee about WAL.
- Open review items: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion, missing midpoint identity, crop destination + User 11/app enforcement, unguarded capture retry, stable ID need. USB pin module integration pending.

## Live acceptance checklist

### Strict user constraints (verbatim from the main goal file)
HARD GUARDS from `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`:
1. Phone: vtubers user 11 only; return to User 0 at the end. Never the Samsung (SM_*), never other brands, never GTA 6 Clips (a71775cd...).
2. Never press Post/Share/Upload. Never type passwords or codes. Never solve a CAPTCHA (stop: NeedsHuman). Never tap Play "Download". Never uninstall an app or clear its data.
3. Daytime live runs on vtubers are allowed now, in build mode (build=True), any length. Never create window_override.json. No phone use 05:30-10:00 WIB (the posting run). Stop live work if a ClipMaker sitting starts (data/status.json).
4. vtubers only: no search cap, no write caps, any number of probes (keep logging searches in data/sst-tmp/live_search_ledger.json). Every other brand keeps all its limits.
5. Take the phone lock; wait, never break it. Heat: start below 42 C, stop at 45 C. Do not run the robot Wi-Fi sync.
6. Do not loosen gates or is_niche. All RobotApp tests and ClipMaker tests/test_warmup_gates.py pass.
7. Never read or print secrets, .env, tokens or passwords.
8. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution. Never merge, never push to main.
9. Keep handoffs/niche-seed-feed-2.md (max 60 lines) up to date after each win.

### Accepted live evidence (all must hold)
- [ ] Each app (IG, TT, YT) has 3 consecutive scored attempts that pass, with 2 different creators across those 3 attempts.
- [ ] Each search returns >= 10 unique verified niche watches at >= 90% actual watch time.
- [ ] Count unique verified playback only after the actual ledger reservation. Do not count duplicates, ads, placeholders, app chrome, or unverified watches.
- [ ] Keep search-free diagnostics separate from the 3 consecutive scored attempts. Do not mix them into a scored run.
- [ ] Log every search in `data/sst-tmp/live_search_ledger.json`. Keep every failure; never retry to hide a failed run.
- [ ] Stop on every stop condition (heat, lock, posting window, ClipMaker sitting, CAPTCHA, posting press). Do not bypass them.
- [ ] `feed_niche` printed per app every night with source and date for each feed reading. Do not claim the >= 70% Day 4 target before live numbers show it. Plan Day 4 is unconfirmed.
- [ ] VPN drops stay 0.

### Attempts per app
| App | Search-free diagnostics | Scored attempts (consecutive) | Best result | Live acceptance |
| --- | --- | --- | --- | --- |
| Instagram | `nsf2_ig_pre3` at 15:37:46 WIB: feed-only organic sample 0/8 niche over 10 positions and 8 unique ids; peak 41.7 C; 0 searches, ledger delta 0, VPN drops 0, guard 1/1; no seed | none | 0/8 organic feed | pending |
| TikTok | `nsf2_tt_pre1` at 15:08 WIB failed before lock (WinError5 output folder; no phone or searches). `nsf2_tt_pre2` at 15:16:52 WIB: host status idle, lock cleanly released, Infinix mDNS alias only, no pinned USB, `device_guard` before phone command, no positions, no measurable ledger delta (0 with 2 preexisting entries), no device interaction, no WiFi sync. DeepSeek 15:34 WIB paired identity check confirmed exact Infinix X6815D property with space and serial; lock released; no app activity. `nsf2_tt_pre3` at 15:35:21 WIB: feed-only organic sample 1/6 niche over 10 positions and 6 unique ids, peak 38.7 C, 0 searches, ledger delta 0, VPN drops 0, guard 1/1; no seed | none | 1/6 organic feed | pending |
| YouTube | `nsf2_yt_pre3` at 15:39:36 WIB: feed-only probe stopped on `startup_limits` before app interaction (requires under 42 C and at least 26% battery); 0 positions, 0 dumps, guard 0/1; no numeric reading in the report. `nsf2_yt_pre4` at 15:50:38 WIB: stopped on `account_guard` on `@vtubersclips905` (OCR merged `@vtubersclips90` + `5 videos`); no scored attempt. `nsf2_yt_pre5` at 16:17:33 WIB: feed-only, `verify_probe_account` PASSED live, 0 searches, 0 VPN drops, 0 cleanup errors, 36.7-38.1 C, User 0 restored; read 10 Shorts positions with 0/0 items due to blank-Litho `reel_watch_player` nodes; diagnostic only, no seed proof. STILL 0 scored seed proof (`nsf2_evidence.py`: 0/3 per app) | none | 0/0 items at 10 positions (pre5, diagnostic) | pending |

Feed-only diagnostics did reach the app UI: TT and IG returned organic feed samples with 0 searches. YT stopped on `startup_limits` before app interaction. No scored attempt exists and no seed or watch is proven. Every failed or stopped attempt must be kept in this table and in the evidence list when it happens.

## PRs and failed work
- Draft PR https://github.com/Horali/RobotApp/pull/13: audit coverage through `79c99e9` (Gemini Hydrogen _2, 75 green); later branch commits follow. No push or merge now. Never merge or push to main.
- Landed commits: `8ce3c2c` (full-session playback proof tests), `5427e17` (S11 order/evidence roles), `3551fbe` (verified owner recovery in probe cleanup).
- `fa9acd2` (OpenCode DeepSeek high): IG/TT search-results tap-stay guard + TikTok `end_item()` after `_follow_seed_profile()`; 90 passed.
- `27e5a0e` (OpenCode DeepSeek high): YT OCR handle stat-merge fix (`@vtubersclips905` + `5 videos` -> `@vtubersclips90`), `_safe_channel_row_target` right-side Subscribe trim, `test_nsf2_playback_proof.py` mock fix; 164 passed; legacy YouTube restored to 1/1 -> 9/9 legacy green.
- `4beebc2` (OpenCode DeepSeek high): IG long-session niche-matching seed handle prioritization, non-niche pre-watch skip, explicit ledger-dir seed history isolation; 135 passed; default behavior unchanged.
- `65c1b3f` (OpenCode DeepSeek high): handoff update, 59 lines.
- Orchestrator handover (16:30 WIB): Orchestrator Neon with OpenCode DeepSeek V4.1 Flash (`high`) and OpenCode GPT-6 Luna (`none`) per the 16:00 WIB quota update; one final Astra review only.
- Live diagnostics: `nsf2_yt_pre4` at 15:50:38 WIB stopped on `account_guard` on `@vtubersclips905`; `nsf2_yt_pre5` at 16:17:33 WIB (`--feed-only`): `verify_probe_account` PASSED live, 0 searches, 0 VPN drops, 0 cleanup errors, 36.7-38.1 C, User 0 restored, 10 Shorts positions read with 0/0 items due to blank-Litho `reel_watch_player` nodes. Diagnostic only; STILL 0 scored seed proof (`nsf2_evidence.py`: 0/3 per app).
- YouTube integration `069e088` (Gemini Neon _3): 5 red -> 104 green; actual View Channel vs Subscribe integration; guarded blank-grid fallback; live player proof still missing.
- Ledger provenance `bae625a` (Gemini Hydrogen _3): 50 green; reproduced orphan IG 14:00/14:20 from earlier fake using only SHARED_DATA patched with new WORKTREE_DATA routing; exact original process uncertain; ledger preserved hashes unchanged.
- DeepSeek 15:34 WIB paired identity check: exact Infinix X6815D property with space and serial confirmed; lock released; no app activity.
- pre3 feed-only probes: TT `20261215-153521-863294-tiktok-nsf2_tt_pre3`, IG `20261215-153746-027548-instagram-nsf2_ig_pre3`, YT `20261215-153936-672535-youtube-nsf2_yt_pre3`; CLI base Python 3.12 `-B` with `PYTHONPATH` nsf2 + main venv site-packages and `ROBOTAPP_BUILD_MODE=1 -m robotapp.warmup.nichebench --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 5 --label UNIQUE`; samples only, no seed proof, no live claim.
- PR13 audit coverage through `79c99e9` (Gemini Hydrogen _2): 75 green. Later `d928fac` (Neon _3) cleanup helper: 16 red -> 99 green, integration pending. S11 audit: 10 seeds, 5 guards, 3 feed, 2 negative_feed, 7 health; no full seed chain.
- Replay transition fix `9b14a7f` (Gemini Neon ultra): 10 original red transition cases now pass, 92 total green; historical `--no-local --strict` exit 1 on 55 cases; observed seed_ok IG 2/7, TT 0/6, YT 0/6; hybrid IG 0/5, TT 0/0, YT 0/5; missing transitions and stops still fail; no live motion evidence.
- Host paired-transport probe 15:23/15:25 WIB (OpenCode DeepSeek high): exact 1 active paired alias, USB absent; read-only serial exact, literal model property differed from adb inventory; no app activity.
- Paired transport validation `ea98d73` (Gemini Neon _2): opt-in `--verified-mdns`, exact serial/props/model checks with exact space vs underscore only, no Wi-Fi sync or reconnect to a new alias, USB default; 144 tests passed. Ultra Neon quota stopped first review; independent read-only review `Neon _3` returned ALLOW at `ea98d73` with hashes nichebench `de1744b`, probe_device `efe5d56`; feed-only and creator allowed; permanent link loss may prevent User 0 cleanup, never rebind.
- Verified-count continuation `a09785b` (Gemini Neon _3): 3 failed + 9 passed -> 94 green; verified-count continuation across IG, TT, YT; 5 attempts zero-yield bound; single search.
- `nsf2_tt_pre2` at 15:16:52 WIB (OpenCode DeepSeek high): no device interaction; host status idle; lock cleanly released; Infinix wireless mDNS alias only; no pinned USB; `device_guard` before phone command; no positions; no measurable feed; ledger delta 0 with two preexisting entries; IG/YT unstarted; no WiFi sync; base Python 3.12 `-B` with nsf2 + main venv site-packages worked around prior write failure.
- Paired transport validation `ea98d73`: independent read-only review `Neon _3` returned ALLOW (hashes nichebench `de1744b`, probe_device `efe5d56`); feed-only and creator allowed; permanent link loss may prevent User 0 cleanup, never rebind.
- Sonnet high Main replay, ultra auditor and _2 ledger isolation hit the 5h third-party quota; moved to Gemini. Stable snapshot suite at `1c4d7dc` is pending.
- Old doc revision `7a249a1` is superseded by this refresh; actual baseline `7e4d9a3` data is preserved. Correction `c5e4b59` changes labels and totals to 23 observed + 23 hybrid + 9 modeled = 55. Original baseline tables stay unchanged.
- Metric rework: 11 failed before fixes (pre-search duplicates, conflicting labels, exact threshold); 37 green now.
- Guard controls: 4 integration failures in `8af1a55` were fixed by `7bd8dd4` + `510bf2c`; 38 green now. Later `f93d637` went 4 failed -> 71 passed.
- Crop hash: 2 failed before `c507a2b`; 19 pass now.
- IG Accounts: `90f41ad` fixed the `for_you` red test and short-list miss; 11 focused, 69 related, 8 replay pass. Simulated only.
- Playback privacy: `41120a1` fixed 17 red tests to 85 green plus 15 transport pass.
- Reviews flagged open items. `41120a1` review: midpoint identity, crop destination and User 11/app, unguarded capture retry, stable ID. `f93d637` static re-review: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion.
- YT video-card/Litho fix `a09c9ea`: 2 YT red -> 2 pass; 35 incl all 4 regressions; 40 related; offline synthetic 10+ exact creator Shorts on one search. Simulated only.
- USB pin `26f1384`: 24 new + 15 existing = 39 pass; integration pending.
- Playback credit `9c02b48`: 10 red -> 113 pass; `nsf2_verified_count` read-only callback; ledger + stable IDs.
- Recorded counters `c5e4b59`: 5 red -> 13 green. 19 runs gave search attempts 6/6/6 and watches full 11/5/0, partial 0/1/0 for IG/TT/YT. Zero motion-verifiable. No invented S11 credit. Corrected total 23 observed + 23 hybrid + 9 modeled = 55.
- Guarded proof `733ae6a`: 12 failed + 93 passed -> 106 pass. 3-point player checks incl midpoint; local data/nichebench only; no recapture retry after USB drop; User 11 and package guards.
- Interim full suite on mixed revision: 9 failed, 1389 passed, 0 skipped in 1026 s. Exact log: `C:\Users\child\PROJECTS\RobotApp-nsf2\data\nsf2-suite-first.txt`. Failures are 2 original YT, 3 old watch screen fakes, 4 old probe fixtures. Related focused suites passed later. Full stable rerun still required.
- Plan-date audit: first pending IG Day 2, TT Day 1, YT Day 2. All Day 4 pending unscheduled. Read-only immutable SQLite; no WAL guarantee.
- Passive organic sample `4c6e5da`: 129 pass; not deployed.
- Live entry integration `ebbbcd5`: 18 red -> 4 old two-frame fixture failures left; DeepSeek fixture fix `c019bc8` 4 fixture reds -> 130 green. Neon _3 independent review at `ebbbcd5` allowed both diagnostics at hashes `722b166` and `0b9384d`.
- Strict offline audit at isolated `f482498` snapshot (OpenCode DeepSeek high): exit 1, 14/55 pass (9/9 modeled pass; 41/46 real fail; IG 2/12, TT 0/6, YT 0/11 incl hybrid prefixes; S11 24/27 fail). Historical 19 runs have zero motion verification. Sanitized summary `data/nsf2-audit/replay-audit-summary.json` (ignored).
- YouTube guarded route `e75affd` (Gemini Neon ultra): 39 pass; `r3_yt` screen-0030 allowed View Channel and blocked Subscribe, 0038 OCR `hololiveEnglish`, 0052 six safe Shorts tiles but no later player. Integration `069e088` (Neon _3): 5 red -> 104 green; actual View Channel vs Subscribe and guarded blank-grid fallback; live player proof missing. `postland_yt_stream` screen-0028 blank guard remains.
- Local captures `4c60d7a` (Sonnet 5.5 high _3): 68 pass; new local captures included automatically.
- Antigravity Main Sonnet high quota stopped replay unit. Neon ultra continuing changes.
- Transition tests `98f45ef`: 10 transition tests red, 1 positive. Verified continuation `0b71fdf`: 3 failed, 9 pass, 8 credits from 10. Fixes pending.
- Evidence auditor `710c932` (Sonnet 5.5 high ultra): 59 passed after 15 failures; run `python tools/nsf2_evidence.py --strict`; VPN drops need a separate check.
- Independent selection experiment (Sonnet high _2, fresh history): no verified count calls in 18 simulations.
- TikTok probe `nsf2_tt_pre1` at 15:08 WIB (Gemini Hydrogen _2): WinError5 on output folder before lock; no phone or searches; new operator assigned.
- Two preexisting orphan IG ledger entries at 14:00/14:20 in `data/sst-tmp/live_search_ledger.json` have provenance reproduced at `bae625a`; exact original process uncertain; ledger preserved hashes unchanged; preserve them.
- Orchestrator switched to Pro2. Moderate work uses Sonnet high via Antigravity; Neon does safety reviews; one final Astra review only.
- Agent quota unavailable for every unit; no telemetry exists.
- No push or merge now. pre3 feed-only diagnostics recorded: TT 1/6 and IG 0/8 organic feed samples, YT `startup_limits`; no seed or watch proof; no live NSF2 claim. Plan Day 4 pending. Never claim success before evidence.

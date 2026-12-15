# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 15:44 WIB
Agent: T3 Code Astra NSF2
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`.
- Owner directive: vtubers build probes allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Draft PR https://github.com/Horali/RobotApp/pull/13 is pushed through `069e088`. No push or merge now. Old doc revision `7a249a1` superseded.
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc. Correction `c5e4b59`: 23 observed + 23 hybrid + 9 modeled = 55. Replay numbers are estimates, never live.
- Strict audit at isolated `f482498` (OpenCode DeepSeek high): exit 1, 14/55 pass (9/9 modeled pass; 41/46 real fail; seed_ok IG 2/12, TT 0/6, YT 0/11; S11 24/27 fail). Historical 19 runs have zero motion verification. Summary `data/nsf2-audit/replay-audit-summary.json` (ignored). Needs rerun on current code.
- Recorded counters `c5e4b59`: 5 red -> 13 green. 19 runs: search attempts 6/6/6 IG/TT/YT; full watches IG 11, TT 5, YT 0; partial TT 1. Zero motion-verifiable. No invented S11 credit.
- Guarded proof `733ae6a` (Neon _3): 12 failed + 93 passed -> 106 pass. 3-point player checks incl midpoint. Local data only. No recapture retry after USB drop. User 11 and package guards.
- Live entry `ebbbcd5` (Neon _2): 18 red; fixture fix `c019bc8`: 4 red -> 130 green. Review `Neon _3` allowed both diagnostics at `722b166`, `0b9384d`. PR13 audit through `79c99e9` (Hydrogen _2): 75 green. Cleanup helper `d928fac` (Neon _3): 16 red -> 99 green, integration pending. S11 audit: 10 seeds, 5 guards, 3 feed, 2 negative_feed, 7 health; no full seed chain.
- Verified-count continuation `a09785b` (Neon _3): 3 failed + 9 passed -> 94 green. Verified-count continuation across IG, TT and YT. 5 attempts zero-yield bound. Single search.
- Transition tests `98f45ef`: 10 red, 1 positive. `0b71fdf`: 3 failed, 9 pass, 8 credits from 10. Replay fix `9b14a7f` (Neon ultra): 10 original red transition cases pass, 92 total green. Historical `--no-local --strict` still exits 1 on 55 cases (23 observed, 23 hybrid, 9 modeled); observed `seed_ok` IG 2/7, TT 0/6, YT 0/6; hybrid IG 0/5, TT 0/0, YT 0/5; missing transitions/stops still fail; no live motion evidence.
- YT guarded route `e75affd`: 39 pass. `r3_yt` 0030 View Channel allowed / Subscribe blocked; 0038 OCR hololiveEnglish; 0052 six safe Shorts tiles, no later player. `postland_yt_stream` 0028 blank guard remains. Integration `069e088` (Neon _3): 5 red -> 104 green, actual View Channel vs Subscribe integration, guarded blank-grid fallback; live player proof still missing.
- Passive organic sample `4c6e5da`: 129 pass. Not deployed. Evidence auditor `710c932`: 59 passed; VPN drops need separate check. Local captures `4c60d7a`: 68 pass; new captures included automatically.
- Interim full suite on mixed revision: 9 failed, 1389 passed, 0 skipped in 1026 s. Log `data/nsf2-suite-first.txt` (ignored). 2 original YT, 3 old watch-screen fakes, 4 old probe fixtures. Stable snapshot suite at `1c4d7dc` pending.
- Plan dates (read-only immutable SQLite, vtubers filter): first pending IG Day 2, TT Day 1, YT Day 2. All Day 4 pending unscheduled. No WAL guarantee.
- Live `nsf2_tt_pre2` at 2026-12-15 15:16:52 WIB (OpenCode DeepSeek high): host status idle, lock cleanly released, only Infinix wireless mDNS alias available (no pinned USB), `device_guard` before phone command, no positions, no measurable feed, ledger delta 0 (two preexisting entries preserved), IG/YT unstarted. Base Python 3.12 `-B` with nsf2 and main venv site-packages worked around prior write failure. No device interaction. No WiFi sync.
- Host paired-transport probe (DeepSeek high): 15:23 WIB exact 1 active paired alias, USB absent; 15:25 read-only serial exact but literal model property differed from adb inventory. No app activity. Paired identity check at 15:34 WIB: exact property Infinix X6815D (with space) and serial confirmed; lock released.
- Paired transport validation `ea98d73` (Neon _2): opt-in `--verified-mdns`, checks exact serial props and model (exact space vs underscore only), no Wi-Fi sync or reconnect to new alias, USB default. 144 tests passed. Independent read-only review `Neon _3`: ALLOW at `ea98d73`, hashes nichebench `de1744b`, probe_device `efe5d56`; feed-only and creator; permanent link loss may prevent User0 cleanup, never rebind.
- Ledger provenance `bae625a` (Hydrogen _3): 50 green. Reproduced orphan IG 14:00/14:20 entries from earlier fake using only SHARED_DATA patched with new WORKTREE_DATA routing. Exact original process uncertain; ledger preserved hashes unchanged.
- Live CLI: base Python 3.12 `-B` with `PYTHONPATH` nsf2 + main venv site-packages and `ROBOTAPP_BUILD_MODE=1`: `-m robotapp.warmup.nichebench --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 5 --label UNIQUE`.
- Quotas: Sonnet high Main replay, ultra auditor, _2 ledger isolation and ultra first review of `ea98d73` hit 5h third-party quota; moved to Gemini; `_3` reviewed.
- Live organic feed samples pre3 (2026-12-15, diagnostic only): TT 15:35:21 WIB feed 1/6 at 10 positions, 6 unique ids, peak 38.7 C, 0 searches, 0 VPN drops, guard 1/1; IG 15:37:46 0/8 at 10 positions, 8 unique ids, peak 41.7 C, 0 searches, 0 VPN drops, guard 1/1; YT 15:39:36 `startup_limits` before app interaction (under 42 C and >=26% battery, no numeric reading in report), 0 positions, guard 0/1. Artifacts `data/nichebench/20261215-153521-863294-tiktok-nsf2_tt_pre3`, `data/nichebench/20261215-153746-027548-instagram-nsf2_ig_pre3`, `data/nichebench/20261215-153936-672535-youtube-nsf2_yt_pre3`.
- pre3 audit: ledger delta 0 (2 preexisting orphan IG entries, sha `82dec425...`); no `cleanup_error`; TT 3 ad frames excluded; dumps 29/26, byte-duplicate 7/1, 0 empty; IG pre-feed chrome labels only, no search residue. No seed, no watch, no motion proof; not nightly/Day4 or seed proof. No live NSF2 proof. Every live attempt is a diagnostic, not scored proof.

## Next steps
1. Rerun strict replay audit on current code; fix real blockers (IG 2/12, TT 0/6, YT 0/11, S11 24/27 fail). Keep 9/9 modeled green.
2. Capture a later YouTube player after 0052 to prove the live player path.
3. Finish continuation/open review items; run full stable suite.
4. Deploy organic sample after review; run `python tools/nsf2_evidence.py --strict`; check VPN drops separately.
5. Run live diagnostics with safeguards; log every search; seek 3 consecutive scored attempts per app, 2+ creators, verified playback, >= 90% share, >= 10 niche watches per search. Keep ClipMaker read-only. pre3 organic samples are in; no scored or seed claim yet.

## Open problems / coverage risks
- No live NSF2 proof; no motion-verifiable watch yet; TT `nsf2_tt_pre2` and 15:34 identity check did not interact with app UI.
- Open review items: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion, midpoint identity, crop destination + User 11/app, unguarded capture retry, stable ID. USB pin `26f1384` (39 pass) integration pending. Historical replay still fails with exit 1. YT missing live player proof.
- Two orphan IG ledger entries at 14:00/14:20 preexist this work; provenance reproduced at `bae625a`; preserve hashes unchanged.
- Permanent link loss may prevent User0 cleanup; never rebind. Feed-only and creator routes allowed at `ea98d73`.
- Capture gaps: 2 empty S11 dirs; only 3 PNG in S11; no TikTok postland capture; thin YT captures; loose `.log` files outside run dirs; no screenshots in nichebench roots.
- Organic sample not deployed; VPN drops need separate check; full stable suite pending.

## Decisions and lessons
- Simulated and hybrid metrics are never live evidence. Keep actual baseline numbers and correction clear.
- Keep evidence, every failure, stop conditions, hard guards, prior evidence and ledger entries. Never invent S11 credit. Never claim success before evidence.
- Keep main and ClipMaker untouched. Orchestrator switched to Pro2. Sonnet high via Antigravity for moderate work, Neon for safety reviews, one final Astra review. Antigravity Main quota stopped replay; moved to Gemini.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`; `docs/niche-seed-feed-2-report.md` (full history and wins), `docs/niche-seed-feed-2-baseline.md`; `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tools/nsf2_replay.py`, `tools/nsf2_evidence.py`, `tools/nsf2_local.py`, `tests/test_nsf2_*.py`
- Ignored summary `data/nsf2-audit/replay-audit-summary.json`; ignored suite log `data/nsf2-suite-first.txt`

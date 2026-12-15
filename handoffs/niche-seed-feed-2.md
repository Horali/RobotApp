# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 16:25 WIB
Agent: T3 Code Orchestrator Neon (NSF2 handover from Astra; OpenCode DeepSeek/Luna workers per 16:00 WIB quota update)
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Offline `seed_ok` must be 100% on every capture. Live proof needs 3/3 seed passes per app, 2+ creators, `niche_watches_per_search` >= 10 at >= 90% niche watch share. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md` at `8d37d0a`. Draft PR https://github.com/Horali/RobotApp/pull/13 remote `79c99e9`, local ahead 9 (uncommitted edits in `robotapp/warmup/instagram.py`, `tests/test_nsf2_instagram.py`). No push or merge now. Old doc revision `7a249a1` superseded.
- Owner directive: vtubers build probes allowed now, any number and any duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`. Keep all other hard guards. Main and ClipMaker stay read-only.
- Baseline `7e4d9a3` (Gemini Neon ultra): whole-session offline replay and baseline doc. Correction `c5e4b59`: 23 observed + 23 hybrid + 9 modeled = 55. Replay numbers are estimates, never live. Historic `--no-local --strict` exits 1 (14/55 pass at `f482498`: 9/9 modeled pass, 41/46 real fail; seed_ok IG 2/12, TT 0/6, YT 0/11; S11 24/27 fail; 19 runs have zero motion verification). Needs rerun on current code.
- Recorded counters `c5e4b59`: 5 red -> 13 green. 19 runs: search attempts 6/6/6 IG/TT/YT; full watches IG 11, TT 5, YT 0; partial TT 1. Zero motion-verifiable. No invented S11 credit.
- Test milestones: guarded proof `733ae6a` 12 failed + 93 passed -> 106 pass, 3-point player checks incl midpoint, local data only, no recapture retry after USB drop, User 11 and package guards; live entry `ebbbcd5` 18 red; fixture fix `c019bc8` 4 red -> 130 green; cleanup helper `d928fac` 16 red -> 99 green (verified owner recovery integrated in `3551fbe`); verified-count continuation `a09785b` 3 failed + 9 passed -> 94 green, single search, 5-attempt zero-yield bound; transitions `98f45ef` 10 red, `0b71fdf` 3 failed, 9 pass, 8 credits from 10, replay fix `9b14a7f` 10 original red transition cases pass; `8ce3c2c` full-session playback proof tests; `5427e17` S11 provenance/order.
- YT guarded route `e75affd` 39 pass (`r3_yt` 0030 View Channel allowed / Subscribe blocked; 0038 OCR hololiveEnglish; 0052 six safe Shorts tiles, no later player; `postland_yt_stream` 0028 blank guard). Integration `069e088` 5 red -> 104 green, actual View Channel vs Subscribe integration, guarded blank-grid fallback; live player proof still missing.
- Passive organic sample `4c6e5da` 129 pass (not deployed); evidence auditor `710c932` 59 passed (VPN drops need separate check); local captures `4c60d7a` 68 pass, new captures included automatically; PR13 audit through `79c99e9` (Hydrogen _2): 75 green. Interim mixed-revision suite: 9 failed, 1389 passed, 0 skipped in 1026 s (`data/nsf2-suite-first.txt`, ignored); 2 original YT, 3 old watch-screen fakes, 4 old probe fixtures; stable snapshot suite at `1c4d7dc` pending.
- Plan dates (read-only immutable SQLite, vtubers filter): first pending IG Day 2, TT Day 1, YT Day 2. All Day 4 pending unscheduled. No WAL guarantee.
- Ledger provenance `bae625a` (Hydrogen _3): 50 green. Reproduced orphan IG 14:00/14:20 entries from earlier fake using only SHARED_DATA patched with new WORKTREE_DATA routing; exact original process uncertain; ledger preserved, hashes unchanged (sha `82dec425...`).
- Paired transport validation `ea98d73` (Neon _2): opt-in `--verified-mdns`, exact serial props and model (exact space vs underscore only), no Wi-Fi sync or reconnect to new alias, USB default. 144 tests passed. Read-only review `Neon _3`: ALLOW at `ea98d73`, hashes nichebench `de1744b`, probe_device `efe5d56`; feed-only and creator routes allowed; permanent link loss may prevent User0 cleanup, never rebind. USB pin `26f1384` (39 pass) integration pending.
- Live CLI: base Python 3.12 `-B` with `PYTHONPATH` nsf2 + main venv site-packages and `ROBOTAPP_BUILD_MODE=1`: `-m robotapp.warmup.nichebench --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 5 --label UNIQUE`.
- Quotas: Sonnet high Main replay, ultra auditor, _2 ledger isolation and ultra first review of `ea98d73` hit 5h third-party quota; moved to Gemini. 16:00 WIB update: OpenCode DeepSeek/Luna workers. Orchestrator Neon; one final Astra review.
- Live diagnostics (no scored proof): `nsf2_tt_pre2` 15:16:52 WIB host idle, lock cleanly released, only Infinix wireless mDNS alias (no pinned USB), `device_guard` before phone command, no positions, no measurable feed, ledger delta 0 (two preexisting entries preserved), IG/YT unstarted, no app UI interaction. Paired identity 15:34 WIB: exact property Infinix X6815D (space) and serial confirmed, lock released.
- Live organic samples pre3 (2026-12-15, diagnostic only): TT 15:35:21 WIB feed 1/6 at 10 positions, 6 unique ids, peak 38.7 C, 0 searches, 0 VPN drops, guard 1/1; IG 15:37:46 0/8 at 10 positions, 8 unique ids, peak 41.7 C, 0 searches, 0 VPN drops, guard 1/1; YT 15:39:36 `startup_limits` before app interaction (under 42 C and >=26% battery, no numeric reading), 0 positions, guard 0/1. Artifacts `data/nichebench/20261215-153521-863294-tiktok-nsf2_tt_pre3`, `data/nichebench/20261215-153746-027548-instagram-nsf2_ig_pre3`, `data/nichebench/20261215-153936-672535-youtube-nsf2_yt_pre3`.
- pre3 audit: ledger delta 0 (2 preexisting orphan IG entries, sha `82dec425...`), no `cleanup_error`; TT 3 ad frames excluded; dumps 29/26, byte-duplicate 7/1, 0 empty; IG pre-feed chrome labels only, no search residue.
- Live `nsf2_yt_pre4` (15:50 WIB): stopped on `account_guard` due to OCR merging `@vtubersclips90` + `5 videos`.
- Fix `27e5a0e`: YT OCR handle stat-merge fix (`@vtubersclips905` + `5 videos` -> `@vtubersclips90`), `_safe_channel_row_target` right-side Subscribe trim, `test_nsf2_playback_proof.py` mock fix (164 passed; legacy YouTube back to 1/1 -> 9/9 legacy green).
- Fix `fa9acd2`: IG/TT search-results tap-stay guard + TikTok `end_item()` after `_follow_seed_profile()` (90 passed).
- Live `nsf2_yt_pre5` (16:17 WIB, search-free `--feed-only`, 0 searches, 0 VPN drops, 36.7-38.1 C, User 0 restored): `verify_probe_account` PASSED live; read 10 Shorts positions, `0/0` feed items because Infinix YouTube Shorts Litho overlay exposes `reel_watch_player` with empty a11y text/desc.
- Saved capture audit (`r3_ig`/`r4_ig`/`r1_ig_b`): 100% identity, 0% `is_niche` on non-`_hololive` handles with short captions; `r2_tt`/`r5_tt` target handles pass `is_niche` 100%.
- In progress: IG niche-handle seed prioritization (`instagram.py`) and YT blank-Litho Shorts fail-closed OCR fallback (`seed_steer.py`/`youtube.py`/`nichebench.py`), then live long-session 10+ watch seed probes (`--minutes 16`) across TT, IG, YT.
- Still NO live scored seed proof yet (`nsf2_evidence.py`: 0/3 per app); keep all failures honestly. Every live attempt is a diagnostic, not scored proof. No live motion proof, no watch, no nightly/Day4 or seed claim.

## Next steps
1. Finish and test IG niche-handle seed prioritization and YT blank-Litho Shorts fail-closed OCR fallback; commit by exact path.
2. Run live long-session 10+ watch seed probes (`--minutes 16`) across TT, IG, YT; log every search; keep hard guards and User 0 restored.
3. Rerun strict replay audit on current code; fix real blockers (IG 2/12, TT 0/6, YT 0/11, S11 24/27 fail). Keep 9/9 modeled green.
4. Capture later YouTube player after 0052; finish continuation/open review; run full stable suite.
5. Deploy organic sample after review; run `python tools/nsf2_evidence.py --strict`; check VPN drops separately. Seek 3 consecutive scored attempts per app, 2+ creators, verified playback, >= 90% share, >= 10 niche watches per search. Keep ClipMaker read-only.

## Open problems / coverage risks
- No live NSF2 proof; no motion-verifiable watch yet; TT `nsf2_tt_pre2` and 15:34 identity check did not interact with app UI.
- Open review items: TT feed return before exact handle check, possible wireless retry, missing zero-search assertion, midpoint identity, crop destination + User 11/app, unguarded capture retry, stable ID; historical replay still fails with exit 1; YT missing live player proof; USB pin `26f1384` integration pending.
- Two orphan IG ledger entries at 14:00/14:20 preexist this work (sha `82dec425...`); provenance reproduced at `bae625a`; preserve hashes unchanged.
- Permanent link loss may prevent User0 cleanup; never rebind. Feed-only and creator routes allowed at `ea98d73`.
- Capture gaps: 2 empty S11 dirs; only 3 PNG in S11; no TikTok postland capture; thin YT captures; loose `.log` files outside run dirs; no screenshots in nichebench roots.
- Organic sample not deployed; VPN drops need separate check; full stable suite pending.

## Decisions and lessons
- Simulated and hybrid metrics are never live evidence. Keep actual baseline numbers and correction 23 observed + 23 hybrid + 9 modeled = 55 clear.
- Keep evidence, every failure, stop conditions, hard guards, prior evidence and ledger entries. Never invent S11 credit. Never claim success before evidence.
- Keep main and ClipMaker untouched. Orchestrator Neon; workers OpenCode DeepSeek/Luna per 16:00 WIB quota update; one final Astra review. Earlier: Sonnet high via Antigravity for moderate work, Neon safety reviews; Antigravity Main quota stopped replay, moved to Gemini.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`; `docs/niche-seed-feed-2-report.md` (full history and wins), `docs/niche-seed-feed-2-baseline.md`; `../RobotApp/docs/niche-seed-feed-report.md`, `../RobotApp/docs/nsf-land-ab-report.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tools/nsf2_replay.py`, `tools/nsf2_evidence.py`, `tools/nsf2_local.py`, `tests/test_nsf2_*.py`
- Ignored summary `data/nsf2-audit/replay-audit-summary.json`; ignored suite log `data/nsf2-suite-first.txt`

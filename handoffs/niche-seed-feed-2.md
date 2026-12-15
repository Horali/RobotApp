# Niche seed feed 2 (exploration, [NSF2])

Status: active
Needs user: no
Updated: 2026-12-15 17:13 WIB
Agent: T3 Code Orchestrator Neon (OpenCode DeepSeek/Luna workers)
Touches: RobotApp main (read-only), ClipMaker (read-only)

## Goal and why
Make the vtubers warmup niche on IG, TT and YT with almost no live searches. Feed_niche prints nightly toward >= 70% by Day 4. Measure first.

## Owner narrowed scope (17:12 WIB)
1. Prove ONE app first: TikTok (or Instagram if TikTok stays blocked) to 3/3 consecutive live seed passes with verified playback (`tools/nsf2_evidence.py --app tt`).
2. YouTube PARKED until one app passes 3/3 live (no new YT work).
3. No more offline tools or audits. Strict loop only: live probe -> read failure -> 1 small DeepSeek fix + done-test -> live probe.
4. Report at 3/3 live or stuck after 5 tries on same failure.

## Current state
- PM live loop 2026-12-15 17:22-19:23 WIB (no AI, branch e47af7a, 12-min probes, start limit 43 C via NSF2_MAX_START_C): 15 probes, full log and stop reasons in `data/nichebench/pm-live-log.md` (not in git). FIRST LIVE PASS: IG seed `pm_ig_seed_1901` passed (robocosan_hololive, 10 verified watches from 1 search, 340/340 s niche). TT seed: 3 verified niche watches/search, cut by the time limit (1738, 1849). TT stream: 2/3 and 7-8 verified watches (1824, 1912; 1912 ended on adb RemoteDisconnected). IG stream 0/3 twice. YT seed 0/3 twice. Failures to fix: TT too slow per watch, IG stream 0 verified, account_guard (1753), cleanup error (1849), RemoteDisconnected (1912), VPN drop x2.
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Prompt: `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`. Draft PR https://github.com/Horali/RobotApp/pull/13. No push or merge now.
- Owner directive: vtubers build probes allowed now, any number and duration. No search cap or cooldown. Log every search in `data/sst-tmp/live_search_ledger.json`.
- Hard guards: User 11 -> User 0; no Samsung/Post/Download/CAPTCHA; heat <42/45 C; lock; main/ClipMaker read-only.
- Baseline `23+23+9=55` (legacy 9/9 green; `--no-local` 17/55). Replay numbers are estimates, never live.
- Ledger: two preexisting orphan IG entries at 14:00/14:20 (sha `82dec425...`); preserve hashes unchanged.
- Latest commits: `66d8738` (TT niche priority), `8b72691` (YT blank-Litho OCR), `71e63e2` (GuardedScreen Play-sheet refresh/mid-tap heal), `1a5354d` (YT Shorts OCR stability), `6945a37` (3-app niche skip + TT rotation), `e707ea5` (evidence display_name map), `4f91ce2` (animating Play-sheet dismiss/Back fallback).
- Latest live runs: `nsf2_yt_pre6` PASS (0/5 niche, 5 OCR Shorts); `nsf2_tt_seed1` and `nsf2_tt_seed2` FAIL (`write_guard` on Play sheet, 0 searches, fixed in `71e63e2`/`4f91ce2`); `nsf2_tt_seed3` running live now.
- Live CLI: base Python 3.12 `-B` with `PYTHONPATH` nsf2 + main venv site-packages and `ROBOTAPP_BUILD_MODE=1`: `-m robotapp.warmup.nichebench --live tt --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 5 --label UNIQUE`.
- STILL 0/3 confirmed live until `nsf2_tt_seed3..5` pass. Every live attempt is a diagnostic until scored.

## Next steps
1. Strict loop on TikTok: live probe -> read failure -> 1 small DeepSeek fix + done-test -> live probe.
2. Use Instagram only if TikTok stays blocked.
3. Keep YouTube parked until one app passes 3/3 live.
4. Report at 3/3 live or stuck after 5 tries on same failure.

## Open problems / decisions
- Live proof so far: IG seed 1/3 passes (pm_ig_seed_1901); TT and YT 0/3. See the pm loop note above.
- Owner phone review of INSTAGRAM (2026-12-15 19:40), fix later: (1) niche watch is a fixed time (IG 34.0 s every reel, TT 38.0 s). Cause: seed watch = min(est_len_s, limit), but the reel length is never read, so len_src="typical" (base.py begin_item) gives one fixed guess. Fix (owner rule): read the real length (or detect the loop), then watch a random 70-130% of it per niche reel/Short on all 3 apps (TT, IG, YT); (2) open the feed tab with a refresh after the searches (TT: tap Home again, IG: re-tap Reels) before the feed sample; (3) sample_probe_feed only reads 10 items and swipes on, even on niche matches: it must dwell on niche matches like the real session; (4) 0 likes/follows because the loop ran without --allow-writes; vtubers has no write caps, so add it next run; (5) the owner saw a few niche reels in the IG feed, but the robot scored 0/8 feed niche (pm_ig_seed_1901): feed niche detection misses them (caption-text only?); check the screens.
- Simulated and hybrid metrics are never live evidence. Keep actual baseline 23+23+9=55 clear.
- Keep evidence, every failure, stop conditions, hard guards, prior evidence and ledger entries. Never invent S11 credit. Never claim success before evidence.
- Permanent link loss may prevent User0 cleanup; never rebind.

## Where to look
- `../RobotApp/docs/niche-seed-feed-2-goal-prompt.md`; `docs/niche-seed-feed-2-report.md`, `docs/niche-seed-feed-2-baseline.md`
- `tools/nsf2_metrics.py`, `tools/nichebench.py`, `tools/nsf2_replay.py`, `tools/nsf2_evidence.py`, `tools/nsf2_local.py`, `tests/test_nsf2_*.py`

# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 00:29 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (nightly `feed_niche` logging in `tools/phone_warmup.py`)

## Goal and why

Make `vtubers` (`a3fbbea9`, User 11) warmup find and watch real hololive seed creators across IG, TT, and YT (`seed_ok = 100%`), hit `>= 80%` `niche_watch_share` in-session, eliminate unrecovered User 11 VPN drops, and report `feed_niche` per app in nightly runs.

## Current state & numbers

- Branch: `explore/niche-seed-feed` in `C:\Users\child\PROJECTS\RobotApp-niche` (`1b49655`). Target deadline: `05:30` phone stop, `05:45` push.
- Baseline: pre-edit offline suites `107 + 97 + 22` passed; Task 1 Hop 1 (`nichebench`) running unmodified S11 + 9 legacy baseline (`docs/niche-seed-feed-baseline.md` pending).
- Phone state: FREE (`PhoneLock` released), User `0` foreground, User `11` stopped, battery `34.8C` (00:28 WIB), `6/6` live searches left per app on `2026-12-15`.
- Sol helpers:
  - Task 1 (initial): `95fc2998-b93d-4771-811c-513ea54f6913` -> `CONTEXT-HANDOFF` hop 1 (`nichebench.py`, CLI).
  - Task 1 Hop 1 (`[NSF] Finish nichebench tests and baseline (hop 1)`): **running** on `codex` (`taskId: node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3Ac589395e-a7aa-4261-9177-75f5a9082e45`).
  - Task 2 (`[NSF] Diagnose User 11 VPN drops root cause`): **done** (`docs/vpn-user11-root-cause.md`, `d7bfb763-67c5-45f7-a23b-616da04419d3`).
  - Raw Infinix VPN check (`task-378`): **done**. Always-on `io.nekohasekai.sfa/.bg.VPNService` (`uid:1110238`) started at ~15s (`1110238 io.nekohasekai.sfa`), `tun0` (`172.19.0.1/30`, `OwnerUid: 1110238`) connected at ~18s.
  - Task 3 (`5f27a299`): paused (T3 `isolation:"worktree"` defaults to ClipMaker workspace; use disjoint `shared` in `RobotApp-niche` once baseline commits).

## Next steps

1. When Task 1 Hop 1 completes, verify `tools/nichebench.py` + `pytest tests/test_nichebench.py`, commit baseline + `nichebench` (`[NSF]`) to `explore/niche-seed-feed`.
2. Run disjoint Wave 2 on `RobotApp-niche` (`codex` Sol): (A) `creators.py` (IG 21, TT 22, YT 34 verified handles) + `seed_steer.py` + `test_seed_allowlist.py`; (B) `vpn.py` + `cli.py` + `base.py` (VPN PID/service scoping + 10s recovery + `niche_watch_share` / `feed_niche`).
3. Run Wave 3 per-app seed/steer rewrites (`instagram.py`, `youtube.py` + `post/youtube.py`, `tiktok.py`) + S11 replay tests + `ClipMaker/tools/phone_warmup.py` nightly `feed_niche` printing.
4. Hit `100%` `seed_ok` on offline `nichebench` and 0 regressions across RobotApp + ClipMaker tests.
5. Run 5-min User 11 VPN stability probe, then guarded `3/3` live probes per app (`>= 2` distinct creators, `>= 80%` `niche_watch_share`, `feed_niche`).
6. Stop phone by `05:30 WIB` (User 0, Jakarta TZ, lock free); write `docs/niche-seed-feed-report.md`, update handoff, push by `05:45 WIB`.

## Decisions and lessons

- Runtime: Base Python 3.12 (`C:\Users\child\AppData\Local\Programs\Python\Python312\python.exe`) with `PYTHONPATH=C:\Users\child\PROJECTS\RobotApp-niche;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`.
- Verified web+dump allowlist staged in scratch (`IG 21`, `TT 22`, `YT 34` w/ `verified_title`); exclude IG `hololive_official` (missing) & `yukihanalamy_hololive` (photo-only).
- S11 frame causes: `yt-seed-s11e` OCR has `@hololiveEnglish` (`Go to channel` / `View Channel`); `ig-seed-s11c` discarded Grid `Reel by` tiles when Reels tab was slow; `tt_creator_profile_hololive_1.xml` lacks player frames.
- `creators.niche_terms()` must stay identical to `FROZEN_VTUBERS_TERMS` (reads `main`/`fan_pages`/`related`/`keywords`, NOT `platform_seeds`).

## Where to look

- Goal: `../RobotApp/docs/niche-seed-feed-goal-prompt.md`; VPN diag: `docs/vpn-user11-root-cause.md`; baseline (pending): `docs/niche-seed-feed-baseline.md`.

# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 00:10 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (read-only unless gate bug)

## Goal and why

Make `vtubers` (User 11) warmup find and watch real hololive seed creators on Instagram, TikTok, and YouTube on every try, reach >= 80% niche watch share inside sessions, fix User 11 VPN drops, and track `feed_niche` in nightly sessions.

## Current state

- Worktree `C:\Users\child\PROJECTS\RobotApp-niche` on branch `explore/niche-seed-feed` at `5cd9acc` (`origin/s11-wip`).
- 2026-12-15 live search ledger has 0 entries (6/6 searches left per app).
- ClipMaker `warmup.db`: TT Day 1 `open`, IG/YT Day 2 `pending` (13:43 / 11:55 WIB).
- Offline baseline tests green (107 warmup/replay + 97 vpn/lock/browse/rules + 22 ClipMaker gate tests).
- Wave 1 launched: `tools/nichebench.py` + `docs/niche-seed-feed-baseline.md`, and live User 11 VPN drop root-cause check.

## Next steps

1. Finish `tools/nichebench.py` and record offline + live baseline in `docs/niche-seed-feed-baseline.md`.
2. Diagnose and fix User 11 VPN (`io.nekohasekai.sfa`) drops and fast in-run recovery.
3. Rewrite IG/YT/TT seed and steer (ranked 15-30 creator allowlist, skip photo-only, surface playback verifier, hashtag/content fallback, keep app warm).
4. Wire `feed_niche` (next 20 items via `creators.is_niche`) into nightly warmup sessions.
5. Run 3/3 guarded live probes per app (`>= 2` distinct creators/app, `>= 80%` niche watch share, `0` unrecovered VPN drops).
6. Stop phone use by 05:30 WIB, return User 0, free lock; write `docs/niche-seed-feed-report.md` and push branch by 05:45 WIB.

## Open problems

- IG seed: `hololive_official` missing; `yukihanalamy_hololive` has photos only; `kureijiollie` Grid reels discarded when Reels tab loads slow.
- YT seed: `yt-seed-s11e` Channels filter hit `hololive English` without `@` match; `yt-seed-s11f` lost `You` tab on cold start; `yt2` autocomplete open.
- User 11 VPN: `sfa_alive=false` kills tunnel 1-2 min into runs while `NetworkAgentInfo` still shows `VPN CONNECTED`.
- IG feed gate / TT health gate: IG post-VPN Notification Shade `Discover` read; TT Studio scroll interrupted by VPN drop.

## Decisions and lessons

- Use base Python 3.12 with `PYTHONPATH=C:\Users\child\PROJECTS\RobotApp-niche;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages` (venv python hits Low-integrity ACL errors).
- Never call `wifi_sync` or `timezone.to_us()` in probes; use `timezone.set_zone(phone, NEW_YORK)` and restore `JAKARTA`.

## Where to look

- Goal: `../RobotApp/docs/niche-seed-feed-goal-prompt.md`; baseline dumps: `../RobotApp/data/s11-2026-12-14/`
- Code: `robotapp/warmup/{seed_steer,creators,instagram,youtube,tiktok,base,first_post,seedbench}.py`, `robotapp/vpn.py`

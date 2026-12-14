# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 01:02 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (nightly `feed_niche` logging in `tools/phone_warmup.py`)

## Goal and why

Make `vtubers` (`a3fbbea9`, User 11) warmup find and watch real hololive seed creators across IG, TT, and YT (`seed_ok = 100%`), hit `>= 80%` `niche_watch_share` in-session, eliminate unrecovered User 11 VPN drops, and report `feed_niche` per app in nightly runs.

## Current state (`explore/niche-seed-feed` @ `3c24a8e`)

- **Wave 2 landed & verified (`262` passed, `0` failed, `0` skipped)**:
  - `f46f1cb` (Wave 2A): UID/ServiceRecord-scoped User 11 SFA checks, bucket-5 preservation, 10s in-run VPN recovery + app focus verification, per-item `niche_watch_share`, nightly `feed_niche` scoring (`cli.py`, `vpn.py`, `base.py`, `test_vpn_user11_recovery.py`).
  - `3c24a8e` (Wave 2B): verified seed rosters (`IG 21`, `TT 22`, `YT 34`), strict handle/title checks, `recent_seeds.json` rotation, `seed_watch_budget_s`, `is_real_video_player` (`creators.py`, `seed_steer.py`, `test_seed_allowlist.py`).
- **Measured offline baseline (`497d4e9`, `tools/nichebench.py`, 27 S11 dirs + 9 legacy scenarios)**:
  - `instagram`: `seed_ok 0/6 (0.0%)`, `watch_share 0.0% (0.0/1211.6s)`, `feed_niche 0/29`, `vpn_drops 1`, `gate/guard 4/8`
  - `tiktok`: `seed_ok 0/6 (0.0%)`, `watch_share 0.0% (0.0/2080.9s)`, `feed_niche 3/20 (15.0%)`, `vpn_drops 3`, `gate/guard 0/7`
  - `youtube`: `seed_ok 1/6 (16.7%)`, `watch_share 8.9% (108.0/1209.6s)`, `feed_niche 0/2`, `vpn_drops 1`, `gate/guard 0/3`
- **Active Wave 3 Sol tasks (`codex`, `gpt-6.2-sol` high, `shared`, strictly disjoint files)**:
  - **Wave 3A** (`instagram.py`, `post/instagram.py`, `tests/test_instagram_seed_niche.py`): `node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3Ansf-wave3a-instagram-seed-niche-v1`
  - **Wave 3B** (`youtube.py`, `post/youtube.py`, `tests/test_youtube_seed_niche.py`): `node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3Ansf-wave3b-youtube-seed-niche-v1`
  - **Wave 3C** (`tiktok.py`, `first_post.py`, `nichebench.py`, `replay_screen.py`, `tests/test_tiktok_seed_niche.py`, `tests/test_nichebench.py`, `tests/test_warmup_search_replay.py`): `node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3Ansf-wave3c-tiktok-nichebench-v1`
  - **Wave 3D** (`ClipMaker/tools/phone_warmup.py`, `ClipMaker/tests/test_phone_warmup_niche_log.py`): `node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3Ansf-wave3d-clipmaker-feed-niche-v1`
- **Phone state**: `PhoneLock` free before Step B (`6/6` searches left/app; executor running 5-min User 11 VPN stability + 10s recovery probe next).

## Next steps

1. Run 5-min User 11 VPN stability + 10s controlled recovery probe (holds `PhoneLock` during probe, returns to User 0 & releases lock).
2. Wait for Wave 3A–3D completion, verify combined RobotApp (`nichebench --strict` + full suite) & ClipMaker (`test_warmup_gates.py`, `test_phone_warmup_niche_log.py`), commit & push `[NSF]`.
3. Run interleaved `3x3` guarded `--live` probes (`IG/TT/YT`, `>= 20m` gap, `< 42C` start, `45C` stop) capturing real player/niche evidence.
4. Stop all phone use by `05:30 WIB` (User 0, User 11 stopped, Jakarta TZ, lock free); write `docs/niche-seed-feed-report.md` & push by `05:45 WIB`.

## Decisions & lessons

- `watch_slice_loop()` uses `5.0s` slice cap only when `ensure_vpn` is active so unguarded seeded replay timings remain exact.
- Real IG Reels and TT live players lack literal `"Pause"` nodes; use `seed_steer.is_real_video_player()` (`clips_viewer_container`/`Double tap to play or pause` on IG, `long_press_layout` `"Video"` + action prefix on TT).
- Infinix User 11 `io.nekohasekai.sfa` (`uid:1110238`) takes ~17-18s for `tun0` after switch and sits in standby bucket `5` (exempt).

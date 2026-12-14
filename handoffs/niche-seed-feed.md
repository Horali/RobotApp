# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 00:41 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (nightly `feed_niche` logging in `tools/phone_warmup.py`)

## Goal and why

Make `vtubers` (`a3fbbea9`, User 11) warmup find and watch real hololive seed creators across IG, TT, and YT (`seed_ok = 100%`), hit `>= 80%` `niche_watch_share` in-session, eliminate unrecovered User 11 VPN drops, and report `feed_niche` per app in nightly runs.

## Baseline & current state (`explore/niche-seed-feed` @ `497d4e9`)

- Measured offline baseline (`tools/nichebench.py`, 27 S11 dirs + 9 legacy scenarios; 80 pytest cases pass):
  - `instagram`: `seed_ok 0/6 (0.0%)`, `watch_share 0.0% (0.0/1211.6s)`, `feed_niche 0/29`, `vpn_drops 1`, `gate/guard 4/8`
  - `tiktok`: `seed_ok 0/6 (0.0%)`, `watch_share 0.0% (0.0/2121.8s)`, `feed_niche 3/20`, `vpn_drops 3`, `gate/guard 0/7`
  - `youtube`: `seed_ok 1/6 (16.7%)`, `watch_share 9.0% (108.0/1204.4s)`, `feed_niche 0/3`, `vpn_drops 1`, `gate/guard 0/3`
- Phone state: FREE (`PhoneLock` released), User `0`, User `11` stopped, battery `34.8C` (00:28 WIB), `6/6` live searches/app left.
- Active Wave 2 Sol tasks (`codex`, `gpt-6.2-sol` high, `shared` in `RobotApp-niche`, disjoint files):
  - **Wave 2A** (`vpn.py`, `cli.py`, `base.py`, `tests/test_vpn_user11_recovery.py`): `node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3A1250e2fb-52aa-4c61-b173-4974e5f7f11d`
  - **Wave 2B** (`creators.py`, `seed_steer.py`, `tests/test_seed_allowlist.py`): `node:delegated-task:command%3Amcp%3A22f30404-8eaa-4aad-bc71-8e1fad265639%3Adelegate-task%3A9994b3fe-a859-410a-98e5-29e89b3133d4`

## Next steps

1. Wait for Wave 2A & Wave 2B completion, run targeted pytest + offline `nichebench`, commit & push `[NSF]`.
2. Launch Wave 3 disjoint per-app rewrites: IG (`instagram.py`), YT (`youtube.py` + `post/youtube.py`), TT (`tiktok.py` + `first_post.py` + `nichebench` player/VPN alignment + `test_warmup_search_replay.py`), plus `ClipMaker/tools/phone_warmup.py` nightly `feed_niche` printing.
3. Pass offline `tools/nichebench.py --strict` (`100%`), full RobotApp suite, and `ClipMaker/tests/test_warmup_gates.py`.
4. Live phone checks (1 agent on lock, <42C start, 45C stop, 05:30 cutoff): 5-min VPN stability + 10s recovery, then interleaved `3x3` `--live` probes (`IG/TT/YT`).
5. Return phone to User 0, stop User 11, restore Jakarta TZ, release lock by `05:30`; write `docs/niche-seed-feed-report.md` & push by `05:45`.

## Decisions & lessons

- Real IG Reels (`ig-feed-s11d/read-002.json`) and TT (`tt_foryou.xml`) have no `"Pause"` label; use `clips_viewer_container`/`Double tap to play or pause` (IG) and `player_view`/`long_press_layout` + `Like video.` (TT). `nichebench.playback_identity` needs this alignment in Wave 3.
- Infinix User 11 `io.nekohasekai.sfa` (`uid:1110238`) takes ~17-18s for `tun0` after `switch_user`, runs in standby bucket `5` (exempt — never downgrade to `10`), and logs `1110238 io.nekohasekai.sfa`.

## Where to look

- Master plan: scratch `wave2-3-briefs.md`; Baseline: `docs/niche-seed-feed-baseline.md`; VPN diag: `docs/vpn-user11-root-cause.md`.

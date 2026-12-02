Status: active
Needs user: no (live 06:00-10:00 WIB run queued; self-healing Commit 1 starts after 10:00 WIB)
Updated: 2026-12-03 05:05
Agent: T3 Code (Antigravity), main chat 81a7b353
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run the daily 06:00-10:00 WIB phone uploads for active ClipMaker brands cleanly, then implement `docs/self-healing.md` (Commit 1+) after 10:00 WIB.

## Current state
- **Morning queue (2026-12-03 06:00-10:00 WIB)** in `ClipMaker/data/warmup.db`: **5** `queued` rows (`mode='phone'`, `sent_at IS NULL`):
  - **Speed** (`a271b3cb`, Space 10, clip `Kyv61l2vF6M_302@a271b3cb.mp4`, TikTok `48.0.4`): `3ff4535a` (IG), `b1393b32` (TT), `71ae7e87` (YT). All 3 are due at `06:00 WIB`.
  - **G2G** (`f3a1aa5a`, User 0, `no_laptop: true`, clip `twitch_2939911007_203@f3a1aa5a.mp4`): `2cc425d3` (TT), `0895eb2a` (YT). Held by 24h view gate until `08:13 WIB` (YT) and `08:49 WIB` (TT).
  - **Timmy** (`42637bcb`): **0 rows queued** (CR campaign full at `$2,500/$2,500`).
- **Fixes shipped tonight** (pushed to `Horali/*/main`):
  - `RobotApp@55d82c8`: dismiss Play `"Edits: Video Editor"` sheet before IG Share (`docs/popups.md` updated).
  - `ClipMaker@7f535e7`: `robot_rehearsal.requeue()` skips already-queued platforms (`30 passed`).
  - `RobotApp@c4dfd42`: `media.find_media_uri()` matches Chrome ` (1).mp4` duplicate filenames (`34 passed`).
- **Dry runs (`ClipMaker/data/logs/robot_rehearsal.log`)**:
  - **G2G**: **2/2 CLEAN in a row** (`03:28 WIB` 1.8m, `04:19 WIB` 2.1m).
  - **Speed**: `04:31 WIB` CLEAN (`3/3`, 2.6m) -> `04:56 WIB` NOT CLEAN (`0/3`, Chrome ` (1).mp4`, fixed in `c4dfd42`) -> **`05:03 WIB` CLEAN (`3/3`, 3.2m)** after fix; stopped before a 2nd post-fix run to stay inside the `05:15 WIB` cutoff.
- **Pre-05:15 readiness (`05:04 WIB`)**: USB `0953925324001286` online (Wi-Fi TLS `192.168.1.8:38699` up; `192.168.1.52:5555` stale after DHCP changed to `.8`), User 0, `Asia/Jakarta`, `lock=free`, `status=idle`, battery `91%` at `42.8 C` (cooling over 56m before `06:00`), Chameleon `401`, ClipMaker `200` (`0` jobs running), 1 bridge, Task `"ClipMaker robot watch"` `Ready`.

## Next steps
1. At `06:05 WIB` (timer scheduled): watch `06:00-10:00 WIB` live runs via `robot_watch.log`, `data/status.json`, and `warmup.db`; never edit posting code during the window; rescue any `unsure` links from public profiles via `pp.mark_posted`; verify CR submits within 30 min.
2. After `10:00 WIB`: start `docs/self-healing.md` Commit 1 (design approved; add `sitting.py:150` mixed-clip push-cache fix to backlog).

## Open problems
- Battery temperature `42.8 C` at `05:04 WIB` right after Speed #3 (above `< 42.0 C` gate; 56 min idle before `06:00 WIB` gives time to cool).
- `config.json` still lists `192.168.1.52:5555` while phone Wi-Fi IP is `192.168.1.8` (USB `0953925324001286` acts as fallback).
- Incident for self-healing backlog: `robotapp/sitting.py:150` skips push by `str(spec.video)` even if another clip pushed later overwrote top gallery slot (`04:00 WIB` 51s `#301` shadowed 42s `#302`).

## Decisions and lessons (keep)
- Run RobotApp CLI via base Python 3.12 (`PYTHONPATH=RobotApp;RobotApp\.venv\Lib\site-packages`); `.venv` Python fails spawning `adb.exe` (`0xC0000142`).
- Never bypass 24h view checks; G2G stays `no_laptop: true`; cool phone `8-10 min` (`< 40 C`) between runs.

## Where to look
- Self-healing spec: `docs/self-healing.md` | Popups table: `docs/popups.md` | Rehearsal log: `../ClipMaker/data/logs/robot_rehearsal.log`

Status: active
Needs user: no (watching 06:00-10:00 WIB live window; Speed failed & TT paused to protect G2G at 08:50 WIB; fixes + self-healing Commit 1 after 10:00 WIB)
Updated: 2026-12-03 06:30
Agent: T3 Code (Antigravity), main chat 81a7b353
Touches: ClipMaker (../ClipMaker)

## Goal and why
Finish the 2026-12-03 06:00-10:00 WIB live watch cleanly (protect G2G at 08:50 WIB), then fix today's live bugs and start `docs/self-healing.md` Commit 1 after 10:00 WIB.

## Current state
- **Speed (`a271b3cb`) live run (`06:04-06:26 WIB`)**:
  - `3ff4535a` (IG `@speedexpediacli90`): pressed Share (`06:05:40`), stayed on `Reel uploading...` until `06:13:16`, marked `failed` (`UNSURE`). Headless Chrome check at `06:28` saw only Nov 30 reels (re-check at `08:50`).
  - `71ae7e87` (YT `@speedexpediacli`): `failed before Upload` at `06:18:05` (`waited 60s for 'youtube details'`); `cli.py:58` crashed during `hold()`, so row expired `UNSURE` at `06:24:09` (public Shorts confirmed zero new upload).
  - `b1393b32` (TT `@speedexpediacli`): failed TWICE before Post (`06:14:25`, `06:25:55`) on `waited 30s for 'tiktok gallery'` (landed on `CAMERA/PHOTO`). Marked `failed` at `06:30 WIB` to stop 5m retry loop, let battery (`43.0 C` at `06:20`) cool, and protect G2G.
- **G2G (`f3a1aa5a`, User 0, `no_laptop: true`)**: ONLY remaining queued rows (`2cc425d3` TT, `0895eb2a` YT on `#203`). Held by 24h view gate until `08:13 WIB` (YT `jJvgCVwlx80`) and `08:49 WIB` (TT `7714516510034644232`).

## Next steps
1. At `08:50:30 WIB` (timer set, no code edits): re-check `@speedexpediacli90` public IG (rescue `3ff4535a` via `pp.mark_posted` if live); read real 24h views for `d293ac53` (`jJvgCVwlx80`) and `af9cc697` (`7714516510034644232`) via `yt-dlp` and save via `pp.set_views`; watch G2G sit both posts (`2cc425d3`, `0895eb2a`), rescue any `unsure` links, verify CR submits within 30m.
2. After `10:00 WIB`: fix 3 live bugs (below), update stale Wi-Fi IP (`192.168.1.52:5555` -> `192.168.1.8` or verify USB), and start `docs/self-healing.md` Commit 1.

## Open problems
- Live bugs to fix after `10:00 WIB` (never touch posting code during `06:00-10:00 WIB`):
  1. `robotapp/cli.py:58` `emit()` raises `OSError: [Errno 22]` on `print(..., flush=True)` during `hold()` -> loses earlier results (`71ae7e87`) and aborts `hold()`.
  2. TikTok `48.0.4` `_open_gallery()` (`robotapp/post/tiktok.py`) fails to reach Gallery from `CAMERA/PHOTO` screen (`tiktok-before-post-061424.png`, `062554.png`).
  3. IG slow uploads can exceed pre-hold link read and miss confirmation if `hold()` dies.
- Backlog from rehearsals: `robotapp/sitting.py:150` `str(spec.video) not in pushed` mixed-clip push-cache bug; `config.json` still has stale `192.168.1.52:5555`.

## Decisions and lessons (keep)
- Run RobotApp CLI via base Python 3.12 (`PYTHONPATH=RobotApp;RobotApp\.venv\Lib\site-packages`); `.venv` breaks child `adb.exe` (`0xC0000142`).
- Never bypass 24h view checks or edit posting code during `06:00-10:00 WIB`.

## Where to look
- Self-healing spec: `docs/self-healing.md` | Popups table: `docs/popups.md` | Live log: `data/logs/2026-12-03.log`

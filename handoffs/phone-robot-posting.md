Status: active
Needs user: After 10:00 WIB, confirm order: fix today's 4 live posting bugs first, then start docs/self-healing.md Commit 1.
Updated: 2026-12-03 09:31
Agent: T3 Code (Antigravity), main chat 81a7b353
Touches: ClipMaker (../ClipMaker)

## Goal and why
Stabilize daily 06:00-10:00 WIB phone uploads by fixing today's live bugs after 10:00 WIB, then implement `docs/self-healing.md` Commit 1+.

## Current state
- **Final `2026-12-03` morning tally**: `1/5` posted, `0` queued, `data/status.json` `idle` since `09:27:53 WIB`:
  - **G2G (`f3a1aa5a`)**: `0895eb2a` (YT `FaizChess`) **POSTED** (`https://youtube.com/shorts/jgIehoHL4Cc`, pinned comment ok) + **CR SUBMITTED** (`d448d0ec-0913-4a14-80a1-9b04ea851c24`). `2cc425d3` (TT `@gtwogchannelclips`) **failed UNSURE** (not on public profile at `09:11`/`09:15`/`09:30`; `data/shots/tiktok-upload-085821.png` shows ADB Keyboard bar covering Post button + caption mojibake `members ðŸ˜`). Real 24h views saved for yesterday (`d293ac53`: `20`, `af9cc697`: `77`).
  - **Speed (`a271b3cb`)**: **0/3 posted** — `3ff4535a` (IG) `failed UNSURE` (stayed `Reel uploading...`, not on public profile at `06:28`/`08:50`/`09:30`); `b1393b32` (TT) paused `failed` at `06:30` after 2x `waited 30s for 'tiktok gallery'` (`data/shots/tiktok-before-post-061424.png`, `062554.png` stuck on `CAMERA/PHOTO`); `71ae7e87` (YT) `failed before Upload` (`waited 60s for 'youtube details'`) + `cli.py:58` crash.
  - **Timmy (`42637bcb`)**: `0` rows queued (CR campaign full at `$2,500/$2,500`).

## Next steps
1. After `10:00 WIB` (recommend a new fresh session from `HANDOFF.md` + this file): check Space 10 IG & User 0 TT drafts before any requeue, and fix today's 4 live bugs first:
   - (a) `robotapp/cli.py:58` `emit()` `OSError: [Errno 22]` during `hold()`;
   - (b) `robotapp/post/tiktok.py` hide/dismiss ADB Keyboard before tapping Post + handle UTF-8 emoji safely in Trill;
   - (c) `robotapp/post/tiktok.py` `_open_gallery()` from TikTok `48.0.4` `CAMERA/PHOTO` screen;
   - (d) `robotapp/sitting.py:150` `str(spec.video)` push-cache order bug + `data/config.json` stale `192.168.1.52:5555` Wi-Fi IP (`192.168.1.8`).
2. Then start approved `docs/self-healing.md` Commit 1+.

## Open problems
- The 4 live bugs above + IG slow upload over Space 10 US proxy (`Reel uploading...` lasted 12m+).

## Decisions and lessons (keep)
- Run RobotApp CLI via base Python 3.12 (`PYTHONPATH=RobotApp;RobotApp\.venv\Lib\site-packages`); `.venv` breaks child `adb.exe` (`0xC0000142`).
- Never bypass 24h view checks or edit posting code during `06:00-10:00 WIB`.
- Shipped tonight: `RobotApp@55d82c8` (IG Play Edits sheet), `RobotApp@c4dfd42` (Chrome `(1).mp4` lookup), `ClipMaker@7f535e7` (rehearsal dedup).

## Where to look
- Spec: `docs/self-healing.md` | Popups: `docs/popups.md` | Log: `data/logs/2026-12-03.log` | Shots: `data/shots/tiktok-upload-085821.png`, `data/shots/tiktok-before-post-062554.png`

Status: active
Needs user: no (2026-12-04 queue ready, both dry runs CLEAN; live watch 06:05 WIB; self-healing Commit 1 after 10:00 WIB)
Updated: 2026-12-04 03:30
Agent: T3 Code (Antigravity, Orchestrator Neon)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Run the 2026-12-04 06:00-10:00 WIB uploads for Speed and G2G cleanly (no posting-code edits inside the
window), then implement `docs/self-healing.md` Commit 1+ after 10:00 WIB.

## Current state
- Pushed `Horali/RobotApp` main `2718c9e..18f0a4a`: the six 2026-12-03 fixes (`240 passed`) and
  `18f0a4a` (`YouTubePoster._open_you` dismisses a late promo sheet before tapping `You`,
  `docs/popups.md`, `tests/test_youtube_you_tab.py`; targeted run 32 passed).
- Pushed `Horali/ClipMaker` main `b545bef`, `a092dd3`: `ROBOT_ORDER = ("youtube", "tiktok", "instagram")`
  so Instagram stays in front for `hold()` and never chokes YouTube over Space 10's slow US proxy.
  ClipMaker `ui_background.py` restarted on the new code 03:08 WIB (PID 12080 + 53316).
- Queue for 06:00 WIB (`ClipMaker/data/warmup.db`, 4 rows `queued`, `mode='phone'`, `sent_at IS NULL`):
  - Speed `a271b3cb` (Space 10, `Kyv61l2vF6M_302`, CR active $796.14/$8,000): `b27cbfc6` YT,
    `65bf05fc` TT, `8e23f194` IG.
  - G2G `f3a1aa5a` (User 0, `no_laptop`, `trill`, `twitch_2939911007_203`, CR active $317.40/$1,000):
    `a2ec1216` TT. G2G YT not queued: 24 h views of `jgIehoHL4Cc` due 09:07 WIB, no other clip rendered.
  - Timmy paused ($2,500/$2,500). All 5 Speed/G2G accounts verified linked on Content Rewards.
- Dry runs (fake 06:05 WIB, Post never pressed): G2G 03:11 WIB CLEAN 2/2 (2.5 min);
  Speed 03:27 WIB CLEAN 3/3 (5.4 min, Space 10 VPN rebuilt by the robot).
- Readiness 03:27 WIB: phone `192.168.1.8:5555` user 0, Asia/Jakarta, idle, no lock, Space 10 IG
  force-stopped, 56 % at 40.4 C (cooling 2.5 h). Chameleon 401 (in `task-310`), ClipMaker 200,
  one bridge, `ClipMaker robot watch` Ready.

## Next steps
1. Watch 06:00-10:00 WIB from logs only (`robot_watch.log`, `RobotApp/data/logs/2026-12-04.log`,
   `data/status.json`, `warmup.db`). No `uiautomator dump`, no posting-code edits in the window.
   Watch `@speedexpediacli90` for yesterday's stuck `3ff4535a` finishing next to `8e23f194`.
   Check every CR submit inside 30 min; rescue `unsure` links from the public profiles with
   `pp.mark_posted`.
2. After 09:08 WIB note that G2G YT's 24 h gate opened (views for `jgIehoHL4Cc`, next G2G clip).
3. After 10:00 WIB start `docs/self-healing.md` Commit 1+.

## Open problems
- Space 10 Instagram still holds yesterday's `3ff4535a` ("Keep Instagram open to finish posting... 45.0%").
  It cannot be cancelled from the UI; IG is force-stopped and now runs last, so watch for a duplicate.
- Phone is unplugged (56 % at 03:27, about 50 % at 06:00, above the 30 % gate).
- Chameleon runs inside this session's `task-310`; keep the thread alive until 10:00 WIB.

## Decisions and lessons (keep)
- Keep `ROBOT_ORDER` YouTube -> TikTok -> Instagram: Instagram's upload keeps the space awake for
  `hold()`, and its slow proxy upload starved YouTube's details screen twice (2026-12-03, 2026-12-04).
- Use Android SDK `adb.exe` and base Python 3.12 with `PYTHONPATH`; the `.venv` Python breaks `adb.exe`.
- Never bypass the 24 h view checks and never edit posting code during 06:00-10:00 WIB.

## Where to look
- Spec `docs/self-healing.md` | Popups `docs/popups.md` | Rehearsals `../ClipMaker/data/logs/robot_rehearsal.log`
- Robot log `data/logs/2026-12-04.log` | Status `data/status.json`

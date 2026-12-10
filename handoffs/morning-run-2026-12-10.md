Status: waiting
Needs user: No (waiting for the 06:00-10:00 WIB posting window to close before running live phone checks via cheap ADB worker).
Updated: 2026-12-10 09:17
Agent: T3 Code, gemini-4-neon, f54c8c77-ad60-4a1b-9496-d055d83953b9

## Goal and why
Fix all 7 live morning-run issues observed on 2026-12-10 across all 3 platforms (TikTok, Instagram, YouTube), all spaces (User 0 + secondary spaces), and all flows with root-cause prevention and runtime self-healing.

## Current state
- All 7 fixes implemented, unit-tested, and pushed to `Horali/RobotApp` `main`:
  1. Per-UID TX counters (`uid_stat` -> `trafficcontroller` -> `qtaguid`), Wi-Fi ADB `wlan0` noise rejection on User 0, and frozen-progress stall exit in `upload_watch.py`, all 3 posters, `post_stay`, and `hold()`.
  2. Safe `force-stop` of finished `POSTED`/`FAILED` apps across all users including `user == 0` (`sitting.py`, `g2g.py`), never touching `UNSURE` or active uploads.
  3. Non-u2 TikTok LIVE room/preview auto-escape + static-chrome `screen_stuck` fix (`engage.py`, `sitting.py`, `warmup/tiktok.py`, YT `_back_to_feed`).
  4. Non-target ANR `Close app` (`android_bg_anr` in `popups.json`/`popups.py`) + global `U2Screen` focus self-heal (`ui.py`) + field re-tap retry in YT `_write_title`, IG `_write_caption`, TT `_write_caption`.
  5. IG post-share own-Reel viewer direct copy (`…`) + exit to `Profile` (`post/instagram.py`), and IG views Bloks spinner + `Discover people` scroll (`views.py`, `cli.py`).
  6. `leave_space()` retries `stop-user` and verifies zero running secondary spaces; `cmd_leave_space()` returns non-zero if any remain running (`cli.py`).
  7. Removed deprecated Android 13 `CLOSE_SYSTEM_DIALOGS` 20 s broadcast (`adb.py`).
- Unit tests: `tests/test_morning_run_2026_12_10.py` (`18/18`) + full affected suite passing with zero regressions.
- Phone was NOT touched during `06:00-10:00 WIB`.

## Next steps
1. After `10:00 WIB` (via cheap ADB worker only), verify on the live phone (`192.168.1.52:5555`):
   - `pm list packages -U --user 0` and which per-UID TX counter (`uid_stat`, `dumpsys connectivity trafficcontroller`, or `xt_qtaguid`) returns live bytes on Android 13.
   - `robot views --platform instagram --user 12 --upload-id test` on `@timmyclips92` (Space 12) returns a real play count and leaves phone on User 0 + `Asia/Jakarta`.
   - `robot leave-space` returns exit 0 with zero running secondary users.
2. Once live verification passes, delete `handoffs/morning-run-2026-12-10.md`, remove its `Active tasks` line in `HANDOFF.md`, and push.

## Open problems
- Confirm on the Infinix X6815D Android 13 kernel whether `/proc/uid_stat` or `dumpsys connectivity trafficcontroller` is the active per-UID TX source.

## Decisions and lessons (keep)
- Over Wi-Fi ADB (`:` or `_adb-tls-connect` in serial), raw `wlan0` TX is dominated by our own polling (~1,620 KB/poll) and must never be treated as upload progress.
- Scope ANR target-app exclusions (`exclude_match_line`) to the `"isn't responding"` title node so background app ANRs over YouTube/TikTok/IG still tap `Close app`.
- `engage.py` OCR must crop above the bottom nav bar (`0.68..0.87`) and ignore static chrome words when deciding `screen_stuck`.

## Where to look
- `robotapp/{upload_watch,sitting,g2g,engage,ui,popups,views,cli,adb}.py`, `robotapp/popups.json`
- `robotapp/post/{youtube,instagram,tiktok}.py`, `robotapp/warmup/tiktok.py`
- `tests/test_morning_run_2026_12_10.py`

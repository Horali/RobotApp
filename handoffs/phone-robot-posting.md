Status: active
Needs user: no (fresh chat: commit & push the verified fix files + handoffs, start Chameleon, prepare the 2026-12-04 morning run before 05:15 WIB, then start docs/self-healing.md Commit 1 after 10:00 WIB)
Updated: 2026-12-04 00:30
Agent: T3 Code (Antigravity), handing off from chat 81a7b353 to a fresh chat
Touches: ClipMaker (../ClipMaker)

## Goal and why
Commit the verified 2026-12-03 live bug fixes, prepare and dry-run the 2026-12-04 06:00-10:00 WIB uploads for G2G and Speed (all phone work before 05:15 WIB), then start approved `docs/self-healing.md` Commit 1+ after 10:00 WIB.

## Current state
- **Fixes saved on disk in `RobotApp` and verified, but UNCOMMITTED (commit & push first!)**:
  1. `robotapp/cli.py` + `tests/test_emit.py`: `emit()` catches closed stdout (`OSError`) and encoding errors, so `hold()` cannot crash.
  2. `robotapp/sitting.py` + `tests/test_sitting_hold.py`: re-push when the video changes (`last_video`), and pass `media_uri` to posts that share a clip.
  3. `robotapp/post/tiktok.py` + `docs/popups.md` + `tests/test_post_flow.py`: dismiss the ADB Keyboard (`Clear Text`/`Switch IME`) with `hide_keyboard` then `Back`, and refuse the press if it is still up; strip non-ASCII emoji; tighter corner gallery thumbnail tap with 3 retries.
  4. `robotapp/post/youtube.py`: details-screen wait raised from `60 s` to `120 s`.
  5. `tests/test_post_once.py`: `StubPoster._handle(self, expected: str = "")`.
- **Local `.env` (gitignored, never commit)**: `PHONE_SERIAL` now `192.168.1.8:5555`.
- **Verified**: full `RobotApp` pytest passed (`240 passed, 0 failed`). Real-phone G2G dry run (`2026-12-03 23:46-23:55 WIB`, Wi-Fi `192.168.1.8`) reached Post/Upload on `2/2` posts (`af9cc697` TT, `0895eb2a` YT); both TikTok fixes fired live, and `data/shots/tiktok-dry-run-235130.png` shows the Post button uncovered with ASCII text.
- **2026-12-03 morning result (`warmup.db`, `0` rows queued)**: G2G YT `0895eb2a` posted (`https://youtube.com/shorts/jgIehoHL4Cc`) + CR submitted (`d448d0ec-0913-4a14-80a1-9b04ea851c24`); G2G TT `2cc425d3` failed `UNSURE` (not public); Speed `0/3` (`3ff4535a` IG `UNSURE`/not public, `b1393b32` TT paused, `71ae7e87` YT failed before Upload); Timmy paused (campaign full at `$2,500/$2,500`).
- **Services**: Chameleon (`127.0.0.1:38100`) was offline at `23:55 WIB` (`ConnectError` skipped the CR link check).

## Next steps
1. Commit & push the atomic code/test commits and the handoff commits in `Horali/RobotApp` (`-- <paths>`, zero AI attribution, never commit `.env`/`data/`); push `ClipMaker/docs/handoff.md` in `Horali/ClipMaker`.
2. Start Chameleon detached (`CustomBrowser/app` `npm start`, unset `ELECTRON_RUN_AS_NODE`); verify ClipMaker (`http://localhost:8765/api/state`), `1` bridge, and Task `"ClipMaker robot watch"` (`Ready`).
3. Before `05:15 WIB` (`2026-12-04`): verify the phone is under `40 C`; check Space 10 IG and User 0 TT drafts for yesterday's `UNSURE` rows (`3ff4535a`, `2cc425d3`); confirm the Speed and G2G CR campaigns are open; queue clips for Speed + G2G (not Timmy); run the Speed dry run (not run yet after the fixes) and the G2G dry run (cool `8-10 min` under `40 C` between runs).
4. Watch the `06:00-10:00 WIB` live run (never edit posting code during the window); after `10:00 WIB`, start `docs/self-healing.md` Commit 1+.

## Open problems
- The Speed dry run has not run yet after tonight's fixes (skipped at `23:55` to cool the battery).
- Chameleon was offline at `23:55 WIB` and must be restarted before the CR checks and `06:00 WIB`.
- Speed IG uploads slowly over its US proxy (`Reel uploading...` lasted 12 min+ on 2026-12-03).

## Decisions and lessons (keep)
- Run RobotApp CLI and pytest with base Python 3.12 (`PYTHONPATH=RobotApp;RobotApp\.venv\Lib\site-packages`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`); the `.venv` Python breaks `adb.exe` (`0xC0000142`) and native DLLs in the sandbox.
- Never bypass 24h view checks or edit posting code during `06:00-10:00 WIB`. Shipped earlier on 2026-12-03: `RobotApp@55d82c8`, `RobotApp@c4dfd42`, `ClipMaker@7f535e7`.

## Where to look
- Spec: `docs/self-healing.md` | Popups: `docs/popups.md` | Verified shot: `data/shots/tiktok-dry-run-235130.png` | Rehearsal log: `../ClipMaker/data/logs/robot_rehearsal.log`

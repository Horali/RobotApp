# Pop-ups that block a post (and where each one is handled)

Rule: every time a run is blocked by something on screen, add it here AND add a handler in code
before the rerun, so the next run clears it alone. Never tap Post/Share/Upload/Delete/Discard/Next
from a pop-up handler.

| Pop-up (seen) | Handler | Where |
|---|---|---|
| "<app> isn't responding" (ANR, e.g. XOS Launcher) | tap Wait | `ui.clear_blockers` |
| ANR window in front before uiautomator2 attaches | adb BACK + CLOSE_SYSTEM_DIALOGS | `AdbPhone.close_system_dialogs` |
| "Use USB for" chooser (cable wiggle) | adb BACK before attach; BACK in step | `close_system_dialogs`, `clear_blockers` |
| uiautomator2 attach / screen read hangs | hard limit 60 s / 45 s, then close pop-ups and retry | `ui._within`, `U2Screen.connect` |
| Android permission ask (camera, mic, media) | "While using the app" / "Allow" | `clear_blockers`, `post/permissions.grant_all` (pm grant first) |
| Notification permission ask | "Don't allow" | `clear_blockers`, `instagram._clear_dialog` |
| Play "needs additional files" sheet | close / back | `clear_blockers` |
| YouTube full-screen promo at start (Black Friday "Get streaming services", only an unlabelled X) | a "close…"/"dismiss…" description, else back after 4 misses (restart the app if back left it) | `YouTubePoster._open` / `_clear_dialog` |
| Play "Download additional files from Google Play?" after TikTok Share (PlayCoreAcquisitionActivity) | back, Share once more; the link then comes from ClipMaker's public-profile lookup | `TikTokPoster._read_link`, ClipMaker `phone_robot.tiktok_link_from_profile` |
| Google Play "Edits: Video Editor" install sheet over Instagram editor/share screen (seen 2026-12-03 03:40 WIB) | press Back (never tap Install) | `InstagramPoster._is_play_install_sheet` / `_screen_past_sheets` |
| Instagram templates sheet (Browse / Saved) | back | `clear_blockers`, `instagram` editor loop |
| Instagram "Keep editing your draft?" (left by a dry run) | Start new video (never Discard a real post) | `clear_blockers`, `instagram._open_reel_camera` |
| Instagram app not in front twice | back + start_app again | `instagram._open` |
| "Add to desktop" / "Add to home screen" ask (TikTok after Post) | Cancel / Not now, else back | `clear_blockers`, `tiktok._wait_uploaded` |
| Recents (Overview) in front mid-post | back, then reopen the app | `tiktok._left_the_app`; nav-bar taps refused in `U2Screen.tap` |
| Instagram link not readable (Reels viewer, owner clipboard) | tile by label, More/Share menu, paste in search | `instagram._read_link`, `tools/ig_link.py` |
| TikTok tip/promo boxes | close / cancel / not now / no thanks | `tiktok._dismiss_control` |
| ADB Keyboard bar ("Clear Text / Enter / Switch IME") over TikTok Post button (seen 2026-12-03 08:57 WIB) | hide_keyboard, then Back up to 2x; refuse press if still up | `TikTokPoster._dismiss_keyboard` / `_keyboard_visible` |
| YouTube promo/engagement sheet ("Remind me again", Close) over the bottom bar right after launch (seen 2026-12-04 02:45 WIB) | dismiss Close, then read the bottom bar again up to 4x | `YouTubePoster._open_you` via `_clear_dialog` |
| Generic: not now, skip, maybe later, got it, dismiss, no thanks | tap it | `clear_blockers` (`_SAFE_DISMISS`) |

Watchers of a live run: read logs and screenshots only. A `uiautomator dump` from another process
kills the robot's uiautomator2 server (2026-11-30, the sitting exited -1).

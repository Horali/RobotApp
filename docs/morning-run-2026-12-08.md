# Morning run 2026-12-08: preparation notes

Prepared 02:55-04:10 WIB by Claude (Opus), while the owner slept. Nothing was posted by hand.
No safety gate or switch was changed. `data/phone_robot.json` was not touched.

## What is queued (8 posts, phone mode, robot)
| Brand | Platform | Clip | Expected |
|---|---|---|---|
| Speed Expedia | YouTube | `Kyv61l2vF6M|305` "Speed called the Expedia winners LIVE" | Opens about 06:51 WIB (23 h 30 after the Dec 7 post) |
| Speed Expedia | Instagram | `Kyv61l2vF6M|305` | **Held by the warmup-days gate** (day 2 open since Nov 16). Will not post. |
| Speed Expedia | TikTok | `Kyv61l2vF6M|304` (never live on TikTok: checked the profile) | The robot first reads the Dec 4 post (0 views). The 0-5 rule will probably rest the account. |
| G2G | YouTube | `ZFmz5r6hGmc|201` "G2G Channel's bet hits as the ref lets a beatdown go too long" | Opens about 07:55 WIB |
| G2G | TikTok | `ZFmz5r6hGmc|201` | Opens about 08:02 WIB |
| Timmy | YouTube | `twitch_2945411829|13` "Timmy runs out of resources and falls to his doom" | Opens about 08:49 WIB |
| Timmy | Instagram | `twitch_2945411829|13` | Opens about 08:07 WIB (sits with the other Timmy posts) |
| Timmy | TikTok | `twitch_2945411829|13` | Opens about 08:49 WIB |

Realistic result: 6 of 8 can post. Speed Instagram and probably Speed TikTok are stopped by safety gates, on purpose.
Timmy's sitting starts about 08:49 WIB and must end by 09:55 WIB, so it has little spare time.

## Choices made without the owner
- **Timmy:** accepted draft `twitch_2945411829|13` (judge score 6, 64 s, newest Timmy VOD). No Timmy clip was free.
- **G2G:** no free clip. Ran two new G2G YouTube streams: `We7W-F4D19E` (boxing, 1 kept moment, score 5)
  and `ZFmz5r6hGmc` (UFC, 1 kept moment, score 7). Accepted and queued the UFC one: clearer reaction and captions.
  The boxing clip `We7W-F4D19E|20` stays in Review (its top crop shows the chest, not the face).
- **Speed:** the campaign allows only footage after 2:56:29 of the Nov 6 stream. Every judged moment there is now used.
  New Speed clips need overlapping moments (`#212`, `#227`) or a new campaign.
- Titles and captions copy the format of earlier posts for each brand.
- Timmy's campaign is paused, so the Content Rewards submit will fail again (the posts still go up).

## Problems seen
- Two G2G renders failed in the app with a Remotion streaming error (`make-streamer.js:168`). The same render
  worked when run by hand, and the third app retry worked. Cause unknown; it looks random.
- `ZFmz5r6hGmc` detect printed many yt-dlp "Requested format is not available" lines, but the job finished.
- The phone at 04:00: connected over Wi-Fi (`192.168.1.52:38763`, now in `.env`), 81 % battery, unplugged, 34.4 °C.

## Fixes (2026-12-10)

### Bug 1: TikTok posted clip `Kyv61l2vF6M|304` twice
- **Cause:** The first live copy (`7716701489422552333`) was not published by a Dec 8 retry, pop-up tap, or Back press. Its TikTok ID timestamp is `06:02:54 WIB` (`create_time` `06:03:08 WIB`), which occurred before step 3 (`pick video` / `Create`) at `06:03:11 WIB`. On 2026-12-07 at `07:01:45 WIB`, prior row `fb36f3f5` (same clip `Kyv61l2vF6M|304`) pressed Post in Space 10, froze while `Uploading...` when Space 10 stopped, and expired as `UNSURE`. When Space 10, the VPN, and TikTok opened at `06:02:20 WIB` on Dec 8, TikTok auto-resumed that Dec 7 upload and published it at `06:02:54-06:03:08 WIB`. RobotApp did not check for resumed uploads and tapped Post again at `06:06:29 WIB`, which published `7716702383148944653` at `06:06:44 WIB`.
- **Fix (`RobotApp` commit `6f1d9b5`):**
  - Added a sitting-wide `publish_latch` in `robotapp/sitting.py` and `robotapp/post/tiktok.py`. Once any step publishes or could publish for a package in a sitting, the robot never taps Post again.
  - Added `_detect_existing_or_resumed_upload` and `_guard_no_prior_publish` in `robotapp/post/tiktok.py`. The poster checks notifications and banners after `open app`, after `check handle`, on `_editor_to_post` feed exit or timeout, on `_dismiss_keyboard` Back exit, in `_find_post`, and inside `claim_and_press` right before the Post tap. If a resumed upload is active, it waits for it to finish and returns `UNSURE` without pressing Post.
  - Passed `platform` through `wait_for()` to `clear_blockers()` in `robotapp/ui.py`.
  - Added 5 regression tests in `tests/test_tiktok_double_publish.py`.

### Bug 2: upload wait stuck ~44 minutes on one video with no log lines
- **Cause:** The sitting never reached `engage.py`. `ClipMaker/data/ui_console.log` shows it stayed inside `TikTokPoster._wait_uploaded()` (step 10/12) from `06:06:31` until it was killed around `06:50` (`2154 s` plus `492 s` on retry):
  1. TikTok kept a sticky Android notification (`Uploading... 100%`) after video 2 went live at `06:06:44 WIB`. `upload_watch` read `"uploading"` and treated the upload as active forever.
  2. Feed playback and VPN checks on `tun0` caused `16-55 KB` TX spikes. Those spikes exceeded `MIN_MOVING_BYTES = 16 KB` and extended the soft deadline by 120 s repeatedly up to `hard_max = 2254 s`.
  3. `sitting.py` did not pass `HOLD_MINUTES` (20 min) or `must_finish_by` to `TikTokPoster`, `InstagramPoster`, or `YouTubePoster`.
  4. Step `"wait for upload"` had `budget=1`, so `StepRunner` restarted `_wait_uploaded()` from `waited_s=0` after the 2154 s timeout.
  5. `_wait_uploaded()` emitted stdout JSON events only and wrote no `log.info()` lines to `data/logs/2026-12-08.log`.
  6. `engage.py` also used `max(target, max_wait_minutes * 60)`, did not clamp every sleep to `stop_at`, and had no check for a frozen or looping feed screen.
- **Fix (`RobotApp` commit `2ddd3c2`):**
  - Added sticky-100% completion (`STUCK_100_DONE_S = 60 s`, `AT_100_REAL_TX_BYTES = 256 KB` burst required at 100%) and `compute_upload_deadlines()` in `robotapp/upload_watch.py`.
  - Passed `must_finish_by` and `max_upload_wait_s` (`HOLD_MINUTES`) from `robotapp/sitting.py` to all three posters (`tiktok.py`, `instagram.py`, `youtube.py`). Set `budget=0` on `"wait for upload"` / `"wait for shared"`, cleared known pop-ups inline inside the wait loops, honored `sticky_100_done`, and logged 30 s beats, extensions, and cap stops to `robotapp`.
  - Hardened `robotapp/engage.py`: strict `hard_cap_s` and `_wall_remaining` (`stop_at` and posting window) clamp every sleep, upload-wait swipes log to `robotapp`, and non-u2 screen probing (`adb screencap` dHash plus bottom-left RapidOCR text) stops after 3 consecutive unchanged swipes (`stopped_reason="screen_stuck"`).
  - Updated `robotapp/sitting.py` `post_stay` to exit on sticky-100% notifications and updated `hold()` to enforce `must_finish_by` on every beat and write log lines.

### Bug 3: pre-browse skipped, wrong DB row, and link reconciler mismatch
- **Pre-browse cause:** `ClipMaker/tools/ui_background.py` had been running since before Dec 7 11:05 (`ui_console.log` logged pre-`7f82c0b` `KeyError: 'scan_why'`), before commit `eb6764d` added `"upload_sandwich"` to `_sitting_json()`. Its Dec 8 sitting JSON omitted `"upload_sandwich"`, so `Sitting.from_json()` defaulted pre-browse to `(0.0, 0.0)`.
- **Pre-browse fix (`RobotApp` commit `2ddd3c2`):** Added `ensure_live_upload_sandwich()` in `robotapp/sitting.py` (called from `cmd_sitting` on live runs when `upload_sandwich` is omitted, while respecting explicit opt-out), added a 4 s splash pause on real `AdbPhone` after `start_app`, and logged pre-browse start, completion, skip, and disabled states.
- **ClipMaker DB repair (`ClipMaker/data/warmup.db`, backed up to `data/backups/warmup-before-dec10-fix.db`):**
  - Kept all 72 rows (zero rows deleted).
  - Cleared the misattributed clip-304 link from clip-305 row `b711ee9be2704c6db100813297fd3dc8` (`status='failed'`, `post_url=NULL`, `views_24h=NULL`).
  - Marked clip-304 row `e935f96e0ff441a6af554a39ba0092c9` as `status='posted'` with `post_url='https://www.tiktok.com/@speedexpediacli/video/7716702383148944653'`, `sent_at='2026-12-07T23:00:22+00:00'`, `posted_at='2026-12-07T23:06:44+00:00'`, `views_24h=0`, `submit_status='skipped'`, and noted duplicate `7716701489422552333` in `error`.
  - Verified Speed TikTok has no queued rows and keeps its Tier 1 4-day rest (`paused` until `2026-12-12 22:36:44 UTC` / `Sat 12 Dec 17:36 New York`).
- **Reconciler and crash-after-press fix (`ClipMaker` commit `b80808a`):**
  - Updated `newest_tiktok()` and `newest_youtube()` in `tools/phone_robot.py` to fetch `%(id)s\t%(duration)s\t%(title)s` and match by clip title/caption tokens, duration (`+-4 s`), and time window (`started - 10 m` to `started + 4 h` for TikTok; `started + 6 h` cap for Instagram).
  - Fixed `journal_pressed()` to query RobotApp's real `event` column (`event = 'post_pressed'`) instead of the missing `step` column.
  - Updated `tick()` crash cleanup to check `journal_pressed()` before calling `pp.unclaim()`, so a killed sitting after Post stays claimed (`UNSURE`) instead of returning to the queue.
  - Guarded `reconcile_expired_unsure()` and `recover_unpressed_timeouts()` against active sibling rows with the same `(clip_ref, profile_id)` and caught `sqlite3.IntegrityError` to prevent the every-minute crash loop seen after Dec 8 06:50.

### Tests verified
- `RobotApp`: 113 passed across `test_upload_watch.py`, `test_balanced_routine.py`, `test_sitting.py`, `test_sitting_hold.py`, `test_sitting_rule6.py`, `test_tiktok_double_publish.py`, `test_post_once.py`, `test_tiktok_recovery.py`, `test_instagram_recovery.py`, `test_youtube_recovery.py`, `test_phase2_behavior_gates.py`, `test_a6_resilience.py`, `test_views_and_stale_url.py`, `test_tiktok_input_driver.py`, and `test_vpn_speed.py`.
- `ClipMaker`: 77 passed across `test_dec8_reconcile_bugs.py`, `test_tiktok_profile_link.py`, `test_phone_robot_rule6.py`, `test_phone_robot.py`, `test_robot_hold.py`, `test_unsure_resume.py`, `test_unsure_isolation.py`, `test_laptop_views_and_links.py`, and `test_balanced_scheduler.py`.

### Operational note
- `RobotApp` runs fresh from disk for each sitting, so all RobotApp fixes are active for the 06:00 WIB run.
- `ClipMaker/tools/ui_background.py` (started Dec 9, so it already sends `upload_sandwich`) was busy running G2G stream job `MH_YnAwP9-E` and 2 learn jobs at ~03:17 WIB, so it was not restarted mid-job. Restart ClipMaker after those jobs finish to load `ClipMaker` commit `b80808a` into memory.

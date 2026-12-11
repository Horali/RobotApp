Status: active
Needs user: no (a supervised real post comes later; see Next steps)
Updated: 2026-12-12 03:20
Agent: Claude Code desktop, Sonnet 5.5, side session of the ClipMaker PR review (rebase + safety fixes)

## Goal and why
Merge the Neon perf stack (PRs #2-#9, tip `d4507c9`) safely. It cuts active sitting time ~36% and adb calls ~40%, but it rewrites the post-Share paths, which the dry runs never exercised (they stop before Share).

## Current state
- NOT merged. ClipMaker and CustomBrowser perf stacks were merged on 2026-12-11; RobotApp was held on purpose.
- Review (2026-12-12): no secrets, hacks or debug leftovers. Main: 672 pass / 7 pre-existing fails. Stack merged into main: 703/703 pass (after a hand conflict fix).
- Stack is STALE: merging into current main conflicts in `robotapp/media.py` (main `cad846a`, `a26b6cb`: mediastore retry, push time by clip size, `log.warning`) and `robotapp/sitting.py` (main `f218da6`, `3393031`: pre-browse `_back_to_feed()`). A naive resolution drops main's fixes.

## Default-on risks the dry run never ran (fix or gate before merge)
1. Post/Share tap from a cached snapshot: `tiktok.py:422,430`, `instagram.py:335`, `youtube.py:345` (`_take_cached_elements()`); the guard runs on stale elements. Guard logic itself (`_guard_no_prior_publish`, latch, journal, UNSURE) is unchanged.
2. Notification-first upload watch reads the UI only every 10 s: `tiktok.py:1303,1333`, `instagram.py:1105,1138`, `youtube.py:1114,1148`. Post-Share popups are handled up to 10 s late. This is the Dec 8 double-publish path.
3. Link read 0.15 s after Copy link (was 1.5 s), with no clipboard clear: `tiktok.py:1500`, `instagram.py:1391`, `youtube.py:1363`. A stale link from the previous post could be recorded.
4. New YouTube Chrome-paste link fallback after publish (`youtube.py` `_read_link`), no flag.
5. Batched notification+netstats probe (`upload_watch.py`, `adb.py:270` `SUPPORTS_SHELL_BATCH = True`), no flag.
6. `_guard_phone` uses `detect_non_recoverable(check_screen=False)`: no captcha/challenge screen check between posts.

## Next steps
1. Rebase the stack onto current main; resolve `media.py` and `sitting.py` keeping main's fixes.
2. Fix 1 and 3 (fresh `screen.elements()` before the Post tap; clear or compare the clipboard before Copy link). Put 2, 4, 5, 6 behind default-OFF settings, or keep them and test them in step 3.
3. With the user awake, outside 06:00-10:00 WIB if possible: one real post each on TikTok, Instagram and YouTube, watched through Share, upload watch and link capture; include a stale-clipboard case and a popup after Share.
4. Only then merge #2-#9 in order (retarget each to main, merge commits) and pull the main checkout.

## Where to look
- PRs: https://github.com/Horali/RobotApp/pulls (#2-#9)
- Neon real-phone dry-run report: `C:\Users\child\.t3\worktrees\RobotApp\audit-dry-run-robotapp-845fb5803bc1ffb6\dry_run_evidence\real_phone_2026-12-11\real-phone-dry-run-report.md`
- `adb_persistent_socket` stays OFF (needs one more clean pass + a supervised Pass 3).

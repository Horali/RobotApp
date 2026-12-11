Status: waiting
Needs user: supervised real post (user awake)
Updated: 2026-12-12 03:46
Agent: Claude Code desktop, Sonnet 5.5, side session of the ClipMaker PR review (rebase + safety fixes, done)

## Goal and why
Merge the Neon perf stack (PRs #2-#10) safely. It cuts active sitting time ~36% and adb calls ~40%, but it rewrites the post-Share paths. The dry runs stop before Share, so those paths never ran live. The Dec 8 double publish was in the same area: safety beats speed.

## Current state
- NOT merged. Rebased onto main `e5432f4` on 2026-12-12; all PRs MERGEABLE, each on the branch below it: #2 `99cdaba` (-> main), #3 `fef055c`, #4 `6bcd324`, #5 `317c8f7`, #6 `ed91578`, #7 `5b82679`, #8 `0abffe6`, #9 `d881ebe`, #10 `4f098ec` (`perf/post-share-safety`, the safety fixes, on top of #9).
- Conflicts kept main's fixes: `media.py` (mediastore retry, `log.warning`, content write 300 s in both paths, batch timeout 330 s) and `sitting.py` (pre-browse `_back_to_feed()` after the adaptive launch wait). Every main code commit since the stack base was checked line by line.
- #10 fixes risk 1 (fresh `screen.elements()` before every guard and before the press) and risk 3 (clipboard read before "Copy link", poll up to 2 s for a NEW link, never the old link or an earlier link of the sitting; a copy that never lands ends UNSURE with no link). Guard, latch, journal and UNSURE logic are unchanged.
- #10 gates, all default OFF (OFF = main's behavior). Turn ON with the env var or `.env`; read once per process: `fast_upload_watch` (`ROBOTAPP_FAST_UPLOAD_WATCH`, risk 2), `youtube_chrome_link_fallback` (`ROBOTAPP_YOUTUBE_CHROME_LINK_FALLBACK`, risk 4), `batched_upload_probe` (`ROBOTAPP_BATCHED_UPLOAD_PROBE`, risk 5), `skip_screen_check_between_posts` (`ROBOTAPP_SKIP_SCREEN_CHECK_BETWEEN_POSTS`, risk 6). See `robotapp/gates.py`.
- Tests: full suite on the #10 tip: **727 passed, 0 failed** (703 on the rebased #9 tip + 24 new in `tests/test_post_share_safety.py`; main alone was 672 pass / 7 pre-existing fails, fixed by #2). Run: base Python 3.12, `PYTHONPATH` = worktree + main `.venv\Lib\site-packages`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

## Next steps (supervised real post, Queen Hora awake and watching the phone)
Setup: run the #10 tip from its own worktree, not from the robot's main checkout. One brand per app. Post inside 06:00-10:00 WIB with the live robot paused for that brand, or use the dated `window_override.json` on Queen Hora's order (ClipMaker `docs/decisions.md` 2026-12-11). Never use GTA 6 Clips.
1. Run A, all gates OFF: one real post each on TikTok, Instagram, YouTube. Check, per app:
   a. Press: exactly one Post/Share/Upload tap; `journal.pressed` is true; no second tap.
   b. Upload watch: log beat "waiting for upload" about every 30 s; the watch ends when the upload is done.
   c. Stale clipboard: before the post, copy an older link of that app on the phone. The recorded link must be the NEW post (open it on the profile). If the copy does not land, the result must be UNSURE with no link, never the old link.
   d. Popup after Share (Add to desktop, a permission ask): time how long the robot needs to clear it. If none shows, pull the notification shade once during the upload and check the robot recovers.
   e. Note the time from Share to "upload confirmed" and the link read time.
2. Run B (optional): turn ON one gate at a time, in this order, one real post each: `batched_upload_probe`, `skip_screen_check_between_posts`, `fast_upload_watch`, `youtube_chrome_link_fallback` (YouTube in a space only). Pass: checks a-e hold, a popup clears in under 15 s with `fast_upload_watch`, no wrong link.
3. If run A passes: merge #2-#10 in order (retarget each to main, merge commits), then pull the main checkout. Keep each gate OFF in `.env` until its run B passes.

## Open problems
- Not run live: the link baseline read (`screen.clipboard()` before the tap) can be slow or empty on the real IME. If empty, the flow is main's flow (no baseline), but the sitting-level and previous-link checks still apply.
- `adb_persistent_socket` stays OFF (needs one more clean pass + a supervised Pass 3).
- The local branch `perf/sandwich-continuity-sanitize` in the T3 worktree is stale; origin is right. Do not edit T3 worktrees.

## Decisions and lessons
- Risk 5 gates only the notification+netstats probe in `upload_watch.py`. Other `batch_shell` users (media staging, system guards, recovery) stay ON: they run before Share and the dry runs reached them.
- Risk 6 finding: `_guard_phone` ignores brand-scope results (`scope != "phone"`), so skip or not gives the same stop decisions. The gate only restores main's extra focus read.
- Fresh reads cover all guard sites of the 3 posters (open app, check handle/account/channel, press) and TikTok `_find_post`. Cost: about 2-3 extra reads per post. The Share/Upload button still comes from the earlier "find" step, as on main.
- The sitting's link memory lives on the journal object (one per sitting), not in module state, so tests and sittings never leak into each other. Poll time is 2.0 s (main: flat 1.5 s); in a space it reads once.
- Old flow tests held a fixed clipboard link: their fake screens now keep it empty until "Copy link". Tests force every gate OFF; use `gate_on("name")`.
- Force-push rule: push the 8 branches with `--atomic` and one `--force-with-lease=<branch>:<sha>` each.

## Where to look
- PRs: https://github.com/Horali/RobotApp/pulls (#2-#10). Gates: `robotapp/gates.py`. Tests: `tests/test_post_share_safety.py`.
- Neon dry-run report: `C:\Users\child\.t3\worktrees\RobotApp\audit-dry-run-robotapp-845fb5803bc1ffb6\dry_run_evidence\real_phone_2026-12-11\real-phone-dry-run-report.md`

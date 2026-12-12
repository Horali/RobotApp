Status: waiting
Needs user: supervised real post (user awake)
Updated: 2026-12-12 04:25
Agent: Claude Code desktop, Sonnet 5.5, side session of the ClipMaker PR review (rebase + safety fixes, done)

## Goal and why
Merge the Neon perf stack (PRs #2-#10) safely. It cuts active sitting time ~36% and adb calls ~40%, but it rewrites the post-Share paths. The dry runs stop before Share, so those paths never ran live. The Dec 8 double publish was in the same area: safety beats speed.

## Current state
- NOT merged. Rebased onto main `e5432f4` on 2026-12-12; all PRs MERGEABLE, each on the branch below it: #2 `99cdaba` (-> main), #3 `fef055c`, #4 `6bcd324`, #5 `317c8f7`, #6 `ed91578`, #7 `5b82679`, #8 `0abffe6`, #9 `d881ebe`, #10 `4dc1add` (`perf/post-share-safety`, the safety fixes, on top of #9).
- Conflicts kept main's fixes: `media.py` (mediastore retry, `log.warning`, content write 300 s in both paths, batch timeout 330 s) and `sitting.py` (pre-browse `_back_to_feed()` after the adaptive launch wait). Every main code commit since the stack base was checked line by line.
- #10 fixes risk 1 (fresh `screen.elements()` before every guard and before the press) and risk 3 (clipboard read before "Copy link", poll up to 2 s for a NEW link). A link is never recorded if it equals the old clipboard link, a link of this sitting, or a link the journal (`data/robot.db`) holds as `posted` for another upload of that platform (compared by video id / shortcode, `link_key()`). A copy that never lands ends UNSURE with no link. Guard, latch, journal and UNSURE logic are unchanged.
- #10 gates, all default OFF (OFF = main's behavior). Turn ON with the env var or `.env`; read once per process: `fast_upload_watch` (`ROBOTAPP_FAST_UPLOAD_WATCH`, risk 2), `youtube_chrome_link_fallback` (`ROBOTAPP_YOUTUBE_CHROME_LINK_FALLBACK`, risk 4), `batched_upload_probe` (`ROBOTAPP_BATCHED_UPLOAD_PROBE`, risk 5), `skip_screen_check_between_posts` (`ROBOTAPP_SKIP_SCREEN_CHECK_BETWEEN_POSTS`, risk 6). See `robotapp/gates.py`.
- Tests: full suite on the #10 tip: **740 passed, 0 failed, exit code 0** (703 on the rebased #9 tip + 37 in `tests/test_post_share_safety.py`; main alone was 672 pass / 7 pre-existing fails, fixed by #2). Run: base Python 3.12, `PYTHONPATH` = worktree + main `.venv\Lib\site-packages`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

## Next steps (supervised real post, Queen Hora awake and watching the phone)
Setup: Queen Hora picks the account, the clip and a NEW upload id per app (a real public post; the press claim is per upload forever). Post inside 06:00-10:00 WIB or with the dated `window_override.json` on Queen Hora's order (ClipMaker `docs/decisions.md` 2026-12-11). Never use GTA 6 Clips. `cli post` takes the shared phone lock (`%LOCALAPPDATA%\PhoneLock\phone.lock`, waits 60 s): the live robot must not be running.
The run needs the live robot's journal and settings. A worktree has no `.env` and an empty `data/robot.db`, so the press guard and the link memory would not see the live posts. Load the main `.env` into the shell only, set `ROBOTAPP_DATA`, then check before posting (checked 2026-12-12: prints the worktree path, `...\RobotApp\data`, True, all four gates False):
```powershell
$main = "C:\Users\child\PROJECTS\RobotApp"; $wt = "$main\.claude\worktrees\nifty-bartik-e7c660"   # any worktree on origin/perf/post-share-safety
Get-Content "$main\.env" | Where-Object { $_ -match '^\s*[A-Za-z_]\w*\s*=' } | ForEach-Object { $k, $v = $_ -split '=', 2; Set-Item "Env:$($k.Trim())" $v.Trim().Trim('"') }
$env:ROBOTAPP_DATA = "$main\data"; $env:PYTHONPATH = $wt; Set-Location $wt
& "$main\.venv\Scripts\python.exe" -c "import robotapp, robotapp.config as c; s=c.Settings.load(); print(robotapp.__file__, s.data_dir, s.db_path.exists())"
& "$main\.venv\Scripts\python.exe" -m robotapp.cli post tiktok --user <space> --video <clip.mp4> --caption "..." --upload-id perf-check-<date>-tt
```
No worktree on the tip? `git -C $main worktree add $main\.claude\worktrees\perf-check origin/perf/post-share-safety`, then set `$wt` to it. Use `instagram` and `youtube` for the other two apps. Gates ON for Run B: set `$env:ROBOTAPP_<GATE>="1"` in the same shell. Never switch the branch of the main checkout.
1. Run A, all gates OFF: one real post each on TikTok, Instagram, YouTube. Check, per app:
   a. Press: exactly one Post/Share/Upload tap; `journal.pressed` is true; no second tap.
   b. Upload watch: log beat "waiting for upload" about every 30 s; the watch ends when the upload is done.
   c. Stale clipboard: on user 0, copy any older link of that app before the post. In a space, u2 cannot read the space's clipboard, so copy an older link that `robot.db` holds as `posted` for that platform (the journal check is what catches it there). The recorded link must be the NEW post (open it on the profile). If the copy does not land, the result must be UNSURE with no link, never the old link.
   d. Popup after Share (Add to desktop, a permission ask): time how long the robot needs to clear it. If none shows, pull the notification shade once during the upload and check the robot recovers.
   e. Note the time from Share to "upload confirmed" and the link read time.
2. Run B (optional): turn ON one gate at a time, in this order, one real post each: `batched_upload_probe`, `skip_screen_check_between_posts`, `fast_upload_watch`, `youtube_chrome_link_fallback` (YouTube in a space only). Pass: checks a-e hold, a popup clears in under 15 s with `fast_upload_watch`, no wrong link.
3. If run A passes: merge #2-#10 in order (retarget each to main, merge commits), then pull the main checkout. Keep each gate OFF in `.env` until its run B passes.

## Open problems
- Not run live: the link baseline read (`screen.clipboard()` before the tap) can be slow or empty on the real IME. If empty, the flow is main's flow plus the sitting and journal link checks.
- Gap: in a space, a link left on the clipboard by an earlier post that ended UNSURE without a URL is in neither the journal nor the pre-copy read, so TikTok and YouTube accept it. Instagram's `shortcode_time` age check catches it. Not closed: needs a supervised look.
- The journal link check rejects a true link that equals an older WRONG link stored in `robot.db` by the pre-fix code. Result: UNSURE with no link (safe). Look the post up by hand.
- `adb_persistent_socket` stays OFF (needs one more clean pass + a supervised Pass 3).
- The local branch `perf/sandwich-continuity-sanitize` in the T3 worktree is stale; origin is right. Do not edit T3 worktrees.

## Decisions and lessons
- Risk 5 gates only the notification+netstats probe in `upload_watch.py`. Other `batch_shell` users (media staging, system guards, recovery) stay ON: they run before Share and the dry runs reached them.
- Risk 6 finding: `_guard_phone` ignores brand-scope results (`scope != "phone"`), so skip or not gives the same stop decisions. The gate only restores main's extra focus read.
- Fresh reads cover all guard sites of the 3 posters (open app, check handle/account/channel, press) and TikTok `_find_post`. Cost: about 2-3 extra reads per post. The Share/Upload button still comes from the earlier "find" step, as on main.
- In a space (Users 10/11/12) u2 reads the owner clipboard, so a missed "Copy link" tap can paste yesterday's link in Chrome. The journal check (not the pre-copy baseline) catches that when the old link is recorded as `posted`. Sitting memory lives on the journal object; poll time is 2.0 s (main: flat 1.5 s), one read in a space.
- Old flow tests held a fixed clipboard link: their fake screens now keep it empty until "Copy link". Tests force every gate OFF; use `gate_on("name")`.
- Force-push rule: push the 8 branches with `--atomic` and one `--force-with-lease=<branch>:<sha>` each. Pipe tests to a file and print the exit code: a pipe into `tail` hides it.

## Where to look
- PRs: https://github.com/Horali/RobotApp/pulls (#2-#10). Gates: `robotapp/gates.py`. Tests: `tests/test_post_share_safety.py`.
- Neon dry-run report: `C:\Users\child\.t3\worktrees\RobotApp\audit-dry-run-robotapp-845fb5803bc1ffb6\dry_run_evidence\real_phone_2026-12-11\real-phone-dry-run-report.md`

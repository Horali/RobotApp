# Neon brief: fix the 3 bugs from the 2026-12-08 morning run

Written 2026-12-10 ~02:50 WIB by Opus (Claude). Paste everything below the line into a new Neon thread.

---

Fix 3 bugs that showed up in the first real run of the balanced routine (2026-12-08). Repos: `C:\Users\child\PROJECTS\RobotApp` and `C:\Users\child\PROJECTS\ClipMaker`.

## Time limit (read first)
The robot runs today. ClipMaker starts a sitting from about 06:00 WIB and spawns RobotApp from the working tree.
- Commit and push working fixes by **05:30 WIB**. After 05:30, do not leave any file half-edited: either the tree is at a green, pushed commit, or you revert your own unstaged edits.
- Do not run anything on the phone between 05:30 and 10:05 WIB. Use tests and fakes.

## Evidence
- RobotApp log: `data/logs/2026-12-08.log` (Speed sitting, space 10, from 06:00:22).
- ClipMaker DB: `data/warmup.db`, table `uploads`.
- Notes: `docs/morning-run-2026-12-08.md`.

## Bug 1: TikTok was posted twice
Speed TikTok clip `Kyv61l2vF6M|304` went live twice: video `7716701489422552333` at 06:03:08 WIB and `7716702383148944653` at 06:06:44 WIB. The log shows one `press post` (06:06:29). Before it: `06:03:31 tiktok: still on camera after gallery tap (attempt 1); retrying`, a 45.9 s editor step, a pop-up dismissed at 06:04:20, and `the keyboard is still up; pressing Back` at 06:05:59.
Find which path published the first copy (a retry, a pop-up dismiss that hit Post, a Back that published, or a TikTok quick-post). Then make a second publish impossible in one attempt: once any action could have published, never tap Post again in that sitting; check the profile or the upload notice first. Add a test for the path you found.

## Bug 2: the upload wait got stuck on one video for ~35 minutes
After `06:06:31 tiktok step 10/12: wait for upload`, the log has no more lines until the process was killed about 06:40. The owner watched the phone show the same video again and again. This is the new post-stay / upload-wait extension (`engage.py` slow dwell, `upload_watch.read_upload_notifications`, `sitting.py`).
Make it safe: a hard time cap that always works, log lines during the wait, and a stop when swipes do not change the screen (the video does not move). Find why it did not stop at `HOLD_MINUTES` or `must_finish_by`.

## Bug 3: the pre-browse did not run, and the DB rows are wrong
- The sitting went from `open app` straight to posting (06:02:20 to 06:03). The balanced routine says 3-5 min of pre-browse on the first app. Find why it was skipped.
- In the ClipMaker DB, the 06:06 TikTok link was saved on the wrong row: `b711ee9be2704c6db100813297fd3dc8` (clip 305) is `posted` with `.../video/7716702383148944653`, which is really clip 304. The clip-304 row `e935f96e0ff441a6af554a39ba0092c9` is still `queued`. If nothing changes, the robot will post clip 304 a third time when Speed TikTok's rest ends (Dec 12).
  - Fix the data: the owner approves this (2026-12-10). Put the right link on the right row, and take the clip-304 row out of the queue (mark it posted with one of the two links, and note the duplicate in `error`). Do not delete any row.
  - Fix the cause: find how the link reconciler (`expire_out` / the profile link reader) matched a post to the wrong clip, and make it match by clip, not just "newest post".

## Rules
- Other sessions share these trees. Commit by path only (`git commit -- <paths>`). Never `git add -A`, stash, reset or force-push.
- Small Conventional Commits, pushed to `main`. No AI attribution in commits.
- Run the related tests before each commit; say which pass.
- Do not change the safety gates (warmup days, 0-5 view rest, posting window) unless a bug is in them.
- When done, write what you found and fixed in `docs/morning-run-2026-12-08.md` under a new heading "Fixes (2026-12-10)", and tell the owner in a few lines, including anything not fixed before 05:30.

Status: active
Needs user: is the laptop allowed again for G2G YouTube? (2026-12-02 09:00 the user kept the laptop Short because it gets views; `no_laptop` stays on until the user says so)
Updated: 2026-12-02 09:10
Touches: ClipMaker (../ClipMaker: queue, bridge submits, tools/phone_robot.py, data/phone_robot.json)
Agent: Claude desktop app, Opus 5.5, main session c38e86b8 (handing over; any agent may continue from this file)

Rule (user, 2026-12-02): one session does all the work; no side sessions that message each other. Continue from this file.

## Goal and why
The phone robot (RobotApp; Android spaces 10 = Speed, 12 = Timmy, 11 = vtubers, owner user 0 = G2G only) posts queued clips to IG/TikTok/YouTube between 06:00 and 10:00 WIB; the bridge submits each link to Content Rewards. The user wants the uploader fully reliable first, then up to 4 brands, then the warm-up moved off the laptop.

## Morning 2026-12-02: the 5 rows
1. Timmy IG e91dafa4: pressed 06:01, robot could not read the link, row stayed claimed and blocked the queue (`pp._out`). The parent found reel DgbHREbTw-r (06:02:18) on the public profile and saved it 08:09.
2. Timmy TikTok 28c9fe64: POSTED 06:12 (video 7714477450264136974). Submit failed: Content Rewards "Campaign is not active" (6b6d063d); the IG submit will likely fail the same way.
3. Timmy YouTube 34eb9e40: 06:20 failed before upload on a trim screen ("0 to 15 seconds"; tapping Done would cut it to 15 s). Ran again 08:10: Upload pressed 08:12:32 but not confirmed (no title field found); the 20-min hold ended; not public at 08:33. Set to **failed** with an UNSURE note to free the queue: check the Timmy YouTube app/Studio for a stuck upload before any requeue.
4. G2G TikTok af9cc697 (robot, trill, user 0): 08:41 failed before Post (share sheet ignored the first Video tap; fixed: RobotApp retaps Video). 08:43 retry pressed Post 08:44; link saved 08:49 (video 7714516510034644232); **submitted**.
5. G2G YouTube d293ac53: POSTED by the laptop API 08:13 (youtube.com/shorts/jJvgCVwlx80), submitted; pinned comment not done (pin by hand). The user first ruled **never upload G2G from the laptop** (0 views), then at 09:00 said: keep this Short, it gets views (do NOT delete it). Now G2G has `youtube_by_phone` true and `no_laptop` true; code 0c7f031 keeps no-laptop rows away from the bridge worker.

## Fixed overnight (all pushed)
- Watchdog: Chameleon restart never worked (`cd /d "..."` quoting) -> cwd + `CustomBrowser/chameleon-start.log` (055b74d, proven: up in 50 s). Scheduled runs crashed under pythonw (`sys.stdout` None) and wrote no log after 02:34 -> f074cd7.
- Chameleon goes down because nothing starts it after a laptop restart (12-01: 02:29, 05:00 Windows Update, 14:56); the 05:45 watch now restarts it.
- G2G in user 0: config user 0 + trill + handles (only G2G may use user 0). `check_g2g` reads only user 0's VPN (5cff70f, d196164); trace-page OCR works from any process and maps 1D -> ID (13aa142).
- TikTok: each post carries `account_handle`; a different handle always stops before Post, an unreadable one stops only in user 0 (524d461, 0c2eb8f); OCR fallback and "Continue editing" -> Save draft (92f1851, 4f8b6b1, 2e1d026).
- ClipMaker sends `length_s`: IG/TT/YT pickers tap only a tile of the clip's length (e296bae). YouTube accepts the "Add from Gallery" screen.
- Rehearsal: one brand at a time (2eef686). Timmy CLEAN 03:02 and 03:47; G2G TikTok reached Post 4 times.

## Next steps
1. After 10:00 WIB 2026-12-02: remove `skip_24h_check_until` (and its note) from `data/phone_robot.json`.
2. Timmy YouTube 34eb9e40 (failed, UNSURE): outside 06:00-10:00, check space 12's YouTube app ("Your videos"/uploads) with a Haiku agent. If the Short is there, save its link (`pp.mark_posted`); if not, requeue it for the next morning. Then find why the editor showed a 15 s trim screen and why no title field was found; fix in RobotApp `post/youtube.py`; rehearse outside the window.
3. Content Rewards: submit every posted row whose campaign is active. Timmy (6b6d063d) says "Campaign is not active": check the campaign page; if it is closed, mark it closed in the DB and queue no more Timmy clips. G2G rows are submitted. G2G YouTube: pin the comment by hand.
4. Queue the next morning: pick 1 clip per active robot brand (G2G now; Timmy only if its campaign is open), accept it without taste learning: `ui.update_clip(v, r, '<8-char brand key>', state='accepted', versions=vs)` with `vs[-1]['learned']=True`, then `cp.queue_post(...)` for IG/TT/YT phone rows (`ui.get_clip` takes the short brand key, e.g. 42637bcb).
5. IG link read failed live ("Reel uploading…" still showing): read it again later from the profile, so a claimed row never blocks the queue.
6. A claimed-but-unsure row blocks every brand (`pp._out`): add a timeout (e.g. 20 min) that sets it to unsure-failed and lets the queue move.
7. Later: view reader (24 h); warm-up off the laptop; Chameleon autostart at logon; pause Windows Update on run days (needs the user's yes).

## Open problems
- Timmy YouTube channel name reads "Kai Plays" while the DB handle is TaylorHayes-e7c.
- The phone heats to 42-43 C with runs close together (limit 42 C): cool 8-10 min between runs.
- Pre-existing test failure: `tests/test_phone_posts.py::test_telegram_sends_once_and_replies_mark_the_post_and_its_views`.

## Decisions and lessons (keep)
- One session/agent does all the work; no side sessions messaging each other (user, 2026-12-02). Never ask the user questions while they sleep: pick the safe option and report.
- **Never upload G2G from the laptop** (the user, 2026-12-02 08:14: 0 views); `no_laptop` in phone_robot.json enforces it.
- **No rehearsals inside 06:00-10:00 WIB.** 2026-12-02 08:07: a G2G rehearsal ran in the live window (the clock was not checked after a wait). The phone lock kept it apart and nothing was pressed, but never again: check the WIB time before every rehearsal.
- Dry runs must use the real tick path (`tools/robot_rehearsal.py <brand>`); robot-only dry runs missed a gate bug.
- A rehearsal stops at the Post screen and leaves a draft; the next TikTok open shows "Continue editing this post?".
- Watch every live run for stalls (no new step for 2 min = check at once). Haiku agents make every adb call and screen read.
- Never press Post twice: the robot's journal refuses it; a stuck upload can still go live later.
- A space put in the background pauses its uploads; Android stops background users.
- The user chose Wi-Fi adb (192.168.1.52:5555) for run days; USB 0953925324001286 is the fallback (it was used this morning).
- A Samsung SM_S936B (the user's S25+) shows on adb/mDNS; the robot only accepts its own serial.

## Where to look
- Paths without a repo prefix are in ClipMaker (C:/Users/child/PROJECTS/ClipMaker), except `robotapp/...`, which is here.
- `tools/phone_robot.py`, `tools/robot_watch.py` (log `data/logs/robot_watch.log`), `tools/robot_rehearsal.py` (log `data/logs/robot_rehearsal.log`), `data/phone_robot.json` (not in git).
- RobotApp: `robotapp/sitting.py` (hold), `g2g.py`, `leakcheck.py` (check_g2g, OCR), `post/tiktok.py` (handle), `post/youtube.py`, `data/logs/<date>.log`, `data/shots/`.

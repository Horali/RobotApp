Status: active
Needs user: keep no_laptop=true on G2G YouTube or allow laptop again? Also confirm clipping @TheG2GChannel YouTube / Speed Kyv61l2vF6M for tomorrow's queue.
Updated: 2026-12-02 09:33
Touches: ClipMaker (../ClipMaker: queue, bridge submits, phone_posts.py, tools/phone_robot.py, data/phone_robot.json)
Agent: T3 Code (Antigravity), main chat 81a7b353 (handing over; any agent may continue from this file)

Rule (user, 2026-12-02): one session does all the work; no side sessions that message each other. Continue from this file.

## Goal and why
The phone robot (RobotApp; Android spaces 10 = Speed, 12 = Timmy, 11 = vtubers, owner user 0 = G2G only) posts queued clips to IG/TikTok/YouTube between 06:00 and 10:00 WIB; the bridge submits each link to Content Rewards. Make the uploader fully reliable first, then scale up to 4 brands, then move warm-up off the laptop.

## Morning 2026-12-02: outcome & fixes
- Timmy IG `e91dafa4` (DgbHREbTw-r) and TT `28c9fe64` (7714477450264136974) posted; both submits failed 422 because CR campaign `6b6d063d` hit `$2,500/$2,500` (`paused`, `budget_exhausted`). Marked `paused` in ClipMaker DB.
- Timmy YT `34eb9e40`: 06:20 hit 15 s trim screen; 08:12 logged Upload pressed on a blank spinner (`Add details` only), failed as UNSURE. Do not requeue (campaign paused).
- G2G TT `af9cc697` (user 0, trill) posted & submitted (`7714516510034644232`). G2G YT `d293ac53` (`jJvgCVwlx80`) posted by laptop API & submitted; keep it (`no_laptop` true until user changes it), pin comment by hand.
- Pushed today: RobotApp `017a18b` (YT loaded details, photo-trim reject, pre-claim button check) and `6232be4` (IG share-sheet & post-engage link retry); ClipMaker `306f6ed` (IG public profile link read + 20-min `_out` unsure timeout); `ui_background.py` restarted onto new code; `data/journal.db` removed.

## Next steps
1. After 10:00 WIB 2026-12-02: remove `skip_24h_check_until` and `_skip_24h_check_note` from `ClipMaker/data/phone_robot.json`.
2. After 10:00 WIB: check space 12 YouTube app ("Your videos"/uploads) with a Haiku agent for `34eb9e40` (expect absent; do not requeue), then run `tools/robot_rehearsal.py f3a1aa5ae667442fb1f2b799ccad30c7 --requeue` (cool 8-10 min if >= 40 C before any second brand). Leave phone on User 0, `Asia/Jakarta`, `lock=free`.
3. Queue tomorrow once user replies & 24 h views clear: G2G has 0 unposted clips (`twitch_2939911007` had 0 keeps; `@TheG2GChannel` YouTube has recent streams/videos) and Speed Expedia has 0 unposted valid clips (`Kyv61l2vF6M` only has ~7.7 min after 2:56:29; #300/#301 posted). Accept chosen clips with `vs[-1]['learned']=True`, then `cp.queue_post(...)`.
4. Pin `"Watch Live @TheG2GChannel"` on `https://youtube.com/shorts/jJvgCVwlx80` by hand.
5. Later: 24 h view reader; warm-up off laptop; Chameleon autostart at logon; pause Windows Update on run days (needs user's yes).

## Open problems
- Timmy YouTube channel reads "Kai Plays" while DB handle is `TaylorHayes-e7c`.
- Phone heats to 42-43 C on back-to-back runs (limit 42 C): cool 8-10 min between runs.
- Pre-existing test failures: `tests/test_phone_posts.py::test_telegram_sends_once_and_replies_mark_the_post_and_its_views`, `tests/test_tiktok_profile_link.py::test_sitting_carries_the_space_proxy`.

## Decisions and lessons (keep)
- One chat/agent does all the work; no side sessions messaging each other. Never ask sleeping user; pick safe option.
- Never upload G2G from laptop (`no_laptop` in `phone_robot.json`); never delete `jJvgCVwlx80`; never press Post twice.
- **No phone work or rehearsals inside 06:00-10:00 WIB** except live runs; check WIB time first. Rehearsals use `tools/robot_rehearsal.py <brand>`.
- Rehearsal leaves a TikTok draft -> next open closes "Continue editing this post?" with Save draft. Background Android users pause uploads.
- Wi-Fi adb `192.168.1.52:5555` for run days (USB `0953925324001286` fallback; never Samsung `SM_S936B`). Haiku subagent only when doing adb calls after 10:00 WIB.

## Where to look
- ClipMaker: `tools/phone_robot.py`, `tools/robot_watch.py` (`data/logs/robot_watch.log`), `tools/robot_rehearsal.py` (`data/logs/robot_rehearsal.log`), `phone_posts.py`, `data/phone_robot.json`.
- RobotApp: `robotapp/sitting.py`, `robotapp/ui.py`, `robotapp/post/instagram.py`, `robotapp/post/tiktok.py`, `robotapp/post/youtube.py`, `data/logs/<date>.log`, `data/shots/`.

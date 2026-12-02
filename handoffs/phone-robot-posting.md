Status: active
Needs user: 1) Approve docs/self-healing.md design + confirm whether 3x rehearsals include Timmy (paused) or G2G+Speed only; 2) morning queue/views + no_laptop + pin jJvgCVwlx80.
Updated: 2026-12-02 18:35
Touches: ClipMaker (../ClipMaker: queue, bridge submits, phone_posts.py, tools/phone_robot.py, data/phone_robot.json)
Agent: T3 Code (Antigravity), main chat 81a7b353 (handing over; any agent may continue from this file)

Rule (user, 2026-12-02): one session does all the work; no side sessions that message each other. Continue from this file.

## Goal and why
The phone robot (RobotApp; Android spaces 10 = Speed, 12 = Timmy, 11 = vtubers, owner user 0 = G2G only) posts queued clips to IG/TikTok/YouTube between 06:00 and 10:00 WIB; the bridge submits each link to Content Rewards. Make the uploader self-healing (`docs/self-healing.md`) and pass 3 clean rehearsals per brand, then scale up to 4 brands, then move warm-up off the laptop.

## Current state (2026-12-02 18:35)
- Design ready for review: `docs/self-healing.md` (Step/StepRunner loop, `popups.json`, SAFE/DENY + DENY-context rules, `data/incidents/` bundles, `cli.incidents`, XML replay tests, 7-commit plan).
- Morning 2026-12-02 live outcome: Timmy CR campaign `6b6d063d` paused at `$2,500/$2,500` (IG/TT live; YT `34eb9e40` confirmed not uploaded in Space 12 at `10:08 WIB`, do NOT requeue). G2G TT `af9cc697` & YT `d293ac53` (`jJvgCVwlx80`) live & submitted.
- Previous fixes pushed: RobotApp `017a18b` (YT) & `6232be4` (IG); ClipMaker `306f6ed` (IG profile read + 20-min `_out` timeout); `ui_background.py` restarted; `skip_24h_check_until` removed.
- Post-10:00 rehearsals: G2G `f3a1aa5a` (`10:18 WIB`) `CLEAN` (`2/2`, 1.9 min); Speed `a271b3cb` (`10:24 WIB`) `CLEAN` (`3/3`, 5.3 min).

## Next steps
1. Wait for user review of `docs/self-healing.md`, then implement Commit 1 (`popups.json` + `popups.py`) -> Commit 7 (migrate YT, IG, TT onto `StepRunner` + ClipMaker Rule 6 handling) with `pytest` after every commit.
2. Outside `06:00-10:00 WIB` (cool 8-10 min between runs): pass 3 clean rehearsals in a row per brand (`robot_rehearsal.py <brand> --requeue`) and convert every incident bundle (`cli.incidents`) into an XML replay test.
3. Wait for user answers on morning items: Speed 24 h views (`DgYlG3ixnmP`, `7713803540904381709`, `hYHswCXlXBk`), G2G `@TheG2GChannel` YT / Speed `Kyv61l2vF6M` clips to queue, `no_laptop: true`, hand-pin `jJvgCVwlx80`.
4. Later: 24 h view reader; warm-up off laptop; Chameleon autostart at logon; pause Windows Update on run days (needs user's yes).

## Open problems
- Phone reaches `42-43 C` after heavy runs (limit `42 C`): cool 8-10 min before starting any new run (sandbox note: run base Python 3.12 + `PYTHONPATH`, never `.venv\Scripts\python.exe` directly).
- Pre-existing ClipMaker test failures: `tests/test_phone_posts.py::test_telegram_sends_once_and_replies_mark_the_post_and_its_views`, `tests/test_tiktok_profile_link.py::test_sitting_carries_the_space_proxy`.

## Decisions and lessons (keep)
- One chat/agent does all work; no side sessions messaging each other. Never ask sleeping user; pick safe option.
- Never upload G2G from laptop (`no_laptop: true` in `phone_robot.json`); never delete `jJvgCVwlx80`; never press Post twice.
- **No phone work or rehearsals inside 06:00-10:00 WIB** except live runs; check WIB time first. Rehearsals use `tools/robot_rehearsal.py <brand>`.
- Rehearsal leaves a TikTok draft -> next open closes "Continue editing this post?" with Save draft. Background Android users pause uploads.
- Wi-Fi adb `192.168.1.52:5555` for run days (USB `0953925324001286` fallback; never Samsung `SM_S936B`).

## Where to look
- Self-healing design: `docs/self-healing.md`, `docs/popups.md`.
- ClipMaker: `tools/phone_robot.py`, `tools/robot_watch.py` (`data/logs/robot_watch.log`), `tools/robot_rehearsal.py` (`data/logs/robot_rehearsal.log`), `phone_posts.py`, `data/phone_robot.json`.
- RobotApp: `robotapp/sitting.py`, `robotapp/ui.py`, `robotapp/post/instagram.py`, `robotapp/post/tiktok.py`, `robotapp/post/youtube.py`, `data/logs/<date>.log`, `data/shots/`.

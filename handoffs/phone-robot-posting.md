Status: active
Needs user: yes, two small ones: (1) approve saving G2G YT `0895eb2a` 24 h views = 106; (2) approve re-queuing Speed `#302`
Updated: 2026-12-04 12:15
Agent: T3 Code (Antigravity, Orchestrator Neon)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Finish `docs/self-healing.md` Commits 6-7, then run 3 clean rehearsals per active brand outside
06:00-10:00 WIB so morning uploads recover cleanly without duplicate posts.

## Current state
- Step 1 DONE: ClipMaker `tools/phone_robot.py` stdout `[Errno 22]` fixed (`2fa5447`, 19 tests),
  `ui_background.py` restarted via Task Scheduler `ClipMaker app` (HTTP 200).
- Step 2 DONE (read-only):
  - Space 10 VPN stayed up through the Speed sitting; Android SIGKILLed `io.nekohasekai.sfa`
    at 06:43:47 under low memory after switching to User 0. App is not in `deviceidle whitelist`.
  - Space 10 US proxy (`dbe4201d`, NY Verizon): 399-411 KB/s (vs 1.14-1.58 MB/s direct); 5 MB
    upload returned HTTP 502 after 36 s.
  - Speed `#302` (40.86 MiB, 41.65 s, 8.02 Mbps) vs G2G `#203` (16.05 MiB, 30.40 s, 4.22 Mbps):
    same 1080x1920@60 Remotion `--x264-preset=veryfast` (no `--crf`); gap is length + motion.
- `docs/self-healing.md` Commits 1-5 pushed on `Horali`:
  - Commit 1 `e6ac3b0`: `popups.json`, `popups.py`, `ui.clear_blockers`.
  - Commit 2 `a04a171`: `incidents.py`, `ui.load_xml_fixture`, `cli incidents`.
  - Commit 3 `c6a5604`: `recovery.py` (`StepRunner`, `RecoveryEngine`, Guard 0/0.5/2a-2d).
  - Commit 4 `3fc329e` (RobotApp) + `a68c296` (ClipMaker): sitting + Rule 6 pauses/reconcile.
  - Commit 5 `86692f5`: `youtube.py` on `StepRunner` + XML replay tests (`test_youtube_recovery.py`).
- Waiting on user: G2G YT `0895eb2a` (`jgIehoHL4Cc`) 24 h views = 106 (NULL); Speed `#302` re-queue.

## Next steps
1. Commit 6: migrate `robotapp/post/instagram.py` onto `StepRunner` (pre-claim enabled `Share` check,
   `claim_press` inside `press share`, `AbortPost`, XML replay tests), run IG + post_once tests, push.
2. Commit 7: migrate `robotapp/post/tiktok.py` onto `StepRunner` (pre-claim enabled `Post` check,
   keep `StubPoster._tap_exact("Post")`, `leave_play`, `NotPublished`, XML replay tests), push.
3. Outside 06:00-10:00 WIB: run 3 clean rehearsals per active brand (G2G, Speed; never GTA 6 Clips).
4. Optional after approval: add `io.nekohasekai.sfa` to `deviceidle whitelist` and test a `--crf` cap.

## Open problems
- Space 10 US proxy returned HTTP 502 on a 5 MB upload; large Speed clips risk mid-upload drops.
- Phone heat while plugged in reached 42.0-44.5 C during 2026-12-04 morning; Guard 0 stops at >= 42.0 C.

## Decisions and lessons (keep)
- Put `journal.claim_press(...)` INSIDE the `press_post` step action, never before `StepRunner.run()`.
- Keep `ROBOT_ORDER` YouTube -> TikTok -> Instagram. Use Android SDK `adb.exe` and base Python 3.12.
- Start `ui_background.py` via `schtasks /run /tn "ClipMaker app"`, not `Start-Process`.
- Never bypass 24 h checks, never edit/rehearse in 06:00-10:00 WIB, never touch User 0 except G2G.

## Where to look
- Spec `docs/self-healing.md` | Popups `docs/popups.md` | Robot log `data/logs/2026-12-04.log`
- Step 2 evidence: conversation scratch `step2-diagnostics.md` (this session's brain folder)

Status: active
Needs user: yes, two small ones: (1) approve saving G2G YT `0895eb2a` 24 h views = 106; (2) approve re-queuing Speed `#302`
Updated: 2026-12-04 15:40
Agent: T3 Code (Antigravity, Orchestrator Neon)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Finish 3 clean rehearsals per active brand outside 06:00-10:00 WIB so morning uploads recover cleanly without duplicate posts.

## Current state
- Step 1 & Step 2 DONE (previous checkpoint; see git `b2d31f9` and scratch `step2-diagnostics.md`).
- `docs/self-healing.md` Commits 1-7 all pushed on `Horali`:
  - `e6ac3b0` (popups), `a04a171` (incidents + CLI), `c6a5604` (recovery engine), `3fc329e`/`a68c296` (sitting + Rule 6).
  - Commit 5 `86692f5`: `youtube.py` on `StepRunner` + XML replay tests (`test_youtube_recovery.py`).
  - Commit 6 `9ce9ba2`: `instagram.py` on `StepRunner` + 4 XML fixtures (`test_instagram_recovery.py`).
  - Commit 7 `116ea58`: `tiktok.py` on `StepRunner` + 4 XML fixtures (`test_tiktok_recovery.py`).
  - ClipMaker `45cadef`: `ROBOT_PY` env override in `tools/phone_robot.py` (15 tests pass).
- Rehearsals outside 06:00-10:00 WIB:
  - G2G (`f3a1aa5a`): 1/3 CLEAN at 15:39 WIB (2/2 reached Post, 0 incidents, 2.3 min).
  - Speed (`a271b3cb`): 0/3; paused before Speed #1 because phone reached 41.0 C (>= 40.0 C gate; battery 82%, User 0, `Asia/Jakarta`).
- Waiting on user: G2G YT `0895eb2a` (`jgIehoHL4Cc`) 24 h views = 106 (NULL); Speed `#302` re-queue.

## Next steps
1. Let phone cool below 40.0 C, then run remaining clean rehearsals outside 06:00-10:00 WIB:
   G2G 2 more in a row (`f3a1aa5a`), Speed 3 in a row (`a271b3cb`). Never touch GTA 6 Clips.
2. Check `python -m robotapp.cli incidents` after each rehearsal; turn any new real popup/failure into an XML fixture + rule.
3. Optional after approval: add `io.nekohasekai.sfa` to `deviceidle whitelist` and test a `--crf` cap.

## Open problems
- Phone heat while plugged in reached 41.0 C after 1 rehearsal (42.0-44.5 C in morning); Guard 0 stops at >= 42.0 C.
- Space 10 US proxy returned HTTP 502 on a 5 MB upload; large Speed clips risk mid-upload drops.

## Decisions and lessons (keep)
- Put `journal.claim_press(...)` INSIDE the `press_post` step action, never before `StepRunner.run()`.
- Keep `ROBOT_ORDER` YouTube -> TikTok -> Instagram. Use Android SDK `adb.exe` and base Python 3.12 (`ROBOT_PY` override in sandbox).
- Start `ui_background.py` via `schtasks /run /tn "ClipMaker app"`, not `Start-Process`.
- Never bypass 24 h checks, never edit/rehearse in 06:00-10:00 WIB, never touch User 0 except G2G.

## Where to look
- Spec `docs/self-healing.md` | Popups `docs/popups.md` | Rehearsal log `../ClipMaker/data/logs/robot_rehearsal.log`
- Step 2 evidence: conversation scratch `step2-diagnostics.md` (previous turn's brain folder)

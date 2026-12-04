Status: waiting
Needs user: (1) say "continue" when done using the phone so Speed 3/3 rehearsals can run; (2) approve saving G2G YT 0895eb2a 24 h views = 106; (3) approve re-queuing Speed #302
Updated: 2026-12-04 19:35
Agent: T3 Code (Antigravity, Orchestrator Carbon)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Finish 3 clean rehearsals per active brand outside 06:00-10:00 WIB so morning uploads recover cleanly without duplicate posts.

## Current state
- `docs/self-healing.md` Commits 1-7 all pushed on `Horali` (`e6ac3b0`, `a04a171`, `c6a5604`, `3fc329e`, `86692f5`, `9ce9ba2`, `116ea58`), plus ClipMaker `45cadef`.
- Pushed 4 self-healing / reliability fixes from real-phone rehearsal runs on `main`:
  - `247e127`: wake screen before `leakcheck` and bound `read_trace` by wall-clock deadline.
  - `63c8383`: stop background secondary users in `leave_space` and start them in `enter_space`.
  - `ceae942`: prune stale `robot-*.mp4` clips + per-tile duration matching in `tiktok.py` & `instagram.py` (`2026-12-04-tiktok-gallery-multi-video.xml`).
  - `bfd1afb`: drop mid-sitting `KEYCODE_SLEEP` wait (which triggered `ACTION_SCREEN_OFF` heat) + disable/stop OEM bloatware in `user != 0` + force-stop G2G apps before US sittings.
- Rehearsals outside 06:00-10:00 WIB:
  - G2G (`f3a1aa5a`): **3/3 CLEAN in a row** (`17:29`, `17:36`, `17:44 WIB`; 2/2 reached Post each run, 0 incidents).
  - Speed (`a271b3cb`): **0/3** on `bfd1afb` — paused at 19:35 WIB at Queen Hora's request (`48%` battery, User 0, `Asia/Jakarta`, `lock=free`) before Speed #1 on `bfd1afb` started.
- Waiting on user: phone free signal; G2G YT `0895eb2a` (`jgIehoHL4Cc`) 24 h views = 106; Speed `#302` re-queue.

## Next steps
1. When Queen Hora finishes on the phone (and preferably plugs in / cools `< 39.5 C`, battery `>= 35%`), run 3 clean Speed rehearsals in a row (`python tools/robot_rehearsal.py a271b3cbb90546c8af2c937323f58977 --requeue`) outside `06:00-10:00 WIB` and inspect `robotapp.cli incidents` after each.
2. Turn any new real popup/failure into an XML fixture in `tests/fixtures/incidents/` + regression test + rule/fix before re-running.
3. Optional after approval: add `io.nekohasekai.sfa` to `deviceidle whitelist` and test a `--crf` cap.

## Open problems
- Unplugged phone runs warm (`38.5 C` room idle floor; hits `>= 42.0 C` Guard 0 under sustained load if background apps/users stay active).
- Space 10 US proxy returned HTTP 502 on a 5 MB upload; large Speed clips risk mid-upload drops.

## Decisions and lessons (keep)
- Put `journal.claim_press(...)` INSIDE the `press_post` step action, never before `StepRunner.run()`.
- Keep `ROBOT_ORDER` YouTube -> TikTok -> Instagram. Use Android SDK `adb.exe` and base Python 3.12 (`ROBOT_PY` override in sandbox).
- Never bypass 24 h checks, never edit/rehearse in 06:00-10:00 WIB, never touch User 0 except G2G, and stop secondary users in `leave_space`.
- Never sleep with `KEYCODE_SLEEP` mid-sitting while a secondary space is running (it spikes heat via OEM idle maintenance).

## Where to look
- Spec `docs/self-healing.md` | Popups `docs/popups.md` | Rehearsal log `../ClipMaker/data/logs/robot_rehearsal.log`

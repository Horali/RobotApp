Status: waiting
Needs user: approve saving G2G YT 0895eb2a 24 h views = 106, re-queuing Speed #302, and optional io.nekohasekai.sfa whitelist or --crf cap
Updated: 2026-12-04 22:12
Agent: T3 Code (Antigravity)
Touches: ClipMaker (../ClipMaker)

## Goal and why
Finish 3 clean rehearsals per active brand outside 06:00-10:00 WIB so morning uploads recover cleanly without duplicate posts.

## Current state
- `docs/self-healing.md` Commits 1-7 pushed on `Horali` (`e6ac3b0`..`116ea58`), plus ClipMaker `45cadef`.
- Pushed 6 real-phone fixes on `main`:
  - `247e127`: wake screen before `leakcheck` and bound `read_trace` wall-clock timeout.
  - `63c8383`: stop background secondary users in `leave_space` and start in `enter_space`.
  - `ceae942`: prune stale `robot-*.mp4` clips + per-tile duration matching (`2026-12-04-tiktok-gallery-multi-video.xml`).
  - `bfd1afb`: drop screen-off wait with space active + silence OEM/Meta bloatware in `user != 0` + stop G2G apps before US sittings.
  - `d7443f7`: stage secondary-space clips via MediaStore `content write` before Chrome fallback.
  - `a11d45e`: dim secondary-space backlight (`screen_brightness = 1`) + park on User 0 with spaces stopped (`_cool_secondary_space`) between warm dry-run posts.
- Real-phone rehearsals outside 06:00-10:00 WIB complete:
  - G2G (`f3a1aa5a`): **3/3 CLEAN in a row** (`17:29`, `17:36`, `17:44 WIB`; 2/2 Post each, 0 incidents).
  - Speed (`a271b3cb`): **3/3 CLEAN in a row** (`21:40`, `21:59`, `22:09 WIB`; 3/3 Post each, 0 incidents).
- Phone left on User 0, `Asia/Jakarta`, `90%` battery (`39.4 C`), `lock=free`, secondary spaces stopped, `robot_pause.json` absent.
- Waiting on user: G2G YT `0895eb2a` (`jgIehoHL4Cc`) 24 h views = 106; Speed `#302` re-queue; optional `sfa` whitelist / `--crf`.

## Next steps
1. Apply user decisions once Queen Hora replies (0895eb2a views, Speed #302 re-queue, optional `sfa` whitelist / `--crf` cap).
2. Remove this task file once those live follow-ups close.

## Open problems
- Space 10 US proxy returned HTTP 502 on a 5 MB upload; large Speed clips risk mid-upload drops.

## Decisions and lessons (keep)
- Put `journal.claim_press(...)` INSIDE `press_post`, keep `ROBOT_ORDER` YouTube -> TikTok -> Instagram, use `ROBOT_PY` base Python 3.12.
- Never sleep with `KEYCODE_SLEEP` mid-sitting while a secondary space is running (OEM idle scans spike heat); always `leave_space` before sleeping to cool.
- Use MediaStore `content write` instead of Chrome in secondary spaces to cut staging CPU/heat.

## Where to look
- Spec `docs/self-healing.md` | Popups `docs/popups.md` | Rehearsal log `../ClipMaker/data/logs/robot_rehearsal.log`

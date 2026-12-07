Status: done
Needs user: no
Updated: 2026-12-07 17:10
Agent: T3 Code, gemini-4-neon, 2ec18bd0-e6c0-4717-a79d-5e962524ba6e
Touches: ClipMaker

## Goal and why
Finish Round 2 of the research debate (`docs/debate/05-opus-reply.md`): implement Opus Section 4 (balanced posting routine + 4 morning scheduler rules), change `ACCOUNT_GAP` to owner-decided random `12–20` min, restore `tiktok_phone_only=False` default per D3/W1 middle path, and record round-2 sign-off in `docs/debate/06-neon-reply.md`.

## Current state
- **RobotApp:** Implemented skewed log-normal durations (`robotapp/human.py`), balanced pre-browse `3–5m` first / `2–4m` later with `0–2` safe mid-screen double-tap likes and post-stay `3–5m` upload-wait extension (`robotapp/engage.py`, `robotapp/sitting.py`), added `tests/test_balanced_routine.py`, and wrote `docs/debate/06-neon-reply.md`.
- **ClipMaker:** Restored `tiktok_phone_only=False` default in `scheduler.py` (`82aeb35`, keeping flag for T3); implemented random skewed `12–20` min `ACCOUNT_GAP`, morning window fit/trimming + `06:01–06:05 WIB` jitter, `(a) funded+reachable > (b) best views > (c) rest` priority, `1/day` default + spare-capacity 2nd-post gating, YouTube Month-1 `1 Short/day` lock (`phone_posts.py`, `tools/phone_robot.py`), and `tests/test_balanced_scheduler.py`.

## Next steps
1. Run Test T2 (`deviceUniqueId` User 0 vs User 10), then T1 and T3 in the next batch's first week (`docs/debate/05-opus-reply.md` §5).

## Open problems
- None for this task.

## Decisions and lessons (keep)
- Balanced routine (`~11` min/post) + random `12–20` min brand gap fits `4–5` brands inside `06:00–10:00 WIB` with `20` min reserve.
- Post-stay extends calmly (`14–28s` dwell) when an upload notification is still active so feed pre-fetching does not starve slow VPN uploads.
- Spare-capacity 2nd posts inside the `4h` morning window use a `2h` minimum gap (TT/IG) while YouTube stays locked at `1/day` in Month 1 (`days 0–29`) and `>=8h` in Month 2+.

## Where to look
- `docs/debate/05-opus-reply.md`, `docs/debate/06-neon-reply.md`
- `robotapp/human.py`, `robotapp/engage.py`, `robotapp/sitting.py`, `tests/test_balanced_routine.py`
- `../ClipMaker/phone_posts.py`, `../ClipMaker/tools/phone_robot.py`, `../ClipMaker/scheduler.py`, `../ClipMaker/tests/test_balanced_scheduler.py`

# Warmup fix S3b
Status: active
Needs user: no
Updated: 2026-12-14 00:35 WIB
Agent: T3 Code, Codex
Touches: ClipMaker

## Goal and why
Land creator search in nightly phone warmup for stamped plans.

## Current state
The three runners now select verified creators with the shared search budget.
ClipMaker passes the plan stamp and the optional brand switch.
The first targeted RobotApp run passed 121 tests. ClipMaker passed 104, with 1 skip.

## Next steps
1. Check the scheduler evidence replay and the full per-file pytest run.
2. Commit and push both repos outside 05:30-10:00 WIB.
3. Close PR #12 with the commit list. Record the restart and remove this file.

## Decisions and lessons
Use the normal scheduler for live proof. Keep seedbench for offline and saved live evidence.
Keep the replay feed fixed. Treat short watch time as an estimate if the app gives no length.
Use the exact configured verified YouTube title if the channel header hides the handle.
Keep the warmup window and stop checks in the current runners.

## Where to look
See docs/briefs/warmup-fix-s3b-land.md.

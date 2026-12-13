# Warmup fix S1: plan foundation
Status: active
Needs user: no
Updated: 2026-12-13 18:10
Agent: T3 Code, Claude Opus 5.5 (S1 child of the warmup-research-gaps parent)
Touches: ClipMaker

## Goal and why
New enrollments get the current research plans, and the plan facts reach the phone. Old accounts keep their rows.
Brief: `docs/briefs/warmup-fix-s1-plan.md`. Gap ids: ALL-DB, IG/TT/YT-PLAN, IG/TT-PROFILE, YT-SETUP, YT-GOOGLE,
ALL-TIME, IG-SESSION, TT-TIME.

## Current state
- Step 0 (read) done. Steps 1-8 pending.

## Next steps
1. Enrollment: plan names = preset ids, `plan_version` on profiles, bridge reloads presets before enroll.
2. First post on the first `post: true` day (versioned plans only).
3. One counted session per profile per WIB day + 40 min cap (versioned plans).
4. Drop YT Google steps and IG Story/Highlights/grid photo from presets.
5. IG post-login settle 12-24 h.
6. One profile field per day (presets + phone spec + `profile_setup.py`).
7. Re-enroll vtubers (or script + command if it would block NFP posts).
8. Tests.

## Decisions and lessons (keep)
- New rules apply only to profiles with a `plan_version` (enrolled after S1). Old rows keep old behavior
  (owner: old accounts keep their rows; GTA 6 is off-limits, so its warming rows must not change behavior).

## Where to look
- ClipMaker `warmup_db.py`, `presets/warmup/*.json`, `bridge/brands.py`, `tools/phone_warmup.py`.
- RobotApp `robotapp/warmup/profile_setup.py`.

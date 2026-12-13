# Warmup fix S1: plan foundation
Status: active
Needs user: no
Updated: 2026-12-13 18:35
Agent: T3 Code, Claude Opus 5.5 (S1 child of the warmup-research-gaps parent)
Touches: ClipMaker

## Goal and why
New enrollments get the current research plans, and the plan facts reach the phone. Old accounts keep their rows.
Brief: `docs/briefs/warmup-fix-s1-plan.md`. Gap ids: ALL-DB, IG/TT/YT-PLAN, IG/TT-PROFILE, YT-SETUP, YT-GOOGLE,
ALL-TIME, IG-SESSION, TT-TIME.

## Current state
- Code for steps 1-6 written (ClipMaker `warmup_db.py`, presets, `bridge/brands.py`, `tools/phone_warmup.py`,
  `tools/reenroll_warmup.py`; RobotApp `profile_setup.py` pushed `b49f905`). New tests: ClipMaker
  `tests/test_s1_plan_foundation.py` (13 pass), RobotApp `tests/test_profile_setup_one_field.py` (pass).
- Live DB backup: `ClipMaker/data/warmup.db.bak-s1-2026-12-13` (integrity ok). No live write yet.
- Full ClipMaker suite: running per file (a single full run hangs). Pre-existing fails: `test_upload.py` collection,
  `test_balanced_scheduler.py::test_rule1_window_fit...` (fails on base commit too).

## Next steps
1. Finish the suite, compare failures with base (`git worktree` at `$TMP/cm-base`), commit + push ClipMaker.
2. Step 7: `.venv/Scripts/python tools/reenroll_warmup.py --brand a3fbbea9b9fb493bb1473577aa94ad95 --apply`
   (outside 00:00-04:45 and 06:00-10:00 WIB). NFP posts go direct (no ClipMaker gate), so it does not block them.
3. Close: lessons to `ClipMaker/docs/decisions.md`, S1 done note in `warmup-research-gaps.md`, delete this file.

## Decisions and lessons (keep)
- Plan name = preset `preset_id` (`tiktok_lean_5day` ...); `plan_version` = preset `version` (IG/TT 3.1.0, YT 4.1.0).
  The duplicate `baseline_*.json` files are gone; `load_presets` reads every plan JSON. Old names stay on old rows;
  `wdb.plan_label()` reads them.
- First post: on stamped plans the days after the first `post: true` day become `skipped` when it is done, so the
  account graduates then (TT Lean day 4, TT Safe day 6).
- One session a day: `wdb.stamped_plan_wait` in `due_profiles` (a session with >= 60 s watched counts, except an
  early error). `should_close_day` closes a stamped day after one session with >= 80% of its planned watch.
  Phone cap 40 min for all phone sessions (`_fit_watch_budget`). Browser worker cap left for S8.
- One field a day: preset `profile_setup_fields` (one robot field a day; `channel_create`/`country_us` are by hand).
  `phone_warmup.plan_setup_field` carries a failed field to the next night; robot `max_fields: 1` guard.
  No profile edit in the checkpoint calm (all plans). Creator switch: by hand only, never on an edit day.
- IG settle: 12-24 h (per-profile seed) after `first_login_at` (set by `login-start`), else after activation.
- Touched `tools/phone_warmup.py` beyond the session cap (setup field choice + first-login record): step 6/5
  could not be done elsewhere. No S2 file touched.
- New rules apply only to profiles with a `plan_version` (enrolled after S1). Old rows keep old behavior
  (owner: old accounts keep their rows; GTA 6 is off-limits, so its warming rows must not change behavior).

## Where to look
- ClipMaker `warmup_db.py`, `presets/warmup/*.json`, `bridge/brands.py`, `tools/phone_warmup.py`.
- RobotApp `robotapp/warmup/profile_setup.py`.

# Warmup fix S10: fixes from the re-audit (brief)

You are a fresh session. Read `docs/research/gap-map/reaudit-2026-12-14.md` (the 180-id re-audit, top 10 list),
`handoffs/warmup-research-gaps.md` and `docs/research/gap-map/fix-sessions.md` first. Code only: no phone, no adb.

## Fix (each: code + tests, own commit)
1. YT-WATCH-1: the default YouTube warmup path watches long-form for only 25-40 s. Stamped plans must watch long-form
   3-5.5 min per video (S2 numbers in `robotapp/warmup/rules.py`). Find why the default path does not use them.
2. Preset numbers lost: `off_niche_videos` and `niche_searches` from the day plan must reach the phone runners
   (ClipMaker `tools/phone_warmup.py` -> RobotApp CLI args -> runners). A stamped TikTok light night must not search
   when the plan says 0 searches.
3. Correct stale notes in `docs/research/gap-map/fix-sessions.md` (append a "S10 corrections" line; do not rewrite
   other sessions' notes): TT-ENV-4 and TT-ENV-3 are partial; the 14-day edit freeze exists (`514694b`);
   vtubers IG checkpoint #11 was resolved 2026-12-14 01:10.
Skip anything that needs new phone screens.

## Hard rules
- `main` runs live; the morning posts run at 06:00 WIB. HARD DEADLINE: push only before 05:30 WIB and only with the
  touched tests passing. If not done safely by 05:15, push nothing, save your diff as a patch in
  `ClipMaker/data/` or `RobotApp/data/`, and restore the files (`git checkout --`). Never leave a half edit in the tree.
- Old accounts (no `plan_version`) keep their behavior. Time limit on every test. Never restart the bridge.
- Stage by name, `git commit -- <paths>`, Conventional Commits, no AI attribution. No secrets.
- Plain short sentences to the owner; address the owner as "Queen Hora".
Done: add an "S10 done" line to `docs/research/gap-map/fix-sessions.md` (commits, tests, restart needed yes/no).

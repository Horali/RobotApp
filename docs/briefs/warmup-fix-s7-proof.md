# Warmup fix S7: final proof (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
Last session of the warmup fix plan. S1, S2, S3 (+S3b landed on main), S4, S5, S6 and S8 are done. The bridge runs all
of it (restarted 2026-12-14 00:45 WIB). Your job: prove it works for real, fix small breaks, and report honestly.

## Read first
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`), `HANDOFF.md`; ClipMaker `AGENTS.md`, `docs/handoff.md`.
2. `RobotApp/handoffs/warmup-research-gaps.md` and `RobotApp/docs/research/gap-map/fix-sessions.md` (every done note,
   the commands each session left for you).
3. `RobotApp/docs/research/gap-map/README.md` (the 180 gap ids).

## Facts
- Test brand vtubers (ClipMaker brand a3fbbea9...), Android user 11, Infinix at 192.168.1.8 (adb port changes; was 36377;
  adb at %LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe). Never the Samsung (192.168.1.67 / SM_*).
- vtubers plans (stamped): IG mvp 6-day (checkpoint #11 resolved 2026-12-14 01:10, profile resumed), TT lean 5-day,
  YT aged 5-day. YouTube re-signed in 2026-12-13 22:30. IG handle on the phone is `horalixscripts8`.
- Night 1 (2026-12-13, S3 seedbench, 0 writes): TT search OK, 3 seeds; YT search backed out (fix `f9db24d` not proven live);
  feed niche 0/20 on both (day 1, expected). `data/robot_pause.json` paused vtubers phone warmup until 2026-12-14 05:00.
- The first scheduled night with all new code: 2026-12-15 00:00-04:55 WIB.

## Part A (now, until 05:30 WIB 2026-12-14)
1. Full fake run (`--fake`) of a stamped warmup night on all 3 apps and a fake posting sitting. Fix small breaks.
2. Posting browse proof (S5): `python tools/browse_proof.py --platform instagram tiktok youtube --minutes 0.8`
   (RobotApp folder, PYTHONPATH recipe in HANDOFF; user 11 only, no writes, no post). If all 3 pass (`proof=selected` or
   `label`, `fallback=False`, quick skips shown), set `DEFAULT_SURFACES = NEW_SURFACE` and `DEFAULT_NICHE_SKIP = True` in
   `robotapp/browse_surface.py`, test, push before 05:30.
3. Gates (S4): run each phone gate read-only on vtubers once; check rows land in `warmup_first_post_gates`;
   unreadable must queue NeedsHuman, never pass.
4. Laptop (S8): one short passive dry run of each laptop worker on a vtubers laptop profile ONLY if that account had no
   warmup session tonight; else a fake-page run. Check watch % from real playback, caps and the flag file read.
Write Part A results in your task file. Then STOP the turn and report (the parent resumes you for Part B).

## Part B (after the 2026-12-15 night run; the parent resumes you)
5. Read the night's logs and `warmup_sessions`: one session per account, 40 min cap, seed-and-steer ran (searches, exact
   handle, seed watches), skip rate 30-40% off-niche, writes after 70-80% watched, caps held, one profile field.
6. Measure the feed niche % (next 20) per app and compare with night 1. Report the trend honestly; do not call 70% met
   unless the live number says so.
7. Update `RobotApp/docs/research/gap-map/README.md` with a status column per theme. A separate Sol re-audit of all 180 ids
   runs after you; leave it a list of commits and evidence paths.

## Hard rules
- Phone: vtubers user 11 only; never User 0 (except G2G), never other brands; GTA 6 Clips (`a71775cd...`) off-limits.
  Phone lock (`robotapp lock`): wait if held, never break it. Never type passwords or codes, never solve a CAPTCHA
  (NeedsHuman). Heat: start below 42 C, stop at 45 C. No phone use 05:30-10:00 WIB. Never press Post/Share/Upload.
- One full warmup session per account per night: tonight vtubers TT and YT already had theirs (S3). No extra warmup
  runs on them; inspection and the browse proof are fine.
- `main` runs live: tests before every push; push nothing 05:30-10:00 WIB. Never restart Chameleon or the bridge;
  write "restart needed" in the report.
- Never read or print secrets. Stage by name, `git commit -- <paths>`, Conventional Commits, no AI attribution.
- ASD-STE100 style to the owner; address the owner as "Queen Hora".

## Handoff
Task file `RobotApp/handoffs/warmup-fix-s7-proof.md` (<= 60 lines) + one line in `HANDOFF.md` Active tasks. When done,
add an "S7 done" note to `docs/research/gap-map/fix-sessions.md`, delete the task file and its line.

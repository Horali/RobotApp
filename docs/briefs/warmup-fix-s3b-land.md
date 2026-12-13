# Warmup fix S3b: land seed-and-steer on main (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
S3 (Neon) built seed-and-steer on branch `explore/warmup-seed-steer` (draft PR #12, worktree
`C:\Users\child\PROJECTS\RobotApp-sst`). It is an exploration PR: it is proof, not for merge. Your job is phase 2:
move the good parts to `main` in small, tested steps, so the scheduled nightly warmup uses them from 2026-12-15 00:00 WIB.

## Read first
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`), `HANDOFF.md`, `handoffs/warmup-research-gaps.md`,
   `docs/research/gap-map/fix-sessions.md` (all done notes), `handoffs/warmup-seed-steer.md` (S3).
2. In the worktree: `docs/warmup-seed-steer-report.md`, `docs/warmup-seed-steer-baseline.md`, and `git log main..explore/warmup-seed-steer`.

## Live facts (night 1, 2026-12-13, vtubers user 11, 0 writes)
- TikTok: search opened the right profile (`@suisei_hosimati_hololive`), 0 wrong, 3 full seed watches in 2.47 min,
  next-20 feed niche 0/20 (day 1; a feed shift needs days).
- YouTube: sign-in OK; search found the right channel but backed out (the header has no @handle); fixed offline in
  `f9db24d`, not yet proven live. Feed niche 0/20. Instagram off (checkpoint #11).
- Offline numbers are "offline only". Live targets 1-2 are NOT met yet.

## Work
1. Review the branch diff. Keep: creator-name search with exact handle check (IG Accounts -> Reels, TikTok Users tab
   with `:id/kfv` etc., YouTube Channels chip + hidden-handle match), the search budget ledger (6/app/day, 20 min gap),
   the YouTube sign-in guard, the TikTok live-overlay fix, OCR fallback, the replay fixtures and tests, `seedbench`.
   Drop or keep OFF: profile deep links (keep off), anything that only games the offline bench.
2. Land it on `main` as small commits/PRs (about 300 lines each), each with its tests passing. Wire seed-and-steer into
   the normal nightly warmup runners (it must run from the scheduler, not only from `seedbench`), behind a switch that
   defaults ON for stamped plans (`plan_version` set) and OFF for old accounts.
3. Keep S2 rules (`rules.py`, `creators.py`, `can_write`) and S4 gates working: run the warmup, gate and replay tests.
4. Full RobotApp pytest with a time limit per file (one replay file hung once: use `timeout`). Known old failure:
   `test_keyboard` (phone lock held).
5. Close draft PR #12 with a comment that lists the landed commits. Do not delete the branch.

## Hard rules
- No phone use, no adb (code and tests only). S7 proves it live.
- `main` runs live: tests before every push; push nothing 05:30-10:00 WIB.
- Never read or print secrets. GTA 6 Clips (`a71775cd...`) is off-limits. Stage by name, `git commit -- <paths>`,
  Conventional Commits, no AI attribution.
- ASD-STE100 style to the owner; address the owner as "Queen Hora".

## Done
Seed-and-steer is on `main`, wired into the nightly runners for stamped plans, tests pass, PR #12 closed with the list.
Add an "S3b done" note to `docs/research/gap-map/fix-sessions.md` (commits, switch name, restart needed yes/no).

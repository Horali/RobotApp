# NSF2 integration and review

Status: active
Needs user: no
Updated: 2026-12-16 02:15
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Three threads change the warmup robot at the same time on 3 branches: `explore/niche-seed-feed-2` (niche detection, worktree `RobotApp-nsf2`), `explore/nsf2-fixes` (`RobotApp-nsf2-fix`), `explore/nsf2-youtube` (`RobotApp-nsf2-yt`). Two more start now: `explore/nsf2-robustness` and `explore/niche-image-check`. Keep one integration branch that always merges all of them cleanly and passes the tests, and review the code deeply, so the final landing on `main` is fast and safe.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-integ`, branch `explore/nsf2-integration`. Never push to the other branches; never edit the other worktrees. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`.

## Next steps (repeat about every 60 minutes until told to stop)
1. `git fetch`, merge every branch above into `explore/nsf2-integration`. Resolve conflicts here only. Write each conflict and how you solved it in `docs/nsf2-integration-log.md`.
2. Run the full test suite with base Python 3.12 (`PYTHONPATH=<worktree>;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`). Record pass/fail counts.
3. Review the new diff vs `main` deeply: bugs, guard or safety holes (posting, User 0, Samsung, write caps for non-vtubers brands, loosened gates or is_niche), dead code, test gaps. Write findings, ranked, in `docs/nsf2-review.md` with file:line. Do not fix other threads' code yourself; the PM forwards findings.
4. Push. Update this file.
No phone use at all in this task.

## Rules (owner)
- You run on Antigravity ULTRA (no quota limit) as Gemini 4 Neon xhigh. Subagents are allowed (Neon/Hydrogen workers) if you have the tool.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name, `git commit -- <paths>`. Commit small, push often.
- Update this task file after each step (Status, Updated, Current state, Next steps). Write it in the MAIN checkout named below.

## Done when
The PM says all branches are final; then the integration branch merges clean, the tests pass, the review has no open high findings, and a landing plan for `main` is written.

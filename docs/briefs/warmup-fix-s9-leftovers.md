# Warmup fix S9: leftovers (brief)

You are a fresh session. You have no chat history. Everything you need is in files.
S1-S8 are done; S7 (final proof) runs at the same time and uses the phone. You do CODE ONLY: the items earlier sessions
left open in their done notes.

## Read first
1. `C:\Users\child\PROJECTS\RobotApp\AGENTS.md` (or `CLAUDE.md`), `HANDOFF.md`; ClipMaker `AGENTS.md`, `docs/handoff.md`.
2. `RobotApp/handoffs/warmup-research-gaps.md` and `RobotApp/docs/research/gap-map/fix-sessions.md` (every done note:
   the "Left" lists are your input).

## Work (each item: code + tests, commit and push alone)
1. ALL-REC-4: the phone runners read the S6 flag file `%LOCALAPPDATA%\PhoneLock\recovery_flags.json` (contract in the S6
   note): no writes or uploads before `*_blocked_until`, write caps times `cap_factor`, no work when `needs_human`.
   Missing or broken file = no block. Same read in the posting path before a press (refuse, never crash).
2. ALL-REC-3: the phone light rewarm visit reads `rewarm_minutes` from the recovery verdict (now fixed 10-15 min).
3. IG-PROFILE-2 / TT-PROFILE-2: no profile edit for 14 days after the last planned field (stamped plans only).
4. YT-POST-4 / YT-POST-5: `ClipMaker/tools/upload.py` refuses an automatic upload for a young stamped YouTube channel
   that the S6 pace does not allow (old channels unchanged).
5. Anything else marked "left (not my files)" that is code-only and small. Skip items that need new phone screens.

## Hard rules
- No phone, no adb, no live runs (S7 owns the phone). Do not edit `robotapp/browse_surface.py` or files S7 touches;
  check `git log` and S7's task file `RobotApp/handoffs/warmup-fix-s7-proof.md` before you edit a file.
- `main` runs live (bridge + morning posts 06:00-10:00 WIB): run the touched test files with `timeout` before every
  push; push nothing 05:30-10:00 WIB. Old accounts (no `plan_version`) keep their behavior. Never restart the bridge.
- Never wait on a command with no time limit. Never read or print secrets. GTA 6 Clips (`a71775cd...`) off-limits.
- Stage by name, `git commit -- <paths>`, Conventional Commits, no AI attribution.
- Plain, short sentences to the owner; address the owner as "Queen Hora".

## Done
Each item fixed (commit) or left with a reason. Add an "S9 done" note to `docs/research/gap-map/fix-sessions.md`
(commits, tests, restart needed yes/no).

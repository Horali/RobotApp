# Phone health guard: catch low RAM and system ANR before a run

Status: active
Needs user: no
Updated: 2026-12-16 18:56
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
On 2026-12-16 the Infinix showed "Process system isn't responding" 83 times in one run (yt_fx_26). Cause: User 0 was out of RAM (76 MB free, MemAvailable 2.57 GB of 7.57, swap 1.9 GB used, load 34, system_server 112% CPU) from the owner's own apps (adware com.hoffnung, SHAREit, a screen translator), plus a 2.8-day uptime. The PM removed the junk (owner OK), but the robot must detect this itself before and during runs and stop or heal instead of failing runs.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-phonehealth`, branch `feat/phone-health-guard` (from origin/explore/nsf2-integration). Note NSF2 YouTube already added an ANR popup self-heal for typing (commit b3dbe8d on explore/nsf2-youtube); merge that branch in and build on it, do not duplicate.

## Steps
1. Preflight health check (read-only adb): MemAvailable, swap used, loadavg, uptime, top CPU processes (with user id), system ANR in dumpsys activity / current focus "u0 android", temperature. Thresholds in one config place; record them in the run report.
2. Policy: if unhealthy, wait and re-check (cool-down) up to a limit, then skip the run with a clear reason and a "needs owner" line naming the top CPU apps. Never stop or remove User 0 apps by itself (owner-only). Allowed self-heal inside robot spaces only: force-stop apps in the robot's own user, stop idle robot users 10-12 that are not the target user (am stop-user) if they hold RAM.
3. During runs: a light periodic check; on a system ANR dialog, tap "Wait" (never "Close app" on system), count it, and abort the run cleanly past a limit.
4. Optional: suggest a reboot in the report when uptime > 2 days and health is bad (do not reboot by itself).
5. Offline tests with fake adb outputs; full suite green; one live read-only preflight on the real phone (no run needed) when the lock is free.

## Done when
Preflight + in-run guard + report lines built, tests green, one live preflight report attached in this file, branch pushed.

## Hard rules (owner, always)
- Queen Hora is away: never ask questions; decide with the safest recommended option and write the choice in this file.
- Never read or print secrets, .env values, tokens or passwords; never write them in files. Never type passwords or codes on a device; never solve a CAPTCHA (stop and log it). Never press Post/Share/Upload.
- Phone: Infinix only (wireless serial adb-0953925324001286-5g4Eab._adb-tls-connect._tcp). Never touch User 0, the Samsung (SM_*, 192.168.1.67:*) or GTA 6 Clips. Live phone tests only in User 11 (vtubers test brand, brand a3fbbea9b9fb493bb1473577aa94ad95). Take the shared PhoneLock (robotapp/window.py, data/phone.lock in the RobotApp main checkout); wait for it, never break it. Your phone priority is LOWEST, after NSF2 YouTube, NSF2 fixes and niche image check. Start under 43 C, stop at 45 C. No phone use 05:30-10:00 WIB. Never uninstall apps or clear app data.
- Laptop live tests: only vtubers Chameleon profiles; check the brand id before each launch; one laptop run at a time.
- Git: work only in your worktree and branch. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution lines, push often. Never merge to main (the PM lands work). Write this task file in the MAIN checkout of its repo and push it after each step.
- Do not edit files owned by other live tasks (handoffs/nsf2-*.md, niche-*.md, laptop-warmup-parity.md).

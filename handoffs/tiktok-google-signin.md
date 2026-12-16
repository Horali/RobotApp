# TikTok "Continue with Google" sign-up and login on the phone

Status: active
Needs user: no
Updated: 2026-12-16 18:56
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's accounts use his Gmail on TikTok, Instagram and YouTube. Today `robotapp/login/tiktok.py` signup_account (~line 934) always goes "Use phone or email" (email + code). Add a Google path: the Gmail is added once BY HAND as the Android Google account of that user space; TikTok "Continue with Google" then picks that device account, so the robot never types a password. Instagram has NO Google sign-up (Facebook/email/phone only): keep email + code for IG with Gmail.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin`, based on `origin/feat/devloop-email-codes` (it already holds the devloop/Gmail code readers; keep both working). Merge `origin/explore/nsf2-integration` in early so you build on the newest UI helpers.

## Steps
1. Read login/tiktok.py, login/devloop.py, the Gmail code reader, cli.py account commands, and the existing "Continue with Google" signature (tiktok.py ~45) and _dismiss_google_onetap (~1662).
2. Add an account option (e.g. `--method google` or email type "google-signin" in the account record) for TikTok signup and login: tap "Continue with Google", pick the account chooser row whose email matches the expected Gmail (verify by text, never pick another account), accept consent screens, then the normal birthday/username steps. Stop and log on CAPTCHA, SMS, "verify it's you" or unknown screens.
3. Add a check that the expected Google account exists in that user space before starting (read-only, e.g. dumpsys account for the user); if missing, stop with a clear message "add the Gmail by hand in Settings > Accounts of user N".
4. Offline tests with saved UI dumps/fakes for: chooser with 1 and 2 accounts, wrong account guard, consent screen, existing account (login instead of signup), CAPTCHA stop.
5. Live: only a DRY-RUN on User 11 (vtubers) that stops before the final create/confirm tap, and only if a Google account is already present in User 11. Never create a real account. If no Google account is in User 11, skip live and say so.
6. Update docs (how to prepare a space for Google sign-in) and this file.

## Done when
Google path + guards built, offline tests green, full suite green, dry-run done or clearly skipped with reason, branch pushed.

## Hard rules (owner, always)
- Queen Hora is away: never ask questions; decide with the safest recommended option and write the choice in this file.
- Never read or print secrets, .env values, tokens or passwords; never write them in files. Never type passwords or codes on a device; never solve a CAPTCHA (stop and log it). Never press Post/Share/Upload.
- Phone: Infinix only (wireless serial adb-0953925324001286-5g4Eab._adb-tls-connect._tcp). Never touch User 0, the Samsung (SM_*, 192.168.1.67:*) or GTA 6 Clips. Live phone tests only in User 11 (vtubers test brand, brand a3fbbea9b9fb493bb1473577aa94ad95). Take the shared PhoneLock (robotapp/window.py, data/phone.lock in the RobotApp main checkout); wait for it, never break it. Your phone priority is LOWEST, after NSF2 YouTube, NSF2 fixes and niche image check. Start under 43 C, stop at 45 C. No phone use 05:30-10:00 WIB. Never uninstall apps or clear app data.
- Laptop live tests: only vtubers Chameleon profiles; check the brand id before each launch; one laptop run at a time.
- Git: work only in your worktree and branch. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution lines, push often. Never merge to main (the PM lands work). Write this task file in the MAIN checkout of its repo and push it after each step.
- Do not edit files owned by other live tasks (handoffs/nsf2-*.md, niche-*.md, laptop-warmup-parity.md).

# TikTok "Continue with Google" sign-up and login on the phone

Status: active
Needs user: no
Updated: 2026-12-16 19:22
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's accounts use his Gmail on TikTok, Instagram and YouTube. Add a Google sign-in path to TikTok signup and login (`robotapp/login/tiktok.py`, `robotapp/cli.py`): Gmail is added once BY HAND in the space's Android Accounts; TikTok "Continue with Google" picks that verified device account without typing a password. Keep email + code for Instagram and `@devloop.store`/Gmail email flows.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin` (pushed to origin).
- Merged `origin/explore/nsf2-integration` (`85fb7f4`) -> `5cdf3e5`.
- Implementation (`9d8fbd2`) + offline XML fixtures & tests (`e9e6076`) landed and pushed:
  - `tests/test_tiktok_google_signin.py`: **17/17 passed** (0.69s) covering 1- and 2-account choosers, wrong-account guards (chooser + consent + ambiguous card), GMS intro & consent sheets, existing-account login detection during signup, accidental-signup guard during login, CAPTCHA/SMS/verify-it's-you/unknown stops with sanitized dumps, read-only `dumpsys account` pre-check, Registry `email_type="google-signin"` auto-detection, passwordless CLI, IG & `@devloop.store` rejection.
- Full pytest suite running; checking User 11 Google accounts and PhoneLock via cheap worker.

## Next steps
1. Verify full pytest suite is 100% green (fix any regression if found).
2. Run safe User 11 live `--dry-run` (with PhoneLock, `<43 C`, never creating an account) if a Google account exists in User 11 and PhoneLock is free; else skip with clear reason.
3. Update docs (`docs/android-account-ui.md` + space prep guide for Google sign-in), push branch, update this file.

## Open problems
- None.

## Decisions and lessons
- Method selection: `--method auto|email|google|google-signin`; `auto` triggers Google only when account record marks `email_type`/`auth_method` as `google-signin` (plain Gmail stays email+code).
- Passwordless Google path: skip `resolve_secret` and `ensure_gmail` auto-add; read-only `dumpsys account` fails fast with `NeedsHuman(before_submit=True)` instructing `"add the Gmail by hand in Settings > Accounts of user N"`.
- Safe `--dry-run`: stop before tapping the verified GMS chooser row or GMS `Continue`/consent button (plus before final nickname confirm), preventing accidental account creation or login mutation.
- Never silently create an account during `login --method google` (`google_login_no_account`); report `tiktok_google_existing_account` when `signup --method google` signs into an existing TikTok account.

## Where to look
- Worktree: `C:\Users\child\PROJECTS\RobotApp-ttgoogle` (`feat/tiktok-google-signin`)
- Core files: `robotapp/login/tiktok.py`, `robotapp/login/common.py`, `robotapp/cli.py`, `robotapp/registry.py`, `tests/test_tiktok_google_signin.py`, `docs/android-account-ui.md`
- Hard rules: Infinix wireless serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`, User 11 only (`vtubers`), PhoneLock lowest priority, `<43 C` start / `45 C` stop, no phone use `05:30-10:00 WIB`, never create real accounts, never merge to `main`.

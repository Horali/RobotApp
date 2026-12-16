# TikTok "Continue with Google" sign-up and login on the phone

Status: active
Needs user: no
Updated: 2026-12-16 19:36
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's accounts use his Gmail on TikTok, Instagram and YouTube. Add a Google sign-in path to TikTok signup and login (`robotapp/login/tiktok.py`, `robotapp/cli.py`): Gmail is added once BY HAND in the space's Android Accounts; TikTok "Continue with Google" picks that verified device account without typing a password. Keep email + code for Instagram and `@devloop.store`/Gmail email flows.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin` (pushed through `c65bf18`).
- Merged `origin/explore/nsf2-integration` (`85fb7f4`) -> `5cdf3e5`.
- Implementation (`9d8fbd2`), offline XML fixtures & tests (`e9e6076`), docs (`62046b1`), and compatibility fixes (`c65bf18`) landed and pushed.
- Full pytest suite: **2217 passed, 0 failed** (including 17 new `test_tiktok_google_signin.py` tests, 29 devloop tests, and 2171 NSF2/core tests).
- Pre-flight confirmed 3 Google accounts in User 11 (`horalixscripts7@gmail.com`, `horalixscripts8@gmail.com`, `horalixscripts12@gmail.com`) at `38.0 C`. ADB worker checking `PhoneLock` and running safe User 11 `--dry-run`.

## Next steps
1. Complete safe User 11 live `--dry-run` (with PhoneLock, `<43 C`, never creating a real account or logging out live session).
2. Record live dry-run outcome in `docs/android-account-ui.md` (if new findings) and this file, verify clean branch push.

## Open problems
- Waiting on `PhoneLock` (`nichebench-live` held it until ~19:55 WIB on prior check; lowest phone priority respected).

## Decisions and lessons
- Method selection: `--method auto|email|google|google-signin`; `auto` triggers Google only when account record marks `email_type`/`auth_method` as `google-signin` (plain Gmail stays email+code).
- Passwordless Google path: skip `resolve_secret` and `ensure_gmail` auto-add; read-only `dumpsys account` fails fast with `NeedsHuman(before_submit=True)` instructing `"add the Gmail by hand in Settings > Accounts of user N"`.
- Safe `--dry-run`: stop before tapping the verified GMS chooser row or GMS `Continue`/consent button (plus before final nickname confirm), preventing accidental account creation or login mutation.
- Never silently create an account during `login --method google` (`google_login_no_account`); report `tiktok_google_existing_account` when `signup --method google` signs into an existing TikTok account.
- Legacy `cmd_login` / `cmd_account` pass `method="google"` only for Google sign-in so existing email test doubles stay compatible (`c65bf18`).

## Where to look
- Worktree: `C:\Users\child\PROJECTS\RobotApp-ttgoogle` (`feat/tiktok-google-signin`)
- Core files: `robotapp/login/tiktok.py`, `robotapp/login/common.py`, `robotapp/cli.py`, `robotapp/registry.py`, `tests/test_tiktok_google_signin.py`, `docs/android-account-ui.md`
- Hard rules: Infinix wireless serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`, User 11 only (`vtubers`), PhoneLock lowest priority, `<43 C` start / `45 C` stop, no phone use `05:30-10:00 WIB`, never create real accounts, never merge to `main`.

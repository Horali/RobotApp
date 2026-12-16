# TikTok "Continue with Google" sign-up and login on the phone

Status: active
Needs user: no
Updated: 2026-12-16 19:57
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's accounts use his Gmail on TikTok, Instagram and YouTube. Add a Google sign-in path to TikTok signup and login (`robotapp/login/tiktok.py`, `robotapp/cli.py`): Gmail is added once BY HAND in the space's Android Accounts; TikTok "Continue with Google" picks that verified device account without typing a password. Keep email + code for Instagram and `@devloop.store`/Gmail email flows.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin` (pushed through `e6aef46`).
- Merged `origin/explore/nsf2-integration` (`85fb7f4`) -> `5cdf3e5`.
- Implementation (`9d8fbd2`), offline XML fixtures & tests (`e9e6076`), docs (`62046b1`), CLI compat (`c65bf18`), and 2 live-discovered fixes landed:
  - `1b34010`: `Element.package` + `is_system_ui` in `ui.py` / `common.py` (prevents status-bar notifications like `CapCut notification: A stunning template for you` from matching `HOME`), wrong-foreground launcher self-heal in `tiktok.py`, `screen_off_timeout` extension in `cmd_account`.
  - `e6aef46`: `_is_profile_screen` + `_find_profile_tab` in `tiktok.py` (prevents `Following` tab on `For You` feed from ending Profile wait early).
- Live User 11 Check A (missing Gmail read-only pre-check): **PASSED** (`exit 2`, exact `"add the Gmail by hand in Settings > Accounts of user 11"` listing the 3 User 11 Google accounts, User 0 untouched).
- Full pytest suite (`2219` tests) re-running on `e6aef46` while Infinix cools from `43.8 C` (`<43 C` start rule).

## Next steps
1. Verify full pytest suite is 100% green on `e6aef46`.
2. Re-run safe User 11 live `--dry-run` Check B (and Check C if TikTok is already signed in) once phone cools `<43 C` and `PhoneLock` is free.
3. Update `docs/android-account-ui.md` with live dry-run results if needed, push branch, finalize this file.

## Open problems
- Infinix battery hit `43.8 C` at 19:55 WIB; cooling down while full pytest runs.

## Decisions and lessons
- Method selection: `--method auto|email|google|google-signin`; `auto` triggers Google only when account record marks `email_type`/`auth_method` as `google-signin` (plain Gmail stays email+code).
- Passwordless Google path: skip `resolve_secret` and `ensure_gmail` auto-add; read-only `dumpsys account` fails fast with `NeedsHuman(before_submit=True)` instructing `"add the Gmail by hand in Settings > Accounts of user N"`.
- Safe `--dry-run`: stop before tapping the verified GMS chooser row or GMS `Continue`/consent button (plus before final nickname confirm), never creating a real account or logging out a live session.
- Live User 11 lessons: SystemUI notification icons have empty `resource-id` and `package="com.android.systemui"` so `Signature.matches` must filter by `is_system_ui`; `For You` feed shows a `Following` tab so Profile checks must use `_is_profile_screen`.

## Where to look
- Worktree: `C:\Users\child\PROJECTS\RobotApp-ttgoogle` (`feat/tiktok-google-signin`)
- Core files: `robotapp/ui.py`, `robotapp/login/common.py`, `robotapp/login/tiktok.py`, `robotapp/cli.py`, `robotapp/registry.py`, `tests/test_tiktok_google_signin.py`, `docs/android-account-ui.md`
- Hard rules: Infinix wireless serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`, User 11 only (`vtubers`), PhoneLock lowest priority, `<43 C` start / `45 C` stop, no phone use `05:30-10:00 WIB`, never create real accounts, never merge to `main`.

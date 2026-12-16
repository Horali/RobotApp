# TikTok "Continue with Google" sign-up and login on the phone

Status: active
Needs user: no
Updated: 2026-12-16 19:08
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's accounts use his Gmail on TikTok, Instagram and YouTube. Add a Google sign-in path to TikTok signup and login (`robotapp/login/tiktok.py`, `robotapp/cli.py`): Gmail is added once BY HAND in the space's Android Accounts; TikTok "Continue with Google" picks that verified device account without typing a password. Keep email + code for Instagram and `@devloop.store`/Gmail email flows.

## Current state
- Worktree `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin`.
- Merged `origin/explore/nsf2-integration` (`85fb7f4`) -> commit `5cdf3e5` (clean `HANDOFF.md` + `cli.py` lock-list resolution).
- Step 1 (code read) complete. Baseline `test_account_flows.py` + `test_login_flow.py` + `test_devloop_codes.py`: 77/77 pass.
- Starting Step 2-3 implementation: `common.py` pre-check & method resolver, `tiktok.py` Google path & guards, `cli.py` + `registry.py` wiring.

## Next steps
1. Implement `google_accounts_in_space`, `require_google_account_in_space`, `resolve_tiktok_auth_method` (`common.py`) and optional `email_type` in `registry.py`.
2. Implement TikTok Google signup/login path in `tiktok.py` (chooser exact-email match, wrong-account guard, consent, birthday/nickname, existing-account login detection, CAPTCHA/SMS/verify-it's-you/unknown stops, safe `--dry-run`).
3. Wire `--method` + record auto-detection in `cli.py` (skip password lookup and `ensure_gmail` auto-add; reject IG `--method google` and `@devloop.store`).
4. Add offline tests with saved XML dumps/fakes (1 & 2 accounts, wrong-account guard, consent, existing account, CAPTCHA/SMS/verify-it's-you/unknown stops, missing Gmail pre-check, CLI wiring) and run full suite.
5. Check User 11 Google accounts via cheap worker; run User 11 live `--dry-run` (with PhoneLock, `<43 C`) if present, else skip with clear reason.
6. Update docs (`docs/android-account-ui.md` + space setup guide), push branch, update this file.

## Open problems
- None yet.

## Decisions and lessons
- Method selection: `--method auto|email|google|google-signin` on `account login|signup|switch` and `login`; `auto` triggers Google only when account record marks `email_type`/`auth_method` as `google-signin` (preserves plain Gmail email+code).
- Passwordless Google path: skip `resolve_secret` and `ensure_gmail` auto-add for TikTok Google sign-in; fail fast via read-only `dumpsys account` with `NeedsHuman(before_submit=True)` instructing `"add the Gmail by hand in Settings > Accounts of user N"`.
- Safe `--dry-run`: stop before tapping the verified GMS chooser row or GMS `Continue`/consent button (plus before final nickname `Sign up`/`Confirm`), because GMS token exchange on TikTok Android can immediately create an account or sign in.
- Never silently create an account during `login --method google` (stop with `NeedsHuman` if TikTok enters signup birthday/nickname); report `tiktok_google_existing_account` if `signup --method google` signs into an existing TikTok account.

## Where to look
- Worktree: `C:\Users\child\PROJECTS\RobotApp-ttgoogle` (`feat/tiktok-google-signin`)
- Core files: `robotapp/login/tiktok.py`, `robotapp/login/common.py`, `robotapp/cli.py`, `robotapp/registry.py`, `docs/android-account-ui.md`
- Hard rules: Infinix wireless serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`, User 11 only (`vtubers`), PhoneLock lowest priority, `<43 C` start / `45 C` stop, no phone use `05:30-10:00 WIB`, never create real accounts, never merge to `main`.

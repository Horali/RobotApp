# TikTok "Continue with Google" sign-up and login on the phone

Status: waiting
Needs user: no
Updated: 2026-12-16 21:08
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's 2 Gmail brands use Google sign-in on TikTok (added once BY HAND in Settings > Accounts of the user space, so the robot never types a password). Instagram has no Google sign-up and stays on email + code (`GmailCodeReader` / `_poll_gmail_notification_code` for Gmail, `DevloopCodeReader` for `@devloop.store`).

## Current state
- **Ready for PM merge.** Branch `feat/tiktok-google-signin` in `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, pushed to `origin` at `a4c392b` (merged `origin/explore/nsf2-integration` `85fb7f4` -> `5cdf3e5`).
- Commits on `feat/tiktok-google-signin`:
  - `5cdf3e5`: merge `origin/explore/nsf2-integration` (`HANDOFF.md` + `cli.py` lock list resolved).
  - `9d8fbd2`: `common.py` (`google_accounts_in_space`, `require_google_account_in_space`, `resolve_tiktok_auth_method`), `registry.py` (`email_type` + `find_account_record`), `tiktok.py` (`_google_auth_account` + exact-email chooser guard + consent/birthday/nickname/existing-account/stops), `cli.py` (`--method auto|email|google|google-signin`, passwordless skip, IG & `@devloop.store` rejection).
  - `e9e6076` + `7e779c8`: 3 GMS XML fixtures (`tiktok_gms_chooser_one_account.xml`, `tiktok_gms_chooser_two_accounts.xml`, `tiktok_gms_consent.xml`) + 19 offline tests in `tests/test_tiktok_google_signin.py` (19/19 pass).
  - `62046b1` + `a4c392b`: docs in `docs/android-account-ui.md` (Section 3.1: space prep by hand, CLI flags, UI map, exact-email picker rule, IG email+code note).
  - `c65bf18`: keep legacy email login kwargs compatible and resolve sibling `-devloop-codes` worktrees.
  - `1b34010` + `e6aef46` + `a4c392b`: live-discovered fixes — `Element.package` + `is_system_ui` in `ui.py`/`common.py` (blocks SystemUI status notifications like CapCut `"template for you"` from matching `HOME`), wrong-foreground launcher self-heal, `screen_off_timeout` extension in `cmd_account`, `_is_profile_screen` (blocks `For You` `"Following"` tab from matching Profile), single-read Profile wait, and `@<digits>` handle guard.
- **Full test suite on `a4c392b`: 2,219 passed, 0 failed.**
- **Live User 11 dry-run (Infinix, via cheap `adb-worker`, PhoneLock respected, `<43 C`, never created a real account, left on User 0 `Asia/Jakarta`):**
  - Check A (missing Gmail read-only pre-check): **PASSED** (`exit 2`, exact `"add the Gmail by hand in Settings > Accounts of user 11"` listing the 3 User 11 Google accounts `horalixscripts7@gmail.com`, `horalixscripts8@gmail.com`, `horalixscripts12@gmail.com`).
  - Check B (`horalixscripts12@gmail.com --method google --dry-run`): ran twice safely, caught and fixed the SystemUI + Profile bugs above, confirmed User 11 TikTok is actively signed in (used by NSF2 `nichebench-live` on `@vtubersclips70`, so never logged out to reach the logged-out Google chooser); final post-`a4c392b` Check B/C retry yielded to `nichebench-live` holding `PhoneLock` (`21:04-21:34 WIB`) per lowest phone priority.

## Next steps
1. PM: review and merge `origin/feat/tiktok-google-signin` (`a4c392b`) into `main` when ready.
2. Optional live logged-out chooser dry-run on User 11 (or a fresh Une space) once `nichebench-live` is done with `@vtubersclips70`: `robot account signup --app tiktok --user N --email <brand-gmail> --method google --dry-run`.

## Open problems
- Logged-out GMS chooser could not be opened live in User 11 without logging out `@vtubersclips70` (actively used by `nichebench-live`); fully covered offline with saved GMS XML dumps (`19/19` tests green).

## Decisions and lessons
- Owner confirmed (`2026-12-16 20:20 WIB`): TikTok Google sign-in for Une's 2 Gmail brands; Instagram stays email + code (`GmailCodeReader` / `_poll_gmail_notification_code`); picker must match exact brand Gmail, never tap the first account, and stop + report if missing.
- `--method auto|email|google|google-signin`: `auto` enables Google only when account record marks `email_type`/`auth_method` as `google-signin` (plain Gmail stays email+code).
- Safe `--dry-run`: stops before tapping the verified GMS chooser row or GMS `Continue`/consent button (prevents accidental account creation or session mutation).
- Live lessons: SystemUI notification icons have empty `resource-id` and `package="com.android.systemui"` (`is_system_ui` filters them in `Signature.matches`); `For You` has a `Following` tab (`_is_profile_screen` prevents false Profile match).

## Where to look
- Worktree: `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin` (`a4c392b`)
- Files: `robotapp/ui.py`, `robotapp/login/common.py`, `robotapp/login/tiktok.py`, `robotapp/cli.py`, `robotapp/registry.py`, `tests/test_tiktok_google_signin.py`, `tests/fixtures/accounts/tiktok_gms_*.xml`, `docs/android-account-ui.md`

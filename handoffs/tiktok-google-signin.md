# TikTok "Continue with Google" sign-up and login on the phone

Status: waiting
Needs user: no
Updated: 2026-12-17 01:06
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Une's 2 Gmail brands use Google sign-in on TikTok (added once BY HAND in Settings > Accounts of the user space, so the robot never types a password). Instagram has no Google sign-up and stays on email + code (`GmailCodeReader` / `_poll_gmail_notification_code` for Gmail, `DevloopCodeReader` for `@devloop.store`).

## Current state
- **Ready for PM merge.** Branch `feat/tiktok-google-signin` in `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, pushed to `origin` at `1007411` (merged `origin/explore/nsf2-integration` `85fb7f4` -> `5cdf3e5`).
- Key commits on `feat/tiktok-google-signin`:
  - `9d8fbd2` + `e9e6076` + `7e779c8` + `62046b1` + `c65bf18`: read-only `require_google_account_in_space`, `_google_auth_account` (exact-email GMS chooser matching, intro/consent/birthday/nickname/existing-account/stops), `--method auto|email|google|google-signin`, IG & `@devloop.store` guards, 3 GMS XML fixtures, docs (`docs/android-account-ui.md` §3.1).
  - `1b34010` + `e6aef46` + `a4c392b` + `1007411`: live-hardened `Element.package`/`is_system_ui`, launcher relaunch self-heal, `screen_off_timeout` extension, `_is_profile_screen` + `_read_handle` (blocks `For You` `Following` tab false match), `@<digits>` handle guard, and `Welcome back` after Profile tap.
- **Tests:** `20/20` in `tests/test_tiktok_google_signin.py` (`77/77` across Google/account/devloop suites on `1007411`; full `2,219/2,219` suite passed on `a4c392b`).
- **Live User 11 proof (Infinix `0953925324001286`, `vtubers`, exact Gmail `horalixscripts7@gmail.com`, via cheap `adb-worker`, PhoneLock respected, `< 43 C`, 0 passwords/codes):**
  - `2026-12-16` Check A (missing Gmail read-only pre-check): **PASSED** (`exit 2`, exact `"add the Gmail by hand in Settings > Accounts of user 11"` listing `horalixscripts7`/`8`/`12`).
  - `2026-12-17 00:46-00:47 WIB` (`live-proof-tt-swap-tiktok-331bed`, running our `_google_auth_account` merged at `3bd0b66`): tapped `Continue with Google`, GMS picker selected exact `horalixscripts7@gmail.com` out of 3 User 11 accounts, and TikTok opened `"When's your birthday?"` (`data/incidents/2026-12-17/004743-tiktok-google_login_no_account/`). Our `google_login_no_account` guard stopped cleanly without creating a new account (`@vtubersclips70` was registered via email+code, not Google OAuth).
  - `2026-12-17 00:55-00:59 WIB`: `phone-slot-swap` restored `@vtubersclips70` via Welcome back.
  - `2026-12-17 01:03:34-01:04:36 WIB` (single-try live proof on `1007411`, start `42.5 C`, all 3 PhoneLock paths free): `account login --app tiktok --user 11 --email horalixscripts7@gmail.com --method google --expected-handle @vtubersclips70` passed pre-check, opened Profile cleanly, and confirmed **`@vtubersclips70` is logged back in** (`exit 0`, `logged_in=true`, `handle=@vtubersclips70`, `stopped_on=already_logged_in`, `elapsed_s=35.0`, total `61.6s`, 0 incidents).
  - **Post-run phone state (`01:04:37 WIB`):** `user=0`, `Asia/Jakarta`, battery `42.4 C` (`100%`), all 3 `PhoneLock` paths free.

## Next steps
1. PM: review and merge `origin/feat/tiktok-google-signin` (`1007411`) into `main`.
2. Keep `vtubers` (`@vtubersclips70`) on email login (`email_type: gmail`) unless linked to Google OAuth; use `--method google` for Une's 2 new Gmail brands.

## Open problems
- `@vtubersclips70` is not linked to `horalixscripts7@gmail.com` via Google OAuth (picking that exact Gmail in GMS opens TikTok's birthday signup screen, so `google_login_no_account` rightly refuses to create a duplicate account).

## Decisions and lessons
- Owner (`2026-12-16 20:20 WIB`): TikTok Google sign-in for Une's 2 Gmail brands; Instagram stays email + code (`_poll_gmail_notification_code` / `DevloopCodeReader`); GMS picker must match exact brand Gmail and never tap row 0.
- Safe `--dry-run` stops before tapping the verified GMS chooser row or consent button; live `login` stops cleanly with `google_login_no_account` if TikTok opens birthday/nickname signup.
- Live fixes: `is_system_ui` filters status-bar notifications; `_is_profile_screen` + `_read_handle` prevent `For You` `Following` tab false Profile matches; `Welcome back` after Profile tap routes through `Add another account`.

## Where to look
- Worktree: `C:\Users\child\PROJECTS\RobotApp-ttgoogle`, branch `feat/tiktok-google-signin` (`1007411`)
- Files: `robotapp/ui.py`, `robotapp/login/common.py`, `robotapp/login/tiktok.py`, `robotapp/cli.py`, `robotapp/registry.py`, `tests/test_tiktok_google_signin.py`, `tests/fixtures/accounts/tiktok_gms_*.xml`, `docs/android-account-ui.md`
- Live proof JSON: `C:\Users\child\AppData\LocalLow\robotapp-ttgoogle-live\live_proof_result.json`

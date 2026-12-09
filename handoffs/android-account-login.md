Status: waiting
Needs user: No (scheduled for 2026-12-10 10:10 WIB after morning posts; owner updated plan 2026-12-10).
Updated: 2026-12-10 02:48
Agent: T3 Code (Antigravity, thread 7a218ea5)

## Goal and why
Complete Space 11 live and `--dry-run` verification for `robot account` (`login`, `signup`, `logout`, `switch`, `google-add`), fix live UI edge cases, and hand the phone back cleanly on `User 0` for `06:00 WIB` morning posts.

## Current state
- All Space 11 live + `--dry-run` checks finished cleanly (all 24 entries in `data/live_runs_summary.json`):
  - **Live**: `google-add h8` (`68.8s`), `ig signup/logout/login h8` (`@horalixscripts8`: `48.8s` logout, `151.2s` login), `yt login/logout/login h8` + `switch h8->h7->h8` (`34.8s`, `23.4s`, `26.2s`, `50.8s`, `43.6s`), `tt login h7` (`@vtubersclips70`: `135.8s`, Gmail notification OTP), `tt switch h7` (`11.7s`, `already_logged_in`), `ig logout` (`63.9s`), `tt logout` (`65.7s`), `yt logout` (`19.4s`).
  - **`--dry-run` (`horalixscripts9` signup & `horalixscripts7/8` switch/login)**: `ig switch h7 --dry-run` (`82.5s`), `ig signup h9 --dry-run` (`63.2s`), `yt signup h9 --dry-run` (`33.1s`), `tt signup h9 --dry-run` (`135.8s`, `tiktok_signup_code_form`), `ig login h8 --dry-run` (`65.2s`), `yt login h8 --dry-run` (`10.8s`), `tt login h7 --dry-run` (`153.6s`, `tiktok_code_form:6digit_auto_submit`). Verified `account_in_space(phone, 11, "horalixscripts9@gmail.com") is False`.
  - **Expected walls/skips**: `tt signup h8` hit `tiktok_signup_phone_wall`; `tt login h8 --dry-run` showed `"Account doesn't exist"`; live `ig switch h7` (`@vtubersclips90`) skipped while appeal #11 is pending.
- Phone state verified: online (`0953925324001286` USB + `192.168.1.52:38763` Wi-Fi), `User 0`, `Asia/Jakarta`, `stay_on=0`, `PhoneLock=None`. `54` offline tests pass (`test_account_flows.py`, `test_journal.py`, `test_login_flow.py`).

## Next steps
1. Skip `horalixscripts8@gmail.com` TikTok signup (owner 2026-12-10). Wait until after `10:00 WIB` (`PhoneLock` free).
2. Switch `vtubers` (`a3fbbea9b9fb493bb1473577aa94ad95`) and Space 11 VPN to US proxy `dbe4201d-8721-48e2-8488-e1c09ab59f3a` (`65.195.107.138`): update `ClipMaker/data/phone_robot.json` + `ClipMaker/data/warmup.db` (vtubers only, never GTA 6 Clips), run `robot vpn --user 11 --proxy-id dbe4201d-8721-48e2-8488-e1c09ab59f3a`, and confirm IP with `robot leak --user 11 --expected-ip 65.195.107.138` (`ROBOTAPP_BUILD_MODE=1` for vpn/leak only, then unset).
3. Run live `robot account login --app tiktok --user 11 --email horalixscripts7@gmail.com --expected-handle @vtubersclips70` (one try only, stop on any CAPTCHA, never log in Speed/Timmy/G2G in Space 11).
4. Leave phone on `User 0`, `Asia/Jakarta`, `stay_on=0`, `PhoneLock=None`. Once confirmed, retire this task file and its `HANDOFF.md` line. (IG appeal #11 for `@vtubersclips90` was accepted 2026-12-09.)

## Open problems
- Space 11 proxy: Virginia `208.214.162.185` (`7d8a1a48`) expires 2026-12-09 and was NOT renewed (owner choice). Give Space 11 the US proxy `dbe4201d` (`65.195.107.138`, paid to 2027-01-08) or a new one before any live Space 11 run.
- Native Android `tiktok signup` hits `mssdk` phone-number wall on SIM-less phone; laptop Chameleon signup avoids it.

## Decisions and lessons (keep)
- Bounded `_within(ACTION_TIMEOUT=30s)`, off-screen `ViewPager` `EditText` filtering, strict `_is_email_login_form`, button-level waits + 10 retries in `_tap_any`, and Play Store dismissal/retry in `_type_into_field` keep all Space 11 flows reliable.
- IG appeal #11 for `@vtubersclips90` was accepted (owner, 2026-12-09): a live `ig switch h7` / login may run again. Never touch Users 0/10/12, Samsung S25, or GTA 6 Clips.

## Where to look
- `docs/android-account-ui.md`, `data/live_runs_summary.json`, `robotapp/ui.py`, `robotapp/login/{tiktok,instagram,youtube,google,common}.py`, `tests/test_account_flows.py`

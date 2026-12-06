Status: waiting
Needs user: sign up horalixscripts8@gmail.com on TikTok in Chameleon; run Space 11 live checks in 10:00-23:30 WIB
Updated: 2026-12-07 00:37
Agent: T3 Code (Antigravity, gemini-pro-orchestrator)

## Goal and why
Build `robot account` CLI commands (`login`, `signup`, `logout`, `switch`, `google-add`, plus `--dry-run`) for TikTok, Instagram, and YouTube in secondary spaces so Chameleon-created accounts can log in, switch cleanly, and read their own Gmail OTPs on the phone.

## Current state
- Code & offline tests complete on `main`:
  - `window.py` `account` mode (`10:00-23:30 WIB`), `Journal.account_tries_today` (`3/day`, excluding `aborted_before_submit` / `already_logged_in`), and protected GTA 6 Clips guard (`BLOCKED_PROFILE_IDS` + `BLOCKED_EMAILS`).
  - `robot account login|signup|logout|switch|google-add` (`tiktok`, `instagram`, `youtube`, `switch --app all`), `--dry-run`, `--switch`, `--expected-handle`, Chameleon `--email` / `--profile-id` auto-lookup, automatic `--ensure-gmail`, and Gmail UI Inbox sync/read/delete fallback.
  - Saved fallback phone config in `.env` (`ROBOT_FALLBACK_PHONE_COUNTRY/PREFIX/NUMBER`) wired behind opt-in `--use-fallback-phone` on `tiktok` signup (default still stops with `NeedsHuman` on phone walls).
  - Live Space 11 runs completed so far: `4a` (`google-add horalixscripts8@gmail.com`) PASSED (`68.8s`); `4b` (`tiktok` signup `horalixscripts8@gmail.com`) passed Email tab + Gmail UI OTP and hit mandatory `tiktok_signup_phone_wall` (`230.0s`). Stopped to protect trust and keep `+62` burner unused unless requested.

## Next steps (run during 10:00-23:30 WIB only)
1. Have Queen Hora create `horalixscripts8@gmail.com` on TikTok in Chameleon on the laptop.
2. Verify Chameleon auto-login / switch on Space 11 existing accounts (`horalixscripts7@gmail.com` / another Chameleon profile) using `robot account switch --app all --user 11 --email horalixscripts7@gmail.com`.
3. Run live Space 11 verification sequence `4b`-`4f` (`horalixscripts8@gmail.com` IG/YT signup+login, TT login after laptop signup, and `horalixscripts9@gmail.com` `--dry-run` checks), keeping Space 11 left logged into `horalixscripts8@gmail.com` or active warmup profile as desired.
4. Move final verified table into docs and retire this task file when `4b`-`4f` finish.

## Open problems
- Native Android `tiktok signup` triggers `mssdk` phone-number wall after email OTP on this SIM-less + shared-VPN phone; laptop Chameleon signup + phone `login` avoids it.
- Phone warmup window (`00:00-05:00 WIB`) blocked live ADB verification during the final edit pass; all new logic is verified offline in `tests/test_account_flows.py`.

## Decisions and lessons (keep)
- Never touch User 0, User 10, User 12, or GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce` / `kokoronapi@gmail.com` / `horamarachii@gmail.com`).
- Always wake screen after `enter_space` before `u2.connect()`, verify Space 11 VPN lockdown is up, and respect `10:00-23:30 WIB` + max 3/day live attempts.
- Return to Gmail callers via `press_back()` (not `am start`) to preserve multi-step login activity stacks.

## Where to look
- `robotapp/cli.py`, `robotapp/secrets.py`, `robotapp/login/{common,google,tiktok,instagram,youtube}.py`
- `docs/android-account-ui.md`, `tests/test_account_flows.py`, `tests/fixtures/accounts/`, `data/live_runs_summary.json`

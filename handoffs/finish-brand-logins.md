Status: waiting
Needs user: Confirm faizchess55@gmail.com for Speed Instagram (User 10) and say when ready by the phone to run logins outside 06:00-10:00 WIB.
Updated: 2026-11-28 21:58
Agent: Antigravity, execution, thread 468b678f-a9fe-4b40-adc5-bb850ae61253

## Goal and why
Finish the remaining 4/6 brand account logins for Speed Expedia Clips (User 10) and Timmy Clips (User 12) on the Infinix X6815D so scheduled posting can run.

## Current state
- Infinix X6815D (`0953925324001286`) is on Wi-Fi ADB `192.168.1.52:5555` (`PHONE_SERIAL` updated in `.env`; mDNS also advertises `192.168.1.52:37089`).
- Reconnect safety fix pushed (`cd6ec31`): `find_phone` and `cmd_connect` filter mDNS by `usb_serial`, preventing connection to Samsung `RRCY1032Y6F` (`192.168.1.6`). `tests/test_reconnect.py` 8/8 passed.
- Chameleon is up on `127.0.0.1:38100` (10 email accounts); `robot.db` stale `login-timmy-yt3` row closed (`0` running jobs); phone is in User `0`, `Asia/Jakarta`, `lock=free`.
- `robot doctor` over Wi-Fi: online, Infinix X6815D Android 13 SDK 33, battery 54% (37.9 C, ok), apps installed (`musically` 47.9.1, `instagram` 457.0.0.55.73, `youtube` 21.47.483, `sfa` 1.14.4).
- Logged in (2/6): User 10 Speed YouTube (`889b1747-1601-4cfb-a5b8-596024945c68`), User 12 Timmy YouTube (`573014ab-8afd-47d4-b925-1bef3a3845c6`).
- Remaining (4/6): Speed IG (`983e746b...`, `faizchess55@gmail.com`), Speed TT (`a3a0cf89...`), Timmy TT (`6b5f4642...`), Timmy IG (`d8e6d000...`).

## Next steps
1. Wait for Queen Hora to confirm `faizchess55@gmail.com` for Speed Instagram and confirm she is ready by the phone.
2. Run Speed Instagram login (`--user 10 --profile-id 983e746b-e7db-4a49-8396-475461218dd9`) and let Queen Hora solve the character CAPTCHA on the phone.
3. Inspect TikTok landing in User 10 and add/test `"Continue with Google"` in `robotapp/login/tiktok.py` for Speed TT and Timmy TT (`horalixscripts3@gmail.com`, `horalixscripts6@gmail.com`).
4. Retry Timmy Instagram (`--user 12 --profile-id d8e6d000-5a73-43e1-8273-358fd4b20f62`) or investigate alternate path if `65.195.107.138` still spins.
5. Restore phone to User 0, `Asia/Jakarta`, `lock=free`, update `PLAN.md`, and clean up this task file when all 6 logins succeed.

## Open problems
- Speed IG stops at `"Enter the characters you see"` CAPTCHA (human input required).
- Speed TT and Timmy TT spin on email `"Continue"` (`horalixscripts3@gmail.com` / `horalixscripts6@gmail.com` are already in Android OS Google Account Manager).
- Timmy IG spun 120 s on `Log in` over `65.195.107.138` (likely Meta risk throttle).

## Decisions and lessons
- Always pass `usb_serial` into `Reconnector.find_phone` so mDNS never picks up another phone on the LAN.
- `robot --json doctor` places `--json` before the subcommand.
- Chameleon Electron takes ~10-14 s to bind `:38100` and needs `ELECTRON_RUN_AS_NODE` removed.

## Where to look
- `docs/handoff-2026-11-24.md` — full profile IDs, proxy IPs, and login history.
- `robotapp/login/tiktok.py`, `robotapp/login/instagram.py` — login flows.
- `robotapp/reconnect.py`, `robotapp/cli.py` — serial resolution and CLI commands.

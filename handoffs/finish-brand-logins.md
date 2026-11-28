Status: waiting
Needs user: Confirm the Timmy TikTok password (or reset it). Chameleon holds a password that TikTok rejects.
Updated: 2026-11-29 01:47
Agent: Antigravity, execution, thread 468b678f-a9fe-4b40-adc5-bb850ae61253

## Goal and why
Finish the remaining brand account logins for Speed Expedia Clips (User 10) and Timmy Clips (User 12) on the Infinix X6815D so scheduled posting can run.

## Current state
- Infinix X6815D (`0953925324001286`) is on Wi-Fi ADB `192.168.1.8:5555`, restored to User `0`, `Asia/Jakarta`, `lock=free`.
- Chameleon (`127.0.0.1:38100`) is DOWN after a server restart (daemon `task-108` died). Restart it before any login (see `docs/handoff-2026-11-24.md` section 2).
- User 10 and User 12 SFA VPNs use `--protocol socks5` (`65.195.107.138:50100`) with UDP 80/443 reject (`6fe97d4`, `c77ec6a`). Both still up and locked.
- Logged in (`5/6`): Speed YouTube (`@speedexpediacli`), Speed Instagram (`@speedexpediacli90`), Speed TikTok (`@speedexpediacli`), Timmy YouTube (`horalixscripts6`), Timmy Instagram (`@timmyclips92`).
- Remaining (`1/6`): Timmy TikTok (User 12, profile `6b5f4642-b6fa-4eec-ab69-7e3321af1402`).

## Next steps
1. Queen Hora confirms or resets the Timmy TikTok password for `@timmyclips56` (login via email `horalixscripts6@gmail.com` is blocked by "No internet connection", username works).
2. Restart Chameleon, save the right password, then run one login: `login tiktok --user 12 --profile-id 6b5f4642-b6fa-4eec-ab69-7e3321af1402 --email timmyclips56 --keep-space` (`ROBOTAPP_BUILD_MODE=1`).
3. Fix Chrome 158 `read_trace()` in `robotapp/leakcheck.py`.
4. Confirm User 0, Jakarta, `lock=free`, update `PLAN.md`, delete this file when `6/6` done.

## Open problems
- Timmy TikTok: with username `timmyclips56` the app reached "Enter password" (network works) but showed "Username or password doesn't match our records" (`data/shots/tiktok-login-timeout-1795890439.png`). Do not retry with the same password: risk of lockout.
- With email `horalixscripts6@gmail.com` the app shows "No internet connection" even though TCP to TikTok hosts passes. Cause not found.
- Chrome 158 `read_trace()` returns "could not read the trace page".

## Decisions and lessons
- UDP 80/443 reject plus socks5 fixed Speed TikTok and Timmy Instagram.
- `sfa_import` must use exact button labels: "OK" matched "TikTok" inside Play's sheet.
- `@timmyclips56` came from posted URLs in ClipMaker `warmup.db` (`uploads.post_url` redirect).

## Where to look
- `docs/handoff-2026-11-24.md`, `robotapp/vpn.py`, `robotapp/login/tiktok.py`.
- `data/shots/timmy-ig-verified.png`, `data/shots/speed-tt-verified.png`, `data/shots/tiktok-login-timeout-1795890439.png`.

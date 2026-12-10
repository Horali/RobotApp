# Neon brief: phone link that survives Wi-Fi and cable drops, Timmy VPN, G2G YouTube check

Written 2026-12-10 by Claude for the owner. Repo: `C:\Users\child\PROJECTS\RobotApp` (and `ClipMaker` for the DB).
Read `AGENTS.md`, `HANDOFF.md` and `handoffs/morning-run-2026-12-10.md` first. Follow every rule in `AGENTS.md`.

## Time limits
- Phone work only outside 06:00-10:00 WIB. Commit and push working code by 05:30 WIB; never leave a half-edited tree.
- Another session may use the phone. Check `data/phone.lock` before any phone command, and hold the lock while you work.

## 1. The phone link must survive both Wi-Fi changes and cable drops (most important)
What happened on 2026-12-10, 08:35-08:42 WIB: the phone moved by itself from Wi-Fi "pribadi" to "kos gk atas". The laptop stayed on "pribadi", so `192.168.1.52:5555` died. The USB cable (`0953925324001286`) was connected, but the log shows 10 "did not come back" lines and no switch. The transport auto-switch from commit `38182bf` never fired. Find out why.

The owner's facts:
- The laptop picks "kos gk atas" or "pribadi" by itself, so nobody knows which one it is on. The phone must follow the laptop.
- The USB cable is bad and often disconnects itself. Do not make USB the only path.

What done looks like:
- The robot holds a list of working transports (USB serial, Wi-Fi `ip:5555`, and any `_adb-tls-connect` mDNS entry of this phone). When the active one fails, it switches to another one within about 10 s, both ways (Wi-Fi to USB, and USB to Wi-Fi). It logs each switch.
- While any link works, the robot compares the laptop's Wi-Fi (`netsh wlan show interfaces`) with the phone's (`cmd wifi status` or `dumpsys wifi`). If they differ, it moves the phone to the laptop's network. Both networks are already saved on the phone. Find a way that does not need the Wi-Fi password in code; never write a password into the repo. Then it re-runs `adb tcpip 5555` / reconnects Wi-Fi on the new address.
- If no link works for 2 minutes, the robot stops the sitting cleanly (no force-stop of an app with an upload in flight) and alerts, instead of retrying one dead address.
- Tests with fakes for: Wi-Fi lost with USB up, USB lost with Wi-Fi up, phone on another network, both lost.
- Apply this everywhere RobotApp opens the phone (sittings, warmup, views, login, `leave-space`), per `AGENTS.md`.

## 2. Timmy's space-12 VPN failed the speed check
At about 09:04-09:10 WIB the Timmy sitting stopped: "space 12 VPN upload speed is unreadable (below 60 KB/s floor even after 1 rebuild): skipping brand" (`ClipMaker/data/ui_console.log`). Speed's space 10 uses the same US proxy (`65.195.107.138`, renewed to 2027-01-08) and passed. Find the root cause (the speed test itself, the space-12 VPN config, or the proxy). Fix it and add self-healing. Verify outside the posting window.

## 3. G2G YouTube upload that stalled at 90 % (read only, then ask)
Row `a8778a67b7194e45aa821801f5c3a587` (G2G YouTube, `@faizchess`, clip `ZFmz5r6hGmc|201`) pressed Upload at 07:32 WIB and stalled at 90 %. It is still `queued` with an UNSURE note. The Short is not on the public channel. The clip file was re-rendered at 09:12 with the right layout.
- On the phone, in User 0, open YouTube's upload list and READ its state. Do not tap Upload, Cancel, Delete or anything that changes it.
- Report to the owner: still uploading, failed, or live. If it is live, put the link on the row and mark it posted. If it waits in the app, ask the owner before you cancel it. It must never post twice.

## 4. Live check of the 7 fixes from this morning
Run the live checks listed in `handoffs/morning-run-2026-12-10.md` (per-UID TX source, Instagram views on `@timmyclips92`, `leave-space`).

## Done
- Commit by exact path, small Conventional Commits, push to `main`, no AI attribution.
- Update `handoffs/morning-run-2026-12-10.md`. Tell the owner in a few plain lines what works, what you proved on the phone, and anything that needs them.

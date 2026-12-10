# Neon brief: phone link that survives Wi-Fi and cable drops, Timmy VPN, G2G YouTube check

Written 2026-12-10 by Claude for the owner. Repo: `C:\Users\child\PROJECTS\RobotApp` (and `ClipMaker` for the DB).
Read `AGENTS.md`, `HANDOFF.md` and `handoffs/morning-run-2026-12-10.md` first. Follow every rule in `AGENTS.md`.

## Every open problem from the 2026-12-10 run (do all of them)
| # | Problem | State |
|---|---|---|
| 1 | Phone link lost when the phone changed Wi-Fi; USB switch never fired | open, section 1 |
| 2 | Timmy space-12 VPN failed the speed check, brand skipped | open, section 2 |
| 3 | G2G YouTube upload stalled at 90 %, state unknown | open, section 3 |
| 4 | The 7 fixes from 09:18 are not proven on the phone | open, section 4 |
| 5 | One brand can use most of the 4-hour window (G2G took 96 min), so later brands get no turn | open, section 5 |
| 6 | Remotion renders fail at random (`make-streamer.js:168`), a retry works | open, section 6 |
| - | Upload waits counted feed traffic, LIVE screen, YouTube title focus, Instagram views | fixed in code by Neon 09:18, needs section 4 |
| - | Unknown 24-hour views blocked posts | fixed (ClipMaker `3a73705`) |
| - | Stacked layout on G2G YouTube streams | fixed (ClipMaker `25cf473`), clip re-rendered |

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

## 5. Every brand must get its turn in the 06:00-10:00 window
On 2026-12-10 G2G's sitting ran 07:27-09:03 (YouTube upload wait 20 min, TikTok upload wait 20 min, hold 20 min, flush 15 min). Timmy started at 09:04 with too little time left. With the 09:18 fixes the waits should end early, but nothing guarantees it.
- Give each sitting a time budget from the brands still due and the time left in the window, so one brand can never starve the others. Order the brands so the ones that are due first go first.
- Log the budget at the start of each sitting, and why a brand was skipped.
- The 12-20 minute random gap between brands is the owner's decision; keep it.
- This touches `ClipMaker/tools/phone_robot.py` (the scheduler) and `RobotApp/robotapp/sitting.py`. Test with fakes.

## 6. Random Remotion render failures (ClipMaker)
On 2026-12-08 two G2G renders failed in the app with `make-streamer.js:168`; the same render worked by hand, and a third app retry worked. Find the cause (concurrency, timeout, a file lock, two renders at once). Make the app retry a failed render on its own, up to 2 times, and log the real error. Never run a test render while the app renders (`http://localhost:8765/api/state`).

## Done
- Commit by exact path, small Conventional Commits, push to `main`, no AI attribution.
- Update `handoffs/morning-run-2026-12-10.md`. Tell the owner in a few plain lines what works, what you proved on the phone, and anything that needs them.

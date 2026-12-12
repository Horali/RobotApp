# RobotApp decisions

## 2026-12-13: Neon perf stack merged (#2-#10, main `e458bc6`)
- Merged after a supervised real post on the vtubers test accounts (space 11, new code from the PR tip): Instagram 1 Share tap, confirmed in 18 s; YouTube 1 Upload tap, ~30 s; TikTok 1 Post tap, ~94 s (TikTok "done" came from the 100%-no-traffic rule, not a screen). All 3 links new and unique in `robot.db`.
- Dry run (Timmy, space 12) CLEAN 3/3 before the merge. #7-#9 were merged through #10 (closed with a note).
- Main's `0972050` (feed passing as the editor, unproven YouTube You page) conflicted with the stack in `post/tiktok.py` and `post/youtube.py`. Resolution `482236d` keeps main's safety checks plus the stack's fresh reads and return values. Full suite passed. A dry run of the merged code reached Post on YouTube and TikTok (Instagram cut off by a manual stop at 05:59, not a failure).
- Default OFF until each passes a supervised "Run B" post (one gate at a time): `batched_upload_probe`, `skip_screen_check_between_posts`, `fast_upload_watch`, `youtube_chrome_link_fallback` (`robotapp/gates.py`, env `ROBOTAPP_<NAME>=1`). `adb_persistent_socket` stays OFF.
- Known gap: in a space, a link left on the clipboard by an earlier UNSURE post with no URL is not caught on TikTok/YouTube (Instagram's age check catches it).

## 2026-12-13: phone link lessons
- After a reboot or a Wi-Fi change, Wireless debugging turns itself off and port 5555 closes. `wifi_sync.py` only runs at the start of a robot job and needs a live adb link, so it cannot pull back a phone that already left the laptop's network. Fix: USB once, `adb tcpip 5555`, `adb connect <ip>:5555`.
- `doctor.disable_usb_adb_safely()` turns USB debugging off on purpose (stealth). With Wi-Fi debugging also off, nothing can reach the phone. Nothing calls it automatically.
- The vtubers YouTube channel "VTubers Clips" lives under Google account horalixscripts7 (not a "vtubersclips90" entry in the picker).

## Open follow-ups (not started)
- A watcher that keeps the phone on the laptop's Wi-Fi between jobs and reopens 5555 over USB.
- Upload-sandwich browse: mostly the Reels tab (research `docs/research/warmup-recipes-2026.md` says Reels first; the robot scrolls Home only, 2-5 min vs 10-15 min researched). Check the morning window still fits.
- Run B for the 4 gates.

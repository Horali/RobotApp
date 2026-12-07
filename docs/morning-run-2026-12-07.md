# Morning run 2026-12-07: what went wrong and why

Goal of the run: 8 posts (Speed YT/TT/IG in space 10, Timmy YT/TT/IG in space 12, G2G YT/TT in user 0).
Fix task for the next session: `handoffs/morning-run-fixes.md`. Spec for the self-healing rules: `docs/self-healing.md`.

## Timeline (WIB)
- 02:30 No postable clips for Speed and G2G (all accepted clips already posted on every account). Agent made new ones by hand.
- 05:45 `robot_watch`: Chameleon daemon was DOWN again (restarted by the watcher); phone was left in a secondary space (returned to user 0).
- 06:06 Timmy sitting (space 12). YT, TT, IG all "posted, link not readable" -> `unsure_after_post`. Hold 20 min -> `hold timeout`, none live.
- 06:26 The 3 Timmy rows blocked the whole queue until the 20-min `UNSURE_TIMEOUT` set them `failed` (06:53).
- 06:58 Speed sitting (space 10). YT: "YouTube details screen did not appear in 120 s" (failed before Post). TT: unsure, never live.
  IG: stopped by "phone at 46.5 C". The sitting exited 1.
- 07:14 Speed retry: YT and IG posted, live, CR submitted.
- 08:00 G2G (user 0, NO VPN): YT and TT posted and live at the first try.
- 08:39 The 4 stuck posts were still not public; there was no upload notification in user 12. Agent queued different clips on those accounts.
- ~08:55 The 06:2x Timmy IG reel went public by itself (2.5 h late). The tick saw it ("was expired unsure but is live").

## Problems, causes and the self-healing fix each needs
P1. Uploads freeze inside the VPN spaces (Timmy YT/TT/IG, Speed TT). MOST IMPORTANT.
- Facts: every failure was in a VPN space; user 0 (no VPN) posted both at once. The phone's speed meter showed 9-55 KB/s inside
  the spaces during the sittings. The same proxies from the laptop: ~330-770 KB/s down and ~400 KB/s up (`curl` through each proxy).
  Phone Wi-Fi was fine (2.4 GHz, -60 dBm, 144 Mbps, ping 24 ms). CPU 59 C, battery 45.7 C while charging at 100 %.
- Likely causes (not proven, test them in this order):
  a. The robot's `engage` step (about 200-285 s of Shorts/feed watching right after each Post) streams video over the same slow
     VPN and starves the upload in the background.
  b. The next app (TikTok -> IG) and then `leave-space` push the uploading app to the background; Android stops background users,
     so the upload pauses (seen 2026-12-01). The Timmy IG reel finished only after the space ran again later.
  c. sing-box on the phone is slow (CPU heat/throttle, TUN MTU, or UDP/QUIC through a SOCKS proxy).
- Fix: after Post, do NOT engage or switch apps until the app shows the upload is done (TikTok "Posted"/progress gone, IG
  "Posting..." gone, YT upload notification gone). Watch the upload progress (notification or in-app bar) with a timeout scaled to
  file size; keep the space in front while bytes move. Measure VPN throughput at the sitting start (small upload through the space)
  and skip or delay the brand when it is below a floor. Add a test for each.

P2. Link not readable after Post (all 4 stuck posts, plus G2G TikTok again).
- YT: "the video's menu (...) is not on screen" (screen was a loading spinner). IG: "'Profile' is not on screen". TT: no reason.
- G2G TikTok `done` event again carried the YouTube URL of the same sitting (B2 in `handoffs/phone-robot-posting.md`, not fixed).
- Fix: the link is not needed on the phone. Read it on the laptop (yt-dlp / public profile) after the upload finishes; the phone
  step should only confirm "upload done". Never carry a URL from a previous poster into the next `done` event.

P3. One unsure row blocks every brand for 20 min (`phone_posts._out` + `UNSURE_TIMEOUT`).
- Fix: an unsure row must block only its own account, not other brands. Keep looking for its link (profile fallback) for 3 h, and
  mark it posted when found (this part worked for Timmy IG at ~08:55).

P4. The hold (20 min) ended while uploads were stuck; then the space was left, which pauses the upload again (P1b).
- Fix: extend the hold while the upload progress moves; end it early only on "upload done". Report bytes/progress in the beat.

P5. Phone heat stop (46.5 C) while charging at 100 %. Fix: pause charging during sittings if the phone supports it, or cool-down
  waits between apps with the screen off; read the temperature before each app, not only at the start.

P6. Chameleon daemon (38100) was down again before the run (B1). The watcher restarted it at 05:45. Fix: find why it dies at night
  (log the exit reason in CustomBrowser `bridge-supervisor.ts`), and let the watcher run every 5 min all day.

P7. Phone left in a secondary space before the run (warmup or the account-test agent). The watcher fixed it. Fix: every job that
  switches users must `leave-space` in a `finally`.

P8. Views reads failed for Timmy TT `0cbb0a75`, Speed TT `ce811361`, Speed IG `20b3d3fd` ("could not read them on the phone").
  Same slow-VPN cause likely. Fix: read TikTok/IG views on the laptop (yt-dlp) like YouTube does (`_run_youtube_views`).

P9. Tools: `python -m robotapp.cli screen --user 12` crashed in `robotapp/adb.py` `fore_app` (its grep found nothing on this
  build). `screen` takes the phone lock itself, so it fails when a helper holds the lock first. TikTok in space 12 showed
  "display an overlay on the lock screen? DENIED/ALLOW" (not in `popups.json`).

P10. Clip supply (ClipMaker). Speed's campaign allows only 2:56:29-3:04:11 of one VOD; 6 clips now cover most of it. G2G has no
  new VOD since 2026-12-04 and only weak skipped moments (score 4). Fix: the evening warning B7 (no postable clip per account).
  A judge verdict added without a `candidates.json` entry crashed `/api/state` (`KeyError: 'scan_why'` in `tools/ui.py` state());
  make `state()` tolerate a missing `scan_why`.

## Late findings (09:20) - these change P1 and add P11
- P1 cause PROVEN for the "space in the background" part: the 06:20 Timmy TikTok went live at 09:12, exactly when the robot
  opened space 12 again for the new post (the new one went live 09:13). Timmy IG went live ~08:55. The uploads were PAUSED,
  not failed. So the robot must keep the space in front until the upload is done; leaving early pauses it for hours.
- Result: Timmy has 2 TikToks 1 minute apart; Speed TT may get 2 too (the new one ran at 09:19). Late posts miss the
  30-min Content Rewards window (Timmy IG submit `failed`), so a paused upload also loses money.
- Rule for the fix: never re-queue an account whose earlier post is "unsure" on the same day; first bring its space back to the
  front and let the paused upload finish.
P11. Timmy TikTok (`@timmyclips56`) looks shadowbanned and the 24 h check did not see it: 134/140 views on Nov 16-17, then
  0-1 views on every post since Nov 30 (yt-dlp, 2026-12-07). `phone_posts.verdict` said "cleared: a post had 139 views" because
  it uses the best post ever, and the recent TikTok views reads failed on the phone ("could not read them"), so the latest posts
  had no number. Fix: judge on the latest posts only; a failed read is "unknown" (ask/alert), never "cleared"; read TikTok
  views with yt-dlp on the laptop. The agent also turned on `skip_24h_check_until`, which would skip the rest anyway.

## Overrides the agent used today (undo or keep on purpose)
- `ClipMaker/data/phone_robot.json`: `skip_24h_check_until` and `skip_daily_limit_until` = 2026-12-07 10:05 (they expire).
- Accepted by the agent: Timmy `twitch_2945411829|101`, `twitch_2938511694|8`; G2G `twitch_2948508483|201` (judge score 4).
- Added by hand: Speed `Kyv61l2vF6M` ranks 304 and 305 (`candidates.json` + `brands/a271b3cb/judge.json`).
- Speed TikTok ran with `tools/robot_now.py` right after Timmy (user's OK to skip the 30-min brand gap).
- Cancelled the extra Timmy IG row `87739ff7` because the old reel went live late.

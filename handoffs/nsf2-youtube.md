# NSF2 YouTube: seed passes live

Status: waiting
Needs user: Plug in the Infinix phone until battery >= 30% (currently 23% unplugged; startup requires >= 26%) so live YouTube probes yt_fx_7..9 can run.
Updated: 2026-12-16 01:22
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh (subagents allowed; phone single-user)
Touches: none

## Goal and why
The vtubers warmup robot must teach YouTube the niche (Shorts). YouTube seed failed 0/3 twice live on 2026-12-15: the robot found the right channels (hakosbaelz, hololive, hololiveenglish, kosekibijou) but verified 0 watches and watched 0 s ("fewer than three distinct verified seed watches"). Fix it and prove it LIVE: YouTube seed 3/3 (3 distinct verified niche watches per run, 3 runs in a row).

## Cause found (2026-12-15 21:55 + 2026-12-16 01:20, from saved screens, events and playback_evidence)
1. `pm_yt_seed_1840`: old niche check rejected `@hololiveEnglish` Shorts (fixed in `33a39d3`).
2. `pm_yt_seed_1803`: middle/end reads skipped OCR on partly labelled Shorts (`d11536f`), and OCR included watermarks (`OTLO`) or swapped row halves (`c2c311f`).
3. `yt_fx_4`: Transsion USB chooser popped over startup, and `Search filters -> Type -> Channels` Spinner needed a retry (`c2c311f`).
4. `yt_fx_5` (2/3 seed verified on `kosekibijou` + 1 feed watch, 100% niche share, real UI lengths `28s`/`20s`/`28s`): tapped Home-tab videos, aborted chain on Hot Wheels ad, and hit `window_cutoff` on slow feed OCR (fixed in `591acc2`).
5. `yt_fx_6` (2/3 seed verified on `takanashikiara`, 4/4 full Shorts watched with real UI lengths `43s`/`29s`/`25s`/`16s`, 100% niche share, swiped cleanly past Sharpie ad, 10/10 swipes): stopped early because (a) same-creator `#SPONSORED` Short (`F this Pawn!!!! #DD2DA #SPONSORED`) triggered `seed_drift` and YouTube's ticking seekbar fooled `_feed_fingerprint` on a missed swipe, (b) `watch-002` had space-only OCR diff (`IlearnedSPEARFISHINGinBALI` vs `I learned SPEARFISHING in BALI`) and `watch-004` hit a 1-frame black cut at middle, and (c) battery dropped to 24% unplugged (`thermal_pause`). Fixed (a) + `"LIVE"` avatar badge ignore in `d57542e` after merging `origin/explore/niche-seed-feed-2` (`312c46b`) and `origin/explore/nsf2-fixes` (`3a54146`).

## Current state (2026-12-16 01:22)
- Pushed `d57542e` on `explore/nsf2-youtube` (57 targeted tests pass).
- Phone is at 23% battery (unplugged, 37.9 C), below the 26% hard start limit. `yt_fx_7` is queued locally to run automatically once battery >= 30%, temp < 42.5 C, and no higher-priority probe runs.

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2-yt`, branch `explore/nsf2-youtube` (made from `explore/niche-seed-feed-2`). Commit small, push often.
- Two other threads run now: niche detection (`RobotApp-nsf2`, edits `creators.py`, `niche_extract.py`, brand data, niche hooks) and NSF2 fixes (`RobotApp-nsf2-fix`, edits watch time, feed refresh, feed phase, writes, TikTok and Instagram). Edit only YouTube code (`robotapp/warmup/youtube.py`, YouTube parts of `nichebench.py`) where you can. Merge `explore/niche-seed-feed-2` and `explore/nsf2-fixes` into your branch before each live probe, and fix conflicts.
- Write this task file in the main checkout `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/nsf2-youtube.md`).

## Saved evidence (read first)
`C:\Users\child\PROJECTS\RobotApp-nsf2\data\nichebench\`: `20261215-180353-724659-youtube-pm_yt_seed_1803`, `20261215-184019-773482-youtube-pm_yt_seed_1840` (both 0 verified), older `*-youtube-nsf2_yt_pre3..pre6`. Each has `events.json`, `report.json`, `screen-*.json`, maybe `playback_evidence.json` and `playback_crops/`. Live log: `...\data\nichebench\pm-live-log.md`.

## How to work (owner rules)
- Do NOT use subagents. Do every step yourself.
- First find the cause from the saved screens and events: why does a found channel give 0 verified watches (no Short opened? playback proof fails? wrong surface?). Write the cause in this file.
- Then LIVE FIRST: small code change, ONE small unit test, live probe, log. No big test suites, no fake phones.
- Watch rule (owner): read the real Short length, then watch a random 70-130% of it (the fix thread builds this for all apps; reuse it after you merge).
- vtubers (Android user 11) is a TEST brand: no search, write or session caps; account risk accepted.
- Phone: one user at a time. The NSF2 fixes thread has priority. Before a probe, check that no probe runs (`data/nichebench/status.json` in `RobotApp-nsf2`, `RobotApp-nsf2-fix` and `RobotApp-nsf2-yt`, and `adb shell ps` for nichebench). If busy, work on the code and try again later.

## Live probe command
Base Python 3.12 `-B` (the venv Python gives "Access denied"), env `PYTHONPATH=C:\Users\child\PROJECTS\RobotApp-nsf2-yt;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`, `NSF2_MAX_START_C=43`:
`tools/nichebench.py --live yt --vtubers-build-probe --verified-mdns --minutes 12 --sample-feed 10 --allow-writes --label yt_fx_1`. Phone: Infinix, serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`. Never touch `192.168.1.67:39349`.

## Hard rules
Never press Post/Share/Upload/Download. Never type passwords or codes. Never solve a CAPTCHA. Never uninstall or clear app data. Never touch User 0, the Samsung or GTA 6 Clips. Heat: start under 43 C, stop at 45 C. No phone use 05:30-10:00 WIB. Phone locked: wait. Never create `window_override.json`. Do not loosen gates or is_niche. No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Done when
YouTube seed passes 3/3 live with real watch times. Report to Queen Hora. Same failure 5 times in a row: stop and report.

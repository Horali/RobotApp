# NSF2 YouTube: seed passes live

Status: active
Needs user: no
Updated: 2026-12-16 01:02
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh (subagents allowed; phone single-user)
Touches: none

## Goal and why
The vtubers warmup robot must teach YouTube the niche (Shorts). YouTube seed failed 0/3 twice live on 2026-12-15: the robot found the right channels (hakosbaelz, hololive, hololiveenglish, kosekibijou) but verified 0 watches and watched 0 s ("fewer than three distinct verified seed watches"). Fix it and prove it LIVE: YouTube seed 3/3 (3 distinct verified niche watches per run, 3 runs in a row).

## Cause found (2026-12-15 21:55 + 2026-12-16 01:00, from saved screens, events and playback_evidence)
1. Run `pm_yt_seed_1840`: old niche check rejected Shorts from `@hololiveEnglish` (fixed by `33a39d3`).
2. Run `pm_yt_seed_1803`: middle/end reads skipped OCR on partly labelled Shorts (`d11536f`), and OCR could include watermarks (`OTLO`) or swap row halves (`c2c311f`).
3. Run `yt_fx_4` (00:12, `search_ok=false`): Transsion USB charging chooser popped over startup, and `Search filters -> Type -> Channels` Spinner needed a retry (`c2c311f`).
4. Run `yt_fx_5` (00:38, FIRST LIVE VERIFIED WATCHES: 2/3 seed verified on `kosekibijou` with real UI lengths `28s`/`20s`/`28s` + 1 verified feed watch on `@PebbleSonaa`, 100% niche share): failed `window_cutoff` and stopped at 2/3 because (a) `_watch_seed_channel_long_session` did not verify `Shorts` tab stayed selected and `_channel_shorts_tiles` tapped 3h/4h Home-tab video cards (`115s` wasted + minimized player), (b) one in-feed Sponsored Shorts ad (`Hot Wheels`) aborted the whole Shorts chain, (c) 1-char Korean OCR jitter at middle (`#OlO|2IAI` vs `#OlO|2II`) dropped watch 2, and (d) `sample_probe_feed` started a slow YouTube OCR watch with <30s left and hit `window_cutoff`. Fixed (a), (b), (d) in `591acc2`.

## Current state (2026-12-16 01:02)
- Pushed `591acc2` on `explore/nsf2-youtube` (51 targeted tests pass).
- Queuing live probe `yt_fx_6` (yields to higher-priority fixes thread probe `fx_b5_tt_10_4`; phone unplugged at 34% battery / 41.0 C).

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

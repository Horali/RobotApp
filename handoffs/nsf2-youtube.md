# NSF2 YouTube: seed passes live

Status: waiting
Needs user: Release the `owner-hora` phone lock (held until 2026-12-16 10:00 WIB) when ready for run 3/3 (`yt_fx_10`).
Updated: 2026-12-16 02:18
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh (subagents allowed; phone single-user)
Touches: none

## Goal and why
The vtubers warmup robot must teach YouTube the niche (Shorts). YouTube seed failed 0/3 twice live on 2026-12-15: the robot found the right channels (hakosbaelz, hololive, hololiveenglish, kosekibijou) but verified 0 watches and watched 0 s ("fewer than three distinct verified seed watches"). Fix it and prove it LIVE: YouTube seed 3/3 (3 distinct verified niche watches per run, 3 runs in a row).

## Cause found (2026-12-15 21:55 + 2026-12-16 02:00, from saved screens, events and playback_evidence)
1. `pm_yt_seed_1840`: old niche check rejected `@hololiveEnglish` Shorts (fixed in `33a39d3`).
2. `pm_yt_seed_1803`: middle/end reads skipped OCR on partly labelled Shorts (`d11536f`), and OCR included watermarks (`OTLO`) or swapped row halves (`c2c311f`).
3. `yt_fx_4`: Transsion USB chooser popped over startup, and `Search filters -> Type -> Channels` Spinner needed a retry (`c2c311f`).
4. `yt_fx_5` (2/3 verified): tapped Home-tab videos, aborted chain on Hot Wheels ad, hit `window_cutoff` on slow feed OCR (fixed in `591acc2`).
5. `yt_fx_6` (2/3 verified): `#SPONSORED` Short triggered `seed_drift` and YouTube's ticking seekbar fooled `_feed_fingerprint` on a missed swipe (fixed in `d57542e`); stopped on unplugged 24% battery.

## Live proof streak (target: 3/3 in a row)
1. **PASS 1/3 — `yt_fx_7`** (`20261216-014805-092112-youtube-yt_fx_7`, `d57542e`): `seed_ok=true`, `passed=true`, **4 verified seed watches** on `hololiveenglish`, `123.6s` niche watch (`100%` share), `len_from_ui=4`, `feed_refreshed=true`, `7` feed items, `5/5` stuck swipes recovered, `0` VPN drops.
2. **PASS 2/3 — `yt_fx_8`** (`20261216-020156-341179-youtube-yt_fx_8`, `1732675`): `seed_ok=true`, `passed=true`, **5 verified seed watches** on `hololiveenglish`, `181.7s` niche watch (`100%` share), `len_from_ui=6`, `avg_pct=0.963`, `feed_refreshed=true`, `3` feed items, `0` VPN drops.
3. **Run 3/3 waiting**: `yt_fx_9` stopped cleanly before touching the phone (`LockHeld` by `owner-hora` until `2026-12-16 10:00 WIB`).

## Current state (2026-12-16 02:21)
- Branch `explore/nsf2-youtube` (`0450b43`) is pushed and merged cleanly with latest `origin/explore/niche-seed-feed-2` and `origin/explore/nsf2-fixes` (`4d2f3cb`); 130 targeted tests pass.
- Waiting on `owner-hora` phone lock (zero phone/adb touches); ready to run `yt_fx_10` once PM confirms phone is free to complete 3/3 live.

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

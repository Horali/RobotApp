# NSF2 YouTube: seed passes live

Status: active
Needs user: no
Updated: 2026-12-16 12:22
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh (subagents allowed; phone single-user)
Touches: none

## Goal and why
The vtubers warmup robot must teach YouTube the niche (Shorts). YouTube seed failed 0/3 twice live on 2026-12-15: the robot found the right channels (hakosbaelz, hololive, hololiveenglish, kosekibijou) but verified 0 watches and watched 0 s ("fewer than three distinct verified seed watches"). Fix it and prove it LIVE: YouTube seed 3/3 (3 distinct verified niche watches per run, 3 runs in a row).

## Cause found (2026-12-15 21:55 + 2026-12-16 12:20, from saved screens, events and playback_evidence)
1. `pm_yt_seed_1840` / `1803`: old niche check (`33a39d3`), skipped OCR (`d11536f`), watermark/row-swap jitter (`c2c311f`).
2. `yt_fx_4` / `5` / `6`: USB chooser & sticky Channels Spinner (`c2c311f`), Home video taps / ad abort / feed deadline (`591acc2`), `#SPONSORED` drift & ticking seekbar fingerprint (`d57542e`).
3. `yt_fx_11`: YouTube dropped `-EN` from `Ch. hololive` titles; bottom Sponsored card dropped rows above it; `GuardedScreen.tap_xy` refused OCR `Subscribe` without fresh OCR re-check (`59254f1`).
4. `yt_fx_12` (2/3 verified): USB reconnect popped `Your Phone Is Charging`, pushing YouTube into PiP over `sing-box`/Launcher (`5dcfadf`).
5. `yt_fx_13` (2/3 verified): full-frame RapidOCR + 60s double `tail_s` (`1d909c8`/`a86ec4a` cropped Shorts OCR to 40–94%, 4 ONNX threads, 5–15s tail).
6. `yt_fx_15` (2/2 verified, only 2 Shorts fit in 440s): `watch_slice_loop` called `U2Screen.detach()` at watch start even while `PlaybackProofObserver` needed `screen.elements()` 5s later for `middle`, burning 30–45s per clip on u2 re-attach + starting hot at 41.2 C. Fixed by skipping `detach()` while `_playback_proof_active` is True (production stealth unchanged) and cooling below 40.5 C before starting.

## Live proof streak (target: 3/3 in a row)
1. Prior pass: `yt_fx_14` (`20261216-112527-902364-youtube-yt_fx_14`): **4 distinct verified** (`124.2s`, `100%` share, `0` cleanup errors).
2. Fresh 3/3 streak starts now with the mid-watch detach fix: queuing `yt_fx_16`, `yt_fx_17`, `yt_fx_18`.

## Current state (2026-12-16 12:22)
- Branch `explore/nsf2-youtube` has the `playback_proof` detach fix tested (64/64 pass) and pushed to `Horali`.
- Queuing `yt_fx_16` behind `NSF2 fixes`'s `fx_done_tt_3b`.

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

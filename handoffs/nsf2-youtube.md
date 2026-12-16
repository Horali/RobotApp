# NSF2 YouTube: seed passes live

Status: active
Needs user: no
Updated: 2026-12-16 20:21
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh (phone single-user)
Touches: none

## Goal and why
The vtubers warmup robot must teach YouTube the niche (Shorts). YouTube seed failed 0/3 twice live on 2026-12-15: the robot found the right channels (hakosbaelz, hololive, hololiveenglish, kosekibijou) but verified 0 watches and watched 0 s ("fewer than three distinct verified seed watches"). Fix it and prove it LIVE: YouTube seed 3/3 (3 distinct verified niche watches per run, 3 runs in a row).

## Cause found (2026-12-15 21:55 + 2026-12-16 13:40, from saved screens, events and playback_evidence)
1. `pm_yt_seed_1840` / `1803` & `yt_fx_4..6`: old niche check (`33a39d3`), skipped OCR (`d11536f`), watermark/row-swap & Spinner (`c2c311f`), Home video/ad/feed deadline (`591acc2`), `#SPONSORED`/seekbar fingerprint (`d57542e`).
2. `yt_fx_11` / `12` / `13`: `-EN`-dropped `Ch. hololive` titles + OCR `GuardedScreen` re-check (`59254f1`), USB/PiP/SFA/Launcher self-healing (`5dcfadf`), 40–94% Shorts OCR crop + 4 ONNX threads + 5–15s tail (`1d909c8`/`a86ec4a`).
3. `yt_fx_15` / `16`: mid-watch `U2Screen.detach()` stalled `PlaybackProofObserver` 30–45s/clip (`efec4c6`); hot start (>40 C) throttled dumps & opened Recents before OCR (`07a7fbc` + cool <38.5 C).
4. `yt_fx_19` (seed verified **7/9**): organic caption `"mr puzzles..."` false-triggered `CAPTCHA_WORDS` (`7b3147e`).
5. `yt_fx_22` (`kosekibijou`): `scale=0.65` blurred OCR text/spaces and punctuation jittered (`1a239ed`: `scale=1.0` + `_canonicalize_ocr_shorts_caption`).
6. `yt_fx_23`: `More options` landed in GMS `Help` (`84f3005`). `yt_fx_25`/`29`: User 0 low-RAM bloat (76 MB free; 42 junk User 0 pkgs removed by PM at 18:34) triggered `"Process system isn't responding"` during typing -> `FastInputIME` `send_keys` hung >30s (`b3dbe8d`: keep ANR dismiss + atomic `set_text` retry across apps + YT recent suggestion fallback).

## Live proof streak (target: 3/3 in a row, branch `5e4385d`)
1. Prior clean pass on `5e4385d`: `yt_fx_31` **PASS** (`kosekibijou`, 3/7 verified). `yt_fx_32` (`hololiveenglish`, 3/7 verified) and `yt_fx_33` hit external `main_busy` from `ClipMaker-brandfiles` `pytest` writing `RobotApp/data/status.json`.
2. **Run 1/3 (`yt_fx_34`) — PASS** (`kosekibijou`, 3 distinct verified seed watches / 5 watched, `95.8s` verified / `183.5s` runner, `100%` verified share, `len_from_ui=5`, `avg_pct=0.754`, `feed_refreshed=true`, `1/1` stuck-swipe recovery, `0` VPN drops, `0` ANR, `0` cleanup errors).
3. Next: run `yt_fx_35` (2/3) now, then `yt_fx_36` (3/3).

## Current state (2026-12-16 20:21)
- Branch `explore/nsf2-youtube` (`5e4385d`) is clean, 0 peer commits ahead, pushed to `Horali`.
- `yt_fx_34` passed (1/3) cleanly with zero ANR; queuing `yt_fx_35` (2/3) via `data/run_yt_probe.ps1` (waits `< 39.2 C`, lock free, no `ClipMaker` pytest; Infinix sleeping at `39.9 C`, `64%` battery).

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

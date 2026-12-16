# NSF2 fixes: watch behavior and live passes

Status: waiting
Needs user: Log TikTok @vtubersclips70 back in on User 11 if another TikTok live probe is needed (showed 'Welcome back / Log in' at 00:21 WIB)
Updated: 2026-12-17 00:24
Agent: T3 Code, Antigravity ULTRA 2 Gemini 4 Neon (no subagents; phone released)
Touches: none

## Goal and why
The vtubers warmup robot must teach TikTok, Instagram and YouTube the niche. The 2026-12-15 live loop (17:22-19:23, 15 probes) and Queen Hora's phone review found the problems below. Fix them and prove each fix LIVE on the phone. Live log: `C:\Users\child\PROJECTS\RobotApp-nsf2\data\nichebench\pm-live-log.md`. Branch notes: `C:\Users\child\PROJECTS\RobotApp-nsf2\handoffs\niche-seed-feed-2.md`.

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2-fix`, branch `explore/nsf2-fixes` (made from `explore/niche-seed-feed-2`). Commit small, push often.
- A second thread (niche detection, `handoffs/niche-text-match.md`) works in `RobotApp-nsf2` on `explore/niche-seed-feed-2` and edits `creators.py`, `niche_extract.py`, brand data and the niche hooks in the runners. Do not edit `creators.py`, `niche_extract.py` or brand data. Keep runner edits small. Merge `explore/niche-seed-feed-2` into your branch before each batch, and fix conflicts.
- Write this task file in the main checkout `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/nsf2-fixes.md`).

## How to work (owner rules)
- Do NOT use subagents. Never call `invoke_subagent`. Do every step yourself.
- LIVE FIRST. Per fix: small code change, ONE small unit test, then a live probe on vtubers, then log the result. No big test suites, no fake phones.
- vtubers (Android user 11) is a TEST brand: no search, write or session caps; account risk accepted. Other brands keep every limit.
- Phone: one user at a time. Before a probe, check that no other probe runs (`data/nichebench/status.json` in both worktrees, and `adb shell ps` for a running nichebench). You have priority; the niche thread waits for you.

## Fix list (in order)
Batch A:
1. Niche watch time: read the real reel/Short length (UI label, progress bar, or detect the replay loop), then watch a random 70-130% of it, on TT, IG and YT. Today `len_src="typical"` gives a fixed guess (IG 34.0 s, TT 38.0 s; `base.py begin_item`).
2. Refresh the feed after the searches, before the feed phase (TT: tap Home again; IG: re-tap Reels; YT: re-tap Shorts).
3. Feed phase: stop and watch (rule 1) every feed item that is niche; skip off-niche fast. Today `nichebench.sample_probe_feed` swipes past all items.
4. Run probes with `--allow-writes`; check that likes and follows really happen on niche items (check the write rules in `base.py`).
Batch B:
5. TikTok seed: reach 10 verified niche watches per search (today 3, cut by the time limit).
6. Instagram search-stream: 0 verified watches twice; find out why and fix.
Batch C (only if it happens again): account_guard (TT 17:53), cleanup error (TT 18:49), adb RemoteDisconnected (TT 19:12), VPN drops.
Batch C also (check in your live logs, fix if seen again): IG seed 0 verified watches (2 tries before the 19:01 pass); reels skipped because playback was not confirmed (1 in pm_ig_seed_1901); TT `search_stream_drift` (pm_tt_stream_1912).
YouTube is NOT yours: a third thread (`handoffs/nsf2-youtube.md`, worktree `RobotApp-nsf2-yt`) fixes it and will merge your branch. It waits for the phone; you keep priority.

## Live probe command
Base Python 3.12 `-B` (the venv Python gives "Access denied"), env `PYTHONPATH=C:\Users\child\PROJECTS\RobotApp-nsf2-fix;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`, `NSF2_MAX_START_C=43`:
`tools/nichebench.py --live ig --vtubers-build-probe --verified-mdns --minutes 12 --sample-feed 10 --allow-writes --label fx_ig_1` (add `--search-stream` for stream; `tt`/`yt` for other apps). Phone: Infinix, serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`. Never touch `192.168.1.67:39349`.

## Hard rules
Never press Post/Share/Upload/Download. Never type passwords or codes. Never solve a CAPTCHA. Never uninstall or clear app data. Never touch User 0, the Samsung or GTA 6 Clips. Heat: start under 43 C, stop at 45 C. No phone use 05:30-10:00 WIB. Phone locked: wait. Never create `window_override.json`. Do not loosen gates or is_niche. No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Progress (Batch A Steps 1-4 complete, live-proven on IG & TT)
- Fix 1 (`b559bb6`): `clip_length.py`, 70-130% watch (`base.py`), IG Reels-tab/tile fix. Live IG `fx_a1_ig_5`: 3/3 (`23.94s`, `30.11s`, `33.92s`).
- Fix 2 (`1aa050b`): `refresh_feed_tab`, seed-reserve transition, TT/IG profile-tap retry, `:id/dvc` filter. Live TT `fx_a2_tt_3`: 2/2, `feed_refreshed=True`.
- Fix 3 (`0a75160`): niche feed watch & fast off-niche skip (`nichebench.py`). Live IG `fx_a3_ig`: 2/2 loop, 6/6 off skipped.
- Fix 4 (`c5ed7c2`): `niche_writes.py`, vtubers cap lift, IG/TT/probe write hooks. Live IG `fx_a4_ig_2` & TT `fx_a4_tt`: PASS (`seed_ok=True`, real likes/follows).
- Merge (`eed7506`) + test alignment (`7e7bae4`): merged `origin/explore/niche-seed-feed-2`.
- Fix 6 (`86e0be6`): IG `For you` / `Features` search-stream grid, swipe-creator match, settle check, `_feed_fingerprint` volatile filter. Live IG `fx_b6_ig_stream_2` (`allow-writes`): PASS (`search_stream_ok=True`, 7 verified watches, loops `17.0-28.4s`, watch `19.8-45.5s`, 5 likes).
- Fix 5 (`8baabc1`, `9e9ce75`): TikTok `:id/vxb` seekbar length, wall-clock loop, `"Ad"` filter, human player swipe, long-session `stable_watch_id` dedup, feed `window_cutoff` guard. Live TT `fx_b5_tt_10_7` (`allow-writes`): **PASS 10/10** (`seed_ok=True`, `10.0` verified watches/search on `@fbkfoxhololive`, `0` unverified/dups, `feed_refreshed=True`, `2/6` organic VTuber feed hits watched, 4/4 off skipped, 3 likes, 1 follow, `98.6%` niche share). **Batch B complete.**
- Batch C (`746c217`..`4d19ce4`): TT account guard, `u2` rebind, IG lookalike fallback + comments-sheet back-out, `refresh_feed_tab` back-out, PiP dismissal, clip-length wrap reset + 85s cap, VPN resume/startup retry, merged `niche-seed-feed-2`.
- Cycle 10 review fixes (`781fe0d`, `0edc2d8`, `db8b175`, `cdc1dd5`, `30e2e7d`): closed `C-C10-1`, `H-C10-1`, `H-C10-2`, `H-C10-7`, `C-C3-1`, `C-C3-2`, `H-C3-2`, `H-N2`, `H-N11`, `C1` `tap_xy` no-retry, `M-C10-1`, `M-C10-2`, `H5` live-write bounds refresh (`30e2e7d`, 24/24 targeted pass), and all 13 `nsf2-fixes` test failures (full pytest on `cdc1dd5`: `2,069 passed, 3 failed`, `0` `nsf2-fixes` failures).
- **Post-C10 live probes (`--allow-writes`, phone released for `image check`)**:
  - **Instagram `fx_c10_ig_2` — PASS (`rc=0`)**: 5 verified seed watches on `@pavoliareine`, `100%` share, `feed_refreshed=True`, `2/7` organic VTuber feed hits watched (`progress_bar` `26.4s`/`36.9s`), 5 likes, 2 follows, `0` VPN drops.
  - **TikTok `fx_c10_tt_2` + `fx_c10_tt_3`**: `fx_c10_tt_2` verified **9/9** seed watches (`@nekomataokayu_hololive` + `@suisei_hosimati_hololive`, `293.3s`, `100%` share, `feed_refreshed=True`, 3 likes, 1 follow, `0` VPN drops), then caught `H5` (108px right-rail shift on `elBilly007` -> `write_guard`), fixed + tested in `30e2e7d`. Retry `fx_c10_tt_3` stopped on TikTok logged-out `"Welcome back / vtubersclips70 / Log in"` screen (hard rule: never auto-login).
- **Prior 3/3 Done-when passes**: IG 3/3 (`fx_done_ig_1`, `fx_done_ig_2b`, `fx_done_ig_3b`) + TT 3/3 (`fx_b5_tt_10_7` 10/10, `fx_done_tt_1`, `fx_done_tt_2`, `fx_done_tt_3d`). Branch `explore/nsf2-fixes` clean & pushed at `30e2e7d`.

## Done when
Batch A works live (the watch times vary, the feed refreshes, niche feed items get watched, and likes or follows happen), Instagram seed passes 3/3 live, then TikTok seed 3/3. Report to Queen Hora after each batch. Same failure 5 times in a row: stop and report.

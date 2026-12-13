# Warmup seed and steer (exploration, [SST])

Status: active
Needs user: no
Updated: 2026-12-14 00:16
Agent: T3 Code, Gemini Orchestrator (Neon), 8c9db7b0
Touches: ClipMaker (read-only)

## Goal and why
Turn a fresh `vtubers` (`a3fbbea9`, User 11) feed into >=70% niche via never-failing seed-and-steer (`docs/briefs/warmup-fix-s3-goal-prompt.md`).
Targets: >=95% search across multi-day live runs (0 wrong profiles, TT 0 misses/30), >=70% niche in next 20 items (live only), replays 9/9, seed <=6 min (live only).

## Safety & owner exception (2026-12-13 ~22:40 WIB)
- **Owner exception applied cleanly:** Queen Hora ordered Night 1 live `vtubers` (User 11) runs immediately before `00:00 WIB` via warmup-only `%LOCALAPPDATA%\PhoneLock\window_override.json` (`warmup`: `2026-12-13T22:40`..`2026-12-14T04:55 WIB`), never touching posting windows, and deleted at `00:14:51 WIB` right after runs finished.
- `ClipMaker/data/robot_pause.json` pauses `vtubers` until `2026-12-14T05:00 WIB` (1 session/night respected). Max 6 live searches/app/WIB day (`>=20 min` gap). IG `#11` paused OFF.

## Current state (Night 1 live done)
- Branch `explore/warmup-seed-steer` (`RobotApp-sst`, latest commit `82edd46` + report update, PR `#12` open/unmerged); `79/79` targeted tests PASS (`test_warmup_search_replay`, `test_seedbench`, `test_window`).
- **Pre-flight YT check (`ui_probe --apps yt "--yt-queries= "`, `97%`, `39.8C`):** signed in as `VTubers Clips`, `0` sign-in blocks.
- **Live Night 1 (`seedbench --mode history` `20261214-001457`):**
  - **TikTok Day 1 (`1092.36s`, 0 writes, `97%`, `38.1C`):** Search **`100%`** (`@suisei_hosimati_hololive`, `0` wrong, `0` btn_miss), **`3`** full seed watches in **`2.47 min`** (LIVE PASS `<=6m`), next-20 feed **`0.00%`** (`0/20`; item `#46` `#hololive` matched later).
  - **YouTube Day 1 (`879.89s`, 0 writes, `92%`, `38.7C`):** Search **`0.00%`** (`0` wrong, `0` seed, `0.43 min`), feed **`0.00%`** (`0/20`). Root cause captured in `live_20261213-235404_youtube_02_seed_profile.xml`: opened verified `hololive ホロライブ - VTuber Group` (`2.99M`), but YouTube Litho header hides `@hololive`, so `extract_youtube_handle` returned `None`. Also Shorts `desc` uses `Go to channel @handle` + playback timer (`feed_niche_% = 0/20`).
  - **Instagram:** `0` runs (paused `#11`). Phone idle & cool by `00:15 WIB`.

## Next steps
1. Fix `youtube.py` on `explore/warmup-seed-steer` (+ replay tests using real `live_20261213-235404_youtube_*` XMLs): verify verified channel display title/query when `@handle` is hidden on YouTube channel header, fix Shorts `Go to channel @handle` + timer stripping in `_extract_shorts_meta` & dedup, and skip re-search loops when initial seed failed or spacing blocks them.
2. Night 2 (`00:00-04:55 WIB` or Day-2 plan): run 1 live TikTok & 1 live YouTube `seedbench --mode live --n 1` on `vtubers`, track next-20 feed niche trajectory (`>=70%`), and add verified fan-page handles once live-checked.

## Decisions and lessons
- Warmup-only `window_override.json['warmup']` lets `robotapp.window` honor owner warmup exceptions without changing `window_override(day)` or posting guards.
- Real live YT channel pages verify by `Verified` header display title when `@handle` is absent; Shorts `desc` holds `Go to channel @handle` + duration timer.
- `RobotApp/.venv` runs Low-IL: use real `LOCALAPPDATA` on live phone runs, `sst-tmp` `LOCALAPPDATA` only for offline pytest.

## Where to look
- `RobotApp-sst/docs/warmup-seed-steer-report.md`, `data/sst-tmp/seedbench_history_20261213.txt`, `data/sst-tmp/warmup_search/live_20261213-*`, `data/sst-tmp/seedbench/{20261213-232621_tiktok,20261213-235345_youtube}_captions.jsonl`.

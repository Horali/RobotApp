# Warmup Seed and Steer Exploration Report ([SST])

Branch: `explore/warmup-seed-steer` (worktree `C:\Users\child\PROJECTS\RobotApp-sst`, from `origin/main` `32ef1a2`)  
Brand: `vtubers` (`a3fbbea9b9fb493bb1473577aa94ad95`), Android User `11` only  
Frozen `niche_terms('vtubers')` SHA-256: `cb07e085f5725c6c3542f97bb4b6f772261b0f4522af91c8cbcd2de31a08ff36`  
Draft Exploration PR: https://github.com/Horali/RobotApp/pull/12  
Commits: `30f6499`, `9ddeb8b`, `fe345e6`, `a0cfac4`, `8a53621`, `a0d627f`, `ae9d02c`, `834dbdf`, `6a640d3`, `82edd46` (plus main-branch handoffs `767486f`, `57fde11`, `634640f`, `4ea62e6`)

## 1. Summary

Offline seed-and-steer passes the unit tests and offline replay suite across Instagram, TikTok, and YouTube.  
Target `2` (next-20 feed niche %) and Target `4` (seed phase time) ONLY count from **LIVE** runs, because offline feed items come from deterministic fixtures and `14` of the `20` baseline XMLs are reconstructed.  
**Live Night 1 (`2026-12-13 ~23:25 to 2026-12-14 00:14 WIB`, owner exception via scoped warmup-only `window_override.json`, removed right after run):**
- **TikTok (`vtubersclips70`, Day 1, 0 writes):** Search **`100.00%`** (`@suisei_hosimati_hololive`), `0` wrong profiles, `0` button misses, `3` full seed watches in **`2.47 min`** (**Target 4 LIVE PASS <= 6.0 min**), **`0.00%`** (`0/20`) in the first `20` scored cold-start FYP items (item `#46` out of `50` matched `#kosekibijou #hololive`).
- **YouTube (`VTubers Clips`, Day 1, 0 writes):** Signed in with `0` dialogs (`ui_probe` check passed at `97%`, `39.8°C`). Search **`0.00%`**: `_seed_channel` tapped `Go to channel hololive ホロライブ - VTuber Group` and opened the real verified channel (`2.99M subscribers`), then backed out (`wrong channel None`) because YouTube's Litho channel header hides `@hololive`. Feed **`0.00%`** (`0/20`).
- **Instagram (`499b269e`):** **Paused on checkpoint `#11`** (kept OFF).

## 2. Offline Baseline vs Post-Phase-6 Results

Command: `python -m robotapp.warmup.seedbench --app all --mode offline --n <N>`

| App | Stage (Run ID, N) | Search % | Wrong Profile | TT Btn Miss | Seed Full | Next-20 Feed Niche % | Seed Phase | Replays |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Instagram | Baseline (`20261213-184338`, `n=5`) | `0.00%` | `0` | `-` | `0.00` | `15.00%` (15/100) | `5.85 min` | `1/2` |
| Instagram | Post-Phase-6 (`20261213-191635`, `n=20`) | `100.00%` | `0` | `0` | `3.45` | `79.50%` (400 items) | `2.24 min` | `2/2` |
| TikTok | Baseline (`20261213-184338`, `n=5`) | `0.00%` | `0` | `0` | `0.00` | `20.00%` (12/60) | `3.53 min` | `3/6` |
| TikTok | Post-Phase-6 (`20261213-191635`, `n=20`) | `100.00%` | `0` | `0` | `3.50` | `82.50%` (400 items) | `2.39 min` | `6/6` |
| YouTube | Baseline (`20261213-184338`, `n=5`) | `0.00%` | `0` | `-` | `0.00` | `16.00%` (16/100) | `15.32 min` | `0/1` |
| YouTube | Post-Phase-6 (`20261213-191635`, `n=20`) | `100.00%` | `0` | `0` | `4.00` | `81.00%` (400 items) | `2.65 min` | `1/1` |

Post-Phase-6 targeted warmup suite (`7` files): **`97` passing tests** (`6a640d3`: `101` passed; `82edd46`: **`79` passed in `20.03s`**; Night 1 post-mortem fix: **`105 passed in 26.91s`** across `test_warmup_search_replay.py`, `test_seedbench.py`, `test_window.py`, `test_warmup_flows.py`).  
Full `pytest -q` suite at `a0d627f` (`9m57s`): exited `0` (`834` dot markers at `[100%]`, log `data/sst-tmp/full_pytest_phase6.log`).

## 2b. Live Night 1 Results (`2026-12-13`, Owner Exception)

Owner exception (`2026-12-13 ~22:40 WIB`): authorized immediate Day-1 `vtubers` (User `11`) live runs using a warmup-only `%LOCALAPPDATA%\PhoneLock\window_override.json` (`warmup.start = 2026-12-13T22:40:00+07:00`, `warmup.until = 2026-12-14T04:55:00+07:00`), verified never to affect posting (`window_override()` unaffected), and deleted immediately at `00:14:51 WIB` once both runs finished.

Command: `python -m robotapp.warmup.seedbench --app all --mode history` (`20261214-001457`, Infinix `192.168.1.8:36377`, User `11`)

| App | Live Runs | Search % | Wrong Profile | TT Btn Miss | Seed Full | Next-20 Feed Niche % | Seed Phase | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Instagram | `0` | `0.00%` | `0` | `-` | `0.00` | `0.00%` (`0` items) | `0.00 min` | Paused on checkpoint `#11`; kept OFF. |
| TikTok | `1` | `100.00%` | `0` | `0` | `3.00` | `0.00%` (`0/20` items) | `2.47 min` | Opened `@suisei_hosimati_hololive`; `1/50` late item `#46` (`#hololive`); `1092.36s` watch. |
| YouTube | `1` | `0.00%` | `0` | `-` | `0.00` | `0.00%` (`0/20` items) | `0.43 min` | Opened verified `hololive ホロライブ - VTuber Group`, backed out on `None` handle (`879.89s` watch). |

**Live root causes uncovered (captured XMLs & events):**
- **YouTube hidden `@handle` on channel header (`live_20261213-235404_youtube_02_seed_profile.xml`):** Tapping `Go to channel hololive ホロライブ - VTuber Group` opened the real verified official channel (`2.99 million subscribers, 2.1K videos`), but YouTube's Litho header omits `@hololive`, showing only display title `"hololive ホロライブ - VTuber Group, Verified"` and `"Subscribe to hololive ホロライブ - VTuber Group."`, so `extract_youtube_handle()` returned `None`.
- **YouTube Shorts metadata & post-miss search (`live_20261213-235404_youtube_04_feed_item.xml`):** Shorts puts `'Go to channel @handle'` (not starting with `@`) and `'Subscribe to @handle.'` in `content-desc`, places the title at `y <= 0.92 * h` (`2094/2340`), and includes seekbar timer text `'0 minutes 30 seconds of 2 minutes 10 seconds'`.
- **Night 1 YouTube post-mortem fix (offline only, pending Night 2 live verification):** Added `_match_hidden_handle_channel()` for verified Litho channel headers, updated `_extract_shorts_meta()` for `Go to channel @handle`, `0.92 * h` viewport bounds, and timer filtering, and gated `_run_search_query()` with `live_search_allowed` (verified by `105` passing pytest cases including real `yt_channel_hololive_live.xml` and `yt_shorts_live.xml` fixtures; zero phone calls run after Night 1).

## 3. Target-by-Target Scorecard

| Target | Offline Status | Live Status | Real Floor / Blocker |
| --- | --- | --- | --- |
| 1. Search >= 95% (20 runs/app multi-day), 0 wrong profiles, TT 0 misses in 30 tries | **offline only** (`100.00%`, `0` wrong, `0/30` TT misses) | **PARTIAL LIVE (1 night)**: TT `1/1` (`100.00%`, `0` wrong, `0` miss); YT `0/1` (`0` wrong); IG paused `#11` | YT Litho profile hides `@handle` on channel page (`hololive ホロライブ - VTuber Group, Verified`); multi-day `20`-run floor (`<=6/day`) continues next nights. |
| 2. Next-20 feed niche >= 70% after 1 seed-and-steer session (LIVE only counts) | **offline only** (fixture feed: IG `79.50%`, TT `82.50%`, YT `81.00%`) | **NOT MET NIGHT 1 LIVE**: TT `0.00%` (`0/20`, `#46` `#hololive`), YT `0.00%` (`0/20`), IG paused | Day-1 `0`-write seed moved TT only to item `#46`; YT failed seed open (`0` full seed watches). Needs YT handle fix + Day-2/3 runs. |
| 3. Every past search failure passes offline replay | **PROVEN** (`9/9` `REPLAY_SCENARIOS` pass: `2` IG, `6` TT, `1` YT) | N/A (offline suite) | Note: `6` TT live XMLs + `live_20261213-235404_youtube_*` + `yt_results_hololive_live.xml` are real; `14` earlier failure screens are reconstructed. |
| 4. Seed phase <= 6 min/app (`MAX_SEED_PHASE_S = 330.0s`, LIVE only counts) | **offline only** (SimClock: IG `2.24m`, TT `2.39m`, YT `2.65m`) | **TT LIVE PASS (`2.47 min`, `3` videos)**; YT `0.43 min` (aborted seed); IG paused | TT live `2.47 min` confirms budget on real phone/VPN; YT timing needs working verified-channel match. |

## 4. Root Causes Found and Fixed

1. **TikTok feed trap (`hololive` + `"Read or add comments"`):** `engage.is_live_overlay_text` line `99` triggered `"live_room"` whenever `"live"` appeared near `"add comment"`. That trapped TikTok at feed item `12`. Added `_tiktok_live_kind` in `robotapp/warmup/tiktok.py` without touching `engage.py`.
2. **TikTok live selector and Unicode mismatch:** Live APK uses `:id/kfv` for Search (not `:id/kf7` or `:id/vpr`), `:id/d39` Clear avoids `send_keys` `30s` timeouts, `type_text(..., allow_typos=False)` avoids wrong queries, `Users` rows start at `y=408` (`0.174*h`) with `ufr` Follow buttons on the right (`x>=768`), and handles contain Unicode `Cf` bidi marks. Stripped `Cf` characters in `seed_steer.py` and verified `@handle` against `:id/ta5` on the profile screen before watching.
3. **YouTube channel sticky-tab trap and 2-video seeding:** Channel headers triggered `HOME.matches` inside `_back_to_feed()`. Added `_return_to_home()`, searched the `Channels` chip, checked exact handle, watched up to `2` channel long-form videos plus `2` Shorts (`4` full seed videos in `2.65 min`, within `330.0s`), and backed out cleanly.
4. **Instagram missing profile route, phrase queries, and OCR Explore search bar:** Added `creator_query_from_text()` to drop descriptive phrases (`No results` guard), switched to the `Accounts` tab, matched exact handle, added `find_with_ocr_fallback` on both `Search and explore` and the Explore top search box, opened the creator `Reels` tab, and watched `3-4` clips within `330.0s`. Checkpoint `#11` still stops IG immediately.
5. **Rate limits, Day-2+ follow gate, OCR last-fallback, and live `seedbench` modes:** Added `search_budget.py` (`MAX_LIVE_SEARCHES_PER_DAY = 6`, `MIN_SEARCH_GAP_S = 1200`), zero writes on Day `1`, `find_profile_follow_button` (ignoring TikTok `:id/tf5` stat label) for verified Day-2+ Follow/Subscribe after seed watch, `find_with_ocr_fallback` across all 3 apps, structured telemetry (`seed_phase_s`, `seed_watch`, `feed_item`, `search_btn_missing`), and `seedbench --mode build|live|history` with persistent `live_runs.jsonl` plus Samsung `192.168.1.67`/`SM_` hard guard (`_assert_robot_phone`).

## 5. Lucid Trade-Offs and Deferred Scope

- **Profile deep links (`deeplink_profile_url` / `open_profile_deeplink`):** Implemented in `seed_steer.py` **disabled by default** as a fallback helper only, because `am start -a VIEW` does not send a platform search intent signal.
- **"Not interested" / "Don't recommend channel":** Deferred in this phase because `0` live YT/IG menu XMLs exist yet and wrong-button taps risk mute/report mistakes.
- **`fan_pages = []` integrity rule:** Kept empty until live User `11` profile verification captures real `vtubers` clip-page handles; no guessed handles were added.
- **No `engage.py` or posting edits:** Kept all posting files (`robotapp/post/*`, `sitting.py`, `engage.py`) untouched per Hard Guard `#6`.

## 6. Evidence Index

- Live TikTok User `11` XML dumps (`6` files, zero secrets): `tests/fixtures/warmup_search/tt_*.xml`
- Live YouTube User `11` XML fixtures (`3` files, zero secrets): `tests/fixtures/warmup_search/yt_{results_hololive,channel_hololive,shorts}_live.xml`
- Post-Night-1 verification log (`105 passed in 26.91s`): `data/sst-tmp/post_night1_verify.log`
- Reconstructed failure XML fixtures (`14` files): `tests/fixtures/warmup_search/reconstructed/*.xml`
- Offline baseline metrics: `docs/warmup-seed-steer-baseline.md`
- Post-Phase-6 machine summary (`N=20`): `data/sst-tmp/seedbench/20261213-191635_summary.json`
- Saved offline captions (`N=20`, `400` items/app): `data/sst-tmp/seedbench/20261213-191635_{instagram,tiktok,youtube}_captions.jsonl`
- Live Night 1 captions (`20` items/app, Day 1): `data/sst-tmp/seedbench/20261213-232621_tiktok_captions.jsonl`, `data/sst-tmp/seedbench/20261213-235345_youtube_captions.jsonl`
- Live Night 1 events & XMLs: `data/sst-tmp/seedbench/20261213-232734_tiktok_events.jsonl`, `data/sst-tmp/seedbench/20261213-235404_youtube_events.jsonl`, `data/sst-tmp/warmup_search/live_20261213-*.xml`
- Live combined `--mode history` summary: `data/sst-tmp/seedbench/20261214-001457_summary.json`, `data/sst-tmp/seedbench_history_20261213.txt`
- Live search budget ledger (`2026-12-13`: TT `2/6`, YT `2/6`, IG `0/6`): `data/sst-tmp/live_search_ledger.json`
- Log failure sources: `Dec 5` `data/logs/2026-12-*.log` (`6` TikTok `search button not found`), `Dec 5` `warmup_actions` (`#274/#275` YT, `#277/#279` TT), `Nov 13` IG phrase misses.

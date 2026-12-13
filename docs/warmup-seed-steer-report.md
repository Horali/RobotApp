# Warmup Seed and Steer Exploration Report ([SST])

Branch: `explore/warmup-seed-steer` (worktree `C:\Users\child\PROJECTS\RobotApp-sst`, from `origin/main` `32ef1a2`)  
Brand: `vtubers` (`a3fbbea9b9fb493bb1473577aa94ad95`), Android User `11` only  
Frozen `niche_terms('vtubers')` SHA-256: `cb07e085f5725c6c3542f97bb4b6f772261b0f4522af91c8cbcd2de31a08ff36`  
Draft Exploration PR: https://github.com/Horali/RobotApp/pull/12  
Commits before this report update: `30f6499`, `9ddeb8b`, `fe345e6`, `a0cfac4`, `8a53621`, `a0d627f` (plus main-branch handoffs `767486f`, `57fde11`, `634640f`)

## 1. Summary

Offline seed-and-steer now passes the offline replay suite and unit tests across Instagram, TikTok, and YouTube.  
Target `2` (next-20 feed niche %) and Target `4` (seed phase time) ONLY count from **LIVE** runs, because offline feed items come from deterministic fixtures and `14` of the `20` XMLs are reconstructed.  
Live multi-day runs on User `11` remain **PENDING** until the Infinix robot phone (`192.168.1.8:36377`) cools below `42.0°C` with battery above `60%`, while `vtubers` Instagram (`499b269e`) stays paused on checkpoint `#11`.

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

Post-Phase-6 targeted warmup suite (`7` files): **`97` passing tests in `24s`** (`0` failed, `0` xfailed).  
Full `pytest -q` suite (`9m57s`): exited `0` (`834` dot markers at `[100%]`, log `data/sst-tmp/full_pytest_phase6.log`).

## 3. Target-by-Target Scorecard

| Target | Offline Status | Live Status | Real Floor / Blocker |
| --- | --- | --- | --- |
| 1. Search >= 95% (20 runs/app multi-day), 0 wrong profiles, TT 0 misses in 30 tries | **offline only** (`100.00%`, `0` wrong, `0/30` TT misses) | **PENDING** (TT `1/6` BUILD probes captured; YT/IG `0/6`) | Live targets await Infinix `<42°C` and `>60%`. Max `6` live searches/app/WIB day (`>= 20 min` apart). IG `#11` paused. |
| 2. Next-20 feed niche >= 70% after 1 seed-and-steer session (LIVE only counts) | **offline only** (fixture feed: IG `79.50%`, TT `82.50%`, YT `81.00%`) | **PENDING** (S1 TT/YT Day 1 open; IG `#11` paused) | Offline feed items are fixtures (`20` synthetic items). Real measurement requires a live `00:00-04:55 WIB` run. |
| 3. Every past search failure passes offline replay | **PROVEN** (`9/9` `REPLAY_SCENARIOS` pass: `2` IG, `6` TT, `1` YT) | N/A (offline suite) | Note: `6` TT live XMLs are real; `14` failure screens are reconstructed XMLs, not real dumps. |
| 4. Seed phase <= 6 min/app (`MAX_SEED_PHASE_S = 330.0s`, LIVE only counts) | **offline only** (SimClock: IG `2.24m`, TT `2.39m`, YT `2.65m`) | **PENDING** | Simulated clock excludes real network/UI latency; live timing requires a charged night session. |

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
- Reconstructed failure XML fixtures (`14` files): `tests/fixtures/warmup_search/reconstructed/*.xml`
- Offline baseline metrics: `docs/warmup-seed-steer-baseline.md`
- Post-Phase-6 machine summary (`N=20`): `data/sst-tmp/seedbench/20261213-191635_summary.json`
- Saved captions (`N=20`, `400` items/app): `data/sst-tmp/seedbench/20261213-191635_{instagram,tiktok,youtube}_captions.jsonl`
- Earlier Post-Phase-4 captions (`N=20`): `data/sst-tmp/seedbench/20261213-185323_{instagram,tiktok,youtube}_captions.jsonl`
- Baseline captions (`N=5`): `data/sst-tmp/seedbench/20261213-184338_{instagram,tiktok,youtube}_captions.jsonl`
- Live search budget ledger (`2026-12-13`: TT `1/6`, YT `0/6`, IG `0/6`): `data/sst-tmp/live_search_ledger.json`
- Log failure sources: `Dec 5` `data/logs/2026-12-*.log` (`6` TikTok `search button not found`), `Dec 5` `warmup_actions` (`#274/#275` YT, `#277/#279` TT), `Nov 13` IG phrase misses.

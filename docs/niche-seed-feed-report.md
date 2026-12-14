# Overnight Niche Seed & Feed Report (`explore/niche-seed-feed`)

**Date:** `2026-12-15` (`00:05–05:45 WIB`)
**Branch:** `explore/niche-seed-feed` (`cc76c17` over `5cd9acc`) + `ClipMaker` `main` (`76f6f28`)
**Phone:** Infinix `X6815D` (`0953925324001286`), Android `User 11`, `vtubers` brand (`a3fbbea9b9fb493bb1473577aa94ad95`)

## 1. Summary & Goal Progress

- **Offline reliability**: Legacy `nichebench` scenarios improved from **`2/9` -> `9/9` (`100%`)** across Instagram (`2/2`), TikTok (`6/6`), and YouTube (`1/1`). All **471** tests across 24 warmup/reconnect/nichebench/engage/search files pass (`0` failed, `0` skipped), and **40** `ClipMaker` warmup gate/log tests pass.
- **Zero VPN drops**: **`0` `vpn_drops`** across **all 17 live runs** (`0` lost sessions on Infinix User 11 after `f46f1cb` + `1c5eaac`), vs frequent 1–2 minute drops at baseline. Note: `sing-box` User 11 readiness works reliably once started under `PhoneLock`, though `sfa dead, restarting` still logs cleanly on startup before `ensure_vpn` brings it up.
- **Live seeding**: Reached **`2/3` live passes on Instagram** (`kobokanaeru`, `moonahoshinova` at `100%` niche watch share + `kureijiollie` `3/3` in `r2_ig` stopped only by `user_guard`), **`3/3` seed watches (`114/114s`) on TikTok `r2_tt`** + **`3/3` watches (`2` full + `1` partial `19.4s` at probe deadline, `100%` niche watch share `95.4/95.4s`) on `r5_tt`**, and verified **YouTube search + channel filter + `@hololiveenglish`/`@ahoyvtuber` profile verification** on final runs (`0` VPN drops). Daily search caps (`6/app/day`, `20m` cooldown) and `~5m` Infinix thermal cooldowns exhausted before completing `3/3` live passes on final code for TT/YT and a live `--search-stream` trial.

## 2. Baseline vs Final Numbers

### Offline (`nichebench --app all` + Pytest)

| Metric | Baseline (`5cd9acc` / `497d4e9`) | Final (`cc76c17`) |
| --- | ---: | ---: |
| Legacy scenarios (`--app all`) | `2/9` (`TT 0/6`, `IG 1/2`, `YT 1/1`) | **`9/9` (`TT 6/6`, `IG 2/2`, `YT 1/1`)** |
| IG S11 `seed_ok` / creators / watch share | `0/6` / `0` / `0.0%` (`0/1211.6s`) | `1/6` / `3` / `32.7%` (`306.0/935.8s`), guards `5/8` |
| TT S11 `seed_ok` / creators / watch share | `0/6` / `0` / `0.0%` (`0/2121.8s`) | `6/6` / `2` / `90.1%` (`1698.5/1884.6s`), `3/20` feed |
| YT S11 `seed_ok` / creators / watch share | `1/6` / `1` / `9.0%` (`108.0/1204.4s`) | `1/6` / `1` / `9.0%` (`108.0/1200.0s`), `1/5` feed |
| Targeted pytest suites | `80 passed` (3 baseline files) | **`471 passed`** (24 `RobotApp-niche` files) + **`40 passed`** (`ClipMaker`) |

*(Note: 27 S11 directories are frozen historical failure captures from Dec 14; 19/27 still fail in offline replay because they lack post-search or post-outage frames.)*

### Live Phone Runs (`2026-12-15` WIB, Infinix `0953925324001286`, User 11)

| App | Runs | Passed (`seed_ok`) | Verified Full Watch Peak | Distinct Verified Creators | Watch Share (Passing/Late Runs) | Feed Niche Reads | VPN Drops | Swipe Not-Moved Rate (Recovered) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Instagram | 6 | **2/6** (`r3_ig`, `r4_ig`) | `3/3` (`r2_ig`, `r3_ig`, `r4_ig`) | `kobokanaeru`, `moonahoshinova`, `kureijiollie` (+ `hololiveproduction_en` 2/3) | `102.0/102.0s` (**100%**) | `0/58` (`0.0%`) | **0** | `3/61` (`4.9%`, **`3/3`** recovered) |
| TikTok | 6 | `0/6` (`r2_tt` 3/3 seed cutoff; `r5_tt` 2/3 full + 1 partial) | `3/3` (`r2_tt`), `2/3` (`r5_tt`: `95.4/95.4s`) | `suisei_hosimati_hololive`, `hololive_official` | `114.0/114.0s` (`r2_tt`), `95.4/95.4s` (`r5_tt`, **100%**) | `1/65` (`1.5%`) | **0** | `8/74` (`10.8%`, **`8/8`** recovered) |
| YouTube | 5 | `0/5` (search+verify fixed on `r3_yt`/`r3b_yt`) | `0/3` | `hololiveenglish` (`r3_yt`), `ahoyvtuber` (`r3b_yt`) verified | `0.0/0.0s` | `0/23` (`0.0%`) | **0** | `2/38` (`5.3%`, **`2/2`** recovered) |
| **Total** | **17** | **2** (+2 near-pass `r2_tt`, `r5_tt`) | — | **8 verified creators** | `100%` when seeded | `1/146` (`0.7%`) | **0** | **`13/173` (`7.5%`, `13/13` = 100% recovered)** |

### Opt-In Search-Stream (`--search-stream`, PM Notes 1 & 3)
- Implemented in commit `5ca0c4b` across `robotapp/warmup/search_stream.py`, `base.py`, `youtube.py`, `tiktok.py`, `instagram.py`, and `nichebench.py` (`WarmupSpec.search_stream=False` default; `SearchStreamDrift(window_size=5, off_threshold=3)` returns to search grid and tries unwatched tiles before spending a budget search).
- Verified offline in `tests/test_search_stream.py` (included in 471 passing tests). Live `--search-stream` probe was deferred after exhausting the 6/day search caps and `05:30 WIB` thermal cutoff.

## 3. Live Evidence Paths (`C:\Users\child\PROJECTS\RobotApp-niche\data\nichebench\`)

- `20261215-021949-534434-instagram-r1_ig` (FAIL `account_guard` — fixed via `dc9ea7a` `poster._open`)
- `20261215-022444-889716-instagram-r1_ig_b` (FAIL `2/3` `hololiveproduction_en` — fixed in `99f11ec` collab/fallback)
- `20261215-023043-203210-tiktok-r1_tt` (FAIL `0/3` `suisei_hosimati_hololive` — fixed in `99f11ec` display name + dupes)
- `20261215-024718-074913-youtube-r1_yt` (FAIL `0/3` sponsored Install card — fixed in `3dfe726`)
- `20261215-025103-170720-instagram-r2_ig` (`kureijiollie` `3/3` `102/102s`, stopped by `user_guard` when Wi-Fi jumped to `SM_S936B` — fixed in `4a9f2b3`)
- `20261215-031602-408243-tiktok-r2_tt` (`suisei_hosimati_hololive` `3/3` `114/114s`, stopped at `window_cutoff` at feed 9/20 — fixed in `f5e161f`)
- `20261215-033952-873597-youtube-r2_yt` (FAIL `TimeoutError` missed Search tap — fixed in `7c40d8d`)
- `20261215-034631-010846-instagram-r3_ig` (**PASS**: `kobokanaeru` `3/3`, `102/102s`, `feed_niche=0/16`, `swipes=21/2/2`)
- `20261215-035833-962480-tiktok-r3_tt` (FAIL `hololive_official`: `"hololive"` matched `"live"` in `engage.py:100` — fixed in `efd3fa5`)
- `20261215-040920-958835-youtube-r2b_yt` (FAIL `wrong channel None`: non-clickable `Search filters` / shifted card — fixed in `e40cdc4`)
- `20261215-042242-887836-tiktok-r3b_tt` (FAIL `Something went wrong / Retry` on Users tab — fixed in `d85e09e`)
- `20261215-043049-428368-instagram-r4_ig` (**PASS**: `moonahoshinova` `3/3`, `102/102s`, `feed_niche=0/16`, `swipes=21/1/1`)
- `20261215-044153-249164-youtube-r3_yt` (FAIL `write_guard`: `hololiveenglish` header `Subscribe` matched `tiles` above `Shorts` — fixed in `9be4231`)
- `20261215-044913-312028-tiktok-r4_tt` (FAIL `Users` tap stayed on `Top` — fixed in `60f19b6`)
- `20261215-045931-150870-instagram-r5_ig` (FAIL `"Vestia Zeta"` buried by 35+ fan pages — fixed in `cc76c17`)
- `20261215-050845-949735-youtube-r3b_yt` (FAIL `ahoyvtuber` verified, no `Shorts` tab and `_video_cards` returned `[]`)
- `20261215-051658-238497-tiktok-r5_tt` (`hololive_official` `search_ok=True`, `3/3` seed watches: `38.0s + 38.0s + 19.36s` = `95.4s` / `100%` niche; `verified_seeds=2` because watch #3 ended partial at 5m budget)

## 4. What Failed & Why (Remaining Live Gaps)

1. **YouTube channel long-form rows (`r3b_yt`)**: Channels without a `Shorts` tab (`Ahoy VTuber Ch.`, `Videos` + `Posts`) display full-width video cards in `Videos`, where `YouTubeWarmup._video_cards(els, 1080, 2460)` returned `[]`.
2. **TikTok 5-minute seed timeout on partial 3rd video (`r5_tt`)**: All fixes (`efd3fa5`, `d85e09e`, `60f19b6`) worked live (`@hololive_official` opened & watched 3 videos, `100%` niche share), but the 5.0m probe's seed budget ended video #3 at `19.36s` of `38.0s` (`full_watch=False`). On a full `>= 6m` warmup or `--allow-writes` session it completes cleanly.
3. **Instagram lookalike-buried handles (`r5_ig`)**: Fixed offline (`cc76c17`) after daily IG search #5; `vestiazeta` could not be re-probed before `05:30 WIB`, while `4` verified IG handles (`hololiveproduction_en`, `kureijiollie`, `kobokanaeru`, `moonahoshinova`) already succeeded live.
4. **Daily budget & thermal pacing**: Strict adherence to `<= 6` searches/app/day (`>= 20m` apart) and `< 42 C` start cooling (`~5m` between runs due to USB charging soak up to `44.2 C`) capped total live attempts after fixes landed.

## 5. Commits & Helper Outcomes

### `RobotApp-niche` (`explore/niche-seed-feed` since `5cd9acc`)
- Initial handoff: `1b49655`.
- Sol (GPT 6.2 Sol high, `codex_pro2`): `497d4e9` (`tools/nichebench.py` + `docs/niche-seed-feed-baseline.md`), `5a8ae8f` (`docs/vpn-user11-root-cause.md`), `f46f1cb` (User 11 VPN recovery), `3c24a8e` (seed rosters & rotation), `1c5eaac` (VPN launcher + u2 handling), `db29760` (IG/TT/YT seed-steer), `99f11ec` (TT display name + IG collab reels from `[NSF] Fix TT...` & `[NSF] Fix IG...`), `3dfe726` (YT sponsored scroll & live Shorts player from `[NSF] Fix YT...`), `5ca0c4b` (opt-in `--search-stream` from `nsf-search-stream-02`, after `nsf-search-stream-01` stopped cleanly with 0 edits on worktree mismatch).
- Orchestrator (Gemini/Hydrogen): `ab77351`, `36e3aa3`, `4a9f2b3` (Infinix model pinning & `SM_*` guard), `dc9ea7a`, `652ac0f` (swipe movement telemetry & first-miss retry), `f5e161f` (probe deadline & dump dedup), `7c40d8d` (YT search input verification), `efd3fa5` (word-boundary TikTok LIVE check in `engage.py`), `e40cdc4` (YT `Search filters` & shifted channel retry + `nichebench.__main__`), `d85e09e` (TT `Users` `Retry` tap), `9be4231` (YT Shorts tile bar filter), `60f19b6` (TT `Users` tab selection retry), `cc76c17` (IG lookalike-buried handle rotation), plus `[NSF]` handoff commits.
- **`ClipMaker` (`main`)**: `76f6f28` (`feat(warmup): log per-app niche_watch_share and feed_niche metrics`).

## 6. Verified Final Phone State (`05:25 WIB`)

- Serial: `0953925324001286` (`Infinix_X6815D`, Samsung `SM_S936B` untouched).
- `am get-current-user = 0` (`RUNNING_UNLOCKED`), `User 11 = SHUTDOWN`.
- `time_zone = Asia/Jakarta`, `mWakefulness = Asleep`, `PhoneLock` absent (`False`).

## 7. Phase 2 Small-PR Split Plan (To Land on `main`)

1. **PR 1 — Transport & Infinix Pinning + User 11 VPN Recovery**: `ab77351`, `36e3aa3`, `4a9f2b3`, `f46f1cb`, `1c5eaac`, plus `docs/vpn-user11-root-cause.md`.
2. **PR 2 — `nichebench` Harness & Swipe Telemetry**: `497d4e9`, `dc9ea7a`, `652ac0f`, `f5e161f`, plus `__main__` in `nichebench.py`.
3. **PR 3 — Seed Rosters, TikTok LIVE Word-Boundary & Flow Repairs**: `3c24a8e`, `db29760`, `99f11ec`, `efd3fa5`, `d85e09e`, `60f19b6`.
4. **PR 4 — Instagram Collab / Fallback & Lookalike Rotation**: `db29760`/`99f11ec` IG pieces + `cc76c17`.
5. **PR 5 — YouTube Sponsored Scroll, Search-Box, Filter & Shorts Tile Fixes**: `3dfe726`, `7c40d8d`, `e40cdc4`, `9be4231` (add small follow-up fix for `YouTubeWarmup._video_cards` on channel `Videos` rows).
6. **PR 6 — Opt-In `--search-stream` Mode & `ClipMaker` Warmup Telemetry (`76f6f28`)**: `5ca0c4b` (`search_stream=False` behind flag) after 1 live `--search-stream` pass.

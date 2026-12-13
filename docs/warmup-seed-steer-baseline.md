# Warmup Seed-and-Steer Baseline (`vtubers`, User 11)

Measured on unmodified `explore/warmup-seed-steer` (`30f6499`) before changing `instagram.py`, `tiktok.py`, `youtube.py`, or `creators.py`.

## 1. Frozen Niche List (Anti-Trick Lock)
Evaluated strictly via `robotapp/warmup/seedbench.py` (`is_niche_frozen`) using `creators.niche_terms("vtubers")`:
- Terms (`7`): `['holo', 'hololive', 'nijisanji', 'vtuber', 'vtuber clips', 'vtuber debut', 'vtubers']`
- Canonical SHA-256 (`"\n".join(sorted(terms))`): `cb07e085f5725c6c3542f97bb4b6f772261b0f4522af91c8cbcd2de31a08ff36`
- Wrong profile handle opens never count as hits (`search_success_pct == 0%` if opened profile != seed handle) and increment `wrong_profiles_opened`.

## 2. Offline Replay Baseline (`seedbench --app all --mode offline --n 5`)
Command: `python -m robotapp.warmup.seedbench --app all --mode offline --n 5`
Run ID: `20261213-184338` (`summary -> data/sst-tmp/seedbench/20261213-184338_summary.json`)

| App | Search Success `(a)` | Wrong Profiles | TT Search Btn Miss | Seed Videos Full `(b)` | Feed Niche `(c)` | Seed Phase `(d)` | Past Failure Replays | Captions Audit File |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Instagram | 0.00% | 0 | 0 | 0.00 | 15.00% (15/100) | 5.85 min | 1/2 | `20261213-184338_instagram_captions.jsonl` |
| TikTok | 0.00% | 0 | 0 | 0.00 | 20.00% (12/60) | 3.53 min | 3/6 | `20261213-184338_tiktok_captions.jsonl` |
| YouTube | 0.00% | 0 | 0 | 0.00 | 16.00% (16/100) | 15.32 min | 0/1 | `20261213-184338_youtube_captions.jsonl` |

Notes on baseline metrics:
- `seed_phase_min` above includes mid-session `off_streak >= 5` re-search calls (which overwrite `last_search_t`), raising IG to `5.85 min` and YT to `15.32 min` (long-form search + re-search).
- TikTok evaluated `60` feed items (`12` per run x 5) instead of `100` because unmodified `tiktok.py` trapped in an infinite `live_room` exit loop on feed item #12 (`@hololive_clips_daily` / `"hololive"`): real `tt_foryou.xml` contains `"Read or add comments"`, and `"live"` inside `"hololive"` matches `engage.is_live_overlay_text` line 99 (`"add comment" in low and "live" in low` -> `"live_room"`).
- **Methodology caveat:** Offline feed niche % (`15%-20%`) comes from our deterministic unseeded US feed simulator (`replay_screen.py`). Target 2 (`>=70%` real niche feed on the next 20 items) must be measured on live `00:00-04:55 WIB` sessions on User 11 once the phone is charged/cooled, strictly obeying Amendment #1-3 (`<=6` live searches/app/WIB day `>=20 min` apart, 1 session/night coordinated with `warmup.db`, IG paused on checkpoint #11).

## 3. Past Failure Replay Matrix (`9/9` Scenarios Registered)
- **Passing safety/guard replays (`4/9`):**
  - `tt_dec5_systemui_home_blocks_search`: `systemui_taps=0`; reproduces `search_btn_missing=1` when off For You on Dec 5 `Profile` + `SystemUI Home` nav bar.
  - `tt_live_kfv_search_button`: finds `:id/kfv` (`desc='Search'`) on real `tt_foryou.xml` (`search_btn_missing=0`).
  - `tt_play_or_perm_popup_over_search`: dismisses real Play overlay + Dec 12 permission popup cleanly (`systemui_taps=0`).
  - `ig_dec5_challenge_and_tt_captcha`: stops cleanly with `NeedsHuman=True` and `0` CAPTCHA solve attempts on IG `ChallengeActivity` and `2026-12-04-tiktok-captcha.xml`.
- **Failing baseline gaps (`5` scenarios / `5` strict `xfail` tests):**
  - `tt_bidi_handle_and_follow_avoidance`: unmodified `tiktok.py` never opens `Users` tab (`0` profile opens; real handles wrap in `\u200e\u2068...\u2069`).
  - `tt_no_typo_search_and_clear_d39`: `tiktok.py:235` calls `set_text(query)` (`allow_typos=True`) and ignores `:id/d39` Clear search field.
  - `tt_dec5_vtubers_seed_profile`: `0` verified seed profiles opened (`Videos` tab tapped instead of `Users` -> creator profile), plus `live_room` trap on `hololive` FYP items.
  - `yt_dec5_vtubers_channel_seed`: unmodified `youtube.py` uses `Videos` chip and caps `max_videos=2` instead of `Channels` chip -> `@handle` profile -> `Videos`/`Shorts`.
  - `ig_phrase_no_results_vs_accounts_seed`: unmodified `instagram.py` searches `"vtuber clips funny moments"` (`No results found`) and taps `Reels` subtab rather than `Accounts` -> creator `@handle` -> profile `Reels`.

## 4. Historical & Live `vtubers` Evidence
- **2026-12-05 logs & `warmup.db`:** TikTok logged 6x `tiktok warmup: search button not found; skipping search` (`L964, L1334, L1389, L1418, L1439, L1465`) alongside `SystemUI Home` blocks; `warmup_actions` recorded failed searches for TT `6e1be5de` (`#277 "vtubers"`, `#279 "vtuber clips funny moments"`) and YT `9e2426be` (`#274 "vtubers"`, `#275 "vtuber clips funny moments"`). IG `499b269e` hit flag #11 `ChallengeActivity` (`paused_reason='checkpoint'`).
- **2026-12-13 Phase 2 BUILD MODE (`18:10 WIB`):** `tt_foryou.xml` item 0 = `미어캣족장` / `"Today's raccoon"` (`0/1` niche). `tt_creator_profile_hololive_1.xml` verified `@suisei_hosimati_hololive`; 8 candidate Hololive handles captured on `Users` tab (`@hololive_official` started at `y=408 = 0.174*h`, skipped by old `0.22*h` cutoff).
- **Phone state at close of Phase 3b (`18:45 WIB`):** `192.168.1.8:5555` discharging (`AC=false`, `USB=false`), `battery=9%`, `temp=44.5C`. Live `build`/`live` baseline deferred until charged (`>=26%`) & cooled (`<44.0C`).

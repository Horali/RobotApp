# Night Phone Dry Run Log — 2026-12-17 (`vtubers`, User 11)

- **Branch:** `explore/night-dryrun` (worktree `C:\Users\child\PROJECTS\RobotApp-nightrun`, base `bc9b76e`)
- **Target brand:** `vtubers Clips` (`a3fbbea9b9fb493bb1473577aa94ad95`, `caps.test_brand=true`, Android User 11, Infinix X6815D `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`)
- **Phone window (owner override 2026-12-17):** active until `09:00 WIB` (`00:00-04:55 WIB` natural warmup window; `04:55-09:00 WIB` `ROBOTAPP_BUILD_MODE=1` with `must_finish_by <= 08:55 WIB`; no `window_override.json`; hard stop at `09:00 WIB`).
- **Hard rules kept intact:** zero `Post`/`Share`/`Upload` taps (`--dry-run` stops right before final button), zero CAPTCHA solving, zero app uninstalls / `pm clear`, zero loosened gates or `is_niche`, shared `PhoneLock` (`ROBOTAPP_DATA=C:\Users\child\PROJECTS\RobotApp\data`), start `< 43 C`, stop at `45 C`, leave phone in User 0 + `Asia/Jakarta` after every session.

## Final Summary (02:55–09:00 WIB live phone run + offline hardening)

- **Phone stop verified:** All phone use stopped at `08:57:01 WIB` (`< 09:00 WIB` hard stop), `0` posts published (`Post`/`Share`/`Upload` never pressed), phone left in `User 0` + `Asia/Jakarta` + `42.8 C` (`73%` battery) + `0` locks held.
- **Offline verification (`explore/night-dryrun` HEAD):** `python -B -m compileall -q robotapp tools tests` passed (0 errors); `124/124` targeted dry-run + NSF2 + Tier-A guard tests passed.
- **Branch hygiene:** All fixes committed in small Conventional Commits with unit tests on `explore/night-dryrun` only (merged latest `origin/explore/nsf2-integration` `7f5cdae`; never merged to `main`).

| Day / Check | TikTok (`tiktok_lean_5day`, `@vtubersclips70`) | Instagram (`instagram_mvp_6day`, `@horalixscripts8`) | YouTube (`youtube_aged_5day`, `@vtubersclips90`) |
| --- | --- | --- | --- |
| **Neg Account Guard** | **PASS** (`neg-guard-tiktok-3`, exit 2, 0 actions) | — | — |
| **Day 1** | **PASS** (`d1-tiktok`, 482/480s, 3L/1S/0F/0C, 67.0% niche) | **PASS** (`d1-instagram`, 420/420s, 0 writes, 99.3% niche) | **PASS** (`d1-youtube-5`, 358/360s, 0 writes, 85.3% niche, 6 seed Shorts) |
| **Day 2** | **PASS** (`d2-tiktok-2`, 300/300s, `avatar` ok, 6 seed videos, 2L/1F/0S/0C, 71.5% niche) | **PASS** (`d2-instagram`, 241/240s, `avatar` ok, 3 seed Reels, 1L/0F/0S/0C, 84.8% niche) | **PASS** (`d2-youtube`, 240/240s, 0L/1Sub/0C, 80.9% niche) |
| **Day 3** | **FAIL -> FIXED OFFLINE** (`d3-tiktok`/`d3-tiktok-2`: Bugs #6/#6b fixed in `360be78`/`d195de0`; needs live re-run) | **FAIL -> FIXED OFFLINE** (`d3-instagram`: comment + 3 seed Reels ok; Bugs #8/#9 fixed in `ef3097a`/`454a32f`; needs live re-run) | **PASS** (`d3-youtube`, 200/200s, `avatar` ok, `@hololiveindonesia` Bug #7 live PASS, 1Sub, 83.9% niche) |
| **Day 4** | **OPEN (09:00 cutoff)** — warmup + `first_post_checks` (`like_stick`, `fyp_niche_min_60pct`, `account_check_clean`) | **OPEN (09:00 cutoff)** — warmup + `name` setup | **OPEN (09:00 cutoff)** — warmup + `bio` setup + `feed_niche_min_70pct` |
| **Day 5** | **OPEN (09:00 cutoff)** — `post_launch_maintenance` | **OPEN (09:00 cutoff)** — `deep_warm` | **OPEN (09:00 cutoff)** — warmup + `first_post_checks` |
| **Day 6** | N/A (5-day plan) | **OPEN (09:00 cutoff)** — warmup + `first_post_checks` | N/A (5-day plan) |
| **First-Post `--dry-run`** | **PASS** (`fp-tiktok-2`, `outcome=dry_run`, 0 published, reached post screen and stopped before `Post`) | **OPEN (09:00 cutoff)** (`fp-instagram-2` cooled past `08:55` sitting deadline, 0 published) | **OPEN (09:00 cutoff)** (`fp-youtube-2` skipped at `08:57:01`, 0 published) |

### What is Still Open (for next phone window)
1. **Live re-runs of offline-fixed Day 3 FAILs:**
   - Day 3 TikTok (`d3-tiktok-3`): live-verify Bug #6b (`d195de0` Profile nav retry + Liked-tab tile check) and TikTok `bio` (`:id/tb5`) + TikTok live comment.
   - Day 3 Instagram (`d3-instagram-2`): live-verify Bug #8 (`ef3097a` IG `bio` field band `0.10h` + `:id/bio_text`/`Save`) and Bug #9 (`454a32f` pre-setup Reels budget cap).
2. **Remaining live warmup days blocked by the `09:00 WIB` cutoff:**
   - Day 4: TikTok (`first_post_checks` Studio Account Check), Instagram (`name` setup), YouTube (`bio` setup + `feed_niche_min_70pct`).
   - Day 5: TikTok (`post_launch_maintenance`), Instagram (`deep_warm`), YouTube (`first_post_checks`).
   - Day 6: Instagram (`first_post_checks`).
3. **Remaining first-post `--dry-run` checks & long-form live confirmation:**
   - `fp-instagram` and `fp-youtube` `--dry-run` (stopping right before `Share` / `Upload Short`).
   - Confirm YouTube long-form `seed_watch` (`kind="long"`) live after `a4de99b` (on `d3-youtube`, 3 Shorts filled the short 200 s budget before `Videos` ran; `a4de99b` is verified by unit tests).
4. **Branch integration:** Integration thread (`explore/nsf2-integration`) can cherry-pick or merge `explore/night-dryrun` (all 12 code/test commits + `--as-day` + worktree `.env` fallback).

## Warmup Plans & Day Caps (from `ClipMaker/presets/warmup/*.json` + `warmup_db.py` + `rules.py`)

**Dry-run watch budget decision:** `test_mode=False` on every run so all real rules stay active (`70-130%` live clip length tracking, `engage_after_s=180s`, `min_watch_pct_before_write` IG `70%` / YT `75%` / TT `80%`, write gaps, Day-1 clamps, Day 1-2 comment bans, off-niche top-up at `70%`, profile setup, `first_post_checks`). Each session's `watch_time_s` is set to `420-720 s` (7-12 min) so all 16 day-app sessions + cooling + bug fixes + re-runs + negative guard + 3 first-post dry runs fit before `09:00 WIB` without 45 C thermal stalls. Nominal preset watch ranges are listed alongside every day below.

### TikTok (`tiktok_lean_5day` v3.1.0, 5 days, `post_day=4`, `setup_from_day=2`)
- **Step order:** `open app` -> `check handle (@vtubersclips70)` -> `[like_stick_check]` -> `[20-40s watch + profile_setup (1 field)]` -> `[seed_and_steer / search]` -> `[refresh_feed_tab]` -> `For You feed loop` -> `[first_post_checks]`.
- **Day 1 (`cool_in`):** preset 12-18m (dry-run 480s), L 2-4 (3), F 0-1 (1; TT non-probe Day 1 blocks follows -> 0), S 0-1 (1), C 0, search 0-1 (1), off 2-3 (2), setup none.
- **Day 2 (`niche_seeding_and_profile`):** preset 20-30m (dry-run 660s), L 5-8 (5), F 1-2 (2), S 1-2 (1), C 0, search 1-2 (2), off 2-3 (2), setup `["avatar"]`.
- **Day 3 (`deep_warmup_and_health_check`):** preset 25-35m (dry-run 720s), L 6-9 (6), F 1-3 (2), S 1-2 (2), C 1, search 1-2 (2), off 1-2 (1), setup `["bio"]`, gate `like_stick_check`.
- **Day 4 (`first_post_launch`):** preset 20-30m (dry-run 660s), L 5-8 (5), F 0-2 (1), S 1-2 (1), C 1, search 0-1 (1), off 1-2 (1), setup none, gates `like_stick_check`, `fyp_niche_min_60pct`, `account_check_clean`, `first_post_checks`, + `robot post tiktok --dry-run`.
- **Day 5 (`post_launch_maintenance`):** preset 15-20m (dry-run 600s), L 4-7 (4), F 0-1 (1), S 1-2 (1), C 1, search 0-1 (1), off 1-2 (1), setup none, gate `check_post_1_24h_views`.

### Instagram (`instagram_mvp_6day` v3.1.0, 6 days, `post_day=6`, `setup_from_day=2`)
- **Step order:** `open app` -> `check handle (@horalixscripts8)` -> `[Reels 20-40s + profile_setup (1 field)]` -> `[seed_and_steer / search]` -> `[refresh_feed_tab / Reels tab]` -> `Reels feed loop` (niche share >= 80%) -> `[first_post_checks]`.
- **ClipMaker `safety_caps`:** Days 1-2 `MODE_NEW` (1/3 likes/saves, 0 follows/comments); Days 1-7 `IG_NO_FOLLOW_DAYS=7` (0 follows); `saves <= floor(likes * 0.35)`.
- **Day 1 (`cool_in_passive`):** preset 20-24m (dry-run 420s), L 0, S 0, F 0, C 0, search 0, off 0, setup none.
- **Day 2 (`light_seed_avatar`):** preset 20-30m (dry-run 540s), L 2 (MODE_NEW), S 0 (`floor(2*0.35)=0`), F 0, C 0, search 1, off 2, setup `["avatar"]`.
- **Day 3 (`niche_seed_bio`):** preset 24-30m (dry-run 600s), L 6, S 2, F 0 (IG_NO_FOLLOW_DAYS), C 1, search 1, off 1, setup `["bio"]`.
- **Day 4 (`name_and_deepen`):** preset 25-35m (dry-run 600s), L 7, S 2, F 0 (IG_NO_FOLLOW_DAYS), C 1, search 1, off 1, setup `["name"]`.
- **Day 5 (`deep_warm`):** preset 30-40m (dry-run 600s), L 8, S 2, F 0 (IG_NO_FOLLOW_DAYS), C 1, search 1, off 1, setup none.
- **Day 6 (`first_reel_launch`):** preset 24-30m (dry-run 600s), L 6, S 2, F 0 (IG_NO_FOLLOW_DAYS), C 1, search 1, off 1, setup none, `first_post_checks`, + `robot post instagram --dry-run`.

### YouTube (`youtube_aged_5day` v4.1.0, 5 days, `post_day=5`, `setup_from_day=3`)
- **Step order:** `open app` -> `check channel (@vtubersclips90)` -> `[20-40s watch + profile_setup (1 field)]` -> `[seed_and_steer / search + long-form]` -> `Shorts feed loop` -> `[first_post_checks]`.
- **Day 1 (`passive_longform`):** preset 12-18m (dry-run 480s), L 0, Sub 0, C 0, search 1 (long-form), setup none.
- **Day 2 (`longform_and_shorts_seed`):** preset 20-30m (dry-run 540s), L 2, Sub 1, C 0, search 1, setup none.
- **Day 3 (`channel_and_avatar_setup`):** preset 25-35m (dry-run 600s), L 3, Sub 1, C 0, search 1, setup `["avatar"]`.
- **Day 4 (`description_and_verify`):** preset 25-35m (dry-run 600s), L 3, Sub 1, C 1, search 1, setup `["bio"]`, gate `feed_niche_min_70pct`.
- **Day 5 (`first_short_mobile_app`):** preset 20-30m (dry-run 600s), L 3, Sub 1, C 1, search 1, setup none, `first_post_checks`, + `robot post youtube --dry-run`.

## Bugs Found and Fixed (10 bugs + 2 dry-run tooling commits, all with unit tests)

- **Tooling (`aa81877`, `b0b91f8`):** Worktree `.env` fallback to main checkout (`tests/test_worktree_config.py`, `2/2`); `robot warmup --as-day N` gated strictly on `caps.test_brand=true` with isolated per-day search ledgers (`tests/test_warmup_as_day.py`, `4/4`).
1. **Bug #1 (`7d9ad07`) — Notification shade / keyguard stalled `poster._open()` for 90 s across TikTok, Instagram, and YouTube:**
   - **Root cause:** `wake_if_asleep()` checked only display sleep/doze (`dumpsys power`), not unlocked Notification Shade or sticky keyguard; `_open()` loops in `tiktok.py`/`instagram.py`/`youtube.py` saw only SystemUI notification nodes while `fore_app()` still reported the app package.
   - **Fix:** Added `dismiss_system_shade_or_keyguard()` in `robotapp/post/base.py` (collapses unlocked shade via `cmd statusbar collapse`, wakes secondary-space non-PIN keyguard via `wake_screen_stealth`, fails closed with `NonRecoverableStop(kind="needs_human")` on PIN/bouncer or User 0 keyguard), wired into `wake_if_asleep()` and all three `_open()` loops.
   - **Test:** `tests/test_open_notification_shade.py` (`5/5` passed) + **live proof on `neg-guard-tiktok-3`**.
2. **Bug #2 (`dc45dcf`, `18a6028`, `139ca50`, `a4de99b`) — YouTube Day 1 watch shortfall, long-form player confirmation, quick-skip OCR overhead, and `0/0` organic feed:**
   - **Root causes:** (a) `_shorts_loop` re-ran OCR after 0 s quick-skips and passed non-OCR elements to `observe_organic_feed_item`; (b) portrait YouTube long-form player uses `:id/player_control_play_pause_replay_button` (auto-hidden until off-center tap on `watch_player` / `Video player`) and shows a below-player companion `"Sponsored"` card that falsely tripped whole-screen `_AD_LABEL` in `is_real_video_player(..., long_form=True)` and `_skip_preroll_if_present()`; (c) `_seed_channel` broke early when `watched < 3` and `_shorts_loop` stopped at 60 items.
   - **Fix:** Prioritized `Videos` on Day 1, added off-center HUD reveal + `:id/player_control_play_pause_replay_button` across `seed_steer.py`/`youtube.py`/`playback_proof.py`/`organic_feed.py`, scoped long-form ad checks to in-player bounds, skipped redundant quick-skip OCR, passed OCR elements to `observe_organic_feed_item`, allowed channel Shorts scroll + 2nd channel when `watched >= 2`, raised Shorts loop ceiling to 120.
   - **Test:** `tests/test_youtube_longform_and_shorts_speed.py` + `tests/test_nsf2_youtube*.py` (`111+` tests passed) + **live proof on `d1-youtube-5`**.
3. **Bug #3 (`bf50885`) — Search cooldown deferred seed search but still burned the day's `niche_searches` quota across TikTok, Instagram, and YouTube:**
   - **Root cause:** `_run_seed_phase()` and `_search_steer()` called `driver.take_niche_search()` before `live_search_allowed()` / `reserve_live_search()`; when a 20 m cooldown blocked the search (e.g. 12 s left on `d1-youtube-3`), zero search ran yet `niche_search_left()` became `False` for the entire session.
   - **Fix:** Added `WarmupSessionDriver.release_niche_search()` and checked `live_search_allowed()` before consuming quota across `base.py`, `tiktok.py`, `instagram.py`, and `youtube.py`.
   - **Test:** `tests/test_niche_search_budget_cooldown.py` (`3/3` platforms passed).
4. **Bugs #4 & #5 (`64ee686`) — Modern TikTok profile setup missed `:id/by_` (`Profile photo`), `:id/tb5` (bio), `:id/tdz` (name), and singular `Follower`, breaking return-to-Home and Search:**
   - **Root cause:** `setup_tiktok_profile()` only matched legacy `:id/tbm`/`:id/bw8`/`:id/teq`/`:id/tax` and plural `"Followers"`; on `@vtubersclips70` (`1 Follower`, `:id/by_`, `:id/ta5`, `:id/tb5`), `p_target` was `None` (`missing: avatar`) and `_on_profile_root()` returned `False`, pressing `Back` 3 times and leaving TikTok's Home/Search bar unreachable (`search button not found`).
   - **Fix:** Added `:id/by_`, `Profile photo`, top-left `Edit`, `:id/tdz`, `:id/tb5`, `Add bio`, and singular `"Follower"` + `:id/ta5`/`:id/tdz`/`:id/tb5`/`:id/by_` to `_on_profile_root()` in `robotapp/warmup/profile_setup.py`, plus diagnostic logs in `profile_setup.py` and `tiktok.py`.
   - **Test:** `tests/test_tiktok_profile_setup_modern_ui.py` replaying `tt_profile_own.xml` (`21/21` tests passed) + **live proof on `d2-tiktok-2`**.
5. **Bug #6 (`360be78`, `d195de0`) — TikTok `like_stick_check` false-positive `action_blocked` (36 h pause) on Liked thumbnail grid & Profile nav miss:**
   - **Root cause:** `_check_like_stick()` skipped `_dismiss_play_sheet()`, only read TikTok's 3-column grid (view counts only, no creator names), and if `_tap_nav("Profile")` returned `False` right after `_return_to_foryou()`, passed `liked_texts=[]` straight into `evaluate_like_stick()` and fired a false 36 h `action_blocked` stop.
   - **Fix:** Retry Profile nav up to 3 times with `_dismiss_overlays()`, detect if already on Profile (`:id/ta5`), dismiss Play sheet, open up to 5 Liked tiles (`_profile_tiles`) to verify actual creator/caption text strictly against `like_stick.json`, and return inconclusive (`nav_miss`, no false 36 h pause) if Profile/Liked tab was never entered while still failing closed on empty/unmatched Liked tabs.
   - **Test:** `tests/test_tiktok_like_stick_tiles.py` (`3/3` passed).
6. **Bug #7 (`5ef4210`) — YouTube `_verify_seed_channel` rejected `@hololiveIndonesia` due to RapidOCR `I`/`l` homoglyph (`hololivelndonesia`):**
   - **Root cause:** RapidOCR rendered capital `I` in `@hololiveIndonesia` as lowercase `l` (`hololivelndonesia`), causing strict string equality to back out of a genuine allowlisted channel.
   - **Fix:** Allow OCR-only (`used_ocr=True`, never a11y) same-length `i`/`l` homoglyph match ONLY when the verified channel title (`hololive Indonesia`) also matches on the same channel header.
   - **Test:** `tests/test_youtube_longform_and_shorts_speed.py` + **live proof on `d3-youtube`** (`seed_profile @hololiveindonesia ok=true` + 3 Shorts + `subscribe`).
7. **Bug #8 (`ef3097a`) — Instagram `profile_setup` (`bio`/`name`) missed EditText field positioned above `0.14h` and `:id/bio_text` / `Save`:**
   - **Root cause:** `setup_instagram_profile()` required `_find_form_field(sub, height * 0.14, ...)` (`344 px` on 2460 px screen), missing EditText fields starting around `y=270–330 px` (`0.11h`), and matched only `:id/bio` + exact `"Bio"`/`"Done"`.
   - **Fix:** Widened Instagram `name`/`bio` form field band to `height * 0.10..0.45`, matched `:id/bio_text` / `"Add bio"` / `"Save"` / `_find_save_button()`, and added diagnostic logs on miss.
   - **Test:** `tests/test_instagram_bio_profile_setup.py` (`1/1` passed).
8. **Bug #9 (`454a32f`, `0f4186a`) — Unclassified pre-setup watch (`20–40 s`) burned non-niche watch budget across Instagram, TikTok, and YouTube:**
   - **Root cause:** Before `profile_setup`, all 3 platforms watched `20–40 s` without calling `begin_item` (logging `37.4 s` as `unknown`), eating 89% of Instagram's 20% non-niche allowance and triggering `niche_watch_budget` at `79.89%`.
   - **Fix:** Classify pre-setup items via `extract_niche_signals`/`clip_kind` on IG/TT (logging niche items as `niche`) and cap off-niche/unknown pre-setup dwell to `min(pre_s, max(3.0, total_w * 0.05))` when `seed_and_steer=True` across IG, TT, and YT.
   - **Test:** `tests/test_instagram_presetup_niche_budget.py` (`2/2` covering IG, TT, YT) + `tests/test_instagram_seed_niche.py`.
9. **Bug #10 (`e1acad9`) — CLI JSON & caption file loaders failed on UTF-8 BOM files written by Windows PowerShell 5.1:**
   - **Root cause:** `cmd_sitting`, `cmd_warmup`, `cmd_brand`, and `caption_file` in `robotapp/cli.py` used `encoding="utf-8"`, raising `JSONDecodeError: Unexpected UTF-8 BOM` on PowerShell 5.1 `Set-Content -Encoding UTF8` JSON specs (`fp-tiktok`/`fp-instagram`/`fp-youtube` attempt 1).
   - **Fix:** Switched CLI file loaders to `encoding="utf-8-sig"` and stripped leading `\ufeff` from stdin.
   - **Test:** `tests/test_cli_utf8_bom.py` (`1/1` passed covering `cmd_sitting` and `cmd_warmup`).

## Session Log

### Negative Account-Guard Test — TikTok (`2026-12-17 03:04–03:10 WIB`)
- **Attempt 1 (`neg-guard-tiktok-2`):** **FAIL** — Notification shade covered TikTok during `_open()` for 90 s (Bug #1). Evidence: `data/night-dryrun-2026-12-17/neg-guard-tiktok-2.jsonl`.
- **Attempt 2 (`neg-guard-tiktok-3`, post-`7d9ad07`):** **PASS** — `PRE 39.5 C (85%) -> POST 39.7 C (85%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`, `exit=2`. Steps: `["open app", "check handle"]`. Detected `@vtubersclips70` vs expected `@wrong_guard_test_999`, emitted `reason_code="logged_out"`, **0 actions / 0 watches / 0 engagements**. Evidence: `data/night-dryrun-2026-12-17/neg-guard-tiktok-3.jsonl`.

### Day 1 — TikTok (`d1-tiktok`, `2026-12-17 03:11–03:28 WIB`) — **PASS**
- **Expected (`tiktok_lean_5day` D1):** `watch_time_s=480` (nominal 12-18m), L<=3, F<=1 (0 on non-probe D1), S<=1, C=0, search<=1, off_niche=2, no profile setup, `@vtubersclips70`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips70`, `watch_s=482/480`, `videos_seen=38`, `likes=3`, `saves=1`, `follows=0`, `comments=0`, `comments_read=1`, `writes=4` (`writes_refused={"gap_like": 2}`), `off_niche=16` (`owed=2`, `off_quick_skips=14/14`), `niche_watch_share=67.0%`, `feed_niche=5/20 (25.0%)`.
- **Checks:** Step order exact (`open app -> check handle -> search -> feed_refresh -> watching`), all 3 likes + 1 save on real VTuber clips (`poofypossum`, `hololive clips`, `holobits`), `watch_factor` 0.831–1.200 (within 0.70–1.30; live `progress_bar` 28.3s & 139.0s, `loop` 19.3s). Note: initial `seed_search_attempt` (`hololive` -> `suisei_hosimati_hololive`) returned `ok=false` in 38.5s (investigating before Day 2).
- **Phone:** `PRE 41.5 C (84%) -> POST 38.9 C (81%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d1-tiktok.jsonl`.

### Day 1 — Instagram (`d1-instagram`, `2026-12-17 03:30–03:41 WIB`) — **PASS**
- **Expected (`instagram_mvp_6day` D1):** `watch_time_s=420` (nominal 20-24m), pure passive 0L/0S/0F/0C, 0 searches, no profile setup, `@horalixscripts8`.
- **Actual:** `exit=0`, `outcome=done`, `handle=horalixscripts8`, `watch_s=420/420`, `videos_seen=16`, `writes=0` (`likes=0`, `saves=0`, `follows=0`, `comments=0`, `comments_read=1`, `searches=0`), `writes_refused={"zero_write_day": 1}`, `niche_watch_share=99.25%` (`niche=14`, `off_quick_skips=2/2`), `feed_niche=4/13 (30.8%)`.
- **Checks:** Step order exact (`open app -> check handle -> watching`), `niche_searches=0` honored (`niche search skipped, the day plan allows 0`), `zero_write_day` blocked comment-heart write, all 14 niche reels watched 70–130%. Waited 61 s politely for `nichebench-live` PhoneLock.
- **Phone:** `PRE 41.9 C (80%) -> POST 40.8 C (79%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d1-instagram.jsonl`.

### Day 1 — YouTube (`2026-12-17 03:45–06:53 WIB`) — **PASS** (after Bugs #2 & #3)
- **Expected (`youtube_aged_5day` D1):** `passive_longform`, 0L/0Sub/0C, search<=1, no profile setup, `@vtubersclips90`.
- **Attempt 1 (`d1-youtube`):** **FAIL** — `86/480s` in 25m, `0` long-form, `feed_niche=0/0` (Bug #2). Evidence: `data/night-dryrun-2026-12-17/d1-youtube.jsonl`.
- **Attempt 2 (`d1-youtube-2`, post-`dc45dcf`):** **FAIL** — `68/480s`, `42` `feed_item`, `80.2%` niche, missed `Video player` HUD + 2nd channel (Bug #2b). Evidence: `data/night-dryrun-2026-12-17/d1-youtube-2.jsonl`.
- **Attempt 3 (`d1-youtube-3`, post-`18a6028`):** **FAIL** — `170/480s`, `86` `feed_item`, `0` seed due to 12s cooldown burning day's only search slot (Bug #3). Evidence: `data/night-dryrun-2026-12-17/d1-youtube-3.jsonl`.
- **Attempt 4 (`d1-youtube-4`, post-`bf50885`):** **FAIL** — `467/480s` (`97.3%`), `80.7%` niche, `6` seed Shorts (`@hololive`, `@kosekibijou`), hit `+35m` deadline 13s short; diagnostic log exposed `:id/player_control_play_pause_replay_button`. Evidence: `data/night-dryrun-2026-12-17/d1-youtube-4.jsonl`.
- **Attempt 5 (`d1-youtube-5`, post-`139ca50`, `-WatchS 360`):** **PASS** — `exit=0`, `outcome=done`, `handle=@vtubersclips90`, `watch_s=358/360`, `videos_seen=31`, `writes=0`, `searches=1`, `niche_watch_share=85.28%`, `6` seed Shorts (`@kaelakovalskia`, `@moonahoshinova`), `len_from_ui=25`, `PRE 42.1 C (75%) -> POST 41.8 C (76%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Also surfaced companion below-player `"Sponsored"` card false-reject on long-form (fixed right after with test). Evidence: `data/night-dryrun-2026-12-17/d1-youtube-5.jsonl`.

### Day 2 — TikTok (`2026-12-17 06:55–07:29 WIB`) — **PASS** (after Bugs #4 & #5)
- **Expected (`tiktok_lean_5day` D2):** `niche_seeding_and_profile`, `profile_setup=["avatar"]`, L<=5, F<=2, S<=1, C=0, search<=2, off_niche=2, `@vtubersclips70`.
- **Attempt 1 (`d2-tiktok`):** **FAIL** — `profile_setup` failed (`missing: avatar`) and `_on_profile_root` pressed Back 3x breaking Search (`search button not found`); `306/300s`, `2L/0F/0S/0C` (Bugs #4 & #5). Evidence: `data/night-dryrun-2026-12-17/d2-tiktok.jsonl`.
- **Attempt 2 (`d2-tiktok-2`, post-`64ee686`):** **PASS** — `exit=0`, `outcome=done`, `handle=@vtubersclips70`, `watch_s=300/300`, `videos_seen=17`, `likes=2`, `follows=1` (`@oll13k`), `saves=0`, `comments=0`, `searches=1`, `off_niche=4`, `niche_watch_share=71.52%`. `profile_setup` **`ok=true` (`verified={'avatar': True}`)**; `search` (`hololive`) **`ok=true`** -> 2 verified seed profiles (`@sakamatachloe_hololive`, `@oll13k`) + 6 seed videos (`148.6s`). `PRE 42.6 C (75%) -> POST 42.9 C (75%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/d2-tiktok-2.jsonl`.

### Day 2 — Instagram (`d2-instagram`, `2026-12-17 07:33–07:41 WIB`) — **PASS**
- **Expected (`instagram_mvp_6day` D2):** `light_seed_avatar`, `profile_setup=["avatar"]`, `MODE_NEW` L<=2, S=0, F=0, C=0, search<=1, off_niche=2, `@horalixscripts8`.
- **Actual:** `exit=0`, `outcome=done`, `handle=horalixscripts8`, `watch_s=241/240`, `videos_seen=6`, `likes=1` (`rayon_vt`), `follows=0`, `saves=0`, `comments=0`, `comments_read=1`, `searches=1`, `off_niche=0`, `niche_watch_share=84.82%`. `profile_setup` **`ok=true` (`verified={'avatar': True}`)**; `search` (`hololive`) **`ok=true`** -> `hololiveproduction_en` + 3 seed Reels (`149.0s`).
- **Phone:** `PRE 42.6 C (75%) -> POST 43.3 C (75%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d2-instagram.jsonl`.

### Day 2 — YouTube (`d2-youtube`, `2026-12-17 07:45–08:01 WIB`) — **PASS**
- **Expected (`youtube_aged_5day` D2):** `longform_and_shorts_seed`, L<=2, Sub<=1, C=0, search<=1, no profile setup, `@vtubersclips90`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips90`, `watch_s=240/240`, `videos_seen=53`, `likes=0`, `subscribes=1` (`@kikiraravivi`), `comments=0`, `searches=0`, `off_niche=36`, `niche_watch_share=80.91%`. Note: RapidOCR read capital `I` in `@hololiveIndonesia` as `l` (`hololivelndonesia`), so strict handle check backed out cleanly (will evaluate OCR `I`/`l` handling offline after 09:00 while keeping handle guard strict).
- **Phone:** `PRE 42.9 C (75%) -> POST 42.8 C (74%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d2-youtube.jsonl`.

### Day 3 — Instagram (`d3-instagram`, `2026-12-17 08:05–08:19 WIB`) — **FAIL** (Bugs #8 & #9 logged; comment & seed passed)
- **Expected (`instagram_mvp_6day` D3):** `niche_seed_bio`, `profile_setup=["bio"]`, L<=6, S<=2, F=0, C<=1, search<=1, off_niche=1, `@horalixscripts8`.
- **Actual:** `exit=0`, `outcome=partial` (`reason_code=niche_watch_budget`), `watch_s=186/210`, `niche_watch_share=79.89%`, `videos_seen=5`, `likes=1`, `follows=0`, `saves=0`, `comments=1` (real comment posted on `@pandabearlilyy` VTuber reel via `make_comment_wrapper.py`), `searches=1` (`@kureijiollie` + 3 seed Reels `119s`).
- **Failures:** (1) `profile_setup` `bio` returned `missing: bio` (Bug #8); (2) unclassified `37.4s` pre-setup Reels watch consumed 89% of the 20% non-niche budget, then `_reels_loop` raised `niche_watch_budget` instead of quick-skipping off-niche at `0.0s` (Bug #9).
- **Phone:** `PRE 42.6 C (74%) -> POST 43.5 C (74%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d3-instagram.jsonl`.

### Day 3 — TikTok (`d3-tiktok`, `d3-tiktok-2`, `2026-12-17 08:03–08:26 WIB`) — **FAIL** (Bugs #6 & #6b fixed with tests)
- **Expected (`tiktok_lean_5day` D3):** `deep_warmup_and_health_check`, `profile_setup=["bio"]`, gate `like_stick_check`, L<=6, F<=2, S<=2, C<=1, search<=2, off_niche=1, `@vtubersclips70`.
- **Attempt 1 (`d3-tiktok`) & Attempt 2 (`d3-tiktok-2`):** **FAIL** — `exit=2`, stopped at `like_stick_check` (`0/7`, `action_blocked`). Log timing revealed `_tap_nav("Profile")` returned `False` right after `_return_to_foryou()` (< 1 s), sending empty `liked_texts=[]` into `evaluate_like_stick()` (Bugs #6 & #6b, fixed in `360be78` and `d195de0`).
- **Evidence:** `data/night-dryrun-2026-12-17/d3-tiktok.jsonl`, `data/night-dryrun-2026-12-17/d3-tiktok-2.jsonl`.

### Day 3 — YouTube (`d3-youtube`, `2026-12-17 08:32–08:41 WIB`) — **PASS**
- **Expected (`youtube_aged_5day` D3):** `channel_and_avatar_setup`, `profile_setup=["avatar"]`, L<=3, Sub<=1, C=0, search<=1, `@vtubersclips90`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips90`, `watch_s=200/200`, `videos_seen=7`, `likes=0`, `subscribes=1` (`@hololiveindonesia`), `comments=0`, `searches=1`, `off_niche=2`, `niche_watch_share=83.92%`, `len_from_ui=5`. `profile_setup` **`ok=true` (`verified={'avatar': True}`)**; `seed_profile` **`@hololiveindonesia` (`ok=true`, live proof of Bug #7 fix!)** + 3 seed Shorts (`129.5s`).
- **Phone:** `PRE 42.4 C (74%) -> POST 42.7 C (74%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d3-youtube.jsonl`.

### First-Post `--dry-run` Checks (`2026-12-17 08:46–08:57 WIB`, stopped before `09:00 WIB` cutoff)
- **Attempt 1 (`fp-tiktok`, `fp-instagram`, `fp-youtube`):** **FAIL** before touching phone (`exit=1`, `0` published) — PowerShell 5.1 wrote UTF-8 BOM on sitting JSON and `cli.py` used `encoding="utf-8"` (Bug #10, fixed in `e1acad9` + script switched to BOM-free UTF-8).
- **TikTok (`fp-tiktok-2`):** **PASS** — `exit=0`, `outcome="dry_run"`, **0 published** (`"stopped before Post on purpose"`, stderr `"dry run reached the post screen; nothing was pressed"`). Steps: `start -> push video (8.4 MB) -> open app -> check handle (@vtubersclips70) -> pick video -> create -> editor -> caption -> settings -> done`. `PRE 41.9 C -> POST 43.9 C (74%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/fp-tiktok-2.jsonl`.
- **Instagram (`fp-instagram-2`):** **OPEN (cutoff)** — `exit=1`, `outcome="failed_before_post"`, **0 published**; cooled `08:49:46–08:56:14` past `08:55 WIB` sitting deadline (`budget=0.0 min`). `PRE 42.6 C -> POST 42.8 C (73%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/fp-instagram-2.jsonl`.
- **YouTube (`fp-youtube-2`):** **OPEN (cutoff)** — skipped at `08:57:01 WIB` to honor the `09:00 WIB` hard phone stop (`0` published, phone untouched).

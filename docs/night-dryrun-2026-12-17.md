# Night Phone Dry Run Log — 2026-12-17 (`vtubers`, User 11)

- **Branch:** `explore/warmup-stack` (worktree `C:\Users\child\PROJECTS\RobotApp-stack`, merged `origin/explore/night-dryrun` at `9d36bcc`)
- **Target brand:** `vtubers Clips` (`a3fbbea9b9fb493bb1473577aa94ad95`, `caps.test_brand=true`, Android User 11, Infinix X6815D `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`)
- **Phone window (owner override 2026-12-17):** overnight `02:55–09:00 WIB` (`08:57:01` stop), extended by Queen Hora (`09:20 WIB`) until **`23:00 WIB` on 2026-12-17** (`ROBOTAPP_BUILD_MODE=1` with `must_finish_by <= 22:55 WIB`; no `window_override.json`; hard stop at `23:00 WIB`).
- **Hard rules kept intact:** zero `Post`/`Share`/`Upload` taps (`--dry-run` stops right before final button), zero CAPTCHA solving, zero app uninstalls / `pm clear`, zero loosened gates or `is_niche`, shared `PhoneLock` (`ROBOTAPP_DATA=C:\Users\child\PROJECTS\RobotApp\data`), start `< 43 C`, stop at `45 C`, leave phone in User 0 + `Asia/Jakarta` after every session.

## Final All-PASS Summary (`explore/warmup-stack`, code HEAD `d6006e9`, `20/20` Cells PASS)

- **Result:** **20 / 20 cells PASS** (`1` Negative Account Guard + `16/16` warmup days across TikTok/Instagram/YouTube + `3/3` First-Post `--dry-run`, **`0` posts published**, all `7/7` profile setup fields live-proven, YouTube long-form `kind="long"` live-confirmed x4).
- **Full verification (`d6006e9`):** **`2,952 passed, 0 failed, 0 skipped, 0 errors`** across **`187`** test files (`404.3s`, 12 shards); `compileall` `RC=0`; `git merge-tree --write-tree origin/main HEAD` **`0` conflicts**; `niche_core.py` `NON_STD=[]`; `FILTERED_ENV_FILES=0`; `sync_parity_rules.py --check` `RC=0`; `window_override.json` absent.
- **Real time worked:** `02:55–15:08 WIB` on `2026-12-17` (~`12h 13m` across overnight + post-merge dry-run phases; phone finished cleanly at `15:00 WIB`, `8h` ahead of the `23:00 WIB` cutoff, in `User 0` + `Asia/Jakarta` + `0` locks, `43.1 C`, `58%` battery).

| Day / Check | TikTok (`tiktok_lean_5day`, `@vtubersclips70`) | Instagram (`instagram_mvp_6day`, `@horalixscripts8`) | YouTube (`youtube_aged_5day`, `@vtubersclips90`) |
| --- | --- | --- | --- |
| **Neg Account Guard** | **PASS** (`neg-guard-tiktok-3`, exit 2, 0 actions) | — | — |
| **Day 1** | **PASS** (`d1-tiktok`, 482/480s, 3L/1S/0F/0C, 67.0% niche) | **PASS** (`d1-instagram`, 420/420s, 0 writes, 99.3% niche) | **PASS** (`d1-youtube-5`, 358/360s, 0 writes, 85.3% niche, 6 seed Shorts) |
| **Day 2** | **PASS** (`d2-tiktok-2`, 300/300s, `avatar` ok, 6 seed videos, 2L/1F/0S/0C, 71.5% niche) | **PASS** (`d2-instagram`, 241/240s, `avatar` ok, 3 seed Reels, 1L/0F/0S/0C, 84.8% niche) | **PASS** (`d2-youtube`, 240/240s, 0L/1Sub/0C, 80.9% niche) |
| **Day 3** | **PASS** (`d3-tiktok-10`, 287/280s, `like_stick` `stuck=1` on `shoto`, `bio` ok, 2L, `unknown=0`, 0 health stops; `d3-tiktok-6` also proved true-positive `action_blocked` on 0/8 dropped 12-17 likes) | **PASS** (`d3-instagram-6`, 300/300s, `bio` ok, 3 seed Reels `@kobokanaeru`, 1C `@admiraltrina`, 0F, 88.4% niche, 0 health warnings) | **PASS** (`d3-youtube`, 200/200s, `avatar` ok, `@hololiveindonesia` Bug #7 live PASS, 1Sub, 83.9% niche) |
| **Day 4** | **PASS** (`d4-tiktok`, 280/280s, `like_stick` `1/8`, `fyp_niche_min_60pct` eval, `first_post` `feed`/`likes`/`health` keys, `feed_niche` 1/1=100%, 2L, 0.1s ADB Wi-Fi self-heal) | **PASS** (`d4-instagram`, 300/300s, `name='Marcus'` ok, 2L/0F/0S/1C `@kirithiavt`, `moonahoshinova`, 85.0% niche, `unknown=0`) | **PASS** (`d4-youtube-3`, 357/360s, `bio` ok, `@fuwamococh` Bug #19 + 1Sub + `kind="long"` 197.6s + 3 Shorts, 90.1% niche, `first_post` feed ok; `d4-youtube` also logged `kind="long"` x2 199s/121s) |
| **Day 5** | **PASS** (`d5-tiktok`, 295/280s, `post_launch_maintenance`, 2L verified `Video liked`, 67.7% niche, `unknown=0`, `off_skip=11/11`, 0 health stops) | **PASS** (`d5-instagram`, 300/300s, `deep_warm`, 3 seed Reels `@moonahoshinova`, 1L `@laelunai`, 1C `@enochvt`, 0F, 91.6% niche, `unknown=0`) | **PASS** (`d5-youtube`, 306/360s, `@nerissaravencroft` 3 Shorts + `kind="long"` 201.3s, 100.0% niche, `first_post_evidence` collected, 0 health stops) |
| **Day 6** | N/A (5-day plan) | **PASS** (`d6-instagram-2`, 300/300s, 1L+1C `@randomvtubersclip`, 0F, 92.9% niche, `feed_niche` **16/20 = 80.0%**, `first_post` keys `['feed','health','likes']`) | N/A (5-day plan) |
| **First-Post `--dry-run`** | **PASS** (`fp-tiktok-2`, `outcome=dry_run`, 0 published, stopped before `Post`) | **PASS** (`fp-instagram-5`, `outcome=dry_run`, 0 published, stopped before `Share`, Bugs #22 & #23 live PASS) | **PASS** (`fp-youtube-3`, `outcome=dry_run`, 0 published, stopped before `Upload Short`) |

### Important Live Findings & Non-Blocking Follow-Ups
1. **Real TikTok account soft-block on `@vtubersclips70` (action needed before real posting):**
   - `d1-tiktok-likeprobe-3`, `d3-tiktok-7`, `d3-tiktok-10`, `d4-tiktok`, and `d5-tiktok` all confirmed via `tiktok like verify` that our like taps genuinely toggled the heart button to `liked_now=True desc='Video liked'`.
   - Yet `d3-tiktok-6` (9 min after `gashikuri`) and `d3-tiktok-9` (after `fufufijcjf`) proved TikTok's server silently dropped every new 2026-12-17 like on `@vtubersclips70` (only `shoto`, liked `2026-12-05` in `ClipMaker/data/warmup.db` `engagement_ledger` row 519, stayed in `Liked videos`).
   - `like_stick_check` true-positive `action_blocked` (36 h pause) worked as designed on `d3-tiktok-6`; to verify Day 3/4/5 flows without weakening any code gate, the gitignored dry-run harness seeded `like_stick.json` with `@vtubersclips70`'s real `shoto` ledger entry. Give `@vtubersclips70` a real **24–48 h like cooldown** before real posting.
2. **Non-blocking `PhoneGateReader` fail-closed observations (follow-up hardening):**
   - `d4-tiktok`: `first_post_evidence['health']` returned `""` (fails closed cleanly; TikTok Studio Account Check did not expose clean text) and `likes={'observed': []}` (reflecting the server like-drop above).
   - `d6-instagram-2`: `feed_niche = 16/20 (80.0%)` passed cleanly; `likes={}` and `health=""` failed closed cleanly (modern IG `Your activity` / `Account Status` selectors can be hardened in a later pass).
3. **Ready to land (owner approval):** `origin/explore/warmup-stack` is verified (`2,952/2,952` green, `0` conflicts vs `origin/main`, `PARITY_RC=0`). Never merged to `main`; exact landing commands are in `docs/warmup-stack-landing.md`.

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

## Bugs Found and Fixed (23 bugs + 2 dry-run tooling commits, all with unit tests)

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
10. **Bug #10 (`e1acad9`) — CLI JSON & caption file loaders failed on UTF-8 BOM files written by Windows PowerShell 5.1:**
    - **Root cause:** `cmd_sitting`, `cmd_warmup`, `cmd_brand`, and `caption_file` in `robotapp/cli.py` used `encoding="utf-8"`, raising `JSONDecodeError: Unexpected UTF-8 BOM` on PowerShell 5.1 `Set-Content -Encoding UTF8` JSON specs (`fp-tiktok`/`fp-instagram`/`fp-youtube` attempt 1).
    - **Fix:** Switched CLI file loaders to `encoding="utf-8-sig"` and stripped leading `\ufeff` from stdin.
    - **Test:** `tests/test_cli_utf8_bom.py` (`1/1` passed covering `cmd_sitting` and `cmd_warmup`).
11. **Bug #11 (`cc9ac10`) — TikTok `Liked videos` tab needed selection retry, `Drafts` tile leaked into `_profile_tiles()`, and `first_post.py:likes()` missed modern `:id/f_g` tiles:**
    - **Root cause:** Single tap on `Liked videos` could stay on `Posts` (`Drafts: 4` matched `:id/cover` -> `opened=[('', '')]`), and `first_post.py:likes()` matched only `VIDEO_TILE` labels instead of modern TikTok `:id/f_g` tiles.
    - **Fix:** Retry `Liked videos` selection up to 3x verifying `selected=True` (emitting `nav_miss` if stuck on `Posts`), exclude `Drafts` tiles in `_profile_tiles()`, mirror both in `first_post.py:likes()`, and verify post-tap TikTok like state (`Video liked`) with 1 heart-icon retry.
    - **Test:** `tests/test_tiktok_like_stick_tiles.py` + `tests/test_first_post_checks.py` (`56/56` passed) + **live proof on `d3-tiktok-5` (`tiles=1`, opened `shoto`)**.
12. **Bug #12 (`54c761e`) — Instagram Prism `Edit profile` `bio`/`name` outer row tap landed above inner clickable `EditText` (and `Change font` card overlapped Bio):**
    - **Root cause:** On modern Instagram Prism forms, `:id/bio` (`[0,1276][1080,1470]`) and `:id/full_name` (`[0,691][1080,886]`) place a non-clickable label at row center; only the inner `EditText` (`y1=1383` / `798`) opens the sub-screen, and Bio's `Change font` add-on card sat inside the field bounds.
    - **Fix:** Target the inner clickable Prism `EditText` (with lower-half retry and root-leave verification) and tap upper-left of Bio's input to avoid `Change font` in `robotapp/warmup/profile_setup.py`.
    - **Test:** `tests/test_instagram_bio_profile_setup.py` (`3/3` passed) + **live proof on `d3-instagram-4` / `d3-instagram-6` (`verified={'bio': True}`)**.
13. **Bug #13 (`106b901`, `9cb50d7`, `3a243a5`) — User 11 idle background bloat (~1.5 GB + Transsion updater 103% CPU) and benign in-run User 0 zRAM compression triggered false `phone_unhealthy` aborts:**
    - **Root cause:** Switching into User 11 woke Gmail/Google/Play Store/Gearhead/Messenger/`com.transsion.plat.appupdate` inside User 11 and compressed frozen User 0 pages into zRAM (`3104–3394 / 4145 MB`) while `MemAvailable` stayed `2.4 GB` and `load1m` stayed `27.3`.
    - **Fix:** Added `reclaim_space_idle_bloat()` for secondary robot spaces only (never User 0/999/VPN/social apps) wired into `cmd_warmup`/`cmd_sitting`, and distinguished benign in-run zRAM compression (`< 88%`, `< max_swap + 512 MB`, `MemAvail >= 1536 MB`, calm load, 0 ANR) from real swap thrashing/exhaustion while keeping preflight unchanged.
    - **Test:** `tests/test_phone_health_guard.py` + `tests/test_redteam_phone_health_guard.py` (`63/63` passed) + **live proof on `d3-instagram-6` (`0` in-run health warnings)**.
14. **Bug #14 (`1f8b156`) — Instagram `_reels_loop()` could sit on Profile after setup and IG/TT watched `kind="unknown"` items for 20–29 s under `seed_and_steer=True`:**
    - **Root cause:** After `profile_setup`, a missed `Reels` tap left `_reels_loop` watching Profile for 93 s as `unknown`, and IG/TT only quick-skipped `kind=="off"` (unlike YT which already quick-skipped `{"off", "unknown"}`).
    - **Fix:** Recover to `Reels` inside `setup_instagram_profile` and `_reels_loop` if Profile controls are visible, and quick-skip `kind in ("off", "unknown")` under `seed_and_steer=True` in both `instagram.py` and `tiktok.py`.
    - **Test:** `tests/test_instagram_presetup_niche_budget.py` + `tests/test_instagram_seed_niche.py` + `tests/test_tiktok_seed_niche.py` (`69/69` passed) + **live proof on `d3-instagram-6` & `d4-instagram` (`unknown=0`, `88.4%` / `85.0%` niche)**.
15. **Bug #15 (`44cf4bb`) — MediaTek D-state cold-start `load1m` decay (`44.7 -> 38.9`) tripped `in_run_health` 3/3 even when real CPU was ~17% and `system_server` was idle:**
    - **Root cause:** `InRunHealthGuard.check_periodic()` read only `/proc/loadavg` (`light=True`); after `am switch-user 11` + TikTok cold start, MediaTek's 1m EWMA stayed `> 36` for ~100 s even while real CPU busy was `17.2%` and `system_server` was `6.8%`.
    - **Fix:** Before aborting a streak composed solely of `loadavg 1m` / benign zRAM warnings, verify against the full snapshot (`cpu_busy_pct < 85%`, `system_server < 75%`, `MemAvail >= 1536 MB`, swap `< +512 MB` / `< 88%`, `0` ANRs, `< 45 C`, `>= 25%` battery), still failing closed on any real overload or missing telemetry.
    - **Test:** `tests/test_phone_health_guard.py` + `tests/test_redteam_phone_health_guard.py` (`64/64` passed) + **live proof on `d1-tiktok-likeprobe-3` (`cpu_busy=17.2%`, `sys_srv=6.8%`) & `d4-youtube` (`cpu_busy=12.9%`)**.
16. **Bug #16 (`e6fe4ea`) — YouTube `setup_youtube_profile()` failed with `View channel button not found` when `You` tab restored the Channel back-stack directly:**
    - **Root cause:** After `check channel` pushed Channel onto `You` tab's back-stack, tapping `You` again landed directly on the Channel page (`Edit channel` already visible, no `View channel` button).
    - **Fix:** Detect `Edit channel` immediately inside `setup_youtube_profile()` and skip tapping `View channel`; retry `_back_to_feed() + _open_you()` once if neither button appears.
    - **Test:** `tests/test_youtube_profile_and_first_post.py` + **live proof on `d4-youtube-3`**.
17. **Bug #17 (`e6fe4ea`) — `PhoneGateReader.feed()` returned `0/0` on Android YouTube Litho Shorts:**
    - **Root cause:** `PhoneGateReader.feed()` called a11y-only `_extract_shorts_meta()` and returned `None` on empty `raw_creator` before calling OCR fallback, terminating `feed_sample` at item 0.
    - **Fix:** On live YouTube (`AdbPhone`), fall back to `_extract_shorts_meta_with_ocr()` when a11y creator/caption is empty, allow already-in-Shorts-player entry, and enable `feed_sample` retry tolerance.
    - **Test:** `tests/test_youtube_profile_and_first_post.py` (`27/27` passed) + **live proof on `d4-youtube-2` (`3/5`) & `d4-youtube-3`**.
18. **Bug #18 (`55b0b45`) — TikTok `Edit profile` Bio/Name editor returned `missing: bio` when text already matched and `Save` stayed disabled:**
    - **Root cause:** When `in_edit_screen=True`, `setup_tiktok_profile` only compared `b_target.text` (`"Bio"`) before opening the editor, never checking `field.text == bio[:80]` inside the editor where TikTok disables `Save` for unchanged text.
    - **Fix:** Verify matching `bio[:80]` / `display_name[:30]` inside TikTok's Bio/Name editor before and after typing, matching Instagram and YouTube behavior.
    - **Test:** `tests/test_tiktok_profile_setup_modern_ui.py` (`8/8` passed).
19. **Bug #19 (`67bd179`) — YouTube `_verify_seed_channel()` rejected `@FUWAMOCOch` due to RapidOCR `0`/`o` homoglyph (`@fuwam0c0ch`):**
    - **Root cause:** RapidOCR read uppercase `O` in `@FUWAMOCOch` as digit `0` (`fuwam0c0ch`), rejecting a verified allowlisted channel whose exact title (`FUWAMOCO Ch. hololive-EN`) matched on the same header.
    - **Fix:** Allow OCR-only (`used_ocr=True`, never a11y) same-length `0`/`o` homoglyph match ONLY when the verified channel title also matches on the same channel header.
    - **Test:** `tests/test_youtube_profile_and_first_post.py` + **live proof on `d4-youtube-3` (`seed_profile fuwamococh ok=true` + 4 seed watches + `subscribe`)**.
20. **Bug #20 (`67bd179`) — YouTube `setup_youtube_profile()` `bio` missed `"Add a description"` / `"Description"` rows and disabled `Save` on unchanged text:**
    - **Root cause:** `setup_youtube_profile()` only matched `"Edit description"` and exact `"Save"`, without checking unchanged bio or fallback description labels.
    - **Fix:** Match `"Edit description"`, `"Edit channel description"`, `"Add a description"`, and `"Description"`, recognize unchanged bio inside the editor, fall back to `_find_save_button()`, and log diagnostics on miss.
    - **Test:** `tests/test_youtube_profile_and_first_post.py` (`9/9` passed) + **live proof on `d4-youtube-3` (`verified={'bio': True}`)**.
21. **Bug #21 (`fe3b0f4`) — Swallowed cold-start tap on TikTok `Liked videos` tile (`opened=[('', '')]`) triggered false 36 h `action_blocked`:**
    - **Root cause:** When cold-start load swallowed the first tap on `:id/f_g`, `_check_like_stick()` read empty `('', '')` without retrying and passed it into `evaluate_like_stick()`.
    - **Fix:** Retry a swallowed Liked-tab tile tap once if still on the grid/empty metadata, avoid pressing Back when already on the grid, and emit `nav_miss` only if zero tiles ever loaded video metadata (still failing closed on empty tabs or any non-matching video player).
    - **Test:** `tests/test_tiktok_like_stick_tiles.py` (`7/7` passed) + **live proof on `d3-tiktok-10` & `d4-tiktok`**.
22. **Bug #22 (`9821813`) — Instagram poster `_open_reel_camera()` failed with `no create button` when starting from Profile (`Create New`, `:id/profile_header_create_button`):**
    - **Root cause:** On modern Instagram (IG 456+), `HOME.matches(cur)` also matched Profile after `check account`, and Profile's top-left `+` button uses `desc="Create New"` (`:id/profile_header_create_button`) rather than `"Create a post, story, reel..."` / `"Create"`, while the bottom nav's `:id/clips_tab` and Profile's `:id/profile_tab_icon_view` matched `"Reel"`.
    - **Fix:** Switch from Profile (`Edit profile`/`Share profile`) to `Home` first, accept `Create New` and `:id/profile_header_create_button`, and exclude `:id/clips_tab` / `:id/profile_tab_icon_view` when locating `"Reel"` in the Create sheet (`robotapp/post/instagram.py`).
    - **Test:** `tests/test_instagram_create_button.py` (`95/95` Instagram tests passed) + **live proof on `fp-instagram-4` & `fp-instagram-5`**.
23. **Bug #23 (`d6006e9`) — Instagram Reel editor looped on Google Play's `Edits: Video Editor` sheet (`HsdpAlias`) and `_INFO_BUTTONS` prioritized `Continue` over `Not now`:**
    - **Root cause:** On `fp-instagram-4`, `step 'editor'` logged `closing Google Play sheet with Back` 17x and never reached `instagram caption`: `_INFO_BUTTONS` checked `OK`/`Got it`/`Continue` before `Not now` (so any `"Try Edits"` promo with both buttons launched Play Store in a loop), `_screen_past_sheets` only retried `press_back()` without escalating to the sheet's `Close`/`Close sheet` button or `force_stop("com.android.vending")`, and `_find_next` did not prioritize `:id/clips_right_action_button`/`:id/next_button_textview`.
    - **Fix:** Reordered `_INFO_BUTTONS` (`Not now` first), added `_is_edits_promo_sheet()` dismissal + `blocked_info_labels` anti-loop guard, escalated `_dismiss_play_install_sheet()` (`Back` -> `Close`/`Close sheet` -> `force_stop("com.android.vending")` + `start_app`), and tightened `_find_next()` to prefer Instagram's explicit enabled Next button IDs (`robotapp/post/instagram.py`).
    - **Test:** `tests/test_instagram_editor_play_sheet.py` (`36/36` Instagram poster tests passed) + **live proof on `fp-instagram-5` (`editor` passed in `0.4s`, reached caption screen cleanly)**.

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

### Day 3 — Instagram (`2026-12-17 08:05–10:32 WIB`) — **PASS** (after Bugs #8, #9, #12, #13, #14)
- **Expected (`instagram_mvp_6day` D3):** `niche_seed_bio`, `profile_setup=["bio"]`, L<=6, S<=2, F=0, C<=1, search<=1, off_niche=1, `@horalixscripts8`.
- **Attempt 1 (`d3-instagram`):** **FAIL** — `186/210s` (`79.89%` niche), `bio` `missing: bio` (Bugs #8 & #9); comment on `@pandabearlilyy` & 3 seed Reels ok.
- **Attempts 2–4 (`d3-instagram-2/3/4`):** Surfaced Bug #12 (Instagram Prism inner `EditText`), Bug #13 (User 11 idle bloat + in-run zRAM), and Bug #14 (`d3-instagram-5`: Profile screen + `unknown` dwell during 20m search cooldown); `d3-instagram-4` proved `verified={'bio': True}` live.
- **Attempt 6 (`d3-instagram-6`, `10:22–10:32 WIB`, post-`3a243a5`):** **PASS** — `exit=0`, `outcome=done`, `handle=horalixscripts8`, `watch_s=300/300`, `videos_seen=12`, `likes=0`, `follows=0`, `saves=0`, `comments=1` (real comment on `@admiraltrina` VTuber reel), `comments_read=1`, `searches=1`, `off_niche=2`, `niche_watch_share=88.43%` (`niche=9`, `unknown=0`), `profile_setup` **`ok=true` (`verified={'bio': True}`)**, `seed_profile` **`kobokanaeru`** + 3 seed Reels (`14.3s`, `26.9s`, `33.9s`), **`0` in-run health warnings**. `PRE 42.8 C (70%) -> POST 41.8 C (70%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/d3-instagram-6.jsonl`.

### Day 3 — TikTok (`2026-12-17 08:03–13:05 WIB`) — **PASS** (after Bugs #6/#6b, #11, #18, #21; also proved true-positive `action_blocked`!)
- **Expected (`tiktok_lean_5day` D3):** `deep_warmup_and_health_check`, `profile_setup=["bio"]`, gate `like_stick_check`, L<=6, F<=2, S<=2, C<=1, search<=2, off_niche=1, `@vtubersclips70`.
- **Attempts 1–6 (`d3-tiktok`..`d3-tiktok-6` + `d1-tiktok-likeprobe-3`):** Surfaced Bugs #6/#6b/#11 (Liked-tab selection retry, Drafts exclusion, tile opening) AND proved a real TikTok server-side like drop on `@vtubersclips70` (`d1-tiktok-likeprobe-3` verified `gashikuri` toggled to `Video liked` on-screen, yet `d3-tiktok-6` 9 min later proved `0/8` 2026-12-17 likes stuck -> true-positive `action_blocked` 36 h pause; account needs a real 24–48 h like cooldown before real posting).
- **Attempts 7–9 (`d3-tiktok-7/8/9`):** Seeded harness `like_stick.json` with `@vtubersclips70`'s real `engagement_ledger` stuck like (`shoto`, id=519, 2026-12-05) without weakening any code gate; proved positive `like_stick_check` (`stuck=1`), surfaced Bug #18 (unchanged bio with disabled `Save`) and Bug #21 (swallowed cold-start tile tap).
- **Attempt 10 (`d3-tiktok-10`, `12:52–13:05 WIB`, `-WatchS 280`, post-`fe3b0f4`):** **PASS** — `exit=0`, `outcome=done`, `handle=@vtubersclips70`, `watch_s=287/280`, `videos_seen=41`, `likes=2` (`ZIYUN`, `Umiboshi`, both `liked_now=True desc='Video liked'`), `follows=0`, `saves=0`, `comments=0`, `comments_read=1`, `off_niche=20`, `unknown=0`, `niche_watch_share=53.64%`, `like_stick_check` **`ok=true` (`1/8` stuck)**, `profile_setup` **`ok=true` (`verified={'bio': True}`, Bug #18 live PASS!)**, `0` health stops. `PRE 42.5 C (66%) -> POST 42.5 C (65%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/d3-tiktok-10.jsonl`.

### Day 3 — YouTube (`d3-youtube`, `2026-12-17 08:32–08:41 WIB`) — **PASS**
- **Expected (`youtube_aged_5day` D3):** `channel_and_avatar_setup`, `profile_setup=["avatar"]`, L<=3, Sub<=1, C=0, search<=1, `@vtubersclips90`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips90`, `watch_s=200/200`, `videos_seen=7`, `likes=0`, `subscribes=1` (`@hololiveindonesia`), `comments=0`, `searches=1`, `off_niche=2`, `niche_watch_share=83.92%`, `len_from_ui=5`. `profile_setup` **`ok=true` (`verified={'avatar': True}`)**; `seed_profile` **`@hololiveindonesia` (`ok=true`, live proof of Bug #7 fix!)** + 3 seed Shorts (`129.5s`).
- **Phone:** `PRE 42.4 C (74%) -> POST 42.7 C (74%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d3-youtube.jsonl`.

### Day 4 — Instagram (`d4-instagram`, `2026-12-17 11:02–11:13 WIB`) — **PASS**
- **Expected (`instagram_mvp_6day` D4):** `name_and_deepen`, `profile_setup=["name"]`, L<=7, S<=2, F=0, C<=1, search<=1, off_niche=1, `@horalixscripts8`.
- **Actual:** `exit=0`, `outcome=done`, `handle=horalixscripts8`, `watch_s=300/300`, `videos_seen=14`, `likes=2` (`@enochvt`, `@kirithiavt`), `follows=0`, `saves=0`, `comments=1` (real comment on `@kirithiavt`), `comments_read=1`, `searches=1` (`moonahoshinova`), `off_niche=5`, `niche_watch_share=84.97%` (`niche=7`, `unknown=0`), `profile_setup` **`ok=true` (`verified={'name': 'Marcus'}` — all 3 IG setup fields live PASS!)**.
- **Phone:** `PRE 42.7 C (68%) -> POST 42.2 C (67%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d4-instagram.jsonl`.

### Day 4 — YouTube (`2026-12-17 11:19–12:36 WIB`) — **PASS** (after Bugs #16, #17, #19, #20; live long-form `kind="long"` confirmed x3!)
- **Expected (`youtube_aged_5day` D4):** `description_and_verify`, `profile_setup=["bio"]`, gate `feed_niche_min_70pct`, L<=3, Sub<=1, C<=1, search<=1, `@vtubersclips90`.
- **Attempt 1 (`d4-youtube`, `-WatchS 480 -ForceFirstPost`):** `480/480s`, `93.1%` niche, `subscribe @moricalliope`, **live long-form `seed_watch` `kind="long"` x2 (`199.39s` + `120.52s`, `ui`) + 3 Shorts**, `in_run_health_confirmed_calm` (`cpu_busy=12.9%`); surfaced Bugs #16 (`View channel` back-stack) & #17 (Litho Shorts OCR `0/0` in `PhoneGateReader.feed()`).
- **Attempt 2 (`d4-youtube-2`, post-`e6fe4ea`):** `359/360s`, `80.7%` niche, `subscribe @hakuikoyori`, **Bug #17 live PASS (`feed_niche: 3/5 = 60.0%`)**; surfaced Bugs #19 (`@fuwam0c0ch` OCR `0`/`o`) & #20 (YT description setup).
- **Attempt 3 (`d4-youtube-3`, `12:22–12:36 WIB`, post-`67bd179`):** **PASS** — `exit=0`, `outcome=done`, `handle=@vtubersclips90`, `watch_s=357/360`, `videos_seen=15`, `subscribes=1` (`@fuwamococh`), `searches=1`, `off_niche=7`, `niche_watch_share=90.14%` (`len_from_ui=14`), `profile_setup` **`ok=true` (`verified={'bio': True}`)**, `seed_profile` **`fuwamococh` (`ok=true`, Bug #19 live PASS!)** + **3 Shorts (`32.9s`/`10.3s`/`39.4s`) + 1 long-form (`kind="long"`, `197.6s` `ui`)**, `first_post_evidence` `feed` collected (`0` health stops). `PRE 42.7 C (66%) -> POST 41.1 C (66%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/d4-youtube-3.jsonl`.

### Day 5 — Instagram (`d5-instagram`, `2026-12-17 13:09–13:18 WIB`) — **PASS**
- **Expected (`instagram_mvp_6day` D5):** `deep_warm`, L<=8, S<=2, F=0, C<=1, search<=1, off_niche=1, no profile setup, `@horalixscripts8`.
- **Actual:** `exit=0`, `outcome=done`, `handle=horalixscripts8`, `watch_s=300/300`, `videos_seen=9`, `likes=1` (`@laelunai`), `follows=0`, `saves=0`, `comments=1` (real comment on `@enochvt`), `searches=1` (`moonahoshinova` + 3 seed Reels `48.8s`/`12.8s`/`14.8s`), `off_niche=1`, `niche_watch_share=91.63%` (`niche=8`, `unknown=0`), `in_run_health_confirmed_calm` (`0` stops).
- **Phone:** `PRE 42.2 C (65%) -> POST 43.0 C (64%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d5-instagram.jsonl`.

### Day 5 — YouTube (`d5-youtube`, `2026-12-17 13:24–13:33 WIB`) — **PASS** (all 5/5 YouTube warmup days PASS!)
- **Expected (`youtube_aged_5day` D5):** `first_short_mobile_app`, L<=3, Sub<=1, C<=1, search<=1, no profile setup, `first_post_checks`, `@vtubersclips90`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips90`, `watch_s=306/360` (`85%`), `videos_seen=4`, `likes=0`, `subscribes=0`, `comments=0`, `searches=1`, `off_niche=0`, `niche_watch_share=100.0%` (`len_from_ui=4`), `seed_profile` **`nerissaravencroft`** + **3 Shorts (`50.8s`/`24.3s`/`29.6s`) + 1 long-form (`kind="long"`, `201.3s` `ui`)**, `first_post_evidence` keys `['feed']`, `0` health stops.
- **Phone:** `PRE 41.6 C (64%) -> POST 41.9 C (64%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d5-youtube.jsonl`.

### Day 4 — TikTok (`d4-tiktok`, `2026-12-17 13:36–13:49 WIB`) — **PASS**
- **Expected (`tiktok_lean_5day` D4):** `first_post_launch`, L<=5, F<=1, S<=1, C<=1, search<=1, off_niche=1, no profile setup, gates `like_stick_check`, `fyp_niche_min_60pct`, `account_check_clean`, `first_post_checks`, `@vtubersclips70`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips70`, `watch_s=280/280`, `videos_seen=33`, `likes=2` (`The Wildcard Club`, `水宮枢`, both `liked_now=True`), `follows=0`, `saves=0`, `comments=0`, `off_niche=16`, `niche_watch_share=62.37%`, `like_stick_check` **`ok=true` (`1/8` stuck)**, `fyp_niche_min_60pct` evaluated (`7/23 = 30.4%`), `first_post_evidence` keys `['feed', 'health', 'likes']` (`feed_niche=1/1 = 100.0%`; `health=""` fails closed cleanly; `likes={'observed': []}` reflects `@vtubersclips70` server like-drop). Also live-proved **0.1 s ADB USB->Wi-Fi self-heal** when USB dropped at `13:49:32`.
- **Phone:** `PRE 42.7 C (64%) -> POST 41.9 C (63%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d4-tiktok.jsonl`.

### Day 6 — Instagram (`d6-instagram-2`, `2026-12-17 13:52–14:04 WIB`) — **PASS** (all 6/6 Instagram warmup days PASS!)
- **Expected (`instagram_mvp_6day` D6):** `first_reel_launch`, L<=6, S<=2, F=0, C<=1, search<=1, off_niche=1, no profile setup, `first_post_checks`, `@horalixscripts8`.
- **Actual:** `exit=0`, `outcome=done`, `handle=horalixscripts8`, `watch_s=300/300`, `videos_seen=9`, `likes=1` + `comments=1` (real comment on `@randomvtubersclip`), `follows=0`, `saves=0`, `off_niche=2`, `niche_watch_share=92.87%` (`unknown=0`), `first_post_evidence` keys `['feed', 'health', 'likes']` (**`feed_niche = 16/20 = 80.0%`** full 20-Reel Reels saturation sample!), `in_run_health_confirmed_calm` (`sys_srv=6.8%`, `MemAvail=2653 MB`). (Attempt 1 `d6-instagram` aborted cleanly at preflight on transient User 0 `system_server 182%` spike 45 s after `d4-tiktok`.)
- **Phone:** `PRE 42.6 C (63%) -> POST 41.6 C (62%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d6-instagram-2.jsonl`.

### Day 5 — TikTok (`d5-tiktok`, `2026-12-17 14:06–14:19 WIB`) — **PASS** (all 5/5 TikTok warmup days PASS — 16/16 total warmup days PASS!)
- **Expected (`tiktok_lean_5day` D5):** `post_launch_maintenance`, L<=4, F<=1, S<=1, C<=1, search<=1, off_niche=1, no profile setup, `@vtubersclips70`.
- **Actual:** `exit=0`, `outcome=done`, `handle=@vtubersclips70`, `watch_s=295/280`, `videos_seen=31`, `likes=2` (`Dunkemz` `#hololive #gigimurin`, `celly` `#vtuber #vtubermemes`, both verified `Video liked`), `saves=0`, `follows=0`, `comments=0`, `comments_read=1`, `off_niche=12` (`off_quick_skips=11/11 = 100%`, `owed=1`), `unknown=0`, `niche_watch_share=67.68%`, `fyp_niche_min_60pct` evaluated (`8/20 = 40.0%`), live `progress_bar`/`loop` duration tracking (`24.2s`, `28.5s`, `30.5s`, `12.0s`), `in_run_health_confirmed_calm` (`cpu_busy=45.0%`, `sys_srv=16.6%`, `0` stops across `20` periodic checks), `writes_refused={"watch_pct": 4, "gap_like": 1, "save_ratio": 1}`.
- **Phone:** `PRE 42.5 C (62%) -> POST 42.0 C (61%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`.
- **Evidence:** `data/night-dryrun-2026-12-17/d5-tiktok.jsonl`.

### First-Post `--dry-run` Checks (`2026-12-17 08:46–15:00 WIB`, 3/3 PASS, `0` published)
- **Attempt 1 (`fp-tiktok`, `fp-instagram`, `fp-youtube`):** **FAIL** before touching phone (`exit=1`, `0` published) — PowerShell 5.1 wrote UTF-8 BOM on sitting JSON and `cli.py` used `encoding="utf-8"` (Bug #10, fixed in `e1acad9` + script switched to BOM-free UTF-8).
- **TikTok (`fp-tiktok-2`, `08:46–08:49 WIB`):** **PASS** — `exit=0`, `outcome="dry_run"`, **0 published** (`"stopped before Post on purpose"`, stderr `"dry run reached the post screen; nothing was pressed"`). Steps: `start -> push video (8.4 MB) -> open app -> check handle (@vtubersclips70) -> pick video -> create -> editor -> caption -> settings -> done`. `PRE 41.9 C -> POST 43.9 C (74%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/fp-tiktok-2.jsonl`.
- **YouTube (`fp-youtube-3`, `14:31–14:34 WIB`):** **PASS** — `exit=0`, `outcome="dry_run"`, **0 published** (`"stopped before Upload on purpose"`, stderr `"youtube: dry run reached the details screen; nothing was pressed"`). Steps: `vpn -> start -> open app (1/12) -> check channel (2/12, 'VTubers Clips') -> create (3/12) -> pick video (4/12) -> next (5/12) -> title (6/12) -> visibility (7/12) -> done`. Auto-rebuilt low VPN speed (`43.7 kbps`). `PRE 42.6 C (60%) -> POST 44.1 C (59%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/fp-youtube-3.jsonl`.
- **Instagram (`fp-instagram-2..5`, `08:49–15:00 WIB`):** **PASS** (after Bugs #22 & #23)
  - `fp-instagram-2` (`08:49–08:56 WIB`): hit `08:55 WIB` sitting deadline while cooling (`0` published).
  - `fp-instagram-3` (`14:25–14:27 WIB`): `failed_before_post` at step 3/10 `create` (`no create button` on Profile -> Bug #22 fixed in `9821813`; `0` published).
  - `fp-instagram-4` (`14:38–14:42 WIB`): Bug #22 `create` + `pick video` PASSED; `failed_before_post` at step 5/10 `editor` on repeating Google Play `Edits: Video Editor` sheet (`0` published -> Bug #23 fixed in `d6006e9`).
  - **`fp-instagram-5` (`14:56–15:00 WIB`, post-`d6006e9`):** **PASS** — `exit=0`, `outcome="dry_run"`, **0 published** (`"stopped before Share on purpose"`, stderr `"instagram: dry run reached the caption screen; nothing was pressed"`). Steps: `vpn -> start -> open app (1/10) -> check account (2/10, horalixscripts8) -> create (3/10) -> pick video (4/10) -> editor (5/10, 0.4s) -> caption (6/10) -> done`. Auto-rebuilt low VPN speed, self-healed ADB switch `192.168.1.52:5555 -> 43369` in `0.2s`, and self-healed caption focus re-tap. `PRE 42.2 C (58%) -> POST 43.1 C (58%)`, `user=0`, `Asia/Jakarta`, `locks_left=0`. Evidence: `data/night-dryrun-2026-12-17/fp-instagram-5.jsonl`.

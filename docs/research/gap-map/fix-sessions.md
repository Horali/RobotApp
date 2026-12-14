# Warmup fix sessions: plan and done notes

Moved from `handoffs/warmup-research-gaps.md` on 2026-12-13 (task file cap). Sessions add their done note here.

## Session plan (owner 17:20: start them; normal = Sonnet high, high importance = Opus medium, S3 = Neon orchestrator + /delusional)
- Wave 1 started 2026-12-13 17:25: S1 + S2 (Opus medium). Briefs: `docs/briefs/warmup-fix-s1-plan.md`, `warmup-fix-s2-watch.md`.
  The parent thread starts Wave 2 (S3 Neon, S5 + S6 Sonnet high) when both report done.
  Wave 2a started after S2 done: S3 (Neon orchestrator, /goal) + S5 (Sonnet high, brief `docs/briefs/warmup-fix-s5-browse.md`).
  S6 started after S1 done (Sonnet high, brief `docs/briefs/warmup-fix-s6-recovery.md`). S3 prompt: `docs/briefs/warmup-fix-s3-goal-prompt.md` (Neon orchestrator, branch explore/warmup-seed-steer, tag [SST]).
- S1 Plan foundation (ClipMaker warmup_db + presets, RobotApp profile_setup.py): new enrollments get the current
  preset with a version stamp; clear plan names; first post on the `post: true` day (TT-PLAN-2); one session/day
  rule; drop Google steps; IG post-login settle (IG-PLAN-4); one profile field per day reaches the phone
  (IG-PROFILE-1/4/7, YT-SETUP-1); re-enroll vtubers on the new plan.
- S2 Watch and actions (RobotApp warmup/plan.py, base.py, runner engage code): skip 30-40% off-niche, rewatch,
  creator-list niche detection, watch-% estimate, 70-80% before like/save, 15 writes/session cap, 1 comment/session,
  delays between actions.
- S3 Search, phone (RobotApp runners search code + ClipMaker personas/seeds): seed-and-steer on IG, TikTok
  (fix the search button) and YouTube (more long-form). Seed list per brand. Live proof on vtubers.
- S4 Gates (RobotApp + ClipMaker graduation/launch): IG Like-Stick, niche-feed, Account Status; TT Account Check,
  FYP min samples, Like-Stick needs data; YT feed 70%. Fail blocks the first post; unreadable asks on Telegram.
- S5 Posting browse (RobotApp sitting.py, engage.py): IG Reels tab + niche skip, TT For You check. Keep 3-5 min.
- S6 Recovery, cadence, environment (ClipMaker phone_posts.py, warmup_db recovery): ALL-REC, IG/TT/YT-POST,
  ALL-ENV / TT-ENV for new brands.
- S8 Laptop parity (ClipMaker warmup_worker*.py, Chameleon): same rules as S1-S4 in the browser workers
  (IG-DESKTOP, TT-BROWSER, YouTube worker): skip rate, watch-% from real playback, write caps, seed-and-steer,
  one field per day, gates where the web shows them. Shared numbers come from one place.
- S7 Final proof: full fake run, live vtubers dry runs on phone AND laptop, a fresh Sol re-audit of every gap id,
  update the gap map.
- S2 done (2026-12-13): commits `5656323` `8e180c3` `e306a1c` `c223cbe` `1e11386`. For S3: `robotapp.warmup.is_niche(text, brand)`,
  `niche_terms(brand)`, `seed_creators(brand)` (`creators.py`; brand = id, 8-hex key or name), numbers in `warmup/rules.py`,
  write gate `WarmupSessionDriver.can_write()`. Fan-page handles empty: S3 fills them after a traced live search.
  Left: preset day totals (S1), YT long-form video count (S3), off-niche top-up/re-seed (S3), TT copy-link/LIVE and
  YT Watch Later (new UI, no offline proof), posting browse (S5), laptop workers (S8). Lessons: `docs/decisions.md`.
- S1 done (2026-12-13): ClipMaker `718243c` `9e35fd8` `5cd499a` `c43652e` `4a3ba36` `ea144aa` `bd31c35`, RobotApp `b49f905`. Stamped plans (`plan_name` =
  preset id, `plan_version`); first post on the first `post: true` day; one session per WIB day (40 min phone cap);
  IG settle 12-24 h after `first_login_at`; one profile field a night (`phone_warmup.plan_setup_field`, robot
  `max_fields`); Google/Story/grid/Creator steps dropped; preset days fit 15 writes + 1 comment. New rules apply to
  stamped plans only. vtubers re-planned (IG mvp 6d, TT lean 5d, YT aged 5d; IG still paused on checkpoint #11).
  Left: browser worker 40-min cap + one field + calm (S8),
  YT channel creation/country/banner by hand, no 14-day edit freeze code. Lessons: ClipMaker `docs/decisions.md`.
  RESTART NEEDED: the Chameleon bridge and ClipMaker `ui_background.py` still run the old code (started 12-13
  01:59/06:19); restart them before 2026-12-15 00:00 WIB (vtubers day 2, first profile field).
- S3 live night 1 (2026-12-13, `explore/warmup-seed-steer`, PR `#12`): Owner exception (`window_override.json` removed at `00:14 WIB`) ran live Day-1 (`vtubers` User `11`, `0` writes): **TikTok** `100%` search (`@suisei_hosimati_hololive`), `0` wrong, `0` misses, `3` full seed watches in `2.47 min`, `0%` on next `20` items (`#46` matched `#hololive`); **YouTube** (`VTubers Clips` signed in, `0` dialogs) `0%` search (`0` wrong, `0` seed, `0.43m`), `0%` feed (header omitted `@hololive`); **IG** paused `#11`. Post-Night-1 offline fix now on `explore/warmup-seed-steer` (`youtube.py`: verified channel header fallback, Shorts `Go to channel @handle` / `0.92*h` / timer cleanup, `_run_search_query` budget gate; `105` tests passed with real Night 1 XMLs), ready for Night 2. Report: `RobotApp-sst/docs/warmup-seed-steer-report.md`.
- S5 done (2026-12-13): commits `0ce8fdb` (niche watching in engage), `3f63793` (surface helper + sitting wiring + tests), plus the
  browse proof tool `145feb7`. Switch: sitting JSON `upload_sandwich.browse_surface` (`new`/`old` or per platform) and
  `browse_niche_skip`; env `ROBOTAPP_BROWSE_SURFACE`, `ROBOTAPP_BROWSE_NICHE_SKIP`, `ROBOTAPP_BROWSE_IN_DRY_RUN`. Default OLD
  (Home) and niche skip OFF: no live proof yet (the phone lock was held / robot phone off). For S7, outside 05:30-10:00 WIB with
  the lock free and the space VPN up: `python tools/browse_proof.py --platform instagram tiktok youtube --minutes 0.8`
  (RobotApp folder, base Python + PYTHONPATH recipe in HANDOFF; user 11 only, no writes, no post). Pass = each app prints
  `proof=selected` (or `label`) with `fallback=False` and engage `niche={...}` shows quick_skips. Then set
  `DEFAULT_SURFACES = NEW_SURFACE` and `DEFAULT_NICHE_SKIP = True` in `robotapp/browse_surface.py`. Left: IG-FEED-1 day mix (warmup,
  not S5), YT-FEED-3 (laptop worker, S8), search/long-form in YT-FEED-2 (deliberate deviation: balanced routine is a feed scroll).
- S6 done (2026-12-13), ClipMaker commits `d0ef097` `579b9ed` `7b1a389` `761235d` `47597e4` `207e264` `44847aa`. Rules apply to
  STAMPED plans (`plan_version` set) and new brands only; old rows take the old path (tests prove it). Numbers + research lines:
  `ClipMaker/pace_recovery_numbers.py`. Logic: `phone_posts.py` (`stamped_pace`, `verdict`, `pace`), `warmup_recovery.py`,
  `warmup_db.warmup_mode/safety_caps`. Decisions: ClipMaker `docs/decisions.md` "posting pace, recovery tiers and environment (S6)".
  **Flag contract for runners (RobotApp must read it; ClipMaker only writes it):** file `%LOCALAPPDATA%\PhoneLock\recovery_flags.json`
  (same folder as `window_override.json`). Written atomically every 10 min by `tools/phone_robot.tick` and at once by `record_stop`. Missing
  or broken file = no block. Times are UTC ISO strings. Keys under `profiles` are ClipMaker `profile_id`; only stamped profiles with an open
  window appear. Shape: `{"version":1,"updated_at":iso,"profiles":{"<profile_id>":{"platform","brand_id","reason":"action_block|reverted_like|ip_change|needs_human",
  "raised_at":iso|null,"writes_blocked_until":iso|null,"uploads_blocked_until":iso|null,"cap_factor":1.0|0.5,"cap_factor_until":iso|null,"needs_human":null|"needs_human: ..."}}}`.
  Runner rule: before `*_blocked_until` do NO like/save/follow/comment/post/upload for that profile; until `cap_factor_until` multiply every write
  cap by `cap_factor`; if `needs_human` is set, start no work for the profile. ClipMaker already enforces posting + warmup targets itself, so the
  file is a second guard. Humans: `.venv/Scripts/python warmup_recovery.py env-ok|status-ok|stop|rebind <profile_id> "<note>"` (ClipMaker folder).
  **Gap status.** Fixed (commit): ALL-REC-2 (Tier 2 clock needs a person's env-ok record; `207e264`), ALL-REC-3 (retire after 3 failed tests 44 h apart; rewarm 15-20 min + 3-5 likes in the verdict),
  ALL-REC-4 (48 h stop then 50% caps: posting, warmup targets, flag file; `761235d`/`207e264`), IG-POST-3, TT-POST-4, YT-POST-2 (stamped pace; `d0ef097`),
  ALL-ENV-1 + TT-ENV-3 + TT-ENV-4 (device/IP binding, needs_human pause, max 3 stamped TikTok accounts per phone; `761235d`), IG-POST-6 (breaker needs env-ok + status-ok).
  Partial: ALL-REC-5 (status/proxy/originality checks are records a person writes; 7-day blackout covers the 72 h freeze; raw-camera test and fraud-score lookup left),
  ALL-REC-4 (runners must still read the file; reverted-like is only recorded by `stop`, no detector), ALL-REC-3 (phone_warmup light visit length still 10-15 min: it should read `rewarm_minutes`),
  TT-ENV-3 (a proxy shared with another brand is a warning only; `ENV_BLOCK_SHARED_PROXY`; vtubers shares Speed's and Timmy's).
  Already fixed elsewhere: ALL-REC-6 (RobotApp `login_policy.check_login_allowed`: one login, device-move refusal, stop on CAPTCHA, 2 tries a day; the ClipMaker caller runs `login` without `--force`),
  ALL-REC-10 (S2 write cap). Deliberate deviation (owner): ALL-REC-1 (4-day soft rest), ALL-REC-7 (waiver; for stamped accounts it never lifts a recovery block), ALL-REC-8 (light IG likes),
  IG-POST-1, TT-POST-1, YT-POST-1 (balanced routine), IG-POST-2, TT-POST-3, YT-POST-3 (06:00-10:00 WIB window), TT-ENV-1 (space VPN tunnel). Research silent: ALL-REC-9.
  Left (not my files): IG-POST-4, YT-POST-6 (first-post clip rules in `campaign_posts.py`), IG-POST-5, YT-POST-7 (no delete flow; latch exists), TT-POST-2, TT-POST-5 (robot upload code),
  YT-POST-4, YT-POST-5 (`upload.py` has no age gate; auto uploads of a young stamped channel are not refused), ALL-ENV-2, TT-ENV-2 (locale/GPS/SIM read-back needs the phone),
  YT-POST-8 (not verifiable offline), YT-POST-9 (history, not code). Tests: `tests/test_s6_recovery.py` (39). Old failures unchanged: `test_balanced_scheduler`(1), `test_phone_robot_rule6`(1), `test_phone_robot_stdout`(2), `test_upload`.
  Dry run on a copy of the live DB: the 3 vtubers profiles bind with no pause, IG `checkpoint` pause kept. RESTART NEEDED (bridge + `ui_background.py`) to load S1 + S6; the recovery pass then writes the new tables and the flag file.
- 2026-12-13 21:55: bridge + ui_background restarted by the parent (S1 + S6 code live; recovery tables created).
  S8 started (Sonnet high, brief `docs/briefs/warmup-fix-s8-laptop.md`). S4 starts after S3 reports.
- Order: S1 + S2 in parallel -> S3 + S5 + S6 in parallel -> S4 + S8 in parallel -> S7. Total 8 sessions.


## S4 done (2026-12-14)

- ClipMaker code: `d4f5837`, `c164830`, `7c7d2d1`, `8bf390d`, `6820c57`. ClipMaker handoff: `104912a`.
- RobotApp code: `ba95648` reads the phone checks. `deea685` stops a publish tap if the checks expire.
- The first post requires a pass for each check from the last 24 hours. The queue waits if a check expires. Old plans are exempt.
- Results are in ClipMaker's `data/warmup.db`, table `warmup_first_post_gates`. Each result stores the day, UTC time, source, status, and evidence.
- Instagram checks are `ig_like_stick`, `ig_niche_feed`, and `ig_account_status`.
- TikTok checks are `tt_like_stick`, `tt_fyp_niche`, and `tt_account_check`. YouTube uses `yt_feed_niche`.
- All seven S8 laptop hooks are active on the first-post day. An unclear screen returns `unreadable`. The watchdog sends a Telegram NeedsHuman notice.
- Both devices score 20 consecutive items with `creators.is_niche`. Instagram and YouTube need 14 matches. TikTok needs 12. A short sample needs a person.
- S3 adapter contract. The phone's `warmup_done.first_post_evidence.feed` has `checked_at` and `value`. The value is an ordered list of items with distinct `id` and readable `text`. S4 leaves the S3 branch and search files alone.

### Gap status

- **Fixed.** IG-GATE-1, IG-GATE-2, IG-GATE-3, TT-GATE-1, TT-GATE-2, TT-GATE-3, and YT-GATE-1. Policy `d4f5837`, phone `ba95648` and `c164830`, laptop `7c7d2d1`.
- **Fixed.** IG-GATE-4, TT-GATE-4, and TT-NICHE-5 in `8bf390d`. Stamped plans require real actions. TikTok Lean repeats Day 3. TikTok Safe failures and confirmed lost likes wait 48 hours and need an environment audit.
- **Deliberate deviations.** IG-GATE-5, TT-GATE-5, TT-GATE-6, and YT-GATE-3 keep the owner's views policy and existing age checks. The IG non-follower share and the ordinary YouTube Shown in Feed diagnosis remain open.
- **Deliberate deviation.** YT-GATE-2 uses the YouTube feed check. The account identity check stays separate. The owner dropped the Instagram Story and grid checks from IG-GATE-3.

### Tests and release

- ClipMaker passed 21 S4 gate tests, 47 bridge tests, 16 S1 plan tests, and 39 S6 tests. Scheduler, posting, phone warmup, laptop workers, profile setup, the watchdog, and the approval script passed.
- RobotApp passed 3 native check tests, 23 warmup flow tests, and 37 publish safety tests. The sitting, post flow, and post-once files also passed.
- Known ClipMaker failures were the persona preset lookup, one `test_phone_robot_rule6` test, and two `test_phone_robot_stdout` tests. The standalone `test_upload.py` collected zero pytest cases. The isolated balanced scheduler file passed.
- The schema check on a copy of the live backup preserved the legacy account and day rows.
- **Restart needed.** Restart the Chameleon bridge and ClipMaker `ui_background.py` before S7. No process restarted in S4.
- **Left for S7.** Check the real phone and laptop screens. In particular, check the liked lists and account status labels. S4 ran offline only. No phone, adb, or live laptop warmup was used.

## S3b done (2026-12-14)

- RobotApp search code landed in `192f796`, `03e3f7c`, `b7a96e5`, `2ff4e1e`, and `6697c82`.
- RobotApp fixtures and replay landed in `7b55d8a`, `58af993`, `86d75ab`, `79419e8`, `d32e351`, `96b32ea`, `012ae26`, and `3faffaf`.
- RobotApp evidence and seedbench landed in `32dda38` and `122821d`. ClipMaker passes the plan stamp in `dbc7f5c`. The ClipMaker release note is `18ce096`.
- The `seed_and_steer` switch defaults on for a job with `plan_version`. It defaults off for older plans. Set it to `false` in the ClipMaker brand entry in `data/phone_robot.json` to turn it off.
- Stamped jobs allow six search attempts per app per WIB day. The ledger requires 20 minutes between attempts. A creator must match the expected handle before a seed watch.
- YouTube can use an exact configured title with a verified header when the handle is hidden. Creator profile deep links are off.
- The replay uses a fixed feed. YouTube long-form previews count as partial watches. Short watch completion uses an estimate if the app shows no clip length.
- RobotApp passed 880 tests across 83 files with a 150-second limit per file. The final warmup and gate run passed 122 tests. Seedbench passed 9 of 9 replays.
- All six fake command runs passed. ClipMaker passed 104 tests, with one skip, across the scheduler, bridge, phone warmup, and first-post gates.
- **Restart needed.** Restart the Chameleon bridge before 2026-12-15 00:00 WIB so it sends the plan stamp. RobotApp starts a new process for each job.
- **Left for S7.** Verify the real YouTube channel route and the effect on the feed. Instagram remains paused on checkpoint #11. S3b did not use the phone or adb.
- Read saved nightly evidence with `python -m robotapp.warmup.seedbench --app all --mode history --robot-db data/robot.db`.

## S9b done (2026-12-14)

- ClipMaker `bb2dae3` closes item 4. A stamped channel uses the phone for 30 days. Automatic uploads also need Post-20 opt-in and graduation.
- The direct uploader checks the S6 pace, recovery stop, and Post-20 cap before OAuth. It records stamped uploads for the next pace check.
- The UI uses the configured house handle. The CLI can identify the signed-in channel by profile ID or handle. Unstamped accounts keep their prior route.
- All 134 targeted pytest cases and the standalone upload script passed with time limits. The upload tests used fake requests.
- Restart needed for the ClipMaker UI and Chameleon bridge.

## S10 corrections (2026-12-14, from the re-audit `reaudit-2026-12-14.md`)

- **TT-ENV-4 is partial, not fixed.** The 3-accounts-per-phone limit counts stamped TikTok profiles only. The phone already holds 4 TikTok accounts (users 0, 10, 11, 12), 3 unstamped, so a new batch can pass. S6 and S4 notes above that list it as fixed are stale.
- **TT-ENV-3 is partial.** A proxy shared with another brand is only a warning (`ENV_BLOCK_SHARED_PROXY` is False). vtubers, Speed and Timmy share proxy `dbe4201d`.
- **The 14-day profile edit freeze exists.** ClipMaker `514694b` added `warmup_db.profile_edit_freeze_until`, wired in `tools/phone_warmup.py` and `laptop_session.py`. The S1 note "no 14-day edit freeze code" is stale.
- **vtubers Instagram checkpoint #11 was resolved 2026-12-14 01:10** (the screen check showed the logged-in profile, handle `horalixscripts8`). The S3 and S3b notes "IG paused on checkpoint #11" are stale.

## S10 done (2026-12-14)

- RobotApp `784cd5e` (YT-WATCH-1): the YouTube seed phase watched long-form 25-40 s, hard-coded in `_seed_channel`. It now uses `plan_long_watch_s` (3-5.5 min) and a 15 min YouTube seed cap (`MAX_YT_SEED_PHASE_S`). TikTok and Instagram keep the 5.5 min cap. If the day budget is small, the watch shrinks to fit.
- RobotApp `caf12e4` + ClipMaker `be2ecb8` (TT-NICHE-4, TT-SEARCH-1, TT-WATCH-2): a stamped plan keeps `niche_searches` and `off_niche_videos` through `resolve_day_targets`, and `build_warmup_spec` sends them as `targets.niche_searches` and `targets.off_niche`. RobotApp caps niche searches per session (a seed phase or search steer counts 1; re-seeds too). With a plan number sent, `off_niche` is exact (no default 2-3). A stamped light visit sends 0 searches (RobotApp also defaults stamped `light` to 0). Old plans (no `plan_version`) send and read nothing new.
- Left: a day already resolved before this change (vtubers TikTok day 1) has no numbers in `resolved_json`, so it keeps the old behavior. IG and YouTube presets have no search count, so they are not capped.
- Tests: RobotApp 16 new (`tests/test_s10_plan_numbers.py`) + warmup, seedbench, replay, flows, browse, gates, recovery files all pass; ClipMaker 4 new + phone warmup, light, S6, gates, db pass. Known failure unchanged: `test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm` (fixed date, fails without this change too).
- Restart needed: **yes** for the Chameleon bridge and ClipMaker `ui_background.py` (the spec builder changed). RobotApp starts a new process for each job. Restart before 2026-12-15 00:00 WIB.

## S7 Part A (daytime 2026-12-14) - interim note

Run by the S7 test sub-agent on the Infinix (user 11, vtubers) from about 14:20 WIB. Evidence: `data/s7-proof-2026-12-14/` (not in git).

- **Browse proof (step 2): passed, default flipped (RobotApp `966153d`).** IG `proof=selected` (Reels), YT `proof=selected` (Shorts), TT `proof=selected` (For You) on the 2nd run. The 1st TikTok run was `unverified` (cold start: Play sheet over the app); it fell back to the old browse, no error. Quick skips shown on IG/TT. `DEFAULT_SURFACES = NEW_SURFACE`, `DEFAULT_NICHE_SKIP = True`; the dry-run hook stays off. Tests updated (`tests/test_browse_surface.py`).
- **Gate reads (step 3), read-only, zero write targets, scored into a COPY of `warmup.db`:** IG and TT ran; YT did not finish (see below).
  - IG: the handle was never read (`poster._handle()` returned None: IG 456 shows the handle in `action_bar_title` without "@"), so the evidence packet was empty and every gate was `unreadable`. Fixed in `51fb6f3`; the wrong-account guard in the IG warmup is now live too. After the fix: `ig_niche_feed` unreadable (only 2 of 20 reels readable: the sample stops at the first reel with no creator/caption), `ig_account_status` unreadable (page not clear), `ig_like_stick` unreadable (no earlier likes: correct).
  - TT: `tt_fyp_niche` = **fail, 1/20 niche** (honest day-1 number), `tt_account_check` unreadable, `tt_like_stick` unreadable (no earlier likes).
  - YT: the first run read the sing-box screen after a VPN restart (fixed, below); the second run reached the feed but both searches failed and the run hit my 500 s limit. Not scored.
  - Unreadable queued NeedsHuman in the copy-DB proof of the earlier session and never passed. No live `warmup_first_post_gates` row was written (the checks are only due on the first-post day: IG day 6, TT day 4, YT day 5).
- **Fixes found live (code):**
  - `51fb6f3` IG handle read (above).
  - `02b9b25` Play sheet "TikTok needs to download additional files": one close routine `robotapp/play_sheet.py` (Dismiss/Close if in the tree, else Back; never Download; no wait for the control), called by the poster open/post flows and by the warmup driver check (browse, search, seed, gate reads; max 2 s to notice). 5 closes in 90 s end the session (`play_sheet_loop`). The popups.json rule stays as a fallback. Tests: `tests/test_play_sheet_instant.py` (13).
  - Same commit: after a VPN restart the warmup brings its own app back to the front (the YouTube session had read the sing-box screen for a minute).
- **Play download (owner cancelled the task):** I tapped "Download from Play" ONCE before the cancel arrived. Nothing changed: TikTok stays 48.1.4, `lastUpdateTime` 2026-12-13 07:58, 66 splits before and after. I did not touch Play again.
- **Phone facts:** the Infinix is on Wi-Fi "Kos gk atas" (192.168.1.8), the laptop on "Pribadi". The robot's Wi-Fi sync would switch the phone to Pribadi and drop adb, so every live run used a scratch `sitecustomize` hook that turns the sync off for that run only (no repo change). The phone sits at 41-44 C while charging; heat held the work twice. The sing-box VPN dies about 1-2 min into a session on this phone; the recovery restarts it.
- **Test suite:** full RobotApp run passes (rc=0 before the Play fix; after it, 1 failure that only came from my own live run holding the phone lock; it passes alone).

## S7 Part A + B (daytime 2026-12-14) - final note

Same sub-agent, same evidence dir `data/s7-proof-2026-12-14/` (not in git). Owner moved Part B to daytime. All runs: vtubers only, Android user 11, build mode (`build=True`), one real session per app, no Post/Share/Upload, no password or CAPTCHA step. Restart needed: **no** (RobotApp code only; RobotApp starts a new process for each job).

**Commits (RobotApp):** `966153d` browse default flipped; `51fb6f3` IG handle from `action_bar_title`; `02b9b25` Play sheet closes at once; `6a31a3b` seed handle ignores the TikTok badge mark (U+FFFC); `66d793c` YouTube restarts the app once before it says "logged out"; `7bf070c` interim note.

**Real sessions (live `warmup.db`, Day 1 each):**

| App | Time (WIB) | Watched | Items | Off-niche quick skips | Writes | Result |
|---|---|---|---|---|---|---|
| IG | 16:13-16:43 (29.7 min) | 1117 s | 84 (niche 0, off 80) | 32/80 = 40% | 0 | Day 1 done. Day 2 at 2026-12-15 13:43 WIB. |
| TT | 16:46-17:18 (32 min) | 1098 s | 82 (niche 3, off 63) | 29/63 = 46% | 0 | Day 1 stays open (quota not met). Due again tonight. |
| YT | 17:35-17:55 (20 min) | 914 s | 30 (niche 14, off 6, unknown 10) | 1/6 = 17% | 0 | Day 1 done. Day 2 at 2026-12-15 11:55 WIB. |

**Part B checks:**
- One session per account, all under the 40 min cap: **pass**.
- Seed and steer: IG search "hololive" failed (`ok:false`, no seeded creator). YT search "hololive" failed. TT seed worked (exact profile `@suisei_hosimati_hololive`, 3 full watches of about 38 s), but the re-seed failed on the badge mark (fixed in `6a31a3b`). **IG and YT seed search is still unproven.** Cause not found.
- Off-niche skip rate 30-40%: IG 40% (in band), TT 46% (above), YT 17% (below; only 6 off-niche items, so a weak sample).
- Writes after 70-80% watched: **not testable**. IG was watch-only (a checkpoint in the last 168 h), TT saw no niche item in the steer phase, YT Day 1 allows 0 writes. Caps were never close.
- One profile field: **not testable** (no profile field on Day 1).
- Feed niche share (session `watch_stats`, not a gate read): IG 0/84, TT 3/82 (all 3 were the seed watches), YT 14/30. Night 1 was TT 0/20 and YT 0/20. YT is better. IG and TT are not. The 70% target is **not met** on any app. A gate read on TT after the session was 1/20 (fail). I did not run a new gate read after the YT session (phone heat 40-44 C).
- Heat: no session reached 45 C. One run began at 43 C because my own shell chain ignored a failed cool-wait (it ended at 44.9 C). Lesson: chain `wait_cool` with `&&`.

**Live DB changes (backup `ClipMaker/data/warmup.db.bak-s7-yt-false-logout-2026-12-14`):** YouTube raised logout flag #12 on a false alarm (the You tab showed "VTubers Clips"). I resolved the flag (`false_alarm`), resumed the profile and released 1 counted error run. `66d793c` stops the false alarm.

**Laptop workers (step 4): not run live.** The 3 vtubers profile ids are shared by the phone and the laptop. A laptop run would use the one session of the WIB day and could move the account to a second device. The fake-page proof of S8 stands.

**First-post gate reads:** no live `warmup_first_post_gates` row was written (checks are due only on IG day 6, TT day 4, YT day 5). Unreadable never passed. IG feed sample reads 2 of 20 reels; IG Account Status page is not clear to the reader. TT account check is unreadable. These are findings; I did not loosen the gates (owner decision).

**Tonight's night run (2026-12-15 00:00 WIB):**
- IG: Day 2 is due 13:43 WIB, so tonight skips IG. Same as the old plan.
- TT: Day 1 is still open, so tonight runs TT Day 1 again. This is correct.
- YT: Day 2 is due 11:55 WIB, so tonight skips YT.
- No phone pause in `data/robot_pause.json` (brands `{}`). Nothing blocks the 06:00 posting. No fix needed.

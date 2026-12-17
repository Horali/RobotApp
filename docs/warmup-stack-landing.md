# RobotApp Warmup Stack — Phase 2 Landing Guide (`explore/warmup-stack`)

- **Branch:** `origin/explore/warmup-stack` (built in `C:\Users\child\PROJECTS\RobotApp-stack`)
- **Base:** `RobotApp` `origin/main` @ `c603e8e` (contains NSF2 integration `7dc8a36` + handoff update `c603e8e`)
- **Final code commit:** `d6006e9` (Merge 9 `9d36bcc` + 13 live dry-run hardening commits for Bugs #11–#23; all `20/20` `vtubers` live dry-run cells PASS)
- **Final full pytest (`d6006e9`):** **`2,952 passed, 0 failed, 0 skipped, 0 errors`** across **`187`** test files (`404.3s` across 12 disjoint file shards, plain Python 3.12, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `-o addopts=""`, zero `pytest-xdist`)
- **Static & safety gates:**
  - `python -m compileall -q robotapp tests`: **PASS (`RC=0`)**
  - Filtered `check_environment(...)` audit (`H-C17-1`): **`FILTERED_ENV_TOTAL=0`** across all of `robotapp/`
  - `robotapp/warmup/niche_core.py` import purity: **`NON_STD=[]`** (100% pure Python stdlib)
  - `git merge-tree --write-tree origin/main HEAD`: **`0` conflicts** (clean fast-forward / `--no-ff` merge onto `main`)
  - **Phone / ADB usage during prep:** **0 calls** (offline only; night runner owns phone until `09:00 WIB`)

---

## 1. Merge Order, Branch Summary, and Per-Merge Test Totals

All 9 branches were merged strictly one by one onto `explore/warmup-stack` from `origin/main` (`c603e8e`). Full pytest ran after every single merge, and every conflict or post-merge regression was resolved on the stricter/safer side without loosening any gate, `is_niche` check, or safety cap.

| # | Branch (Tip SHA) | Merge Commit (+ Follow-ups) | Diffstat vs Prev | What It Adds | Full Pytest After Merge |
|---|---|---|---|---|---|
| 0 | `origin/main` (`c603e8e`) | base | — | NSF2 integration (`7dc8a36`) + Tier A safety hardening | `2,312 passed, 0 failed` (baseline) |
| 1 | `fix/nsf2-tier-b` (`8b2f64a`) | `ec52ed8` | 25 files (`+1,724/-126`) | Closes all 11 Tier B quality HIGHs (`H-N1`/`H1`, `H2`, `H6`/`H7`, `H8`, `H9`/`H13`, `H-N9`, `H-N10`, `H11`, `H17`/`H18`, `H27`/`H28`) + cheap Tier C hardening + `H-C17-2` residual | **`2,349 passed, 0 failed`** (155 files, `0` conflicts) |
| 2 | `feat/brand-files` (`d4b6618`) | `52052cf`, `18ecfd7`, `00d8e91` | 14 files (`+3,819/-26`) | Canonical `robotapp/warmup/brand_files.py`, `presets/brands/schema.json`, 4 brand JSON files (`vtubers`, `G2G`, `Speed`, `Timmy`), User 0 `proxy_id == ""` & duplicate `phone_space_user` enforcement | **`2,456 passed, 0 failed`** (157 files; `1` ULP fix in `00d8e91` verified `10/10`) |
| 3 | `feat/devloop-email-codes` (`f63ca67`) | `cd42dab` | 20 files (`+4,427/-44`) | Devloop alias generator (`devloop_alias.py`), offline/live email code poller (`robotapp/login/devloop.py`), CLI `account make-alias` & login code integration | `2,525 passed, 1 failed` (161 files; sole failure `test_devloop_e2e_offline.py:599` resolved in Merge 4 `c65bf18`) |
| 4 | `feat/tiktok-google-signin` (`352f682`) | `523e3b0` | 12 files (`+4,252/-180`) | TikTok Google Sign-In flow (`method="google"`), strict GMS account chooser fail-closed handling (2+ accounts, consent, wrong account), XML fixtures | **`2,585 passed, 0 failed`** (163 files; includes `test_devloop_e2e_offline.py` PASS) |
| 5 | `feat/phone-health-guard` (`7dc8a76`) | `65f1404`, `dba20d9` | 33 files (`+4,729/-180`) | Fail-closed preflight & in-run `robotapp/health.py` (battery, temperature, RAM `/proc/meminfo`, CPU load `/proc/loadavg`, screen-timeout restoration) wired into warmup/login/account/post/sitting | **`2,646 passed, 0 failed`** (165 files; `6` pre-health stub fixes in `dba20d9` verified `58/58`) |
| 6 | `feat/phone-slot-swap` (`4691108`) | `ccec41b` | 35 files (`+8,103/-187`) | `robotapp/account_guard.py` (fail-closed screen/handle guard), `robotapp/slot_swap.py` (safe slot swap & outbox), `robotapp/bridge_events.py`, fuzz/adversarial suites | **`2,760 passed, 0 failed`** (170 files, `304.0s`) |
| 7 | `feat/watch-variety` (`726faa1`) | `912a076`, `4a4282d` | 26 files (`+7,269/-584`) | `search_plan.py`, `watch_variety.py`, `watched_memory.py`, `discoveries.py`, diverse long-form/Shorts card selection, inline/end niche-like rates, bridge outbox sync | **`2,846 passed, 0 failed`** (176 files; `1` retry fix in `4a4282d` verified `10/10`) |
| 8 | `explore/shared-niche` (`3a99957`) | `b91da7e` | 11 files (`+2,328/-1,320`) | Pure-stdlib `robotapp/warmup/niche_core.py` single source of truth shared with ClipMaker laptop warmup, thin delegating `creators.py` / `learned_creators.py` / `plan.py` | **`2,916 passed, 0 failed, 0 skipped, 0 errors`** (178 files, `349.4s`) |
| 9 | `explore/night-dryrun` (`b209730`) | `9d36bcc` | 17 files (`+1,285/-84`) | 2026-12-17 live `vtubers` dry-run fixes (Bugs #1–#10: shade/keyguard dismiss, YT long-form `player_control_play_pause_replay_button` + below-player companion `Sponsored` scope + OCR `I`/`l` title-verified homoglyph, cooldown-safe `release_niche_search` across TT/IG/YT, modern TT profile `:id/by_`/`:id/tb5`/singular `Follower`, TT `like_stick_check` Profile retry + Liked tiles, IG `bio`/`name` `0.10h` field band, 3-platform pre-setup watch budget cap, CLI `utf-8-sig` BOM support, `--as-day` gated on `caps.test_brand=true`) | **`2,930 passed, 0 failed, 0 skipped, 0 errors`** (184 files, `441.1s`) |

---

## 2. Conflicts Encountered and Exact Safer-Side Resolutions

### Merge 1 — `fix/nsf2-tier-b` (`ec52ed8`)
- **Git conflicts:** 0.

### Merge 2 — `feat/brand-files` (`52052cf`, `18ecfd7`, `00d8e91`)
- **Git conflicts:** 0.
- **Semantic conflict fixed (`18ecfd7`):** `presets/brands/a3fbbea9b9fb493bb1473577aa94ad95.json` predated Tier B `H-N1`/`H1` and re-introduced bare `"holo"`, `"vallure"`, and unbounded `cuts?[a-z0-9]*`. Tightened `a3fbbea9.json` to remove `"holo"`/`"vallure"` and use boundary-terminated `holocuts?(?![a-z])` / `nijicuts?(?![a-z])`, preserving Tier B precision and 1:1 file-vs-legacy parity (`128/128` targeted pass).
- **Float ULP bug fixed (`00d8e91`):** `robotapp/vpn.py:783-805` `recovery_foreground` could return `0.6000000000058208` for a `0.6s` cap at high Windows `time.monotonic()`. Clamped `rem = min(cap, deadline - time.monotonic())` so timeout never exceeds the requested cap (`test_nsf2_robust_vpn.py` `10/10` pass).

### Merge 3 — `feat/devloop-email-codes` (`cd42dab`)
- **Conflicts (2):**
  1. `robotapp/cli.py:3128` — Kept both `"vpn-check"`, `"setup-next"`, `"release"` lock/window guards AND `and not skip_account_guard` for offline `account make-alias`.
  2. `HANDOFF.md` — Retained both active-tasks blocks cleanly.
- **Post-merge note:** `tests/test_devloop_e2e_offline.py:599` fell back to legacy `Devloop/src/worker.js` when run in a worktree not named `*-devloop-codes`; automatically fixed by Merge 4 (`c65bf18`).

### Merge 4 — `feat/tiktok-google-signin` (`523e3b0`)
- **Conflicts (1):**
  1. `HANDOFF.md` — Kept `ours` (newer stack state). Auto-merged `cli.py` and `ui.py` verified clean.

### Merge 5 — `feat/phone-health-guard` (`65f1404`, `dba20d9`)
- **Conflicts (3):**
  1. `robotapp/cli.py` (6 hunks) — Wrapped `cmd_login` in `attach_in_run_health_guard` while preserving Devloop snapshot/poll AND TikTok `method="google"` dispatch; kept `prev_timeout`/`restore_screen_timeout` + `health_stack` in `cmd_account`; kept `"health"` + `not skip_account_guard` in `main()`.
  2. `robotapp/warmup/instagram.py:272` & `robotapp/warmup/tiktok.py:159` — Preserved Tier A `C10` 5-tuple exception handling with `NonRecoverableStop` re-raise.
- **Follow-up (`dba20d9`):** Added healthy `/proc/meminfo` & `/proc/loadavg` mock responses to 2 pre-health stub phones in `tests/test_tier_a_wp3_nichebench_evidence.py` (`58/58` passed) without loosening fail-closed preflight health guards.

### Merge 6 — `feat/phone-slot-swap` (`ccec41b`)
- **Conflicts (7):**
  1. `robotapp/cli.py` (4 hunks) — Combined `fake_swap_guard` + `health`, `driver = None` + preflight/`health_stack`, and `"health"` + `"guard-check"` in window & lock tuples.
  2. `robotapp/config.py:105` — Combined `ROBOTAPP_ENV_FILE` override with `_default_env_file()` worktree fallback.
  3. `robotapp/post/instagram.py:593` — Kept `allow_saved_chooser: bool = True` + `dismiss_system_shade_or_keyguard` import.
  4. `robotapp/warmup/instagram.py` & `robotapp/warmup/tiktok.py` — Preserved `account_guard` imports AND Tier A `C10` `NonRecoverableStop` re-raise.
  5. `robotapp/warmup/probe_device.py` — Kept accessibility-first probing AND stricter exact-only OCR with `@\s+` whitespace-only normalization (no lookalike/homoglyph folding).
  6. `robotapp/warmup/youtube.py:261` — Kept stricter fail-closed `verify_warmup_account(self, return_to_feed=True)`.
- **Test alignments to stricter merged guards (inside `ccec41b`):**
  - `tests/test_redteam_slot_swap.py` (`test_rt026` 2-arg `wake_if_asleep` stub, `test_rt028` `rid="vision:ocr"`).
  - `tests/test_redteam_fuzz_guards.py` (fixed-daytime clock stub so `test_fuzz_400_slot_swap` does not trip `05:30-10:00 WIB` morning window depending on wall clock).
  - `tests/test_tier_a_wp1_core_safety.py` (`test_cn5` updated for exact-only OCR without lookalike folding).
  - `tests/test_tier_a_wp2_warmup_guards.py` (`test_c10`/`test_c12` aligned to registered `vtubers` brand file and stricter `NonRecoverableStop(kind="wrong_account")`).

### Merge 7 — `feat/watch-variety` (`912a076`, `4a4282d`)
- **Conflicts (7):**
  1. `robotapp/cli.py` & `robotapp/config.py` — Combined watch-variety CLI/config flags with health guard, slot swap, and Devloop hooks.
  2. `robotapp/warmup/base.py` — Merged `brand_file`/`bridge_sink`/`health_guard` with watch-variety `query_memory`/`watched_memory`/`bridge_url`/`outbox`/`_init_watch_variety_state`.
  3. `robotapp/warmup/niche_writes.py` — Merged `allow_writes`/`kind=="niche"`/`_is_own_driver_handle`/`niche_inline_like_prob` WITH Tier A `C6` (`not vtubers_probe or driver.likes > 0`) AND Tier C `_extract_live_authors` + fail-closed `_author_matches`.
  4. `robotapp/warmup/instagram.py`, `tiktok.py`, `youtube.py` — Preserved `account_guard` + `NonRecoverableStop` + `_reveal_long_controls`/`_watch_videos_section` + `clip_is_niche` + YT write parity `C6`.
- **Safety regression caught & fixed inside `912a076` (`H-C17-1`):** Removed **9 filtered `check_environment(...)`** calls introduced by `feat/watch-variety` across `instagram.py`, `tiktok.py`, `watch_variety.py`, and `youtube.py`; verified `FILTERED_ENV_TOTAL=0`.
- **Test alignments inside `912a076`:** Updated `tests/test_redteam_watch_variety.py` (per-platform `vtubers` handles) and `tests/test_watch_variety_flows.py` (`@vtubersclips90` above `View channel`) for strict `account_guard`.
- **Follow-up (`4a4282d`):** Tracked `tried_cards` across retries in `robotapp/warmup/youtube.py:_watch_videos_section` so dead-card retries skip already-attempted cards under `select_diverse_candidates` (`10/10` passed).

### Merge 8 — `explore/shared-niche` (`b91da7e`)
- **Conflicts (6):**
  1. `robotapp/warmup/base.py` — Preserved `is_off_limits_brand`, `brand_files` registration, and User 0 no-proxy guard.
  2. `robotapp/warmup/creators.py` — Thin re-export from `niche_core` preserving object identity (`creators.BRANDS is niche_core.BRANDS`, `is_niche is niche_core.is_niche`), plus `_refresh_brands()` hooked via pure-stdlib `niche_core.register_brand_refresh(_refresh_brands)` and `brand_source()`.
  3. `robotapp/warmup/learned_creators.py` & `robotapp/warmup/plan.py` — Clean delegation to `niche_core`.
  4. `robotapp/warmup/niche_extract.py` — Kept stricter `min(len(cand), len(title_key)) >= 8` + empty-title fail-closed check.
  5. `tests/test_phase2_feed_detection.py` — Kept `assert "holo" not in creators.niche_terms("vtubers")`.
- **`niche_core.py` hardening inside `b91da7e`:** Preserved 100% pure stdlib (`NON_STD=[]`) while keeping all Tier B `H-N1`/`H1` precision fixes (no `"vallure"`, boundary-terminated `holocuts?(?![a-z])` / `nijicuts?(?![a-z])`, `_ocr_thin_char_drop`, `_COOCCUR_GENERIC_ONLY` covering all 21 non-anchor members, `register_brand_refresh`, and stdlib `logging.getLogger("robotapp").warning("... refusing to overwrite")` in `_read_learned_store` for `C9`).
- **Test alignment inside `b91da7e`:** Updated `tests/test_tier_a_wp3_nichebench_evidence.py:423` (`test_c3`) to pass a structured `vp6` topic so both `C3` and `RT-080` (`audio_owned=False` stranger-audio anti-hijack guard) remain strict.

### Merge 9 — `explore/night-dryrun` (`9d36bcc`)
- **Conflicts (3):**
  1. `robotapp/warmup/instagram.py:1468` (`_search_steer`) — Kept both `reserve_live_search` + `release_niche_search()` on cooldown defer (Bug #3) AND `self.driver.search_plan.note_query_started(query)` after budget approval so deferred searches neither burn quota nor phantom-record queries in `search_plan`.
  2. `robotapp/warmup/tiktok.py:1384` (`_search_steer`) — Same combined resolution as `instagram.py`: `reserve_live_search` + `release_niche_search()` first, then `step: search` + `self.driver.search_plan.note_query_started(query)`.
  3. `robotapp/warmup/youtube.py:1152` (`_search_and_watch_long`) — Preserved the stack's `try:` wrapper, `used_query`, `search_plan.note_query_started(q)`, and `select_diverse_candidates` while keeping Bug #3's `live_search_allowed()` pre-check before `take_niche_search()`.
- **Auto-merged files audited:** `robotapp/cli.py` (`utf-8-sig` BOM support across all JSON/caption loaders), `robotapp/warmup/base.py` (`release_niche_search`), `robotapp/warmup/organic_feed.py` & `playback_proof.py` & `seed_steer.py` (`:id/player_control_play_pause_replay_button` + below-player companion `Sponsored` scoping), `robotapp/warmup/profile_setup.py` (modern TikTok + IG bio/name fixes), and `robotapp/warmup/youtube.py` (`tried_cards` + `select_diverse_candidates` preserved alongside `long_watched` + off-center HUD reveal).
- **Safety gate audit on `9d36bcc`:**
  - `FILTERED_ENV_TOTAL=0` across all of `robotapp/`; `niche_core.py` import purity `NON_STD=[]`; `account_guard` and `NonRecoverableStop` intact across all 3 platforms.
  - `5ef4210` (`I`/`l` OCR homoglyph) verified strictly scoped to `YouTubeWarmup._verify_seed_channel()` ONLY when `used_ocr=True`, exact length, `i`/`l`-only diff, and verified channel display title matches on the same header (`probe_device.py`, `test_cn5`, and `test_redteam_slot_swap.py` remain exact-only and green).
  - Drift checks (`ClipMaker-champarity` `tools/sync_* --check` against `RobotApp-stack` `9d36bcc`): `sync_parity_rules.py --check` **PASS (`RC=0`)** (`laptop_parity_rules.json matches RobotApp HEAD 9d36bcc & RobotApp HEAD 9d36bcc`); `sync_brand_files.py --check` (`RC=1`, only `a3fbbea9.json` intentionally tighter) and `sync_laptop_rules.py --check` (`RC=1`, only `niche_core.py` + `laptop_rules.json` intentionally tighter) show zero new drift from `night-dryrun`.
  - `git merge-tree --write-tree origin/main HEAD`: **`0` conflicts**.

---

## 3. ClipMaker Parity Audit (`origin/explore/chameleon-parity` @ `89db32b`)

All three ClipMaker sync scripts in `C:\Users\child\PROJECTS\ClipMaker-champarity` were run in `--check` mode against `C:\Users\child\PROJECTS\RobotApp-stack` (`HEAD b91da7e`), plus direct LF-normalized SHA-256 comparison against both `ClipMaker-champarity` (`89db32b`) and `ClipMaker-phonesync` (`1c23554`).

### Sync Script Results

| Command | Result | Details |
|---|---|---|
| `python tools/sync_parity_rules.py --check --robotapp C:\Users\child\PROJECTS\RobotApp-stack --watch-variety-ref HEAD --safety-ref HEAD` | **PASS (`RC=0`)** | `laptop_parity_rules.json matches RobotApp HEAD b91da7e & RobotApp HEAD b91da7e` |
| `python tools/sync_brand_files.py --check --from-disk --robotapp C:\Users\child\PROJECTS\RobotApp-stack` | **EXPECTED DRIFT (`RC=1`)** | 3 preset JSONs byte-identical; `brand_files.py`, `schema.json`, and `a3fbbea9.json` are **strictly newer & tighter** on `RobotApp-stack` (details below) |
| `python tools/sync_laptop_rules.py --check --from-disk --robotapp C:\Users\child\PROJECTS\RobotApp-stack` | **EXPECTED DRIFT (`RC=1`)** | `niche_core.py` and `laptop_rules.json` on `RobotApp-stack` carry Tier B `H-N1`/`H1` + `C9` logging + 3 `watch-variety` keys not yet synced into `ClipMaker-champarity` |

### LF-Normalized SHA-256 Matrix

| File | `RobotApp-stack` (`b91da7e`) | `ClipMaker-champarity` (`89db32b`) | `ClipMaker-phonesync` (`1c23554`) | Verdict |
|---|---|---|---|---|
| `brand_files.py` | `36b596ec015a` (59,204 B) | `77c180cba65b` (58,365 B) | `36b596ec015a` (59,204 B) | **Byte-identical to `feat/phone-sync`**; ahead of `champarity` by `[RT]` `1293c0f` (`_brands_file_lock` + duplicate `phone_space_user` rejection) |
| `presets/brands/schema.json` | `cf1ebcc615f6` (8,688 B) | `88afe6b315db` (8,302 B) | `cf1ebcc615f6` (8,688 B) | **Byte-identical to `feat/phone-sync`**; ahead of `champarity` by `[RT]` `allOf` User 0 `proxy_id == ""` schema guard |
| `presets/brands/f3a1aa5ae667442fb1f2b799ccad30c7.json` (G2G) | `4ad8e49606b1` (2,331 B) | `4ad8e49606b1` (2,331 B) | `4ad8e49606b1` (2,331 B) | **100% byte-identical** |
| `presets/brands/a271b3cbb90546c8af2c937323f58977.json` (Speed) | `272003451c91` (2,430 B) | `272003451c91` (2,430 B) | `272003451c91` (2,430 B) | **100% byte-identical** |
| `presets/brands/42637bcb169a49798e1507ef3815d5be.json` (Timmy) | `d5ca3cdde816` (2,363 B) | `d5ca3cdde816` (2,363 B) | `d5ca3cdde816` (2,363 B) | **100% byte-identical** |
| `presets/brands/a3fbbea9b9fb493bb1473577aa94ad95.json` (vtubers) | `e6bf20c24fe7` (23,526 B) | `5086dcedf7d4` (23,487 B) | `5086dcedf7d4` (23,487 B) | **Intentionally tighter** (`-holo`, `-vallure`, boundary-terminated `holocuts?`/`nijicuts?` from Tier B `H-N1`/`H1`) |
| `niche_core.py` | `f1a45de670ec` (67,972 B) | `08c1a3d6b304` (65,805 B) | N/A | **Intentionally tighter** (Tier B `H-N1`/`H1`, `C9` warning log, `register_brand_refresh`; pure stdlib `NON_STD=[]`) |
| `presets/warmup/laptop_rules.json` | derived from `b91da7e` | pre-Tier-B + missing 3 watch-variety keys | N/A | Differs only in `a3fbbea9` Tier B tightening, `niche_core_sha256`, and `niche_end_like_boost` / `niche_end_like_rate` / `niche_inline_like_prob` (already present in `laptop_parity_rules.json`) |

> **Important:** Do NOT downgrade `RobotApp` back to `ClipMaker-champarity`'s older copies — every diff above is an intentional safety/precision hardening. After landing `explore/warmup-stack` onto `RobotApp` `main`, run the two ClipMaker sync commands in Section 5 so ClipMaker pulls these stricter files in one clean commit.

---

## 4. Status of `origin/explore/night-dryrun` (`b209730`) & Full Live Dry-Run Sweep (`d6006e9`)

`origin/explore/night-dryrun` (`b209730`, containing Bugs #1–#10, `--as-day`, worktree `.env` fallback, and `docs/night-dryrun-2026-12-17.md`) was merged into `explore/warmup-stack` as Merge 9 (`9d36bcc`, `2,930/2,930` green).

On 2026-12-17 (`09:20–15:00 WIB`), the full `vtubers` live dry-run sweep ran directly on `explore/warmup-stack` (`C:\Users\child\PROJECTS\RobotApp-stack`, Infinix User 11, `0` posts published) until **all `20/20` cells passed** (1 Negative Account Guard + 16/16 warmup days across TikTok/Instagram/YouTube + 3/3 First-Post `--dry-run`, all 7/7 profile setup fields, and live YouTube long-form `kind="long"` x4). Thirteen targeted fixes (Bugs #11–#23, each with unit tests and zero loosened gates) were committed directly on `explore/warmup-stack` (`54c761e` through `d6006e9`):
- **Health & space hygiene (`106b901`, `9cb50d7`, `3a243a5`, `44cf4bb`):** secondary-space idle bloat reclaim (including `com.transsion.plat.appupdate`, never User 0/999/VPN/social apps), benign in-run User 0 zRAM compression distinction, and full CPU/system_server verification before aborting MediaTek cold-start `load1m` streaks.
- **TikTok warmup (`cc9ac10`, `55b0b45`, `fe3b0f4`):** `Liked videos` selection retry, Drafts tile exclusion, modern `:id/f_g` Liked tiles in `first_post.py`, post-tap `Video liked` verify, unchanged bio/name recognition with disabled `Save`, and cold-start Liked tile tap retry.
- **Instagram warmup & poster (`54c761e`, `1f8b156`, `9821813`, `d6006e9`):** Prism inner `EditText` for `bio`/`name` + `Change font` avoidance, Profile recovery before `_reels_loop` + IG/TT `unknown` quick-skip, `_open_reel_camera()` leaving Profile + matching `Create New` (`:id/profile_header_create_button`), and Reel editor Google Play `Edits: Video Editor` sheet escalation (`Back` -> `Close` -> `force_stop`) + `Not now`-before-`Continue` promo safety + explicit Next button ID priority.
- **YouTube warmup & first-post (`e6fe4ea`, `67bd179`):** `You` tab Channel back-stack (`Edit channel` already visible), Litho Shorts OCR fallback in `PhoneGateReader.feed()`, title-verified OCR-only `0`/`o` homoglyph (`@FUWAMOCOch`), and `"Add a description"`/`"Description"` + unchanged bio handling.
- **Final verification (`d6006e9`):** **`2,952 passed, 0 failed, 0 skipped, 0 errors`** (`187` files, `404.3s`), `compileall` `RC=0`, `git merge-tree --write-tree origin/main HEAD` **`0` conflicts**, `NON_STD=[]`, `FILTERED_ENV_FILES=0`, `sync_parity_rules.py --check` **`RC=0`**. Full per-cell evidence is in `docs/night-dryrun-2026-12-17.md`.

---

## 5. Exact Landing Commands (Owner Approval Required)

### Step A — Land `explore/warmup-stack` onto `RobotApp` `main`

```powershell
# 1. Confirm GitHub account is Horali
gh auth switch -h github.com -u Horali

# 2. Update main in the main RobotApp checkout
git -C C:\Users\child\PROJECTS\RobotApp fetch origin
git -C C:\Users\child\PROJECTS\RobotApp checkout main
git -C C:\Users\child\PROJECTS\RobotApp pull --ff-only origin main

# 3. Non-fast-forward merge of the verified warmup stack (0 conflicts)
git -C C:\Users\child\PROJECTS\RobotApp merge --no-ff origin/explore/warmup-stack -m "merge(warmup): land Phase 2 warmup stack (9 branches + live dry-run hardening, 2,952 tests green)"

# 4. Post-merge sanity check
python -m compileall -q C:\Users\child\PROJECTS\RobotApp\robotapp C:\Users\child\PROJECTS\RobotApp\tests

# 5. Push main
git -C C:\Users\child\PROJECTS\RobotApp push origin main
```

### Step B — Sync ClipMaker (`explore/chameleon-parity` / `main`) to RobotApp `main`

Run in the target ClipMaker checkout after Step A pushes `RobotApp` `main`:

```powershell
python tools\sync_brand_files.py --from-disk --robotapp C:\Users\child\PROJECTS\RobotApp
python tools\sync_laptop_rules.py --from-disk --robotapp C:\Users\child\PROJECTS\RobotApp
python tools\sync_parity_rules.py --check --robotapp C:\Users\child\PROJECTS\RobotApp --watch-variety-ref main --safety-ref main
```

Then commit and push the synced ClipMaker files (`brand_files.py`, `niche_core.py`, `presets/brands/schema.json`, `presets/brands/a3fbbea9b9fb493bb1473577aa94ad95.json`, `presets/warmup/laptop_rules.json`) and run ClipMaker's pytest suite.

### Rollback (if ever needed)

```powershell
git -C C:\Users\child\PROJECTS\RobotApp revert -m 1 HEAD
git -C C:\Users\child\PROJECTS\RobotApp push origin main
```

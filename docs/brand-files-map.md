# Brand and Niche Data Map (RobotApp, ClipMaker, CustomBrowser)

Last updated: 2026-12-16
Task: `RobotApp/handoffs/brand-files.md` (branch `feat/brand-files` across 3 worktrees)

This document maps every location in `RobotApp`, `ClipMaker`, and `CustomBrowser` that defines, stores, syncs, or reads brand, niche, creator, persona, platform, device, proxy, email, language/region, or cap configuration.

---

## 1. Current Fragmentation Summary

Today a brand is split across **7 independent sources**:

| Concern | Current Source(s) | Repo |
|---|---|---|
| Brand identity, names, main/fan/related creators, keywords, `gaming`, `compound_roots`, `fan_handle_patterns`, `cooccur_groups`, `platform_seeds` | Hardcoded Python dict `BRANDS` in `robotapp/warmup/creators.py` | RobotApp |
| Laptop copy of `BRANDS`, `GAMING_WORDS`, `OFF_LIMITS_BRANDS`, `RULES` | Generated `presets/warmup/laptop_rules.json` via `tools/sync_laptop_rules.py` (`ast` + `exec` of RobotApp `main`) | ClipMaker |
| Brand record (`kind`, `niche`, `proxy_ref`, `warmup_speed`, `source_type`, `clipper_profile`), `brand_sources`, `personas` (`language`, `target_locale`, `search_queries`, `niche_keywords`, `instagram_start_urls`), `warmup_profiles`, `env_bindings` | SQLite `data/warmup.db` | ClipMaker |
| Phone space (`user`), `proxy_id`, `tiktok_package`, `robot`, `warmup_by_phone`, `no_laptop`, `region`, `device`, routing/waiver flags | `data/phone_robot.json` | ClipMaker |
| Test-brand / uncapped exemptions (`vtubers` User 11) | Hardcoded `VTUBERS_BRAND_ID` / `USER=11` / handles in 6+ RobotApp modules | RobotApp |
| Off-limits brand guards (`GTA 6 Clips` `a71775cd...`) | Duplicated in `plan.py`, `learned_creators.py`, `login/common.py`, `tools/phone_warmup.py`, `warmup_gates.py`, `tools/reenroll_warmup.py` | RobotApp + ClipMaker |
| UI creation & editing of brands/personas | `app/ui/src/fleet/NewBrandWizard.tsx`, `FromLinkWizard.tsx`, `BrandDetailPage.tsx` -> ClipMaker Bridge `/v1/brands`, `/v1/personas`, `/v1/brands/:id/clipping` + Chameleon Daemon `/v1/proxies`, `/v1/folders`, `/v1/profiles`, `/v1/email-accounts` | CustomBrowser |

---

## 2. RobotApp (`RobotApp-brandfiles`)

### 2.1 Core Niche & Creator Modules
- **`robotapp/warmup/creators.py` (L36-782)**
  - `BRANDS` (L36-397): keyed by 8-hex `brand_key` (`a271b3cb` Speed, `42637bcb` Timmy, `f3a1aa5a` G2G, `a3fbbea9` vtubers).
    - Common keys: `names`, `main` (`{name, handle}`), `fan_pages`, `related`, `keywords`, `gaming`.
    - Advanced keys (currently on `a3fbbea9`): `compound_roots`, `fan_handle_patterns`, `cooccur_groups`, `platform_seeds` (`tiktok`, `youtube`, `instagram` with `name`, `handle`, optional `role`, `verified_title`, `alternate_handles`, `legacy_alternate_handles`).
  - Matching constants (L399-407): `_FAN_TOKEN_MIN=6`, `_OCR_FUZZY_ROOT_MIN=5`, `_OCR_AUTO_ROOT_MIN=8`, `_OCR_CONFUSABLE_ROOTS` (17 roots), `_CAMEL_SPLIT_ALLOWED_SHORT` (7 short roots).
  - Public API: `known_brand()`, `niche_terms()`, `niche_reason()`, `is_niche()`, `seed_creators()`, `platform_seed_allowlist()`.
  - Private helpers accessed directly by callers/tests: `_brand_entry()`, `_auto_compound_roots()`, `_ocr_fuzzy_hit()`, `_OCR_CONFUSABLE_ROOTS`, `BRANDS`.
- **`robotapp/warmup/plan.py` (L20-471)**
  - Pure stdlib math/constants: `G2G_BRAND_ID`, `OFF_LIMITS_BRANDS`, `GAMING_WORDS` (30 words), `GENERIC_QUERY_WORDS`, `COMMON_WORDS`, `OFF_NICHE_QUERIES`.
  - Functions: `norm_handle()`, `is_own_account()`, `niche_keywords()`, `split_camel_text()`, `normalize_niche_text()`, `niche_match()`, `is_off_niche()`, watch planning, Like-Stick & FYP ratio evaluators.
- **`robotapp/warmup/rules.py` (L1-135)**
  - Standalone stdlib-only global/per-platform rules (`RULES` dict: watch factors, `min_watch_pct_before_write`, `max_writes_per_session=15`, `max_comments_per_session=1`, `save_like_ratio=0.35`, `gap_s`, `day1_max`). Enforced standalone by `tests/test_warmup_rules.py:19-25`.

### 2.2 Callers of `creators.py` & Brand/Cap Logic in `robotapp/`
- **`robotapp/warmup/__init__.py` (L4, 41-56)**: re-exports `is_niche`, `niche_terms`, `seed_creators`.
- **`robotapp/warmup/base.py` (L28-29, 45-46, 117-272, 490-575, 712-752)**:
  - `WarmupSpec.from_json()` parses ClipMaker job JSON (`brand`, `brand_id`, `user`, `proxy_id`, `profile_id`, `platform`, `targets`, `search_queries`, `niche_keywords`, `time_zone`, etc.).
  - Rejects `OFF_LIMITS_BRANDS` and non-G2G `user == 0`.
  - Calls `known_brand()`, `niche_terms()`, `niche_reason()`.
  - `is_vtubers_test_brand()` (L490-497) bypasses `max_writes_per_session` in `can_write()` (L728).
- **`robotapp/warmup/seed_steer.py` (L17, 180-183, 354-408)**:
  - Calls `platform_seed_allowlist()` and `seed_creators()`.
  - Hardcodes `_VTUBERS_BRAND_ID`, `_VTUBERS_USER=11`, `_VTUBERS_HANDLES` for `_vtubers_build_probe_exempt()`.
- **`robotapp/warmup/instagram.py` (L27, 510-541, 632, 656-699, 956, 1173, 1294-1314)**:
  - Calls `is_niche()`, `platform_seed_allowlist()`, `driver.is_vtubers_test_brand()`, and `_is_nsf2_long_session()` (checks `brand_ref` for `vtubers`/`a3fbbea9`).
- **`robotapp/warmup/tiktok.py` (L26, 587-595, 1076, 1182)**: calls `is_niche()`, `platform_seed_allowlist()`, `driver.is_vtubers_test_brand()`.
- **`robotapp/warmup/youtube.py` (L20-22, 766, 836, 1275, 1872, 2183)** & **`youtube_route.py` (L21, 268)**: call `creators.is_niche()`, `platform_seed_allowlist()`.
- **`robotapp/warmup/feed_enrich.py` (L15, 371, 381, 676)**: calls `is_niche()`, `niche_reason()`.
- **`robotapp/warmup/organic_feed.py` (L20, 26-32, 159-198, 457)**: calls `is_niche()`, hardcodes `VTUBERS_BRAND_ID`/`USER`/`HANDLES`.
- **`robotapp/warmup/niche_image.py` (L15, 51, 355-365, 392)**: directly reads `creators._brand_entry()` and `creators.BRANDS.get("a3fbbea9")`.
- **`robotapp/warmup/seedbench.py` (L16, 20-312)** & **`nichebench.py` (L33, 78-82, 136-140, 209-2228)**:
  - **Frozen invariant**: `nichebench.frozen_checksum()`, `tests/test_seedbench.py:16`, `tests/test_seed_allowlist.py:35`, and `tests/test_phase2_feed_detection.py:1609` assert `tuple(sorted(creators.niche_terms("vtubers"))) == FROZEN_VTUBERS_TERMS` (273 terms, SHA-256 `8b57d8da...`).
- **`robotapp/warmup/learned_creators.py` (L22-48)**: stores per-brand learned handles in `data/learned_creators.json`; blocks `OFF_LIMITS_BRANDS`.
- **`robotapp/warmup/replay_screen.py` (L22, 945-985)**: imports `is_niche`, `seed_creators("a3fbbea9")`, builds vtubers replay spec.
- **`robotapp/browse_niche.py` (L53-60, 114-116)** & **`robotapp/sitting.py` (L65-178, 652, 724-730)**: posting Upload Sandwich niche browsing calls `creators.known_brand()` / `creators.is_niche()`.
- **`robotapp/cli.py` (L2408, 2535)**: `cmd_warmup()` calls `creators.is_niche()` on `feed_niche`.
- **`robotapp/registry.py` (L24-147)**: `data/robot.db` tables `spaces` and `brands` (currently empty on live phone because ClipMaker passes space/proxy per job).
- **Locale/Region/Space/Account helpers**: `robotapp/g2g.py`, `robotapp/post/tiktok.py`, `robotapp/timezone.py`, `robotapp/spaces.py`, `robotapp/leakcheck.py`, `robotapp/doctor.py`, `robotapp/login/common.py` (`BLOCKED_PROFILE_IDS`, `BLOCKED_EMAILS`), `robotapp/secrets.py` (Chameleon client).

---

## 3. ClipMaker (`ClipMaker-brandfiles`)

### 3.1 Sync & Laptop Rules
- **`tools/sync_laptop_rules.py` (L1-144)**:
  - Reads `robotapp/warmup/{rules,creators,plan}.py` from `../RobotApp` (`git show main:...` or `--from-disk`), extracts `RULES`, `BRANDS`, `GAMING_WORDS`, `OFF_LIMITS_BRANDS`, `_FAN_TOKEN_MIN`, writes `presets/warmup/laptop_rules.json`.
  - `--check` compares `comparable(have) == comparable(doc)` (ignoring `synced_from`).
- **`presets/warmup/laptop_rules.json` (L1-357)**: generated snapshot read by `laptop_rules.py` (`@lru_cache`).
- **`laptop_rules.py` (L1-446)**:
  - Mirrors `creators.py`: `brand_entry()`, `known_brand()`, `niche_terms()`, `_fan_page_hit()`, `is_niche()`, `niche_kind()`, `seed_creators()`, `seed_queries()`, `own_keywords()`.
  - Watch planner (`plan_item_watch()`, `plan_long_watch_s()`), `effective_caps()`, `WriteGate`.
- **`tests/test_s8_laptop_rules.py` (L37-149)**:
  - `test_json_matches_robotapp_main()` runs `sync_laptop_rules` drift check.
  - `test_niche_logic_matches_robotapp_creators()` directly imports `robotapp.warmup.creators` and compares `known_brand`, `niche_terms`, `seed_creators`, `is_niche` across all 4 brands + unknown + off-limits.

### 3.2 Warmup Workers, Gates, Scheduler & Phone Drivers
- **`niche.py` (L1-75)**: `GAMING_WORDS`, `niche_keywords()`, `niche_match()`.
- **`laptop_session.py` (L1-572)**: `SessionContext` reads `warmup_profiles` (`brand_id`, `persona_id`), computes caps/mode, calls `WriteGate` & `warmup_gates.score_feed`.
- **`warmup_worker.py` (YouTube)**, **`warmup_worker_instagram.py` (IG)**, **`warmup_worker_tiktok.py` (TT)**: call `laptop_rules` (`seed_queries`, `seed_creators`, `niche_terms`, `is_niche`, `own_keywords`, `plan_item_watch`, `WriteGate`) and `niche.py` (`niche_keywords`, `niche_match`).
- **`warmup_gates.py` (L23, 56-68, 394)**: dynamically imports `robotapp.warmup.creators` from `ROBOTAPP_DIR` (fallback `niche.py`); hardcodes `OFF_LIMITS = "a71775cd"`.
- **`scheduler.py` (L1-850)**: excludes `OFF_LIMITS_BRANDS`, routes phone vs laptop warmup.
- **`tools/phone_warmup.py` (L60-61, 1418-1566)**: hardcodes `OFF_LIMITS_BRANDS`, `G2G_BRAND_ID`; `build_warmup_spec()` combines `warmup.db` (`brands`, `personas`, `warmup_profiles`) + `data/phone_robot.json` into the JSON spec for RobotApp.
- **`tools/phone_robot.py`** & **`phone_posts.py`** & **`campaign_posts.py`**: read `data/phone_robot.json` (`user`, `proxy_id`, `tiktok_package`, `robot`, `warmup_by_phone`, `no_laptop`, `region`, `device`, routing flags) + `warmup.db`.
- **`tools/reenroll_warmup.py` (L26-31)**: hardcodes `PROTECTED_BRANDS` (Speed, Timmy, G2G, GTA 6).

### 3.3 Presets & Database (`warmup.db`)
- **`warmup_db.py`**: SQLite schema v9 (`personas`, `brands`, `brand_sources`, `campaigns`, `campaign_platform_accounts`, `warmup_profiles`, `warmup_days`, `warmup_actions`, `warmup_sessions`, `warmup_quotas`, `warmup_flags`, `uploads`, `env_bindings`, `recovery_events`, `warmup_first_post_gates`).
- **`presets/warmup/personas.json`**: 4 fallback preset personas (`persona_gamer_01`, `persona_enthusiast`, `persona_indo_global`, `persona_indo_local`).
- **`presets/warmup/*day.json`**: 6 schedule presets (`fast`/`standard` x 3 platforms).
- **`presets/night_shift.json`**, **`presets/house.json`**, **`presets/streamers/*.json`**, **`presets/taste/<brand_key>.json`**.

### 3.4 ClipMaker Bridge API (`bridge/`)
- **`bridge/brands.py` (L1-484)**: `BrandIn`, `CampaignIn`, `RequirementsIn`, `prepare_brand()`, `run_setup()` (creates Chameleon folder & profiles, enrolls in `warmup_profiles`), `delete_brand()`, `replace_account()`.
- **`bridge/personas.py` (L1-222)**: `PersonaIn`, `PersonaPatch`, `create`, `update`, `list_all`, `find`.
- **`bridge/routes/library.py`**: `/v1/brands` (`GET`, `POST`), `/v1/brands/{id}` (`GET`, `DELETE`), `/v1/brands/draft-from-campaign`, `/v1/brands/{id}/campaigns`, `/v1/personas*`, `/v1/jobs/{id}`.
- **`bridge/routes/clipping.py`**: `GET /v1/clipper/profiles`, `GET/PUT /v1/brands/{id}/clipping`.

---

## 4. CustomBrowser / Chameleon (`CustomBrowser-brandfiles`)

### 4.1 Architecture
- **ClipMaker Bridge (`engineApi` -> IPC `bridge:call`, `/v1/*`)**: manages brands, personas, campaigns, clipping, warmup timelines, flags, jobs. Spawned by `app/src/main/bridge-supervisor.ts` (`python -u -m bridge --port 0`). Allow-listed methods: `GET|POST|PUT|PATCH|DELETE`.
- **Chameleon Daemon (`api` -> IPC `api:call`, `/v1/*`)**: Fastify on `127.0.0.1:38100`, SQLite `custombrowser.db`. Manages profiles, proxies, folders (1 folder per brand), email accounts & assignments, onboarding runs, login states.

### 4.2 Fleet UI (`app/ui/src/fleet/`)
- **`NewBrandWizard.tsx` (L1-586)**:
  - 6 steps: `Type`, `Campaign` (skipped for `niche`), `Niche` (name, niche, platforms, warmup_speed, video source/recipe/twitch), `Persona` (new/existing, AI draft, name, tone, language, target_locale, display_name, bio, avatar, `search_queries`, `niche_keywords`, IG reels), `Proxy` (daemon `/v1/proxies`), `Review`.
  - Submit (`createBrand()`): `POST /v1/brands` -> optional `PUT /v1/personas/:id/avatar` -> `PUT /v1/brands/:id/clipping`.
  - Missing fields needed for brand files: device mode (`phone` space user id vs `laptop` Chameleon profiles), creators/fan pages/related creators, per-platform email type (`devloop_alias` / `gmail` / `google_signin`), caps/test brand flag, region/timezone.
- **`FromLinkWizard.tsx` (L1-119)**: default "+ New brand" entry (toggles to `NewBrandWizard`); reuses `StepNiche`, `StepPersona`, `StepProxy`, `createBrand()`.
- **`BrandDetailPage.tsx` (L1-687)**:
  - Displays header, account cards, day plan table, persona card (`EditPersonaDialog` edits only `display_name`, `bio`, `avatar`), campaigns card.
  - Missing: brand file / brand config edit UI (niche keywords, search queries, creators/fan pages, platforms, device/space, proxy, email type per platform, language/region, caps/test brand).
- **`types.ts` (L1-233)** & **`api.ts` (L1-209)**: TypeScript interfaces for `Brand`, `Persona`, `Campaign`, `BrandClipping`, `Proxy`, `Profile`, `EmailAccount`.
- **Tests**: Node built-in test runner (`node --test tests/*.test.cjs`, notably `tests/brand-from-link.test.cjs`), `npm run typecheck`, `npm run build` in `app/`.

---

## 5. The 4 Active Brands Today (Conversion Targets)

| Brand ID (`key`) | Name | Device / Space | Proxy ID | Platforms & Handles | Persona | Caps |
|---|---|---|---|---|---|---|
| `f3a1aa5ae667442fb1f2b799ccad30c7` (`f3a1aa5a`) | G2GChannel Clips | Phone User 0 (`no_laptop: true`, `trill`) | `""` (home ID) | YT (`FaizChess`), TT (`gtwogchannelclips`) | `persona_hoops_debate_guy` (`English`, `en-US`, `Asia/Jakarta`) | standard |
| `a271b3cbb90546c8af2c937323f58977` (`a271b3cb`) | Speed Expedia Clips | Phone User 10 + Chameleon profiles | `dbe4201d-8721-48e2-8488-e1c09ab59f3a` | YT (`speedexpediacli`), TT (`speedexpediacli`), IG (`speedexpediacli90`) | `persona_jordan` (`English`, `en-US`, `America/New_York`) | standard |
| `42637bcb169a49798e1507ef3815d5be` (`42637bcb`) | Timmy Clips | Phone User 12 + Chameleon profiles | `dbe4201d-8721-48e2-8488-e1c09ab59f3a` | YT (`TaylorHayes-e7c`), TT (`timmyclips56`), IG (`timmyclips92`) | `persona_kai` (`English`, `en-US`, `America/New_York`) | standard |
| `a3fbbea9b9fb493bb1473577aa94ad95` (`a3fbbea9`) | vtubers Clips | Phone User 11 + Chameleon profiles | `dbe4201d-8721-48e2-8488-e1c09ab59f3a` | YT (`vtubersclips90`), TT (`vtubersclips70`), IG (`horalixscripts8`) | `persona_marcus_2` (`English`, `en-US`, `America/New_York`) | `test_brand` (uncapped) |

*Off-limits (never given a brand file; stays blocked in `OFF_LIMITS_BRANDS`):* GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce`).

---

## 6. Key Invariants & Watch-Outs

1. **Frozen VTubers terms checksum**: `niche_terms("vtubers")` / `niche_terms("a3fbbea9")` MUST remain the exact 273 sorted terms in `seedbench.FROZEN_VTUBERS_TERMS` (SHA-256 `8b57d8da...`), and `platform_seed_allowlist("a3fbbea9", ...)` MUST keep exact counts (`ig=21`, `tt=22`, `yt=34`).
2. **Private `creators` compatibility**: `robotapp/warmup/niche_image.py` and `tests/test_phase2_feed_detection.py` access `creators.BRANDS`, `creators._brand_entry`, `_auto_compound_roots`, `_ocr_fuzzy_hit`, `_OCR_CONFUSABLE_ROOTS`. Keep `creators.BRANDS` populated from the brand files (with fallback) so all callers and tests keep working seamlessly.
3. **Drift check & cross-repo parity**: `tools/sync_laptop_rules.py` and `tests/test_s8_laptop_rules.py` currently read `creators.py` from `../RobotApp` `main`. Extend the sync/drift check so both repos load the same schema-validated `presets/brands/*.json` files and verify zero drift between RobotApp and ClipMaker.
4. **Hard safety boundaries**: Never weaken `OFF_LIMITS_BRANDS`, User 0 = G2G only, `publish_latch`, battery/thermal limits, CAPTCHA pause, or posting windows.

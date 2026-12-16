# Red-Team Warmup Stack Measurement

- **Timestamp:** `2026-12-17 03:41:32 WIB`
- **Elapsed:** `1938.4s`
- **Branches measured:** `19`

## 1. Per-Branch Test Suite Results

| Branch | HEAD | Passed | Failed | Errors | Skipped | RT Tests (Pass/Fail) | Typecheck | Time (s) | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |
| `robotapp:feat/phone-slot-swap` | `5bd807b` | 2268 | 1 | 0 | 0 | 0/0 | N/A | 600.0 | **FAIL** |
| `robotapp:feat/watch-variety` | `ea9db30` | 2208 | 0 | 0 | 0 | 0/0 | N/A | 516.5 | **GREEN** |
| `robotapp:feat/tiktok-google-signin` | `1007411` | 2220 | 0 | 0 | 0 | 0/0 | N/A | 512.6 | **GREEN** |
| `robotapp:feat/phone-health-guard` | `49a16fe` | 2195 | 0 | 0 | 0 | 0/0 | N/A | 453.7 | **GREEN** |
| `robotapp:feat/brand-files` | `2c162ec` | 2188 | 0 | 0 | 0 | 0/0 | N/A | 611.8 | **GREEN** |
| `robotapp:feat/devloop-email-codes` | `8a44380` | 1327 | 0 | 0 | 0 | 0/0 | N/A | 441.6 | **GREEN** |
| `robotapp:explore/shared-niche` | `aef2e81` | 2139 | 15 | 0 | 0 | 0/0 | N/A | 546.4 | **FAIL** |
| `robotapp:explore/redteam` | `bc9b76e` | 0 | 0 | 0 | 0 | 0/0 | N/A | 0.1 | **GREEN** |
| `clipmaker:feat/phone-sync` | `896f86b` | 739 | 5 | 0 | 1 | 0/0 | N/A | 258.5 | **FAIL** |
| `clipmaker:feat/search-plan` | `d10d5c0` | 738 | 5 | 0 | 1 | 0/0 | N/A | 233.7 | **FAIL** |
| `clipmaker:feat/brand-files` | `fa61fb5` | 721 | 5 | 0 | 1 | 0/0 | N/A | 188.4 | **FAIL** |
| `clipmaker:feat/warmup-view` | `93680f2` | 719 | 6 | 0 | 1 | 0/0 | N/A | 175.0 | **FAIL** |
| `clipmaker:feat/laptop-warmup-parity` | `5c5d166` | 732 | 5 | 0 | 1 | 0/0 | N/A | 195.6 | **FAIL** |
| `clipmaker:feat/devloop-email-codes` | `4a458a6` | 720 | 6 | 0 | 1 | 0/0 | N/A | 424.6 | **FAIL** |
| `custombrowser:feat/brand-setup-ui` | `4ca014b` | 118 | 0 | 0 | 2 | 0/0 | PASS | 97.6 | **GREEN** |
| `custombrowser:feat/search-plan` | `ef916ac` | 108 | 1 | 0 | 2 | 0/0 | PASS | 74.8 | **FAIL** |
| `custombrowser:feat/brand-files` | `d26c53e` | 104 | 0 | 0 | 2 | 0/0 | PASS | 66.8 | **GREEN** |
| `custombrowser:feat/warmup-view` | `2d4b0b3` | 104 | 0 | 0 | 2 | 0/0 | PASS | 43.2 | **GREEN** |
| `custombrowser:feat/devloop-email-codes` | `91a7328` | 103 | 0 | 0 | 2 | 0/0 | PASS | 31.8 | **GREEN** |
| **TOTAL** | — | **19451** | **49** | **0** | **16** | **0/0** | — | **1938.4** | — |

## 2. Findings Open / Closed by Severity (`docs/redteam-findings.md`)

| Severity | Open | Closed | Other (Owner/Deferred) | Total |
| --- | ---: | ---: | ---: | ---: |
| **CRITICAL** | 33 | 0 | 0 | 33 |
| **HIGH** | 52 | 0 | 0 | 52 |
| **MEDIUM** | 3 | 0 | 0 | 3 |
| **LOW** | 0 | 0 | 0 | 0 |

## 3. Cross-Branch Sync & Drift Checks

| Check | Result | Detail |
| --- | --- | --- |
| brand_files sync (feat/brand-files: CM vs RA) | **PASS** | `brand_files.py and 5 presets/brands files match RobotApp working copy (RobotApp-brandfiles)` |
| brand_files sync (phone-sync vs phone-slot-swap) | **PASS** | `brand_files.py and 5 presets/brands files match RobotApp working copy (RobotApp-slotswap)` |
| niche_core + laptop_rules sync (laptop vs shared-niche) | **PASS** | `laptop_rules.json and niche_core.py match RobotApp working copy (RobotApp-shared)` |
| brand_files.py identity (CM brand-files vs search-plan) | **PASS** | `match` |
| presets/brands/schema.json identity (CM brand-files vs search-plan) | **PASS** | `match` |

## 4. Failing Tests Detail

### `robotapp:feat/phone-slot-swap` (`5bd807b`)
- `tests.test_nsf2_s11_provenance::test_real_s11_corpus_role_distribution_chronology_and_no_failure_reuse`

### `robotapp:explore/shared-niche` (`aef2e81`)
- `tests.test_nsf2_batch_c_resilience::test_u2screen_rebinds_and_retries_on_remote_disconnected`
- `tests.test_search_stream::test_enabled_runner_uses_back_to_open_next_unwatched_tile[youtube]`
- `tests.test_search_stream::test_enabled_runner_uses_back_to_open_next_unwatched_tile[tiktok]`
- `tests.test_search_stream::test_enabled_runner_uses_back_to_open_next_unwatched_tile[instagram]`
- `tests.test_search_stream::test_disabled_runner_keeps_the_seed_and_home_flow[youtube]`
- `tests.test_search_stream::test_disabled_runner_keeps_the_seed_and_home_flow[tiktok]`
- `tests.test_search_stream::test_disabled_runner_keeps_the_seed_and_home_flow[instagram]`
- `tests.test_nsf2_tiktok::test_normal_seed_phase_respects_tight_must_finish_by_hard_deadline`
- `tests.test_nsf2_tiktok::test_long_session_grid_pagination_reaches_ten_distinct_full_watches_with_one_search`
- `tests.test_nsf2_tiktok::test_long_session_player_continuation_reaches_ten_distinct_full_watches_whole_session`
- `tests.test_nsf2_tiktok::test_long_session_respects_hard_deadline`
- `tests.test_nsf2_verified_continuation::test_nsf2_verified_continuation_bounded_exit_at_must_finish_by[tiktok]`
- `tests.test_nsf2_yt_shorts_ocr::test_shorts_ocr_crops_fullscreen_shorts_only_and_offsets_bounds`
- `tests.test_warmup_search_replay::test_tiktok_hololive_fyp_not_trapped_as_live_room`
- `tests.test_first_post_checks::test_u2_ocr_runs_only_when_the_caller_requests_it`

### `clipmaker:feat/phone-sync` (`896f86b`)
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`

### `clipmaker:feat/search-plan` (`d10d5c0`)
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`

### `clipmaker:feat/brand-files` (`fa61fb5`)
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`

### `clipmaker:feat/warmup-view` (`93680f2`)
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_s8_laptop_rules::test_json_matches_robotapp_main`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`

### `clipmaker:feat/laptop-warmup-parity` (`5c5d166`)
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`

### `clipmaker:feat/devloop-email-codes` (`4a458a6`)
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_s8_laptop_rules::test_json_matches_robotapp_main`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`

### `custombrowser:feat/search-plan` (`ef916ac`)
- `onboarding-runner.test.cjs::a stub run: steps, a wall that needs 'I've finished', a wall that needs a value, then done`


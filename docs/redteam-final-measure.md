# Red-Team Warmup Stack Measurement

- **Timestamp:** `2026-12-17 05:55:15 WIB`
- **Elapsed:** `1641.0s`
- **Branches measured:** `19`

## 1. Per-Branch Test Suite Results

| Branch | HEAD | Passed | Failed | Errors | Skipped | RT Tests (Pass/Fail) | Typecheck | Time (s) | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |
| `robotapp:feat/phone-slot-swap` | `4691108` | 2478 | 0 | 0 | 0 | 209/0 | N/A | 557.8 | **GREEN** |
| `robotapp:feat/watch-variety` | `60c9021` | 2264 | 1 | 0 | 0 | 57/0 | N/A | 445.3 | **FAIL** |
| `robotapp:feat/tiktok-google-signin` | `352f682` | 2297 | 0 | 0 | 0 | 77/0 | N/A | 506.1 | **GREEN** |
| `robotapp:feat/phone-health-guard` | `7dc8a76` | 2233 | 0 | 0 | 0 | 38/0 | N/A | 501.1 | **GREEN** |
| `robotapp:feat/brand-files` | `d4b6618` | 2278 | 0 | 0 | 0 | 90/0 | N/A | 550.2 | **GREEN** |
| `robotapp:feat/devloop-email-codes` | `f63ca67` | 1367 | 1 | 0 | 0 | 38/0 | N/A | 399.2 | **FAIL** |
| `robotapp:explore/shared-niche` | `3a99957` | 2204 | 15 | 0 | 0 | 65/0 | N/A | 493.8 | **FAIL** |
| `robotapp:explore/redteam` | `84bc708` | 13 | 0 | 0 | 0 | 13/0 | N/A | 7.4 | **GREEN** |
| `clipmaker:feat/phone-sync` | `1c23554` | 845 | 5 | 0 | 0 | 105/0 | N/A | 161.7 | **FAIL** |
| `clipmaker:feat/search-plan` | `c459b4c` | 851 | 5 | 0 | 0 | 112/0 | N/A | 158.4 | **FAIL** |
| `clipmaker:feat/brand-files` | `1fa8355` | 745 | 5 | 0 | 0 | 23/0 | N/A | 138.9 | **FAIL** |
| `clipmaker:feat/warmup-view` | `aedb0cf` | 750 | 6 | 0 | 0 | 30/0 | N/A | 165.5 | **FAIL** |
| `clipmaker:feat/laptop-warmup-parity` | `ce7a7b3` | 770 | 5 | 0 | 0 | 37/0 | N/A | 130.9 | **FAIL** |
| `clipmaker:feat/devloop-email-codes` | `47c13ca` | 765 | 6 | 0 | 0 | 41/0 | N/A | 260.1 | **FAIL** |
| `custombrowser:feat/brand-setup-ui` | `4b9c7b7` | 177 | 0 | 0 | 2 | 59/0 | PASS | 43.0 | **GREEN** |
| `custombrowser:feat/search-plan` | `cc11be0` | 127 | 1 | 0 | 2 | 19/0 | PASS | 34.7 | **FAIL** |
| `custombrowser:feat/brand-files` | `1080438` | 111 | 0 | 0 | 2 | 7/0 | PASS | 33.4 | **GREEN** |
| `custombrowser:feat/warmup-view` | `d60ccec` | 111 | 0 | 0 | 2 | 7/0 | PASS | 26.9 | **GREEN** |
| `custombrowser:feat/devloop-email-codes` | `be48a0f` | 117 | 0 | 0 | 2 | 13/0 | PASS | 31.0 | **GREEN** |
| **TOTAL** | — | **20503** | **50** | **0** | **10** | **1040/0** | — | **1641.0** | — |

## 2. Findings Open / Closed by Severity (`docs/redteam-findings.md`)

| Severity | Open | Closed | Other (Owner/Deferred) | Total |
| --- | ---: | ---: | ---: | ---: |
| **CRITICAL** | 0 | 33 | 0 | 33 |
| **HIGH** | 0 | 53 | 0 | 53 |
| **MEDIUM** | 0 | 3 | 0 | 3 |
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

### `robotapp:feat/watch-variety` (`60c9021`)
- `tests.test_instagram_seed_niche::test_off_niche_reels_re_searches_rotate_queries[queries0-expected0-1]`

### `robotapp:feat/devloop-email-codes` (`f63ca67`)
- `tests.test_signal_hygiene::test_engage_detaches_screen_and_uses_input_driver`

### `robotapp:explore/shared-niche` (`3a99957`)
- `tests.test_nsf2_batch_c_resilience::test_u2screen_rebinds_and_retries_on_remote_disconnected`
- `tests.test_nsf2_tiktok::test_normal_seed_phase_respects_tight_must_finish_by_hard_deadline`
- `tests.test_nsf2_tiktok::test_long_session_grid_pagination_reaches_ten_distinct_full_watches_with_one_search`
- `tests.test_nsf2_tiktok::test_long_session_player_continuation_reaches_ten_distinct_full_watches_whole_session`
- `tests.test_nsf2_tiktok::test_long_session_respects_hard_deadline`
- `tests.test_nsf2_verified_continuation::test_nsf2_verified_continuation_bounded_exit_at_must_finish_by[tiktok]`
- `tests.test_nsf2_yt_shorts_ocr::test_shorts_ocr_crops_fullscreen_shorts_only_and_offsets_bounds`
- `tests.test_search_stream::test_enabled_runner_uses_back_to_open_next_unwatched_tile[youtube]`
- `tests.test_search_stream::test_enabled_runner_uses_back_to_open_next_unwatched_tile[tiktok]`
- `tests.test_search_stream::test_enabled_runner_uses_back_to_open_next_unwatched_tile[instagram]`
- `tests.test_search_stream::test_disabled_runner_keeps_the_seed_and_home_flow[youtube]`
- `tests.test_search_stream::test_disabled_runner_keeps_the_seed_and_home_flow[tiktok]`
- `tests.test_search_stream::test_disabled_runner_keeps_the_seed_and_home_flow[instagram]`
- `tests.test_first_post_checks::test_u2_ocr_runs_only_when_the_caller_requests_it`
- `tests.test_warmup_search_replay::test_tiktok_hololive_fyp_not_trapped_as_live_room`

### `clipmaker:feat/phone-sync` (`1c23554`)
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`

### `clipmaker:feat/search-plan` (`c459b4c`)
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`

### `clipmaker:feat/brand-files` (`1fa8355`)
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`

### `clipmaker:feat/warmup-view` (`aedb0cf`)
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_s8_laptop_rules::test_json_matches_robotapp_main`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`

### `clipmaker:feat/laptop-warmup-parity` (`ce7a7b3`)
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`

### `clipmaker:feat/devloop-email-codes` (`47c13ca`)
- `tests.test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
- `tests.test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
- `tests.test_s8_laptop_rules::test_json_matches_robotapp_main`
- `tests.test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
- `tests.test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
- `tests.test_persona_queries::test_pool_resolution_persona_then_preset_then_default`

### `custombrowser:feat/search-plan` (`cc11be0`)
- `onboarding-runner.test.cjs::a stub run: steps, a wall that needs 'I've finished', a wall that needs a value, then done`


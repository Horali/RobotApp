# NSF2 Integration Log

Branch: `explore/nsf2-integration` (worktree `C:\Users\child\PROJECTS\RobotApp-integ`).
Policy: merge the five NSF2 branches here, resolve conflicts here only, never edit or push other branches, and run the full base Python 3.12 test suite after each merge cycle.

---

## Cycle 1 — 2026-12-16 02:12–02:55 WIB

### 1. Branch tips merged (`git fetch --all --prune`)
| Branch | Tip SHA | Status in Cycle 1 |
| --- | --- | --- |
| `origin/main` (reference) | `f75e898` | Not merged (reference for diff & landing check) |
| `origin/explore/niche-seed-feed-2` | `c8c0886` | Already an ancestor of `explore/nsf2-integration` |
| `origin/explore/nsf2-fixes` | `0476747` | Fast-forward merge (`c8c0886..0476747`, 23 files) |
| `origin/explore/nsf2-youtube` | `1732675` | 3-way merge -> `04ceb09` (1 conflict resolved) |
| `origin/explore/nsf2-robustness` | `c8c0886` | Already up to date |
| `origin/explore/niche-image-check` | `c8c0886` | Already up to date |

### 2. Conflicts and resolutions
1. **`robotapp/warmup/tiktok.py:1808-1812` (merge of `origin/explore/nsf2-youtube` `1732675` into `0476747`)**
   - **Cause:** Criss-cross merge artifact. Commit `36d0bf6` (`explore/niche-seed-feed-2`) moved `"try tiktok template"` into `TikTokWarmup._META_IGNORE_TEXT` (line 1789), which line 1816 already checks (`t.casefold() not in self._META_IGNORE_TEXT`). Commit `0476747` (`explore/nsf2-fixes`) removed the duplicate inline check `and t.casefold() != "try tiktok template"`, while `1732675` (`explore/nsf2-youtube`) kept that redundant inline line from an earlier merge (`3a54146`).
   - **Resolution:** Kept `HEAD` (dropped the duplicate inline line) because `_META_IGNORE_TEXT` already excludes `"try tiktok template"` at line 1816.
   - **Commit:** `04ceb09` (`chore(nsf2): merge explore/nsf2-youtube into explore/nsf2-integration`).

### 3. Dry-run landing check against `origin/main`
- Command: `git merge-tree --write-tree origin/main HEAD` (`f75e898` vs `04ceb09`).
- Result: **0 code conflicts**. One doc conflict in `HANDOFF.md` only.

### 4. Full test suite result
- Command:
  ```powershell
  $env:PYTHONPATH = "C:\Users\child\PROJECTS\RobotApp-integ;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages"
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
  C:\Users\child\AppData\Local\Programs\Python\Python312\python.exe -B -m pytest -q --tb=short
  ```
- Result: **`2042 passed, 14 failed, 0 skipped, 0 errors`** (`2056` total, duration `36m 08s`).

### 5. Failure breakdown (14 failures, grouped by root cause and owning branch)
1. **API break on `TikTokWarmup._extract_meta` (1 failure — `explore/niche-seed-feed-2`):**
   - `tests/test_nichebench.py::test_tiktok_playback_requires_authentic_player_and_real_metadata`
   - Cause: `robotapp/warmup/tiktok.py:1808` reads `self._META_NON_CAPTION_IDS` (and line 1816 reads `self._META_IGNORE_TEXT`) instead of `TikTokWarmup._META_NON_CAPTION_IDS` / `TikTokWarmup._META_IGNORE_TEXT`, raising `AttributeError` when the method is bound to a `SimpleNamespace` stub (`tests/test_nichebench.py:89`).
2. **Test-order pollution from `importlib.reload(bench)` + fragile `sys.modules` check (3 failures — `explore/niche-seed-feed-2`):**
   - `tests/test_nsf2_route_integration.py::test_captured_postland_yt_stream_blank_grid_unfiltered_screen0018_fails_closed_via_guarded_runner`
   - `tests/test_nsf2_route_integration.py::test_captured_postland_to_r3_yt_missing_player_fails_closed_without_watch_credit`
   - `tests/test_nsf2_route_integration.py::test_illustrative_blank_grid_recovery_shorts_shelf_positive_and_off_niche_negative`
   - Cause: `tests/test_nsf2_cleanup_integration.py:57` runs `importlib.reload(bench)` after pytest has already imported `GuardedScreen` into `tests/test_nsf2_route_integration.py`. `robotapp/warmup/youtube.py:681-684` (`_uses_guarded_screen`) checks `isinstance(self.screen, sys.modules["robotapp.warmup.nichebench"].GuardedScreen)`, which then returns `False`. `youtube.py:926` falls through to blank unclickable Litho tiles and trips `GuardedScreen.tap_xy` (`SessionCutoff: refused a coordinate without a visible target`). Verified: running `tests/test_nsf2_route_integration.py` in isolation passes `5/5`.
3. **TikTok seed loop opens a new tile inside the last 2s before `must_finish_by` (1 failure — `explore/nsf2-fixes`):**
   - `tests/test_nsf2_tiktok.py::test_normal_seed_phase_respects_tight_must_finish_by_hard_deadline`
   - Cause: With the 70-130% watch rule (`b559bb6`), earlier watches run up to ~44s. `robotapp/warmup/tiktok.py:938` checks `clock() >= eff_deadline` with zero buffer before `safe_tap(tile)` + `sleep(2.0)`, so the next tile tap crosses `must_finish_by` (`150s`) and raises `SessionCutoff("window_cutoff")` at line 947 instead of exiting cleanly.
4. **Outdated `>= 38.0` / `>= est_len_s` test assertions after the 70-130% watch-time change (4 failures — `explore/nsf2-fixes`):**
   - `tests/test_nsf2_regressions.py::test_tt_seed_phase_finishes_third_full_watch_under_five_minute_probe_timing` (watched `43.88s`, `33.03s`, `33.67s` vs old `>= 38.0` assert)
   - `tests/test_nsf2_tiktok.py::test_long_session_grid_pagination_reaches_ten_distinct_full_watches_with_one_search` (asserts `>= 38.0`)
   - `tests/test_nsf2_tiktok.py::test_long_session_player_continuation_reaches_ten_distinct_full_watches_whole_session` (asserts `>= 38.0`)
   - `tests/test_search_stream.py::test_enabled_runner_uses_back_to_open_next_unwatched_tile[youtube]` (watched `5.65s` of `6.0s` = 94% vs old `>= 6.0` assert)
5. **`refresh_feed_tab()` runs even when zero searches ran or screen stays on grid/home (5 failures — `explore/nsf2-fixes`):**
   - `tests/test_search_stream.py::test_enabled_runner_uses_back_to_open_next_unwatched_tile[tiktok]`
   - `tests/test_search_stream.py::test_enabled_runner_uses_back_to_open_next_unwatched_tile[instagram]`
   - `tests/test_search_stream.py::test_disabled_runner_keeps_the_seed_and_home_flow[youtube]`
   - `tests/test_search_stream.py::test_disabled_runner_keeps_the_seed_and_home_flow[tiktok]`
   - `tests/test_search_stream.py::test_disabled_runner_keeps_the_seed_and_home_flow[instagram]`
   - Cause: Commit `1aa050b` triggers `refresh_feed_tab(self)` in `tiktok.py:136`, `instagram.py:224`, and `youtube.py:246` based on spec flags (`search_queries` / `seed_and_steer` / `search_stream`) rather than whether a search actually ran, and without returning from `"grid"` first. That calls `screen.elements()` on mock screens whose `state` is `"grid"` or `"home"`, tripping the mock's `assert self.state == "player"` assertion and aborting `run()` before the home feed loop.

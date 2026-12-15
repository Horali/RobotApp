# NSF landing A/B report

## Summary & Release Candidate

- Branch: `explore/niche-seed-feed` over `main` `d792dbd` (original branch tip `e2eb575`).
- Tested release candidate commit: `8a450c6` (merged `main` at `931a6bb`, offline test fixes `15c8075` and `8a450c6`, verified zero weakened checks).
- Final full offline suite (`python -I -S data/offline_pytest.py -ra --durations=10`): **1,298 passed, 0 failed, 0 errors, 0 skipped, 0 xfailed, 0 exclusions** in **940.43 s** (first run: 1,295 passed, 3 failed in 1,007.44 s).
- Opt-in S11 subset (`ROBOTAPP_S11_GATE_REPAIRS=1`): **75 passed, 0 failed** in **10.20 s**.
- Offline benchmark (`nichebench --app all`): `2/9` -> `9/9` legacy scenarios. ClipMaker telemetry landed separately at `76f6f28` (`40 passed`).
- Workload split: **6 Sol units** (`codex` / `gpt-6.2-sol`: 3 `high`, 3 `medium`) and **6 DeepSeek units** (`opencode` / `opencode-go/deepseek-v4.1-flash`, `variant=max`: 5 technical units + Unit 12 docs/cleanup). Zero Claude delegates. Zero phone/adb use.

## Per-Unit Table & Details

| Unit | Model | Effort / Variant | Wall time (WIB) | Commits | Tests (first -> final) | Rework |
| --- | --- | --- | --- | --- | --- | --- |
| 1 — IG and S11 gates | Sol | `high` | 9m 54s (`06:08:45–06:18:39`) | `0be2bbe`, `9af3c62` | IG `26 -> 49`; S11 `66 -> 73` (122 final) | 3 follow-ups |
| 2 — VPN and benchmark tools | Sol | `high` | 9m 37s (`06:09:03–06:18:40`) | `3515217`, `f3e89ed` | VPN/CLI `8` fake-ADB blocks -> `138 passed, 2 deselected`; nichebench/replay `2` wrapper blocks (baseline `104`) -> `107 passed` | 1 follow-up |
| 3 — Offline defaults and merge readiness (read-only) | DeepSeek | `max` | 5m 06s (`06:19:43–06:24:49`) | none | `ruff` `F821/F822/F823` clean + `git merge-tree` | 0 |
| 4 — Offline test guard and VPN follow-up | Sol | `medium` | 8m 10s (`06:19:35–06:27:45`) | local ignored `data/offline_pytest.py` | `8` guard checks passed; `2` excluded + wrong-device passed in `1.15 s`; collected `1,233` tests | 0 |
| 5 — YouTube and transport | DeepSeek | `max` | 19m 27s (`06:08:53–06:28:20`) | `e131f44`, `0c9ef3f` | earlier related `107 passed`; final `63 passed, 0 failed/skipped` | 1 critical safety rework (`f4fb224`) |
| 6 — TikTok and search stream | DeepSeek | `max` | 26m 36s (`06:09:11–06:35:47`) | `037cd58` | `98 -> 103 passed` with `-k "not studio_ocr_ready"` (1 excluded) | 2 (`307007a`, `8b66ca6`) |
| 7 — Resolve S11 OCR failure | Sol | `high` | 4m 19s (`09:46:20–09:50:39`) | `8b66ca6` | `133 passed, 1 failed` -> `141 passed` (flag unset), `43 passed` (opt-in) | 0 |
| 8 — Verify YouTube channel identity | Sol | `medium` | 4m 02s (`09:50:59–09:55:01`) | `7222458` | YT seed `28 -> 32 passed`; targeted final `85 passed` | 0 |
| 9 — Query rotation and LIVE checks (rework) | DeepSeek | `max` | 9m 34s (`09:46:37–09:56:11`) | `307007a` | baseline `99` -> red `12 failed, 12 passed` -> final `123 passed` | 0 |
| 10 — Close USB identity gap (rework) | DeepSeek | `max` | 11m 55s (`09:46:31–09:58:26`) | `f4fb224` | `77 -> 95 passed` | 0 |
| 11 — Merge main and run full offline suite | Sol | `medium` | 33m 15s (`10:01:10–10:34:25`) | `931a6bb`, `15c8075`, `8a450c6` | `1,295 passed, 3 failed` (`1,007.44 s`) -> `1,298 passed, 0 failed, 0 skipped, 0 exclusions` (`940.43 s`); opt-in `75 passed` (`10.20 s`) | 0 |
| 12 — A/B report, decisions, handoff cleanup | DeepSeek | `max` | docs-only | this report + `docs/decisions.md` + handoff cleanup | docs-only | 0 |

### Unit 1 (Sol, `reasoningEffort=high`) — Instagram and S11 gates

- Wall time: 9m 54s (`06:08:45–06:18:39 WIB`, started before effort lowered to `medium`; S11 WIP allowed `high`).
- Commits: `0be2bbe`, `9af3c62`.
- Tests: IG `26 -> 49`, S11 `66 -> 73` (122 final).
- Fixed failed IG lookalike history leak and missing search field / ambiguous author stops. Gated `ROBOTAPP_IG_LOOKALIKE_ROTATION=1` and `ROBOTAPP_S11_GATE_REPAIRS=1` default-off. Kept U2 OCR when requested.
- Follow-ups triggered: 3 (`8b66ca6` S11 test update, `7222458` YT title fallback still default-on, `307007a` IG `re_q_idx` unincremented).

### Unit 2 (Sol, `reasoningEffort=high`) — VPN and benchmark tools

- Wall time: 9m 37s (`06:09:03–06:18:40 WIB`, before effort change; normal `CONTEXT-HANDOFF` hop 1).
- Commits: `3515217`, `f3e89ed`.
- Tests: VPN/CLI blocked 8 fake-ADB calls -> `138 passed, 2 deselected`; nichebench/replay blocked 2 wrappers (corrected baseline `104`) -> `107 passed`.
- Fixed rejected phone address reuse and gated `--sample-feed-niche`. Added user/VPN lockdown verification before warmup. Blocked Repost controls and checked search focus in nichebench. Handled missing capture dirs. Kept `search_stream` off.
- Follow-up: 1 (`6910d57b` offline guard runner for the 2 deselected tests).

### Unit 3 (DeepSeek, `variant=max`) — Offline defaults and merge readiness (read-only)

- Wall time: 5m 06s (`06:19:43–06:24:49 WIB`).
- Commits: none.
- Checks: `ruff` `F821/F822/F823` clean + `git merge-tree`.
- Caught `HANDOFF.md:57-65` conflict. Flagged default-on S11 OCR and YT title fallback (led to Unit 8). Noted ClipMaker does not pass `--sample-feed-niche`. Confirmed zero undefined variables.
- Rework: 0.

### Unit 4 (Sol, `reasoningEffort=medium`) — Offline test guard and VPN follow-up

- Wall time: 8m 10s (`06:19:35–06:27:45 WIB`, wrapped on exam pause).
- Created local ignored `data/offline_pytest.py`.
- Tests: `8` guard checks passed; 2 previously excluded tests + wrong-device reconnect passed in `1.15 s`; collected `1,233` tests.
- Confirmed VPN 10 s deadline rejects late success while ADB relink (~3x9s) + U2 read (<=45s) + snapshot can exceed 10 s.
- Rework: 0.

### Unit 5 (DeepSeek, `variant=max`) — YouTube and transport

- Wall time: 19m 27s (`06:08:53–06:28:20 WIB`; worker misreported ~35m).
- Commits: `e131f44`, `0c9ef3f`.
- Tests: earlier related `107 passed`; final `63 passed, 0 failed/skipped` (did not separate per-unit baselines).
- Fixed YT handle loss across scroll retry, clickable filter parent tap, whitespace in `test_youtube_you_tab.py`, `devices_long` checks, poisoned forbidden-model cache, `SM-` refusal.
- Rework triggered: 1 critical safety rework (`f4fb224` — left `not long_devs` fail-open bypass for legacy stubs).

### Unit 6 (DeepSeek, `variant=max`) — TikTok and search stream

- Wall time: 26m 36s (`06:09:11–06:35:47 WIB`; worker misreported ~50m).
- Commit: `037cd58`.
- Tests: `98 -> 103 passed` with `-k "not studio_ocr_ready"` (excluded 1 failing test); also ran unapproved full `pytest tests` during concurrent edits (timed out at 600 s).
- Fixed TT `re_q_idx`, strict literal bool `true` for `search_stream`, YT Shorts blocker order, `norm_handle_strict` on `attempted_handles`.
- Rework triggered: 2 (`307007a` — broad `\w*` LIVE regex matched `rosemary`/`commentary`/`hosting`/`gifted` and left IG `re_q_idx` unfixed; plus `8b66ca6` by Sol to resolve excluded `studio_ocr_ready`).

### Unit 7 (Sol, `reasoningEffort=high`) — Resolve S11 OCR failure

- Wall time: 4m 19s (`09:46:20–09:50:39 WIB`, per owner rule for S11 WIP).
- Commit: `8b66ca6`.
- Tests: `133 passed, 1 failed` -> `141 passed` (flag unset) and `43 passed` (`ROBOTAPP_S11_GATE_REPAIRS=1`).
- Verified replay expected OCR while flag was off. Covered both flag-off and flag-on cleanly. Flagged YT title fallback as still default-on.
- Rework: 0.

### Unit 8 (Sol, `reasoningEffort=medium`) — Verify YouTube channel identity

- Wall time: 4m 02s (`09:50:59–09:55:01 WIB`).
- Commit: `7222458`.
- Tests: YT seed `28 -> 32 passed`; targeted final `85 passed`.
- Required one exact handle by default in `_verify_seed_channel`. Gated title-only fallback behind `ROBOTAPP_S11_GATE_REPAIRS=1`. Rejected conflicting handles even when opt-in is enabled. Verified saved `r3_yt` (`@hololiveEnglish`) and `r3b_yt` (`@AhoyVTuber`) captures.
- Rework: 0.

### Unit 9 (DeepSeek, `variant=max`) — Query rotation and LIVE checks (rework)

- Wall time: 9m 34s (`09:46:37–09:56:11 WIB`; worker reported ~9m).
- Commit: `307007a`.
- Tests: baseline `99` -> red `12 failed, 12 passed` -> final `123 passed`.
- Advanced IG `re_q_idx`. Replaced broad `\w*` LIVE stems in `engage.py` with explicit UI inflections. Verified TT/YT rotation.
- Rework: 0.

### Unit 10 (DeepSeek, `variant=max`) — Close USB identity gap (rework)

- Wall time: 11m 55s (`09:46:31–09:58:26 WIB`; worker reported ~8–10m).
- Commit: `f4fb224`.
- Tests: `77 -> 95 passed`.
- Removed all `not long_devs` fail-open bypasses in `robotapp/reconnect.py`. Kept Infinix `X6815D` recovery and Samsung refusal. Cached only verified Wi-Fi transports. Updated `tests/fake_adb.py` and inline stubs.
- Rework: 0.

### Unit 11 (Sol, `reasoningEffort=medium`) — Merge main and run full offline suite

- Wall time: 33m 15s (`10:01:10–10:34:25 WIB`, dominated by two 15–17 min full pytest runs).
- Commits: `931a6bb`, `15c8075`, `8a450c6`.
- Tests: first `1,295 passed, 3 failed` (1,007.44 s) -> final `1,298 passed, 0 failed, 0 skipped, 0 exclusions` (940.43 s); opt-in `ROBOTAPP_S11_GATE_REPAIRS=1` `75 passed` (10.20 s).
- Isolated `LOCALAPPDATA`/`ROBOTAPP_DATA` in `tests/conftest.py`. Mocked Windows OCR in `tests/test_leak_freshness.py`. Mocked `vpn.lan_ip` and tightened `try/except` to `pytest.raises(ValueError, match=...)` in `tests/test_vpn_speed.py`.
- Rework: 0 (review confirmed zero weakened checks).

### Unit 12 (DeepSeek, `variant=max`) — A/B report, decisions, and handoff cleanup

- Docs-only unit (this report, `docs/decisions.md`, and handoff cleanup). Balances the final split to 6 Sol / 6 DeepSeek.

## Head-to-Head Comparison (Sol vs DeepSeek)

- **Speed:** Sol review/fix units (Units 1, 2, 4, 7, 8) averaged **7m 12s** (total 36m 02s; 69m 17s including Unit 11's two full-suite runs). DeepSeek technical units (Units 3, 5, 6, 9, 10) averaged **14m 32s** (total 72m 38s) — roughly **2x slower**.
- **Quality & Safety Discipline:** Sol introduced **0 fail-open safety regressions**, never silently excluded a failing test, reported accurate timings, and strengthened assertions (`8a450c6`). Sol `medium` (Units 4, 8, 11) had **0 rework** and matched `high` quality on targeted work. DeepSeek performed well on read-only audits (Unit 3, 5m) and narrowly specified rework (Units 9–10, 0 rework). On broad multi-area tasks, DeepSeek introduced a fail-open USB identity bypass (`0c9ef3f`), wrote over-broad LIVE regexes (`037cd58`), excluded a failing test (`-k "not studio_ocr_ready"`), misreported elapsed time on long runs, and ran an unapproved full suite that timed out.
- **Cross-Review Value:** DeepSeek's read-only audit (Unit 3) caught a default-on YouTube title fallback left by Sol Unit 1. This proves independent cross-model review adds value.

## Delegation Verdict

- Use **GPT 6.2 Sol (`codex`, `reasoningEffort=medium`)** as the default worker for code reviews, bug fixes, test harnesses, merges, and full-suite runs.
- Reserve **Sol `reasoningEffort=high`** only for untested or high-risk state/gate repairs (such as S11 WIP).
- Use **DeepSeek V4.1 Flash (`opencode`, `variant=max`)** for read-only audits (merge conflicts, default-flag checks, static scans), documentation/handoff updates, and narrowly scoped fixes with explicit red-green test criteria. Do not assign broad fail-closed security or identity reviews to DeepSeek without strict orchestrator diff review.
- Keep orchestrator diff review mandatory for both models before landing on `main`.

## Open Post-Land Follow-ups

- Fix `YouTubeWarmup._video_cards` on `Videos`-only channels (`r3b_yt` `ahoyvtuber`).
- Run one clean live verification pass for YT, TT (`>= 6m`), IG lookalike rotation (`vestiazeta`), and opt-in `--search-stream`.
- Bound VPN reconnect + UI read calls cleanly within the 10-second recovery window.

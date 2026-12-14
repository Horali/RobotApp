# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 01:25 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `36e3aa3`)

- **Phone pause (01:14–01:25 WIB)**: Infinix X6815D returned cleanly to owner at `01:15:40 WIB` (`am_get_current_user=0`, `u11_running=False`, `37.5C`, `PhoneLock=None`). Zero adb during pause.
- **Landed commits**:
  - RobotApp `ab77351` & `36e3aa3`: block `SM_*`/wrong-model transports & poisoned cache in `resolve_transports`/`reconnect` (`32 passed`).
  - ClipMaker `76f6f28` on `main`: nightly per-app `niche_watch_share` + `feed_niche` logging (`40 passed`, `warmup_gates.py` untouched).
- **Partial live VPN probe (`task-924`)**: verified Infinix X6815D (`35.4C`), preserved bucket `5`, brought VPN up in `1.73s` (`pid=2143`, `lockdown=True`), held `4/4` samples (`62.7s`, `0` drops) before owner pause.
- **Wave 3 offline triage (`task-976`)**: `codex` hit credit limit on 3A/3C; **`codex_pro2`** (`gpt-6.2-sol`) verified available.
  - `nichebench_offline`: **`legacy 9/9 PASS`** (`IG 1/6, 32.7%`; `TT 6/6, 90.8%`; `YT 1/6, 9.1%`; `s11_ig_seed_s11b` PASS).
  - Pytest (14 files): `5` passed (`test_warmup_search_replay 53`, `test_seed_allowlist 38`, `test_warmup_rules 21`, `test_youtube_seed_niche 9`, `test_youtube_you_tab 4`); `9` failures (`test_instagram_seed_niche 1`, `test_s10_plan_numbers 1`, `test_tiktok_seed_niche 1`, `test_nichebench 1`, `test_first_post_checks 1`, `test_warmup_flows 3`, `test_seedbench 1`); `2` timeouts at 45s (`test_youtube_flow`, `test_instagram_flow`).

## Next steps

1. Run `codex_pro2` (`gpt-6.2-sol` high, disjoint files) to resolve the 2 timeouts + 9 offline failures across Wave 3A (`instagram.py`/`post/instagram.py`), 3B (`youtube.py`/`post/youtube.py`), and 3C (`tiktok.py`/`first_post.py`/`nichebench.py`/`tests`), verify full RobotApp suite + `nichebench`, commit & push `[NSF]`.
2. After `>= 01:25 WIB` and only if no new pause arrives: complete 5-min VPN stability + 10s recovery probe, then interleaved `3x3` `--live` probes (`IG/TT/YT`, `>= 20m` gap, `< 42C` start, `45C` stop).
3. Stop phone by `05:30 WIB` (User 0, U11 stopped, Jakarta TZ, lock free); write report & push by `05:45 WIB`.

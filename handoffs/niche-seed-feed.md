# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 03:07 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ Fix A)

- **Fix A verified (`03:07 WIB`)**: `reconnect.py`, `adb.py`, `cli.py`, `nichebench.py` (`68 passed, 0 failed` across `test_reconnect.py`, `test_adb_relink.py`, `test_transport_resilience.py`, `test_nichebench.py`).
- **Live probes (`2026-12-15` WIB, User 11, `0` VPN drops across all 5 probes)**:
  - `r1_ig` (`02:19`, 35s): `account_guard` -> fixed `dc9ea7a`.
  - `r1_ig_b` (`02:24`, 5m46s): `search_ok` (`hololiveproduction_en`), `2/3` (`68s`) -> collab fix `99f11ec`.
  - `r1_tt` (`02:30`, 4m15s): `search_ok` (`@suisei_hosimati_hololive`), `0/3` -> display-name fix `99f11ec`.
  - `r1_yt` (`02:47`, 3m24s): `search_ok=False` (tall Sponsored ad + Shorts surface) -> Sol C fixing now.
  - `r2_ig` (`02:51`, 4m23s): `kureijiollie` `3/3` (`102/102s`, `100.0%`), Wi-Fi dropped and jumped to Samsung -> Fix A pinned model/USB.
- **Phone state (`03:06 WIB`)**: Infinix `X6815D` ONLINE (`0953925324001286` USB + `192.168.1.52:39725`), **`User 11` active, `America/New_York`, `40.5 C`, `90%`**, `PhoneLock` free.
- **Budget left (`2026-12-15`)**: `TT 5/6` (clear), `YT 5/6` (`03:08:34+`), `IG 4/6` (`03:11:36+`).
- **Active helper**: `nsf-live-yt-fix-01` (`codex_pro2` / `gpt-6.2-sol`, thread `thread:delegated-task:command%3Amcp%3Ae4932697-99bb-42b3-a2f5-d44cbe89c3aa%3Adelegate-task%3Ansf-live-yt-fix-01`).

## Next steps

1. Recover Infinix `0953925324001286` cleanly (`User 0`, stop `User 11`, `Asia/Jakarta` TZ, `keyevent 223` sleep cool).
2. Verify Sol C + 16 core test files + `nichebench` offline, then commit/push on `explore/niche-seed-feed`.
3. Run `r2_tt`, `r2_yt`, `r3_ig`, `r3_tt`, `r3_yt` (+ Round 4 if needed) until `3/3` pass/app (`05:30 WIB` hard stop, `05:45 WIB` final report/push).

## Decisions and lessons (keep)

- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. If a job takes Sol **1–2 tool calls** with a small output, Sol does it itself.
  2. If it takes **3+ tool calls** or has big output (screen dumps, logs, long files), Sol gives it to `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Give multi-step phone work that needs judgment to `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna (a failed Luna run redone costs more than it saved).

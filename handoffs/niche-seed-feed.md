# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 03:15 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed`)

- **Offline gate (`03:15 WIB`)**: `351` passed (`0` failed, `0` skipped) across 17 gate files; `nichebench` offline `9/9` legacy PASS (`NB_RC=0`).
- **Sol C + PM Note 2 ready**:
  - `seed_steer.py` + `youtube.py`: tall Sponsored ad scroll-past + chooser Back recovery + live Shorts container HUD detection (`0046`/`0047` vs ads/`0051`/`0072`/`0079`).
  - `base.py` + `nichebench.py`: `feed_swipe` `moved` logging + immediate first-miss slow/long retry + checkpoint counts.
- **Live probes (`2026-12-15` WIB, User 11, `0` VPN drops across 5 runs)**:
  - `r1_ig` (`account_guard` -> `dc9ea7a`), `r1_ig_b` (`2/3` `hololiveproduction_en` -> `99f11ec`), `r1_tt` (`0/3` display name -> `99f11ec`), `r1_yt` (`0/3` Sponsored+Shorts -> Sol C), `r2_ig` (`kureijiollie` `3/3`, `102/102s`, ADB Samsung jump -> `4a9f2b3`).
- **Phone state (`03:08:42 WIB`)**: Infinix `X6815D` (`0953925324001286`) at `User 0`, `Asia/Jakarta`, `Asleep`, `39.9 C`, `90%`, `PhoneLock` free.
- **Budget left (`2026-12-15`)**: `TT 5/6` (clear), `YT 5/6` (clear), `IG 4/6` (clear).

## Next steps

1. Run Sol D (`nsf-search-stream-01`) in an isolated worktree for opt-in `search_stream` (PM Notes 1 & 3).
2. Run sequential Round 2/3 live probes (`r2_tt`, `r2_yt`, `r3_ig`) on USB `0953925324001286` (`05:30 WIB` hard stop, `05:45 WIB` final report/push).

## Decisions and lessons (keep)

- **PM Notes 1–3 (`search_stream` flag):** opt-in `search_stream=False` default watches inside search results streams (YT Shorts, TT Videos, IG keyword Reels -> account fallback) with 5-item drift window (leave at `3/5` off-niche, Back to grid unwatched tile first before new search within 6/day 20m cap), longer niche watches, fast off-niche skips, keeping short home feed for `feed_niche` and untouched frozen gates.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. If a job takes Sol **1–2 tool calls** with a small output, Sol does it itself.
  2. If it takes **3+ tool calls** or has big output (screen dumps, logs, long files), Sol gives it to `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Give multi-step phone work that needs judgment to `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna (a failed Luna run redone costs more than it saved).

# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 03:52 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `7c40d8d`)

- **Final-code commit (`7c40d8d`)**: verified YouTube `:id/search_edit_text` open/retry (`126` offline tests pass; `369` core tests pass before YT retry, `9/9` legacy `nichebench` pass).
- **`r3_ig` PASS (`03:46–03:51 WIB`, USB `0953925324001286`, `6m`)**:
  - `seed_ok=True`, `kobokanaeru` (3rd distinct IG creator after `hololiveproduction_en`, `kureijiollie`), `verified_seeds=3`, `niche_watch_s=102.0/102.0s` (`100.0%`), `feed_niche=0/16` (`20/20` positions read), `swipes=21` (`2` missed -> `2` retry recovered), `vpn_drops=0`.
- **Previous final-code / pre-fix live checks**:
  - `r2_tt`: seed `3/3` (`suisei_hosimati_hololive`), `114/114s` (`100%`), `vpn_drops=0`, `swipes=9` (`1`->`1`), `window_cutoff` during `sample_probe_feed` -> fixed `f5e161f`.
  - `r2_yt`: `TimeoutError` on missed Search tap -> fixed `7c40d8d`.
- **Phone state (`03:52 WIB`)**: `User 0`, `Asleep`, `41.5 C`, `92%`, `PhoneLock` free. Never touch Samsung (`SM_S936B`).
- **Budget left (`2026-12-15`)**: `IG 3/6` (`04:07+`), `TT 4/6` (clear now), `YT 4/6` (`04:00:21+`).

## Next steps

1. Run `r3_tt` once battery drops `< 41.0 C` (or `< 41.8 C`), then `r2b_yt` after `04:00:30 WIB`.
2. Finish `3/3` live runs per app + 1 live `--search-stream` run before `05:30 WIB` hard stop (`05:45 WIB` report/push).

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

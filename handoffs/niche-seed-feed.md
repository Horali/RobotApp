# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 03:22 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `652ac0f`)

- **Offline gate (`03:15 WIB`)**: `351` passed (`0` failed, `0` skipped) across 17 gate files; `nichebench` offline `9/9` legacy PASS (`NB_RC=0`).
- **`r2_tt` (`03:16–03:21 WIB`, USB `0953925324001286`, 5.5m)**:
  - **Seed SUCCEEDED (`3/3`)**: `suisei_hosimati_hololive` (`星街すいせい(本物)`), `114.0/114.0s` (`100.0%`), `wrong_profiles=[]`, `vpn_drops=0`, `seed_time=228.1s`.
  - **Swipes**: `swipes_total=9`, `swipes_not_moved=1`, `swipes_retry_recovered=1`.
  - **Why `seed_ok=False`**: hit `window_cutoff` at 9/20 in `sample_probe_feed` (`5.5m` budget expired after ~60s startup + `228.1s` seed + `~40s` for 9 feed dumps; note `r2_ig` only happened to escape because it crashed earlier). Waiting on plan review to use `--minutes 6 --sample-feed 10` (or separate timing) before `r2_yt`/`r3_ig`.
- **Phone state (`03:21 WIB`)**: `User 0`, `Asleep`, `41.4 C` (`90%`), `PhoneLock` free. Never touch Samsung (`SM_S936B`).
- **Budget left (`2026-12-15`)**: `TT 4/6` (`03:37+`), `YT 5/6` (clear), `IG 4/6` (clear).

## Next steps

1. Decide probe timing (`--minutes 6` + `--sample-feed 10`, or check why `sample_probe_feed` ran out) and cool `< 41 C`.
2. Run `r2_yt`, `r3_ig`, `r3_tt`, `r3_yt` + launch Sol D directly in `RobotApp-niche` during cooldown (`05:30 WIB` hard stop, `05:45 WIB` final report/push).

## Decisions and lessons (keep)

- **PM Notes 1–3 (`search_stream`)**: opt-in `search_stream=False` default watches inside search results streams with 3-of-5 off drift + Back-to-grid unwatched tile re-entry before new search within 6/day 20m cap; keeping `sample_probe_feed` and untouched frozen gates.
- **PM Note 4 (owner asleep)**: decide with recommended option; if BOTH `codex` and `codex_pro2` are out of quota, fallback to `opencode` / `opencode-go/deepseek-v4.1-flash` with small exact briefs.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

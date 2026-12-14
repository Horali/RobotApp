# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 04:28 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `fd52854`)

- **Live probes (`0` VPN drops across all 9 runs)**:
  - **IG `1/3`**: `r3_ig` PASS (`kobokanaeru`, `102/102s`, `feed_niche=0/16`, `swipes=21`, `2->2` recovered).
  - **TT `0/3`**: `r3b_tt` (`04:22–04:25 WIB`) FAIL `seed_ok=False` (`0/3` watches, `feed_niche=0/20`, `swipes=19`, `1->1`, `vpn_drops=0`). Root cause: `screen-0038..0039` on Search -> `Users` showed `zw5='Something went wrong'` / `message_tv='Try again later'` / `vt6='Retry'`, and `tiktok.py` `_open_seed_profile` scrolled instead of tapping `Retry`.
  - **YT `0/3`**: `r2b_yt` fixed at `e40cdc4` (`187 passed`, `nichebench --app yt` legacy pass `NB_RC=0`); ready for `r3_yt` (`~04:31+`).
- **Phone (`04:26 WIB`)**: `User 0`, `Asleep`, `42.0 C` (cooling), `92%`, `PhoneLock` free. Never touch `SM_S936B`.
- **Budgets left (`6/day`, 20m gap)**: `IG 3/6` (clear now), `YT 3/6` (clears `~04:31 WIB`), `TT 2/6` (clears `~04:44 WIB` — only 2 left).

## Next steps (before `05:30 WIB` hard stop, push <= `05:45`)

1. Hand back via `enter_plan_mode` for TT `Something went wrong` / `Retry` fix in `robotapp/warmup/tiktok.py` while continuing `r4_ig` (clear now) and `r3_yt` (`~04:31+`).
2. After TT cooldown (`~04:44+`), run remaining TT/YT/IG probes + `--search-stream` trial within `<= 05:24 WIB`.
3. Stop phone `<= 05:30 WIB` (`User 0`, `Asia/Jakarta`, `Asleep`, lock free), run full offline gate, write `docs/niche-seed-feed-report.md`.

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

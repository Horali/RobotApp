# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 04:46 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `d85e09e`)

- **`d85e09e`**: Fixed TikTok Users-tab `"Something went wrong"` / `Retry` tap (`160 passed`). Ready to test on `r4_tt` (`~04:47+`).
- **Live probes (`0` VPN drops across all 11 runs)**:
  - **IG `2/3`**: `r3_ig` PASS (`kobokanaeru`) + `r4_ig` (`04:30–04:36 WIB`) PASS (`moonahoshinova`, `3/3`, `102/102s`, `100%`, `feed_niche=0/16`, `swipes=21`, `1->1`, `vpn_drops=0`).
  - **YT `0/3`**: `r3_yt` (`04:41–04:44 WIB`) searched `"hololive"`, filtered/opened & verified `hololiveenglish` (`ok=True`, `wrong_profiles=[]`), then tripped `write_guard` in `_watch_seed_channel` (`youtube.py:866`): `tiles` included `Description`, header spacer, and `Subscribe to hololive English.` (`y1=1009`) above `Shorts` tab (`y2=1297`), instead of portrait Shorts below `shorts.bounds[3]`.
  - **TT `0/3`**: `r3b_tt` fixed at `d85e09e`, waiting for `r4_tt`.
- **Phone (`04:44 WIB`)**: `User 0`, `Asleep`, `42.4 C` (cooling), `92%`, `PhoneLock` free. Never touch `SM_S936B`.
- **Budgets left (`6/day`, 20m gap)**: `IG 2/6` (`04:51+`), `TT 2/6` (clear NOW), `YT 2/6` (`05:02+`).

## Next steps (before `05:30 WIB` hard stop, push <= `05:45`)

1. Hand back via `enter_plan_mode` for 1-place `_watch_seed_channel` tile filter fix (`y1 >= shorts.bounds[3]`, portrait/play Short, no `Subscribe`/`Description`) in `robotapp/warmup/youtube.py` + regression test.
2. Run `r4_tt`, `r5_ig` (`04:51+`), `r3b_yt` (`05:02+`), `r5_tt` (`~05:10+`), `ss1_ig` / `r4_yt` (`~05:23`) respecting `<= 05:30 WIB` phone stop.
3. Verify `User 0` + `Asia/Jakarta` + `Asleep` + free lock `<= 05:30 WIB`; run full offline gate + write `docs/niche-seed-feed-report.md`.

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

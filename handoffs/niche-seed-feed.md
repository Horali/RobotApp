# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 05:05 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `60f19b6`)

- **`60f19b6`**: Verified/retried TikTok `Users` tab selection in `robotapp/warmup/tiktok.py` (`161 passed`). Ready for `r5_tt` (`~05:10+`).
- **`9be4231`**: Restricted YT Shorts tiles below channel tab bar (`188 passed`). Ready for `r3b_yt` (clear NOW).
- **Live probes (`0` VPN drops across all 13 runs)**:
  - **IG `2/3`**: `r3_ig` (`kobokanaeru`) + `r4_ig` (`moonahoshinova`) PASS; `r5_ig` (`04:59–05:02`) FAIL `search_ok=False` (`swipes=19`, `0->0`, `feed_niche=0/15`, `vpn_drops=0`). Root cause: after 4 rotated IG creators in `recent_seeds.json`, `pick_seed_targets` chose `"Vestia Zeta"` -> `vestiazeta`, whose `"Vestia Zeta"` search showed 35+ lookalike fan accounts and zero `@vestiazeta`.
  - **YT `0/3`**: ready for `r3b_yt` (clear NOW).
  - **TT `0/3`**: ready for `r5_tt` (`~05:10+`).
- **Phone (`05:04 WIB`)**: `User 0`, `Asleep`, `43.5 C` (cooling since `05:02:07`), `92%`, `PhoneLock` free. Never touch `SM_S936B`.
- **Budgets left (`6/day`, 20m gap)**: `YT 2/6` (clear NOW), `TT 1/6` (`~05:10+`), `IG 1/6` (`~05:20+`).

## Next steps (before `05:30 WIB` hard stop, push <= `05:45`)

1. Hand back via `enter_plan_mode` for handling `vestiazeta` / IG target selection + final slots (`r3b_yt`, `r5_tt`, `r5b_ig`) <= `05:24 WIB`.
2. Stop phone `<= 05:30 WIB` (`User 0`, `Asia/Jakarta`, `Asleep`, lock free), run full offline gate, write `docs/niche-seed-feed-report.md`.

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

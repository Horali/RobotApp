# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 04:22 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `e40cdc4`)

- **`efd3fa5`**: Fixed TikTok LIVE word boundaries in `robotapp/engage.py` + `robotapp/warmup/tiktok.py` (`193 passed`).
- **`e40cdc4`**: Fixed `r2b_yt` missed taps (`_clickable_enclosing` on `Search filters`, retry shifted channel candidate without false `wrong_profile`, scan 6 Shorts tiles, `__main__` in `nichebench.py`). `187 passed`, `nichebench --app yt` legacy pass (`NB_RC=0`).
- **Live passes (`0` VPN drops across all 8 runs)**:
  - **IG `1/3`**: `r3_ig` PASS (`kobokanaeru`, `102/102s`, `feed_niche=0/16`, `swipes=21`, `2->2` recovered).
  - **TT `0/3`**: `r3_tt` failed `0/3` watches (`efd3fa5` fixes `"hololive"` `"live"` match; ready to test).
  - **YT `0/3`**: `r2b_yt` failed (`0/3`, `wrong channel None`, `e40cdc4` fixes; `swipes=19`, `2->2` recovered).
- **Phone (`04:22 WIB`)**: `User 0`, `Asleep`, `39.2 C`, `93%`, `PhoneLock` free. Never touch `SM_S936B`.
- **Budgets left (`6/day`, 20m gap)**: `TT 3/6` (clear now), `IG 3/6` (clear now), `YT 3/6` (clears `~04:31 WIB`).

## Next steps (before `05:30 WIB` hard stop, push <= `05:45`)

1. Run `r3b_tt` now, then `r4_ig`, then `r3_yt` (`~04:31+`); update handoff after round.
2. Complete round-robin (`r4_tt`, `r4_yt`, `r5_ig`, `r5_tt`, `r5_yt`, + `ss1_ig --search-stream` if time/cooldown fit before `05:24 WIB`).
3. Verify `User 0` + `Asia/Jakarta` + `Asleep` + free lock `<= 05:30 WIB`; run full offline gate + write `docs/niche-seed-feed-report.md`.

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

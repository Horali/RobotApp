# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 04:54 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `9be4231`)

- **`9be4231`**: Restricted YT Shorts tiles below channel tab bar (`188 passed`, `nichebench --app yt` legacy pass). Ready for `r3b_yt` (`~05:02:30+`).
- **Live probes (`0` VPN drops across all 12 runs)**:
  - **IG `2/3`**: `r3_ig` (`kobokanaeru`) + `r4_ig` (`moonahoshinova`, `102/102s`, `swipes=21`, `1->1`) PASS.
  - **TT `0/3`**: `r4_tt` (`04:49–04:52 WIB`) FAIL `seed_ok=False` (`0/3` watches, `swipes=19`, `4->4`, `vpn_drops=0`). Root cause (`screen-0036..0043`): `safe_tap(Users)` did not switch off `Top` (`Top sel=True, Users sel=False` on `0038..0039`), and `_open_seed_profile` scrolled `Top` videos twice with 0 `:id/tv_username` rows because `tiktok.py` never verified `Users` tab selection.
  - **YT `0/3`**: fixed at `9be4231`, ready for `r3b_yt` (`~05:02:30+`).
- **Phone (`04:52 WIB`)**: `User 0`, `Asleep`, `43.5 C` (cooling), `92%`, `PhoneLock` free. Never touch `SM_S936B`.
- **Budgets left (`6/day`, 20m gap)**: `IG 2/6` (clear NOW), `YT 2/6` (`05:02:30+`), `TT 1/6` (`~05:10+`, last TT search today!).

## Next steps (before `05:30 WIB` hard stop, push <= `05:45`)

1. Hand back via `enter_plan_mode` for 1-place `Users`-tab selection retry in `tiktok.py` (before `_open_seed_profile`), then run `r5_ig` (`IG 3/3`), `r3b_yt` (`05:02:30+`), `r5_tt` (`~05:10+`, TT final shot), and `r4_yt` (`~05:23`) if time fits `<= 05:24`.
2. Stop phone `<= 05:30 WIB` (`User 0`, `Asia/Jakarta`, `Asleep`, lock free), run full offline gate, write `docs/niche-seed-feed-report.md`.

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

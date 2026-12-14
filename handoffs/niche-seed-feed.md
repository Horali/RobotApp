# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 04:04 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `1f78aa6`)

- **Full offline gate (`03:58 WIB`)**: `410` `RobotApp-niche` tests pass (`0` failed, `0` skipped), `9/9` `nichebench` legacy pass, `40` `ClipMaker` tests pass.
- **`r3_ig` PASS (`03:46–03:51 WIB`, `6m`)**: `kobokanaeru` (3rd IG creator), `3/3` (`102/102s`, `100%`), `feed_niche=0/16` (`20/20` read), `swipes=21` (`2`->`2`), `vpn_drops=0`.
- **`r3_tt` (`03:58–04:02 WIB`, `3m52s`)**: `hololive_official` (`hololive production`) verified profile `ok=True`, tapped 6 real videos (`0039..0054`) but `0/3` watched, `feed_niche=1/12`, `swipes=19` (`1`->`1`), `vpn_drops=0`.
  - **Root cause (`robotapp/engage.py:100`)**: `"add comment" in low and any(w in low for w in ("live", ...))` matched `"hololive"` (`"live"` substring) alongside `"Add comment..."`, misclassifying every `hololive production` video as `"live_room"`!
- **Phone state (`04:02 WIB`)**: `User 0`, `Asleep`, `42.9 C`, `92%`, `PhoneLock` free. Never touch Samsung (`SM_S936B`).
- **Budget left (`2026-12-15`)**: `YT 4/6` (clear now), `IG 3/6` (`04:07+`), `TT 3/6` (`04:19+`).

## Next steps

1. Fix `engage.py:100` word-boundary live detection + offline regression test from `r3_tt` (`0039`/`0051`).
2. Run `r2b_yt`, `r4_ig`, and post-cooldown `r3b_tt` + `r3_yt` + `r4_yt`/`r4b_tt` + `--search-stream` (`05:30 WIB` hard stop).

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

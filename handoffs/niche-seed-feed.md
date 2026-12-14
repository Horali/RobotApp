# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 03:43 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `5ca0c4b`)

- **Sol D committed (`5ca0c4b`)**: opt-in `search_stream=False` default across `base.py`, `search_stream.py`, `instagram.py`, `tiktok.py`, `youtube.py`, `nichebench.py` (`369` offline tests pass; `nichebench` offline `9/9` legacy PASS).
- **`r2_yt` (`03:39–03:41 WIB`, USB `0953925324001286`)**: stopped at `39.3s` with `TimeoutError`, `vpn_drops=0`. Root cause: `Safe tap` on `Search` (`screen-0017`, `[936,108,1080,252]`) left YouTube on `Home` (`screen-0018`, `:id/search_edit_text` absent); `_seed_channel` / `_submit_results_query` called `type_text` without verifying `:id/search_edit_text`, timing out in `U2Screen._write_with_self_heal`.
- **Previous TT (`r2_tt`)**: seed `3/3` (`suisei_hosimati_hololive`), `114/114s`, `vpn_drops=0`, `swipes=9` (`1` missed -> `1` retry recovered). Previous IG (`r2_ig`): `3/3` `kureijiollie` before ADB drop.
- **Phone state (`03:41 WIB`)**: `User 0`, `Asleep`, `39.6 C`, `92%`, `PhoneLock` free. Never touch Samsung (`SM_S936B`).
- **Budget left (`2026-12-15`)**: `IG 4/6` (clear now), `TT 4/6` (clear now), `YT 4/6` (`04:00:21+`).

## Next steps

1. Fix YT search box guard/retry (`:id/search_edit_text` check before `type_text`) with `r2_yt` `0016–0018` regression test.
2. Run `r3_ig` + `r3_tt` while YT cooldown clears, then complete `3/3` live runs per app + 1 `--search-stream` run (`05:30 WIB` hard stop).

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

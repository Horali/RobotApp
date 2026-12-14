# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 03:26 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `f5e161f`)

- **Step 1 pushed (`f5e161f`)**: `nichebench.sample_probe_feed` reuses `GuardedScreen.current` (no duplicate feed dumps) and stops cleanly at `<8s` left; `youtube._seed_watch_left` respects `must_finish_by - 55s` (`68` tests pass).
- **`r2_tt` (`03:16–03:21 WIB`, USB `0953925324001286`)**: seed **`3/3`** (`suisei_hosimati_hololive`), `114/114s` (`100%`), `vpn_drops=0`, `swipes=9` (`1` missed -> `1` retry recovered!), hit `window_cutoff` during `sample_probe_feed` 9/20 (fixed `f5e161f`).
- **Active helper (`nsf-search-stream-02`)**: `codex_pro2` / `gpt-6.2-sol`, thread `thread:delegated-task:command%3Amcp%3Ae4932697-99bb-42b3-a2f5-d44cbe89c3aa%3Adelegate-task%3Ansf-search-stream-02`, implementing PM Notes 1 & 3 opt-in `search_stream` in `RobotApp-niche` while Infinix cools.
- **Phone state (`03:21 WIB`)**: `User 0`, `Asleep`, `41.4 C` (`90%`), `PhoneLock` free. Never touch Samsung (`SM_S936B`).
- **Budget left (`2026-12-15`)**: `TT 4/6` (`03:37+`), `YT 5/6` (clear), `IG 4/6` (clear).

## Next steps

1. Verify and commit Sol D (`search_stream`), run full 18-file offline gate + `nichebench` offline.
2. Run live rounds (`r2_yt`, `r3_ig`, `r3_tt`, `r3_yt`, Round 4, + 1 live `--search-stream` trial) until `3/3` pass/app (`05:30 WIB` hard stop, `05:45 WIB` final report/push).

## Decisions and lessons (keep)

- **PM Notes 1–3 (`search_stream`)**: opt-in `search_stream=False` default watches inside search results streams with 3-of-5 off drift + Back-to-grid unwatched tile re-entry before new search within 6/day 20m cap; keeping `sample_probe_feed` and untouched frozen gates.
- **PM Note 4 (owner asleep)**: decide with recommended option; if BOTH `codex` and `codex_pro2` are out of quota, fallback to `opencode` / `opencode-go/deepseek-v4.1-flash` with small exact briefs.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

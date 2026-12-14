# Niche seed and feed warmup exploration ([NSF])

Status: active
Needs user: no
Updated: 2026-12-15 02:47 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `pending commit`)

- **IG/TT/WatchEvidence fixes verified (`02:46 WIB`)**:
  - `instagram.py`: collab Reel authors (`reel_authors`), solo-first grid order, up to 4 swipes past mismatches, `<3` creator fallback (`91` IG/replay tests pass).
  - `tiktok.py`: verified profile display-name attribution (`星街すいせい(本物)`) and `(caption, post_time, music)` dedupe (`74` TT/replay tests pass).
  - `nichebench.py`: YT `long_form` `(caption, author)` fix + allowlisted `WatchEvidence` credit (`creators.is_niche` / `feed_niche` untouched).
  - **Offline gates**: `16` RobotApp core files `342 passed, 0 failed, 0 skipped`; `nichebench` offline `RC=0` (`9/9` legacy PASS); `ClipMaker` `40 passed`.
- **Round 1 live probes (Infinix `0953925324001286`, User 11)**:
  - `r1_ig` (`02:19`, 35s): failed `account_guard` (0 searches) -> fixed `dc9ea7a`.
  - `r1_ig_b` (`02:24`, 5m46s): `vpn_drops=0`, `search_ok=True` (`hololiveproduction_en`), `2/3` seeds (`68s`), `feed_niche=0/11` (collab Reel #3 -> fixed).
  - `r1_tt` (`02:30`, 4m15s): `vpn_drops=0`, `search_ok=True` (`@suisei_hosimati_hololive`), `0/3` watches (display name -> fixed), `feed_niche=0/14`.
  - `r1_yt`: starting now (`37.1C`, `90%`, `PhoneLock=None`). Remaining searches `2026-12-15`: IG `5/6`, TT `5/6`, YT `6/6`.
- **Active helpers**: none.

## Next steps

1. Run `r1_yt`, then `r2_ig` (`02:46+` clear) and `r2_tt` (`02:51+` clear); sleep screen (`keyevent 223`) between probes if `>= 40.5C`.
2. Triage any `r1_yt` failure with an offline test first + `codex_pro2` (`gpt-6.2-sol`), then run interleaved rounds until `3/3` passes per app (`05:30 WIB` hard phone stop, `05:45 WIB` report/push).

## Decisions and lessons (keep)

- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. If a job takes Sol **1–2 tool calls** with a small output, Sol does it itself.
  2. If it takes **3+ tool calls** or has big output (screen dumps, logs, long files), Sol gives it to `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Give multi-step phone work that needs judgment to `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna (a failed Luna run redone costs more than it saved).

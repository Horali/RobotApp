# Niche seed and feed warmup exploration ([NSF])

Status: waiting
Needs user: Review `docs/niche-seed-feed-report.md` and approve Phase 2 PR split onto `main`
Updated: 2026-12-15 05:28 WIB
Agent: T3 Code, Antigravity Orchestrator (Neon), overnight /goal run
Touches: ClipMaker (`tools/phone_warmup.py` committed at `76f6f28`)

## Current state (`explore/niche-seed-feed` @ `cc76c17`)

- **Final offline gate (`05:25 WIB`)**: **471 passed** across 24 `RobotApp-niche` files (`PYTEST_RC=0`, `0` failed/skipped); `nichebench --app all` passed **9/9 legacy scenarios** (`NB_RC=0`, up from `2/9` baseline; `27/27` S11 replayed); `ClipMaker` **40 passed** (`CM_RC=0`).
- **Live results (17 runs, `2026-12-15` WIB, `0` VPN drops on all 17 runs, swipe retry `13/13` recovered across `173` swipes)**:
  - **IG**: `2/6` pass (`r3_ig` `kobokanaeru`, `r4_ig` `moonahoshinova`, `100%` watch share, `0` feed hits); `r5_ig` failed on `vestiazeta` buried by fan pages (fixed offline in `cc76c17`).
  - **TT**: `r2_tt` `3/3` `114/114s`, `r5_tt` `@hololive_official` `3` watches (`2` full + `1` partial `19.4s` = `95.4s`/`100%` share, `1/65` feed hits). `efd3fa5`, `d85e09e`, `60f19b6` verified live.
  - **YT**: `r3_yt` (`hololiveenglish`), `r3b_yt` (`ahoyvtuber`) opened & verified channels (`0` `write_guard`), blocked on `ahoyvtuber` having no `Shorts` tab and `_video_cards` returning `[]`.
  - **`--search-stream`**: implemented & offline-tested (`5ca0c4b`), live probe deferred by daily budget/`05:30` cap.
- **Phone (`05:25 WIB`, `0953925324001286`)**: `User 0` (`RUNNING_UNLOCKED`), `User 11` `SHUTDOWN`, `Asia/Jakarta`, `mWakefulness=Asleep`, `phone.lock` absent. `SM_S936B` untouched.
- **Full report**: `docs/niche-seed-feed-report.md` (with baseline vs final tables, all 17 evidence dirs, helper summary, and 6-PR split plan).

## Next steps (to land on `main`)

1. Fix `YouTubeWarmup._video_cards` on channel `Videos` rows (see `r3b_yt screen-0040`).
2. Run 1 clean daytime/night verification pass for YT, TT (`>= 6m`), IG (`cc76c17`), and `--search-stream` once daily `6/app` search budget resets.
3. Land `explore/niche-seed-feed` + `ClipMaker` `76f6f28` on `main` using the 6 small PRs in `docs/niche-seed-feed-report.md`.

## Decisions and lessons (keep)

- **PM Notes 1–4**: `search_stream` off by default (3-of-5 drift + Back-to-grid re-entry); PM Note 4 `opencode` / `opencode-go/deepseek-v4.1-flash` fallback only if both `codex` accounts lose quota.
- **Sol/Luna/Terra break-even rules (`codex_pro2` only; workers never edit code or start subagents):**
  1. 1–2 tool calls small output -> Sol itself.
  2. 3+ tool calls or big output -> `gpt-6-luna` (`reasoningEffort: "low"`).
  3. Multi-step phone work needing judgment -> `gpt-6.1-terra` (`reasoningEffort: "low"`), not Luna.

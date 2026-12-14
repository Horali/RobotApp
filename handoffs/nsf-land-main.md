# Land the [NSF] branch on main (Astra orchestrator, Sol vs DeepSeek A/B)

Status: active
Needs user: no
Updated: 2026-12-15 06:15
Agent: T3 Code, GPT 6.3 Astra (medium) orchestrator thread, started by the Claude Opus PM thread "WARMUPPP FIXX"
Touches: ClipMaker (read-only; `76f6f28` is already on ClipMaker main)

## Goal and why
Review `origin/explore/niche-seed-feed` (41 commits over main's `2aeba0b`, includes the untested `s11-wip` repairs `5cd9acc`) and land only the proven parts on `main`. This must be done before the IG and YT Day 2 warmup sessions (about 12:00-14:00 WIB on 2026-12-15). Second goal: an A/B test of two worker models on the same kind of work.

## Facts from the overnight run (read first)
- Report: `docs/niche-seed-feed-report.md` and `handoffs/niche-seed-feed.md` on the branch (worktree `C:\Users\child\PROJECTS\RobotApp-niche`).
- Live-proven (17 live runs): 0 VPN drops (`f46f1cb`, `1c5eaac`); IG seed passes (`r3_ig`, `r4_ig`); TT fixes worked live (`efd3fa5`, `d85e09e`, `60f19b6`, `r5_tt` 100% niche watch share); YT search + channel verify (`3dfe726`, `7c40d8d`, `e40cdc4`, `9be4231`); Samsung/wrong-model transport refusal (`ab77351`, `36e3aa3`).
- Offline-only: search-stream watching (`5ca0c4b`, flag default off), IG lookalike rotation (`cc76c17`), the `s11-wip` IG feed gate and seed repairs.
- Open: YT channels with only a Videos tab return 0 cards (`_video_cards`); TT seed budget too short in 5-min probes.

## Roles and models (owner rules)
- Astra (this orchestrator) ONLY plans, splits, reviews diffs and decides. No code edits, no test runs, no adb yourself.
- Workers via `delegate_task`: half the work units go to GPT 6.2 Sol (provider `codex`, model `gpt-6.2-sol`, reasoningEffort high; `codex_pro2` if `codex` is out of credits). The other half goes to DeepSeek (provider `opencode`, model `opencode-go/deepseek-v4.1-flash`, option `variant=max`). Never Claude delegates.
- Sol may use `gpt-6-luna` low / `gpt-6.1-terra` low workers by the rules in `~/.codex/AGENTS.md` (1-2 calls: do it yourself; 3+ calls or big output: Luna).
- Give both models units of similar size and difficulty. Start every brief with "You are a delegated subagent." Keep briefs self-contained.

## Hard rules
- **No phone. No adb. No live probes.** The owner uses the phone now. Code, review and offline tests only.
- Do not loosen gates or `is_niche`. Never press Post/Share/Upload in any code path you add.
- Before you push to `main`: run `Get-CimInstance Win32_Process` and check that no robot / phone_warmup / nichebench process runs from `C:\Users\child\PROJECTS\RobotApp` (a live session imports code from that checkout). If one runs, wait and check again; do not push into a live session.
- Work in the worktree or a new worktree; keep the live checkout `C:\Users\child\PROJECTS\RobotApp` clean until the final fast merge. Stage files by name; `git commit -- <paths>`; Conventional Commits; no AI attribution; push as `Horali`.
- Offline-only features land only behind a default-off flag. Anything unsafe or unclear stays off main and goes to the report.

## Next steps
1. Read the report and the branch handoff. Split the 41 commits into review units (VPN/adb, IG, TT, YT, nichebench/tools, s11-wip, search-stream).
2. Assign units half to Sol, half to DeepSeek. Each worker: review the unit's diff for bugs and rule breaks, fix small issues, run the unit's offline tests, report findings and pass/fail.
3. Review each worker's result yourself (diff read only). Send back weak work once.
4. Merge the proven units into `main` (merge or cherry-pick; your choice, explain it). Run the full offline test suite through one worker before the push. Push.
5. Write `docs/nsf-land-ab-report.md`: per worker model, the units, tests passed first try, rework rounds, bugs found, quality notes, rough time; and your verdict on which work DeepSeek can take from Sol.
6. Update this file and the project `HANDOFF.md`; delete this task file when done and move lasting lessons to `docs/decisions.md`.

## Done when
`main` has the proven parts with all offline tests passing, nothing unproven is on by default, the A/B report exists, and handoffs are clean and pushed.

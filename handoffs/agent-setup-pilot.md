# Agent setup pilot: Astra orchestrator, Gemini workers (3 code units)

Status: waiting
Needs user: no (start after the [NSF] landing is on main; Queen Hora or the PM starts it)
Updated: 2026-12-15 12:00
Agent: not started (planned by the Claude Opus PM thread "WARMUPPP FIXX")
Touches: none

## Goal and why
Test the owner's new agent setup on 3 real code units and measure tokens per unit. The setup rules are in `~/.codex/AGENTS.md` (orchestrator) and `~/.gemini/GEMINI.md` ("Worker mode"). Code and offline tests only; the phone is not needed.

## Setup
- Orchestrator: GPT 6.3 Astra (`gpt-6.3-astra`), reasoningEffort medium, account `codex_pro3` (then `codex_pro2`, then `codex`). Plans, splits, reviews only. No GPT 6.2 Sol, no Gemini Carbon.
- A unit is done only when its report shows the done-test output.
- Workers via `delegate_task`, one Antigravity sub each, briefs start "You are a delegated subagent."
- Cheap jobs: OpenCode Go `deepseek-v4.1-flash` (high) and `gpt-6-luna` (none), batched.

## Units
1. **YT Videos-tab fallback** (Gemini 4 Neon, medium, `antigravity_antigravity_ultra`; needs judgment): channels with only `Videos`/`Posts` tabs make `YouTubeWarmup._video_cards(els, 1080, 2460)` return `[]` (evidence `data/nichebench/20261215-050845-949735-youtube-r3b_yt`, screens 0040-0045). Add a full-width video-card fallback; offline replay test on that capture.
2. **TT seed budget** (Gemini 4 Hydrogen, medium, `antigravity_antigravity_2`; clear spec): the third seed watch was cut at 19.36 s of 38 s by the 5-min probe budget (`r5_tt`). Let the seed phase finish the current watch or scale the budget; tests that the third watch completes in replay.
3. **Niche text matching** (Gemini 4 Hydrogen, medium, `antigravity_antigravity_3`): do `handoffs/niche-text-match.md` steps 2-5 (Japanese terms, hashtags/sound names, auto-learned creators, tests + replay). Then delete that task file and its Active tasks line.

## Next steps
1. Read `HANDOFF.md`, this file and the three evidence paths. Confirm the [NSF] work is on main.
2. Delegate the 3 units in parallel. No phone use.
3. Review each diff; send weak work back once. Have one worker run the full offline suite (`python -I -S data/offline_pytest.py -ra`).
4. The orchestrator reads the combined diff (unit 1 touches gate code: add one fresh-context Astra review for it). Land on main only when no robot process runs from `C:\Users\child\PROJECTS\RobotApp`.
5. Write `docs/agent-setup-pilot-report.md`: per unit the model, account, tokens or quota % used (from the T3 usage page if available), rework rounds, tests first/final, the Codex 5 h quota % the orchestrator used, and a verdict on the setup.

## Done when
The 3 units are on main with the full offline suite passing, the pilot report exists, and this file is removed with its Active tasks line.

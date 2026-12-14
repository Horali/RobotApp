# Land the NSF branch on main
Status: waiting
Needs user: no
Updated: 2026-12-15 06:28 WIB
Agent: T3 Code, GPT 6.3 Astra, NSF landing
Touches: ClipMaker read-only (76f6f28 already on main)

## Goal and why
Land only proven NSF changes. Keep offline-only features off by default. Compare equal review units for Sol and DeepSeek.
The owner needs the laptop for an exam. Stop this session before 06:45 WIB. No phone, adb or live probes today.

## Current state
- Use C:\Users\child\PROJECTS\RobotApp-niche on explore/niche-seed-feed. Original tip e2eb575. Main d792dbd stays untouched.
- The full offline suite has NOT passed on the candidate. The overnight 471 passes cover a subset only.
- Read docs/niche-seed-feed-report.md for 17 earlier live probes. The old branch handoff describes the overnight run only.
- Sol high, Instagram 0be2bbe and S11 9af3c62, about 10 min together. First 26 and 66 passed. Final 49 and 73 passed.
- Sol separated IG misses from successful seeds, rejected ambiguous authors and gated experimental first-post readers.
- Sol high, VPN 3515217 and nichebench f3e89ed, about 10 min together. Initial guard blocked 8 fake device tests and 2 wrapper tests.
- VPN final 138 passed, 2 excluded. Benchmark corrected baseline 104 passed, final 107. Sol tightened lockdown, user checks and search focus.
- DeepSeek max, integration read-only, complete. It found the HANDOFF.md conflict and flagged S11 defaults. No undefined variables reported.
- DeepSeek max, YouTube e131f44 and transport 0c9ef3f, complete. Earlier related set 107 passed. Final 63 passed together. First counts per unit unknown.
- DeepSeek reported about 35 min combined (unverified). It fixed lost handles on scroll, filter taps, Samsung cache and USB model checks.
- Block landing until missing model metadata fails closed for unverified USB devices. Do not keep permissive behavior only for test doubles.
- Sol medium, offline isolation complete. Eight guard checks passed. Both excluded tests and the wrong-device test passed in 1.15 s.
- Local ignored data/offline_pytest.py collected 1,233 tests at that checkpoint. No full run. Sol confirmed late VPN success fails but calls can overrun.
- Pending at checkpoint: DeepSeek max TikTok and shared search stream.
- No review rework requested yet. The original Sol jobs started at high before the effort change. No final model verdict yet.

## Next steps
1. Resume after the exam. Read the branch copy of this file first. Check git status and git log on both checkouts.
2. Review each remaining diff. Verify saved evidence for S11 seed paths. Gate or omit any unclear behavior. Never loosen is_niche or account gates.
3. Merge current main into the reviewed branch in RobotApp-niche. Keep main's active tasks and this branch's latest task notes.
4. In RobotApp-niche have one worker run python -I -S data/offline_pytest.py -ra --durations=10 with phone access blocked. Fix failures and repeat. Record counts and exclusions.
5. Write docs/nsf-land-ab-report.md with effort per unit, first/final tests, time, rework, bugs, quality and delegation verdict.
6. Move lessons to docs/decisions.md. Remove both NSF task files and pointers when complete. Preserve unrelated tasks and untracked research.
7. Check Get-CimInstance Win32_Process before updating main and before pushing. Wait if robot, phone_warmup or nichebench uses RobotApp.
8. Fast-forward main only to the tested result. Push as Horali. Verify origin/main. Commit named paths only with conventional messages.

## Open problems
- YT Videos-only channels return zero cards. A five-minute TikTok probe cut the third watch short. VPN reconnect or UI reads may exceed ten seconds.
- ClipMaker does not request extra feed samples. Keep --sample-feed-niche opt-in. Existing gate evidence can still supply feed_niche.

## Decisions and lessons (keep)
- Keep search_stream, ROBOTAPP_IG_LOOKALIKE_ROTATION and ROBOTAPP_S11_GATE_REPAIRS off by default. Earlier YT channel checks used OCR.
- Preserve publish claims, time limits, heat stops and CAPTCHA stops. No new publish actions. No ClipMaker edits.
- Astra plans and reviews only. Use delegate_task with fresh briefs starting "You are a delegated subagent." Never use Claude.
- Split units equally. Use codex gpt-6.2-sol medium (high only for S11 WIP) and opencode opencode-go/deepseek-v4.1-flash variant=max.

## Where to look
- docs/niche-seed-feed-report.md, docs/vpn-user11-root-cause.md and the local data/HANDOFF-nsf-vpn-nichebench.md.

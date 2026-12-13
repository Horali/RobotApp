# Never-fail posting (exploration, [NFP])

Status: active
Needs user: no (adb port/ip of the phone changes when wireless debugging toggles; owner re-enables it)
Updated: 2026-12-14 04:15
Agent: Claude Code (Sonnet 5.5, high), session started from local_bd0719c0
Touches: ClipMaker (read only: tools/phone_robot.py builds the sitting; nothing changed there)

## Goal and why
Posting on YouTube, Instagram and TikTok must never fail: 1 press per post, own link saved. Prompt: `docs/never-fail-posting/goal-prompt.md`.
Targets: (1) every past failure class has a passing replay test; (2) 30 live dry-run sittings in a row with 0 failures (link probe on);
(3) 9 real posts on vtubers (3 per platform), 1 press each, own link saved; (4) sitting time 50% below the baseline.
Hard guards: phone only until 05:30 WIB, space 11 only, vtubers only, max 3 real posts/platform/day, 30 min apart, never merge.

## Current state
- PR (draft, [NFP], not to merge): https://github.com/Horali/RobotApp/pull/11 ; worktree `C:\Users\child\PROJECTS\RobotApp-nfp`, branch `explore/never-fail-posting` (pushed).
- Measure built: `python -m robotapp.nfp.replay` (17 classes; 16 pass last run, rerun), `tools/nfp_catalogue.py`, `python -m robotapp.nfp.bench --template docs/never-fail-posting/vtubers_template.json --until-streak 30` (waits while battery <36 % unless charging, or the phone lock is held; stop file `data/nfp/STOP`), `python -m robotapp.nfp.probe <platform>`.
- Best clean sitting so far: 8.7-12 min (baseline 14.5 min dry, 19.5 with link probe). Streak 0 of 30 (best 1).
- Fixed: IG profile link, TT stranger video, web-first links (yt-dlp), dark screen, VPN gate (never relaunches over Play sheet), vpn speed noise, cooling (42 C trigger, stops when flat), IG grid wait (unproven).
- Real posts (BUILD MODE, vtubers, space 11): r1 YT posted (LZzXS3_lHvE), IG failed before press (VPN lost), TT press did not register (unsure, never re-pressed); r2 IG posted. r3 running 04:14, r4 planned ~04:45, stop 05:30. Files: `tools/nfp_build_real.py`, `data/nfp/real-N.json/.out`.

## Next steps
1. Finish the replay map (`robotapp/nfp/replay.py`) so all 16 classes pass; run the full pytest.
2. Run the bench until 30 clean sittings in a row (`--until-streak 30`), fix every failure it shows.
3. Cut sitting time (cooling, push, polls) and prove target 2 still holds.
4. Real posts (vtubers): 3 per platform, 30 min apart, different clips from ClipMaker `renderer/out`, never before 05:30 cutoff rules.
5. `docs/never-fail-posting/report.md`, open PR titled `[NFP] ...` (not merged), then delete this file's status.

## Open problems
- IG vtubers profile in space 11 is `horalixscripts8` (the sitting says `vtubersclips90`): the journal's IG link matches `horalixscripts8`.
- The dry run leaves drafts (TikTok "2 drafts"); the link read must never tap the Drafts tile.
- Phone heat: dry-run cools at 39.2 C by leaving the space (VPN dies, rebuild ~25 s). Cooling is ~9 of the 14.5 min.

## Decisions and lessons
- A dry run never reaches the link read, so the bench adds a **link probe** (restart the app, read the newest post's link, compare with the journal). A pass needs the dry run AND the probe.
- A link must be one post's own link (`is_post_link`); TikTok short codes change on every copy, so identity is the resolved video id.
- yt-dlp from the Low-integrity venv python needs TMP moved into `data/` (`robotapp/weblink.py::_env`).
- Tests: run with `TMP`/`TEMP` set to `data/nfp-tmp` (the venv python cannot write the default temp).

## Where to look
`robotapp/nfp/` (classes, replay, bench, probe), `robotapp/weblink.py`, `robotapp/post/base.py` (probe, strict links, vpn gate, wake), `tests/test_nfp_replay.py`, `docs/never-fail-posting/`.

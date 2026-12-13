# Never-fail posting (exploration, [NFP])

Status: active
Needs user: no (real posts on vtubers use BUILD MODE outside 06:00-10:00 on the owner's goal prompt; see Decisions)
Updated: 2026-12-13 16:35
Agent: Claude Code (Sonnet 5.5, high), session started from local_bd0719c0
Touches: ClipMaker (read only: tools/phone_robot.py builds the sitting; nothing changed there)

## Goal and why
Posting on YouTube, Instagram and TikTok must never fail: 1 press per post, own link saved. Prompt: `docs/never-fail-posting/goal-prompt.md`.
Targets: (1) every past failure class has a passing replay test; (2) 30 live dry-run sittings in a row with 0 failures (link probe on);
(3) 9 real posts on vtubers (3 per platform), 1 press each, own link saved; (4) sitting time 50% below the baseline.
Hard guards: phone only until 05:30 WIB, space 11 only, vtubers only, max 3 real posts/platform/day, 30 min apart, never merge.

## Current state
- Worktree: `C:\Users\child\PROJECTS\RobotApp-nfp`, branch `explore/never-fail-posting` (code, tests, docs). `data/` there is a junction to the main `data/`.
- Measures built: `python -m robotapp.nfp.replay` (per-class pass/fail), `python tools/nfp_catalogue.py`, `python -m robotapp.nfp.bench --template docs/never-fail-posting/vtubers_template.json --n 30` (live), `python -m robotapp.nfp.probe <platform> --n N` (dev loop for the link read).
- Baseline: `docs/never-fail-posting/baseline.md` (16 classes; sitting 14.5 min; link probe: 0 of 3 platforms pass).
- Fixed so far (all in the branch): IG saved a PROFILE link; TikTok read a STRANGER's video; strict post-link check; TikTok + YouTube links read from the public profile (yt-dlp) first; app opened on a dark screen; VPN checked right before every press.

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

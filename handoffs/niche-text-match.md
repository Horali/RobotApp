# Niche detection: catch more niche clips

Status: active
Needs user: no
Updated: 2026-12-15 22:16
Agent: T3 Code, Antigravity gemini-pro-orchestrator-neon, thread mcp:4b7d4ef3 (no subagents)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
The robot marks a clip niche only by text: `creators.is_niche` (`robotapp/warmup/creators.py`, used by `base.py is_niche_text`) matches the caption and creator handle against the brand's creators, fan pages, related creators and keywords. Real vtuber clips with a Japanese caption, only hashtags, a sound name, or an unknown creator count as off-niche. So the robot skips good clips in the feed and under-reports the niche share.
Proof (2026-12-15): in the Instagram run `pm_ig_seed_1901` the robot scored the feed 0/8 niche, but Queen Hora saw a few niche reels on the phone. Detection must catch more, on TikTok, Instagram and YouTube, with zero AI cost at run time and no new false hits.

## Current state
- Step 1-6A + live IG done on `RobotApp-nsf2` (`explore/niche-seed-feed-2`):
  - `1731ca6`: audited 4 capture roots and wrote `docs/niche-detection-findings.md`.
  - `33a39d3`, `da75aa3`, `966f988`: expanded `plan.py`, `creators.py` (271 JP/EN terms, compound/fan rules, co-occur, Option A), `seedbench.py`, `learned_creators.py` (3+ static auto-promotion, restricted to real `AdbPhone`).
  - `d5c1cc7`, `5eca25d`: added `niche_extract.py` (IG/TT/YT signals, TT `:id/tv_upvote` exclusion, YT `@handle` bottom-band fix) and wired all flows.
  - `9e37d62`: added `tests/test_niche_detection.py` and updated 6 Option A test files (`plaincreator`).
  - `0e80848`: replayed all 4 saved roots (`74/499 -> 191/499`, `+117`; IG feed `3/157 -> 12/157`, YT feed `0/47 -> 4/47`, `0` regressions, `0` false hits). `nichebench.py --no-local` passed `legacy(modeled) 9/9`.
  - `nd_ig_4` live `--feed-only` probe passed (`0/7` niche, `0` false hits, all display names/audio extracted live; phone restored to User 0, `Asia/Jakarta`, lock free); waiting for `< 43 C` to run `tt` and `yt`.

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Commit small, push often.
- Write this task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Re-run 15-file pytest suite on `966f988`, verify phone `< 43 C`, `status.json == idle`, lock free.
2. Run live `--feed-only` probe (`--sample-feed 10 --minutes 6`) on Infinix User 11 for `tt` (`nd_tt_1`), then `yt` (`nd_yt_1`).
3. Append live verdicts to `docs/niche-detection-findings.md` and update this handoff.

## Rules
- Generic gaming words stay excluded for vtubers. Zero runtime AI. No false hit is worth a new hit.
- Phone: never press Post/Share/Upload/Download, never type passwords or codes, never solve a CAPTCHA, never uninstall or clear data, never touch User 0, the Samsung or GTA 6 Clips. Stop at 45 C. No phone use 05:30-10:00 WIB. If the phone is locked, wait.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Done when
`docs/niche-detection-findings.md` exists; the fixes are committed with unit tests; the replay shows more correct niche hits and zero new false hits on the hand-checked 20; one live feed-only probe per app (TT, IG; YT if it runs) shows the new verdicts. Then report to Queen Hora and wait.

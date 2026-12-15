# Niche detection: catch more niche clips

Status: active
Needs user: no
Updated: 2026-12-15 21:52
Agent: T3 Code, Antigravity gemini-pro-orchestrator-neon, thread mcp:4b7d4ef3 (no subagents)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
The robot marks a clip niche only by text: `creators.is_niche` (`robotapp/warmup/creators.py`, used by `base.py is_niche_text`) matches the caption and creator handle against the brand's creators, fan pages, related creators and keywords. Real vtuber clips with a Japanese caption, only hashtags, a sound name, or an unknown creator count as off-niche. So the robot skips good clips in the feed and under-reports the niche share.
Proof (2026-12-15): in the Instagram run `pm_ig_seed_1901` the robot scored the feed 0/8 niche, but Queen Hora saw a few niche reels on the phone. Detection must catch more, on TikTok, Instagram and YouTube, with zero AI cost at run time and no new false hits.

## Current state
- Step 1-5 done on `RobotApp-nsf2` (`explore/niche-seed-feed-2`):
  - `1731ca6`: wrote `docs/niche-detection-findings.md` (audited 4 capture roots, `pm_ig_seed_1901`, and trap cases).
  - `33a39d3`, `da75aa3`: expanded `plan.py` (NFKC/bidi normalization), `creators.py` (271 JP/EN terms, compound/fan handle rules, co-occur groups, Option A official handles, `niche_reason`), `seedbench.py` (`FROZEN_VTUBERS_SHA256 = f2fa678ea89f1e6a6355e1a1411a8f6f68686106ee3a9fff65e8639739414b61`), and `learned_creators.py` (3+ static-match auto-promotion).
  - `d5c1cc7`, `5eca25d`: added `niche_extract.py` (IG display name/collabs/audio, TT `:id/psc`/`:id/ptm`/`:id/vp6`/`:id/be2` excluding `:id/tv_upvote`, YT bottom `@handle` fix + search pill/lower lines + `_shorts_loop` OCR) and wired all flows.
  - `9e37d62`: added `tests/test_niche_detection.py` and updated 6 legacy Option A test files (`plaincreator`); all 15 niche/warmup test files pass (0 failures).
  - `0e80848`: replayed all 4 saved roots (`tools/niche_detection_replay.py`): `74/499 -> 191/499` (`+117`; IG feed `3/157 -> 12/157`, YT feed `0/47 -> 4/47`, TT feed `3/119 -> 3/119`), `0` regressions, `0` false hits on all 117 new hits / 20-item audit; `nichebench.py --no-local` passed `legacy(modeled) 9/9`.

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`. Commit small, push often.
- Write this task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Check `data/status.json` (`idle`), WIB time, Infinix mDNS, and battery temp `< 43 C`.
2. Run live `--feed-only` probe (`--sample-feed 10 --minutes 6`) on Infinix User 11 for `ig`, `tt`, and `yt` (base Python 3.12 `-B`).
3. Verify each `report.json` (`feed_niche`, `checkpoints.feed_items`) for 0 false hits and confirm Infinix returns to User 0, `Asia/Jakarta`, and lock free.
4. Append live verdicts to `docs/niche-detection-findings.md` and update this handoff.

## Rules
- Generic gaming words stay excluded for vtubers. Zero runtime AI. No false hit is worth a new hit.
- Phone: never press Post/Share/Upload/Download, never type passwords or codes, never solve a CAPTCHA, never uninstall or clear data, never touch User 0, the Samsung or GTA 6 Clips. Stop at 45 C. No phone use 05:30-10:00 WIB. If the phone is locked, wait.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Done when
`docs/niche-detection-findings.md` exists; the fixes are committed with unit tests; the replay shows more correct niche hits and zero new false hits on the hand-checked 20; one live feed-only probe per app (TT, IG; YT if it runs) shows the new verdicts. Then report to Queen Hora and wait.

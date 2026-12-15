# Niche detection: catch more niche clips

Status: active
Needs user: no
Updated: 2026-12-15 22:28
Agent: T3 Code, Antigravity ULTRA (antigravity_antigravity_4) gemini-pro-orchestrator-neon, thread mcp:4b7d4ef3, subagents allowed (phase 2)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
The robot marks a clip niche only by text: `creators.is_niche` (`robotapp/warmup/creators.py`, used by `base.py is_niche_text`) matches the caption and creator handle against the brand's creators, fan pages, related creators and keywords. Real vtuber clips with a Japanese caption, only hashtags, a sound name, or an unknown creator count as off-niche. So the robot skips good clips in the feed and under-reports the niche share.
Proof (2026-12-15): in the Instagram run `pm_ig_seed_1901` the robot scored the feed 0/8 niche, but Queen Hora saw a few niche reels on the phone. Detection must catch more, on TikTok, Instagram and YouTube, with zero AI cost at run time and no new false hits.

## Current state
- All code, unit tests, saved-screen replay, docs, and live `--feed-only` probes are done on `RobotApp-nsf2` (`explore/niche-seed-feed-2`, `1731ca6..5c3dd0c`):
  - `1731ca6`, `6b6975e`, `d8abb60`, `5c3dd0c`: complete `docs/niche-detection-findings.md` (corpus audit, ranked fixes, replay tables, 20-item hand check, live probe verdicts).
  - `33a39d3`, `da75aa3`, `966f988`: expanded `plan.py` (NFKC/bidi normalization), `creators.py` (271 JP/EN terms, compound/fan rules, co-occur, Option A), `seedbench.py` (`FROZEN_VTUBERS_SHA256 = f2fa678ea89f1e6a6355e1a1411a8f6f68686106ee3a9fff65e8639739414b61`), and `learned_creators.py` (3+ static auto-promotion, restricted to real `AdbPhone`).
  - `d5c1cc7`, `5eca25d`: added `niche_extract.py` (IG/TT/YT signals, TT `:id/tv_upvote` exclusion, YT `@handle` bottom-band fix) and wired all flows.
  - `9e37d62`: added `tests/test_niche_detection.py` and updated 6 Option A test files (`plaincreator`); all 15 niche/warmup test files pass (`0` failures on `966f988`).
  - `0e80848`: replayed all 4 saved roots (`tools/niche_detection_replay.py`): `74/499 -> 191/499` (`+117`; IG feed `3/157 -> 12/157`, YT feed `0/47 -> 4/47`, TT feed `3/119 -> 3/119`; IG seed `11/39 -> 36/39`, TT seed `51/118 -> 117/118`, YT seed `6/19 -> 19/19`), `0` regressions, `0` false hits on all 117 new hits / 20-item audit; `nichebench.py --no-local` passed `legacy(modeled) 9/9`.
  - Live `--feed-only` probes on Infinix User 11 (`0` false hits, phone restored to User 0, `Asia/Jakarta`, lock free): IG `nd_ig_4` `PASS` (`0/7`, extracted display names/audio); TT `nd_tt_1` `PASS` (`2/7`, caught `#SakuraMiko` + glued `hololiveDreams English Account`); YT `nd_yt_1` blocked before feed by cold User 11 `adb.py:1067` `resolve-activity` `RuntimeError` (same transient seen once on `nd_ig_1`, though `dumpsys package` shows YouTube installed).

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`.
- Task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Done (`Done when` met). Waiting for Queen Hora to review results and merge/delete this task file when ready.

## Rules
- Generic gaming words stay excluded for vtubers. Zero runtime AI. No false hit is worth a new hit.
- Phone: never press Post/Share/Upload/Download, never type passwords or codes, never solve a CAPTCHA, never uninstall or clear data, never touch User 0, the Samsung or GTA 6 Clips. Stop at 45 C. No phone use 05:30-10:00 WIB. If the phone is locked, wait.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Done when
`docs/niche-detection-findings.md` exists; the fixes are committed with unit tests; the replay shows more correct niche hits and zero new false hits on the hand-checked 20; one live feed-only probe per app (TT, IG; YT if it runs) shows the new verdicts. Then report to Queen Hora and wait.

## Phase 2 (owner, 2026-12-16 00:20): FEED niche detection
Phase 1 is done. Seed detection is now strong, but FEED detection is weak: replay TT feed `3/119`, IG feed `12/157`, YT feed `4/47`. A feed item often shows little text. Goal: catch far more niche FEED items on all 3 apps, with zero new false hits and no paid AI at run time.
- You run on Antigravity ULTRA (unlimited plan). Subagents are ALLOWED now: use Neon/Hydrogen workers for code reading, saved-screen audits, research and code. Only YOU touch the phone, one probe at a time.
- First audit the feed misses on the saved screens (all 4 roots plus the new `RobotApp-nsf2-fix/data/nichebench/*` and `RobotApp-nsf2-yt/data/nichebench/*` runs). For each missed niche feed item, find what signal exists: on-screen text by local OCR (captions burned into the video, cover text), sound or music name, hashtags hidden behind "more", creator avatar/handle on the profile, comments, the "because you watched" label, etc. Rank the signals by gain.
- Build the top signals. Local OCR is allowed (it already runs for YT Shorts). Keep every rule from phase 1: no loosened gates, generic gaming words stay out, a 20-item hand check with 0 false hits, replay before/after.
- Phone: the NSF2 fixes thread (`RobotApp-nsf2-fix`) has priority, then YouTube (`RobotApp-nsf2-yt`). Before a probe check that no probe runs. Heat: start under 43 C. Use `--feed-only` probes.
- Work in `RobotApp-nsf2` on `explore/niche-seed-feed-2`; the other 2 branches merge yours. Commit small, push often. Update this file after each step.
Done when: replay feed niche hits at least double on TT and IG with 0 new false hits, one live feed-only probe per app shows the gain, then report to Queen Hora.

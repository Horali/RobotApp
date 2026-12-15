# Niche detection: catch more niche clips

Status: active
Needs user: no
Updated: 2026-12-15 21:35
Agent: T3 Code, Antigravity gemini-pro-orchestrator-neon, thread mcp:4b7d4ef3 (no subagents)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
The robot marks a clip niche only by text: `creators.is_niche` (`robotapp/warmup/creators.py`, used by `base.py is_niche_text`) matches the caption and creator handle against the brand's creators, fan pages, related creators and keywords. Real vtuber clips with a Japanese caption, only hashtags, a sound name, or an unknown creator count as off-niche. So the robot skips good clips in the feed and under-reports the niche share.
Proof (2026-12-15): in the Instagram run `pm_ig_seed_1901` the robot scored the feed 0/8 niche, but Queen Hora saw a few niche reels on the phone. Detection must catch more, on TikTok, Instagram and YouTube, with zero AI cost at run time and no new false hits.

## Current state
- Steps 1-5 done: investigated `creators.py`, `base.py`, `nichebench.py`, `instagram.py`, `tiktok.py`, `youtube.py`, and audited all 4 saved capture roots (IG 156 feed / 39 seed-stream, TT 108 feed / 88 seed-stream, YT 47 feed / 20 seed-stream).
- Wrote and committed `docs/niche-detection-findings.md` on `RobotApp-nsf2` (`explore/niche-seed-feed-2`) documenting per-app screen fields, `pm_ig_seed_1901` (`screen-0096` `randomvtubersclip` missed due to glued handle + unread display name `Random Vtuber Clip`), YT bottom-band `@handle` bug, TT `:id/tv_upvote` repost trap, and ranked fixes.
- Building Rank 1-3 fixes next (`plan.py`, `creators.py`, `learned_creators.py`, `niche_extract.py`, `seedbench.py`, and wiring across all 3 apps).

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2` (the NSF2 run is paused; no other agent edits it now). Commit small, push often. If `git log` shows commits from another agent while you work, stop and report.
- Write this task file in the main checkout `C:\Users\child\PROJECTS\RobotApp` (commit `docs(handoff): ...` with `git commit -- handoffs/niche-text-match.md`).

## Next steps
1. INVESTIGATE YOURSELF first. Do not call `invoke_subagent` or any subagent tool; do every step yourself.
2. Read `creators.is_niche`, `niche_terms`, `_fan_page_hit`, `base.py is_niche_text`, `nichebench.sample_probe_feed` and `score_feed`, and the vtubers brand data.
3. Read the real saved screens: `RobotApp-nsf2/data/nichebench/20261215-*/screen-*.json`, `playback_crops/`, `events.json`, `report.json`, and `data/s11-2026-12-14/*`. Start with `20261215-190111-554524-instagram-pm_ig_seed_1901` (feed = the last screens).
4. For each app, list every text the screen gives (caption, hashtags, sound or music name, creator handle, display name, OCR text, other labels). For each feed item, write: the texts, the robot's verdict, your verdict, and why it was missed.
5. Write `docs/niche-detection-findings.md` (in the worktree): what is missed, why, and the ranked fixes. Commit and push it.
6. Build the fixes, ranked by gain. Ideas (check them against the data, add your own): Japanese and other-language terms (ホロライブ, にじさんじ, VTuber, 切り抜き, member names in JP and EN) in the brand data, not the code; match hashtags, sound names and display names; fuzzy match of handles (fan clip pages like `xxx_clips`, `holo_xxx`); learned creators (auto-add only after 3+ matched clips, with a date and a source, reviewable).
7. Test on real data: replay all saved screens before and after. Hand-check a sample of 20 items. Report the niche hits before and after, and every false hit.
8. Live check (allowed, phone is free): vtubers (Android user 11) is a TEST brand with no search, write or session caps. Run feed-only probes, for example: base Python 3.12 `-B`, `PYTHONPATH=C:\Users\child\PROJECTS\RobotApp-nsf2;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`, `NSF2_MAX_START_C=43`, `tools/nichebench.py --live ig --vtubers-build-probe --verified-mdns --feed-only --sample-feed 10 --minutes 6 --label nd_ig_1`. Use the Infinix by its mDNS serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`; never touch `192.168.1.67:39349`.
9. Update this file after each step.

## Rules
- Do not loosen gates. Generic gaming words stay excluded for vtubers. No false hit is worth a new hit.
- Phone: never press Post/Share/Upload/Download, never type passwords or codes, never solve a CAPTCHA, never uninstall or clear data, never touch User 0, the Samsung or GTA 6 Clips. Stop at 45 C. No phone use 05:30-10:00 WIB. If the phone is locked, wait.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Done when
`docs/niche-detection-findings.md` exists; the fixes are committed with unit tests; the replay shows more correct niche hits and zero new false hits on the hand-checked 20; one live feed-only probe per app (TT, IG; YT if it runs) shows the new verdicts. Then report to Queen Hora and wait.

# Niche detection: better text matching (Option 1)

Status: waiting
Needs user: no (start after the [NSF] run lands; Queen Hora starts the thread)
Updated: 2026-12-15 03:10
Agent: T3 Code, not started (made by the Claude Opus PM thread "WARMUPPP FIXX")
Touches: none

## Goal and why
The robot marks a clip niche only by text: `creators.is_niche` (`robotapp/warmup/creators.py:331`, used by `base.py:444 is_niche_text`) matches the caption and creator handle against the brand's creators, fan pages, related creators and keywords. Real vtuber clips with a Japanese caption, or no caption and an unknown creator, count as off-niche. So the robot skips good clips and under-reports the niche share. Fix this with zero AI cost at run time.

## Next steps
1. Wait until `explore/niche-seed-feed` ([NSF]) is reviewed and landed on main. Read `handoffs/niche-seed-feed.md` (in the `RobotApp-niche` worktree, or on main after the merge) first. Do not work on top of unmerged [NSF] code.
2. Add Japanese and other-language terms for the vtubers brand (for example ホロライブ, にじさんじ, Vtuber, 切り抜き, member names in Japanese and English) to the brand data, not to the code.
3. Match hashtags and sound or music names too, not only the caption and the handle (check what text each app's screen dump gives).
4. Auto-learn creators: when an unknown creator posts niche clips again and again (for example 3+ matched clips), add the creator to a learned list with a date and a source. Keep it reviewable, and never auto-add from one clip.
5. Tests: unit tests for each new rule, and a replay over the saved screen dumps (`data/nichebench/*`, `data/s11-2026-12-14/*`). Report the niche share before and after.
6. Do not loosen gates. Generic gaming words stay excluded for the vtubers brand.

## Done when
The tests pass, the replay shows more correct niche hits with no new false hits on a hand-checked sample of 20 clips, and the code is committed and pushed to main.

## Model
Sonnet, or GPT 6.2 Sol with Luna workers (see the delegation rules in `~/.codex/AGENTS.md`). No phone use is needed.

## Where to look
`robotapp/warmup/creators.py` (is_niche, niche_terms, _fan_page_hit), brand data for vtubers, `robotapp/warmup/base.py:444-456`, `tools/nichebench.py`.

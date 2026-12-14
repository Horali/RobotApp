# Warmup fix S3: search seed-and-steer (delusional /goal prompt for Neon)

Start only after S2 is done (its "S2 done" note in `handoffs/warmup-research-gaps.md` names the niche and seed functions).

```
/goal Make the phone robot turn a fresh account's feed into a niche feed on Instagram, TikTok and YouTube, with a "seed and steer" search that never fails. This is exploratory. Be bold. If the old design is the limit, throw it away and build a better one. Do not be scared of boiling the ocean. Try things that do not look reasonable. Use a swarm of subagents: one per app for code and offline replay. Keep iterating until ALL targets are true, or until 2 live nights pass with no progress.

WHERE:
- C:\Users\child\PROJECTS\RobotApp: adb phone robot. Warmup runners: robotapp/warmup/instagram.py (_search_steer, _reels_loop), tiktok.py, youtube.py; plan.py, base.py, the S2 rules module. Read AGENTS.md/CLAUDE.md, HANDOFF.md, handoffs/warmup-research-gaps.md (owner decisions, final), docs/research/gap-map/README.md (theme 9) first.
- C:\Users\child\PROJECTS\ClipMaker: owns presets/streamers/*.json and presets/warmup/personas.json (seed sources) and the laptop browser worker warmup_worker_instagram.py (it already has a seed reel + DEEP_DIVE_REELS (3,4) + OFF_STREAK_SEARCH 6: copy what works).
- New git worktrees from origin/main, branch explore/warmup-seed-steer in each repo you change. Make data/ a junction to the main data/ (as RobotApp-nfp does). Never edit the main folders. Write handoffs in the main checkout.

THE METHOD (owner decision; the research gives counts only: TikTok 1-2 searches/day, watch the top 3-5; IG 1/day):
Seeds per brand = main streamer handle + 2-3 clip/fan pages + related creators. SEED: search the creator NAME, open the profile (the exact handle), open its Reels/Videos/Shorts tab, watch 3-5 videos in full. STEER: go to Reels / For You / Shorts, watch niche videos in full, engage per the day plan, quick-skip off-niche. Re-seed after about 5 off-niche in a row.
S2 built (use it, do not fork it): robotapp/warmup/creators.py is_niche(text, brand), niche_terms(brand), seed_creators(brand) (brand = id, 8-char key or name); robotapp/warmup/rules.py holds all watch/skip/write numbers; WarmupSessionDriver.can_write(action) is the write gate. The fan-page list in seed_creators is EMPTY on purpose: fill it from live search results, real handles only, each one checked on its profile screen.
Known facts: IG "IShowSpeed travel" gave No results, "IShowSpeed" gave 21 reels (creator names work, phrases fail). TikTok "search button not found; skipping search" 6 times on Dec 5-7, the later fix never proved live. The IG phone path has no creator-profile route today. YouTube watches at most 2 long videos (60-165 s), so Shorts take most of the session.

FIRST: BUILD THE MEASURE. One command, for example `python -m robotapp.warmup.seedbench --app ig|tt|yt --n N`, prints per app:
(a) search success % = the opened profile handle equals the seed handle; (b) seed videos watched in full; (c) niche % of the next 20 feed videos after the seed (creators.is_niche on caption + creator, every caption saved to a file for a human check); (d) seed phase minutes. Plus an offline replay of saved UI dumps for every search screen and every past search failure (from data/logs/2026-12-*.log). Save the baseline to docs/warmup-seed-steer-baseline.md. Without a measure, do not start.
Tricks that do NOT count: widening the niche list after the baseline (freeze it; any change re-measures the baseline with the same list), counting a wrong profile as a hit, dropping failed runs, retry loops that hide failures, a smaller N, test runs on another brand.

TARGETS:
1. Search success >= 95% over 20 live runs per app, 0 wrong profiles opened. TikTok: 0 "search button not found" in 30 tries.
2. Niche % of the next 20 feed videos >= 70% on all 3 apps after one seed-and-steer session (the research's feed gate is 70%).
3. Every past search failure is a replay test, and all pass.
4. Seed phase <= 6 min per app, so the whole night fits the one-session cap (about 40 min).

IDEAS TO TRY (not a limit): search the Accounts/Users result tab, not Top; match the handle text exactly, scroll the results until found; resource-id + text + content-desc fallbacks, OCR as a last fallback; "Not interested" / "Don't recommend channel" on off-niche items as a strong steer; follow or save seed creators when the day plan allows; open the creator's Reels tab and watch in full plus a rewatch; deep links (am start -a VIEW to a profile URL) as a fallback only, with the trade-off measured (it is not a search signal); rotate seeds so no creator is searched twice in a day; learn from the laptop IG worker.

HARD GUARDS (the only things that are not bold):
1. Test brand vtubers only (ClipMaker brand a3fbbea9...), Android User 11 only. Never touch User 0, Speed, Timmy, G2G or any other brand. GTA 6 Clips (a71775cd...) is off-limits. vtubers IG may be paused on a checkpoint: if IG shows a checkpoint or any human check, stop IG and note it; go on with TikTok and YouTube. Never solve a CAPTCHA (pause, NeedsHuman).
2. Phone time: no phone use 05:30-10:00 WIB (posting). Full runs (watching, follows, likes) only 00:00-04:55 WIB, as warmup. Outside that, only BUILD MODE inspection (ROBOTAPP_BUILD_MODE=1): open search, type, dump the UI, open a profile, go back, no watch over 10 s, no writes.
3. One phone: take the robot phone lock (AppData\LocalLow\PhoneLock, `robotapp lock`) for every run. Another session (never-fail posting, handoffs/never-fail-posting.md) also uses this phone on vtubers. If the lock is held, wait; never break it. Only one subagent holds the phone at a time.
4. Writes per session follow the day plan and the S2 caps (max 15 writes, max 1 comment, watch 70-80% before a like or save). Day 1 seed = no writes.
5. Heat: stop at 45 C (thermal_pause) and let the phone cool.
6. No change to posting code (robotapp/post/*, sitting.py, engage.py). Do not break S2's unit tests: run the full pytest before each push.
7. Never read or print secrets, .env, tokens or passwords.
8. Stage files by name. Conventional Commits, tag every commit and the PR title [SST]. No AI attribution. Never merge.
9. Keep handoffs/warmup-seed-steer.md (max 60 lines) up to date after each win; one line for it in HANDOFF.md Active tasks.

BE LUCID: before a risky idea, ask "how bad is this?" and show the real trade-off. If the cost is real (a flagged account, a bot-like pattern, a real account at risk), cut the scope and say so.

PRS IN TWO PHASES: one exploration PR per repo may be large; it is proof the win is possible. When the targets are met, a fresh agent takes it and makes small PRs (about 300 lines each) that keep the biggest wins, each with numbers before and after, each passing the tests.

REPORT: at the end write docs/warmup-seed-steer-report.md: baseline, result per target, the PRs, what failed and why, and the real floor where a target could not be met, with evidence (UI dumps, logs, the saved captions). Add a short "S3 done" note under "Session plan" in handoffs/warmup-research-gaps.md.
```

## Amendment (parent, 2026-12-13, sent to the running S3 thread)
1. At most 6 live searches per app per WIB day on vtubers (inspection included), at least 20 min apart. Target 1 is
   counted over several days; use the offline replay between live tries.
2. One full warmup session per account per night. The S3 night run IS vtubers' warmup session: never a second one.
3. vtubers plans (S1): IG mvp 6-day (paused on checkpoint #11: no IG full sessions while paused), TT lean 5-day,
   YT aged 5-day. Day 1 = no writes.

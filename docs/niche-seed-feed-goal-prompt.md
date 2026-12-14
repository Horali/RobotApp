/goal Make the vtubers warmup truly niche: every app (Instagram, TikTok, YouTube) finds and watches real hololive seed creators on every try, and the feed turns hololive/vtuber within days, proven live on the phone. This is exploratory. Be bold. If the old design is the limit, throw it away and build a better one. Do not be scared of boiling the ocean. Try things that do not look reasonable. Keep iterating until ALL targets are true, or until 10 hours pass with no progress.

WHERE
- C:\Users\child\PROJECTS\RobotApp: adb phone robot (warmup, seed-and-steer, gates). Read AGENTS.md, HANDOFF.md, handoffs/warmup-s11.md, docs/research/gap-map/fix-sessions.md, docs/briefs/warmup-fix-s7-proof.md first.
- C:\Users\child\PROJECTS\ClipMaker: plans and gates (presets/warmup/*.json, warmup_gates.py, data/warmup.db). Read only, unless a gate bug needs a fix.
- Work in a NEW worktree C:\Users\child\PROJECTS\RobotApp-niche, branch explore/niche-seed-feed, from origin/s11-wip (5cd9acc). Never edit the main folder: main runs live and the scheduler imports it.
- Key code: robotapp/warmup/{seed_steer,creators,search_budget,browse_surface,rules,instagram,youtube,tiktok,first_post}.py, robotapp/warmup/seedbench.py, tests/test_warmup_search_replay.py.

FACTS SO FAR (2026-12-14)
- Brand vtubers, Android user 11, Infinix (adb %LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe, model Infinix_X6815D, serial was 192.168.1.8:43661). Handles: IG horalixscripts8, TT vtubersclips70, YT vtubersclips90. Niche: hololive / vtuber clips.
- TT seed works: search, exact handle (@suisei_hosimati_hololive), 3 seeds in 2.5 min.
- IG seed FAILS: "hololive_official" is not in search results; it picked yukihanalamy_hololive, which has photos only (no Reels) -> 0 watches (data/s11-2026-12-14/ig-seed-s11d, ig-seed-s11e).
- YT seed FAILS: search + Channels filter work, 0 seeds watched; last run lost the You tab on cold start (yt-seed-s11e/f).
- IG feed gate PASS 20/20 real reels (ig-feed-s11d). TT Account Check unreadable: user-11 VPN drops at Studio scroll 2 (tt-health-ocr-s11f).
- Feed niche (next 20 / session): night 1 TT 0/20, YT 0/20; Day 1 sessions IG 0/84, TT 3/82 (seeds only), YT 14/30.
- The user-11 VPN drops 1-2 min into many runs: the biggest cause of failed probes.

FIRST: BUILD THE MEASURE
One command `python tools/nichebench.py` that (a) replays EVERY saved dump under data/s11-2026-12-14/ and older seed failures offline, scored per app, and (b) with --live <app> runs one guarded short probe. It prints per app: seed_ok (search ok + exact allowlisted handle opened + >=3 seeds with verified playback), seed time, niche watch share inside the session (niche watch seconds / all watch seconds), feed_niche (next 20 items classified by creators.is_niche), vpn_drops.
Save the baseline to docs/niche-seed-feed-baseline.md. Without a measure, do not start.
Does NOT count: loosening is_niche or a gate predicate; counting placeholders, duplicates, ads or app chrome as reels; retry loops that hide a failed run; dropping a failing dump from the replay; "watched" without verified playback; a smaller allowlist made to pass.

TARGETS
1. seed_ok = 100% on the full replay set for IG, YT and TT, and 3/3 live runs per app (at least 2 different seed creators per app).
2. Niche watch share inside a session >= 80% on all 3 apps (live, measured).
3. vpn_drops = 0 across all live runs of the final code, or a proved root cause with automatic in-run recovery that never loses a session.
4. Feed niche: feed_niche is built into nightly sessions so the 2026-12-15 and 2026-12-16 nights print it per app, with a rising trend toward >= 70% by plan Day 4. Do not claim it before the live numbers show it.

IDEAS TO TRY (not a limit)
- A ranked seed pool per app, not one handle: an allowlist of 15-30 hololive talents and official clip channels; pick by "has Reels / Shorts / videos" from the profile header; skip photo-only accounts automatically.
- Search content, not only people: Reels/Shorts/Videos result tabs, hashtags (#hololive, #vtuber, #hololiveclips), IG audio pages, YT channel Shorts shelves, TikTok sounds. Watch from those surfaces.
- A steer loop: after each seed, chain into "more like this" (related Reels, next Short in a creator's feed, YT up-next) while the niche share stays high.
- Turn every failed dump into a replay test before fixing it. One shared surface verifier ("is this a real playing video by handle X?") for all 3 apps.
- VPN: find why the user-11 tunnel dies (doze, battery saver, app standby, always-on lockdown, proxy keepalive) and fix it at the source; keep a mid-run watchdog that reconnects without leaving the app.
- Keep the app warm between steps; avoid cold starts that lose the You tab or bring back the Play sheet.
- Throw away seed_steer.py and rewrite it as a small state machine with explicit states and timeouts if that is cleaner.

HARD GUARDS
1. Phone: vtubers user 11 ONLY. Never the Samsung (SM_*). Never User 0 except to return to it at the end. Never other brands, never GTA 6 Clips (a71775cd...).
2. Never press Post/Share/Upload. Never type passwords or codes. Never solve a CAPTCHA (stop: NeedsHuman). Never tap Play "Download" (dismiss it). Never uninstall an app or clear its data.
3. Writes (likes/follows) only inside the plan caps and the write gate (IG 70%, TT 80%, YT 75% watched). No profile edits in probes.
4. Max 6 searches per app per WIB day, at least 20 min apart. No extra full warmup session on any account; short probes only.
5. No phone use 05:30-10:00 WIB. Take the phone lock (`robotapp lock`); wait if held, never break it. Heat: start below 42 C, stop at 45 C.
6. Do not loosen gate thresholds or is_niche. All RobotApp tests and ClipMaker tests/test_warmup_gates.py pass; full suite with a time limit.
7. Never read or print secrets, .env, tokens or passwords. Never restart Chameleon, the bridge or ui_background.
8. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution. Never merge, never push to main.
9. Keep handoffs/niche-seed-feed.md (max 60 lines) up to date after each win. If your context gets full, end with CONTEXT-HANDOFF: <path> hop <n>.
Use a swarm of subagents for code and replay work, but only ONE agent may use the phone at a time.

BE LUCID
Before a risky idea, ask "how bad is this?" and show the real trade-off. More searches, more writes, extra sessions or odd tap patterns put a real account at risk of a flag. If the cost is real, cut the scope and say so. A feed cannot turn niche in one night: report the trend honestly.

PRS IN TWO PHASES
One exploration PR from explore/niche-seed-feed may be large; it is proof the win is possible. Tag its title and every commit [NSF]. When targets are met, a fresh agent splits it into small PRs (about 300 lines each), each with before/after nichebench numbers and passing tests.

REPORT
At the end write docs/niche-seed-feed-report.md: baseline, result per target, the list of PRs, what failed and why, and the real floor where a target could not be met, with evidence.

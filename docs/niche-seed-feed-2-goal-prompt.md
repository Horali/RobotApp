/goal Make the vtubers warmup niche on all 3 apps with almost no live searches: every app finds and watches real hololive seeds on every try, each search buys 10+ niche watches, and the feed turns hololive within days, proven live. This is exploratory. Be bold. If the old design is the limit, throw it away and build a better one. Do not be scared of boiling the ocean. Try things that do not look reasonable. Keep iterating until ALL targets are true, or until 10 hours of work pass with no progress. Queen Hora wants this done TODAY (2026-12-15): work now, do not wait for the night. Waiting for a search budget is NOT a reason to stop: do offline work and search-free live probes, and if only search proof is left, write the handoff, set ONE wake-up for 00:05 WIB, then continue.

YOU ARE THE ORCHESTRATOR: plan, split, review, decide. Follow the orchestrator rules in your AGENTS.md: give units to Gemini workers (gemini-4-neon for judgment, gemini-4-hydrogen for clear specs, one Antigravity sub each), cheap reads/audits to OpenCode Go. A unit is done only when its report shows the done-test output.

WHERE
- C:\Users\child\PROJECTS\RobotApp: adb phone robot (warmup, seed-and-steer, gates). Read AGENTS.md, HANDOFF.md, docs/niche-seed-feed-report.md, docs/nsf-land-ab-report.md, docs/decisions.md (2026-12-15 entries) first.
- New worktree C:\Users\child\PROJECTS\RobotApp-nsf2, branch explore/niche-seed-feed-2, from origin/main (48338a2). Never edit the main folder: main runs live.
- ClipMaker (presets/warmup/*.json, warmup_gates.py, data/warmup.db): read only.

FACTS SO FAR (round 1, 2026-12-15)
- Brand vtubers, Android user 11, Infinix_X6815D. Handles: IG horalixscripts8, TT vtubersclips70, YT vtubersclips90. Niche: hololive / vtuber.
- Live seed_ok: IG 2/6, TT 0/6 (2 near passes), YT 0/5. feed_niche 1/146. VPN drops 0/19. Watch share is 100% once seeded.
- LIVE FIRST (owner rule): the phone is free all day and vtubers is the test brand. Iterate ON THE PHONE: live probe -> fix -> live probe. Write no new offline tests or tools during the loop; run the existing offline suite once before landing on main.
- vtubers is a TEST brand (Queen Hora, 2026-12-15): account risk on it does not matter. No search cap, no write caps, no session limits on vtubers. Run as many live probes as you need, now.
- Known bugs: IG `_open_seed_accounts` leaves "For you" selected, not "Accounts" (postland_ig_rot screens 0018-0022), so `remember_miss` never runs. YT: after "Type: Shorts" a 2x2 Litho grid has clickable=False and empty labels (postland_yt_stream screen-0028); Videos-only channels give `_video_cards == []` (r3b_yt ahoyvtuber). TT: the 5-min probe budget cuts the 3rd seed watch at 19.4 s of 38 s (r5_tt).
- Captures: RobotApp-niche\data\nichebench (17 runs), RobotApp\data\nichebench (2 runs), RobotApp\data\s11-2026-12-14.

FIRST: BUILD THE MEASURE
Extend `python tools/nichebench.py` so that the offline replay runs a WHOLE session per app (search -> results -> seed -> watches -> feed) against captured screens, as a fake phone with screens and transitions. Add every capture above. Add the metric niche_watches_per_search. Save the baseline to docs/niche-seed-feed-2-baseline.md. Without a measure, do not start.
Does NOT count: loosening is_niche or a gate; counting ads, placeholders, duplicates or app chrome as reels; "watched" without verified playback; dropping a failing capture; retries that hide a failed run; a smaller allowlist made to pass.

TARGETS
1. Offline: seed_ok 100% on every capture for IG, TT and YT, including all 4 known bugs as red-then-green tests.
2. Live: 3/3 seed passes on one app first (TikTok, else Instagram), then the others. YouTube is parked until one app passes.
3. niche_watches_per_search >= 10 live on every app, at >= 90% niche watch share (one search must feed a long niche session).
4. feed_niche printed per app every night, rising toward >= 70% by plan Day 4. VPN drops stay 0. Do not claim the feed target before the live numbers show it.

IDEAS TO TRY (not a limit)
- A full phone simulator from captures, so whole sessions run offline in seconds. Record every future live step (dump + screenshot) to grow it.
- When the accessibility tree is empty (Litho grids), use screenshot OCR or grid geometry to find and verify tiles.
- Skip the fragile filter: reach Shorts through the channel's Shorts tab, the results Shorts shelf, or the related chain.
- Make one search last: stay in the results, chain related videos, go back to the grid on drift (3 of the last 5 off niche).
- Seed without a search: open the creator's profile or channel directly (app link intent, following list, watch history, related chain). Check the detection trade-off first.
- Tap tabs by text and verify the selected state before you act.
- Give each phase its own time budget so the seed phase always finishes.

HARD GUARDS
1. Phone: vtubers user 11 only; return to User 0 at the end. Never the Samsung (SM_*), never other brands, never GTA 6 Clips (a71775cd...).
2. Never press Post/Share/Upload. Never type passwords or codes. Never solve a CAPTCHA (stop: NeedsHuman). Never tap Play "Download". Never uninstall an app or clear its data.
3. Daytime live runs on vtubers are allowed now, in build mode (build=True), any length. Never create window_override.json. No phone use 05:30-10:00 WIB (the posting run). Stop live work if a ClipMaker sitting starts (data/status.json).
4. vtubers only: no search cap, no write caps, any number of probes (keep logging searches in data/sst-tmp/live_search_ledger.json). Every other brand keeps all its limits.
5. Take the phone lock; wait, never break it. Heat: start below 42 C, stop at 45 C. Do not run the robot Wi-Fi sync.
6. Do not loosen gates or is_niche. All RobotApp tests and ClipMaker tests/test_warmup_gates.py pass.
7. Never read or print secrets, .env, tokens or passwords.
8. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution. Never merge, never push to main.
9. Keep handoffs/niche-seed-feed-2.md (max 60 lines) up to date after each win. If your context gets full, end with CONTEXT-HANDOFF: <path> hop <n>.
Use a swarm of subagents for code and replay work. Only ONE agent may use the phone at a time.

BE LUCID
Before a risky idea, ask "how bad is this?" and show the real trade-off. vtubers account risk is accepted. Real costs that remain: phone heat, the other brands' accounts and the 06:00-10:00 posting run. If one of those is at risk, cut the scope and say so.

PRS IN TWO PHASES
One exploration PR may be large; it is proof. Tag its title and every commit [NSF2]. When the targets are met, a fresh agent makes small PRs (about 300 lines each) with before/after nichebench numbers and passing tests.

REPORT
At the end write docs/niche-seed-feed-2-report.md: baseline, result per target, the PRs, what failed and why, and the real floor where a target was not met, with evidence. Add an agent-setup section: per unit the model, account, rework rounds and quota used.

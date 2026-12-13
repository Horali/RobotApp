# Goal prompt: never-fail posting (YouTube, Instagram, TikTok)

Written 2026-12-13 with the /delusional skill (Theo's method). Run by a fresh Claude Sonnet 5.5 session, effort high.

```
GOAL: Make RobotApp's phone posting on YouTube, Instagram and TikTok so reliable that it never fails: every post goes up with exactly one press, and every link is read and saved. This is exploratory. Be bold. If the old design is the limit, throw it away and build a better one. Do not be scared of boiling the ocean. Try things that do not look reasonable. Keep iterating until ALL targets are true, or until 3 hours pass with no progress.

WHERE: C:\Users\child\PROJECTS\RobotApp (adb phone robot; posters in robotapp/post/youtube.py, instagram.py, tiktok.py; CLI robotapp/cli.py). Read AGENTS.md/CLAUDE.md, HANDOFF.md and docs/self-healing.md first (section 11 = the 2026-12-13 faults). ClipMaker (C:\Users\child\PROJECTS\ClipMaker) feeds it: tools/phone_robot.py builds sittings, tools/robot_rehearsal.py does dry runs on a DB copy. Work in a new git worktree, branch explore/never-fail-posting. Never edit the main folder; write handoffs in the main checkout.

THE PAST (your test set): data/robot.db table journal (2026-11-18 to 2026-12-13): 78 post_pressed, 97 failed_before_post, 42 unsure_after_post (YT 9, IG 14, TT 19). Logs: data/logs/<date>.log. Incidents: data/incidents/. Known faults today: YT share sheet never opened after the Share tap (fixed in f2a78d2, not proven on the phone); IG share never finished because the Speed space VPN died at 08:45 and 4 rebuilds failed; IG wait pressed Back on the Reel editor (fixed, not proven).

FIRST: BUILD THE MEASURE. Before any change:
1. A failure catalogue: every failed_before_post and unsure_after_post in the journal, grouped by root cause, with the log lines that prove it. Save to docs/never-fail-posting/baseline.md.
2. A replay suite: each failure class becomes a test on the fake phone (screen dumps from logs/incidents). One command prints pass/fail per class.
3. A live bench on the REAL phone: one command runs N dry-run sittings (no Post press) for vtubers in space 11 and prints per platform: success rate, time per step, link-read result. Start from docs/never-fail-posting/example_build_vt_sitting.py and `python -m robotapp.cli sitting --file x.json` with ROBOTAPP_BUILD_MODE=1 (the sitting command brings up the VPN and time zone; a bare `post` fails the leak check).
Without a measure, do not start. These do NOT count: retries that hide a failure, deleting or skipping tests, a smaller test set, marking UNSURE as success, a link "found" that is not this post's own link.

TARGETS:
1. 100% of past failure classes have a replay test, and all pass.
2. 30 live dry-run sittings in a row on the real phone (3 platforms each = 90 platform runs) with 0 failures. Any failure resets the count.
3. Real posts on vtubers: 3 per platform (9 total), each with 1 press and its own link saved: 9 of 9.
4. Time per sitting 50% lower than the baseline, with no loss on target 2.

IDEAS TO TRY (not a limit): one shared "prove the page, then act" state machine for all 3 apps; read the link from the app's share intent or clipboard history in place of menus; read the link from the public profile (yt-dlp, web) as a second path; a VPN watchdog that heals before the post, not after; screen signatures learned from all past dumps; replace fixed sleeps with polls; test the 4 default-OFF gates in robotapp/gates.py (Run B) and turn on the ones that prove safe.

HARD GUARDS (the only things that are not bold):
1. The phone runs live posts 06:00-10:00 WIB. Stop ALL phone work by 05:30 WIB and do not touch the phone until 10:00. Check the phone lock first.
2. Only space 11 ("US 1", vtubers brand a3fbbea9b9fb493bb1473577aa94ad95). Never open, post to or change spaces 10 (Speed), 12 (Timmy) or any other brand's space or account.
3. Real posts: only on vtubers, at most 3 per platform per day, at least 30 minutes apart, each with a different clip from ClipMaker renderer/out. Never press Post twice for one upload; the journal guard must stay.
4. Never type passwords, 2FA codes or CAPTCHAs. If an account is signed out, stop and ask the user. Never read or print secrets, .env, tokens or proxy passwords.
5. The full pytest suite must pass. Never run ClipMaker renders. Do not change ClipMaker's queue (data/warmup.db) except through a copy.
6. Stage files by name. Conventional Commits. No AI attribution, no Co-Authored-By. Never merge.
7. Keep handoffs/never-fail-posting.md (max 60 lines, main checkout) up to date after each win, and add its line to HANDOFF.md Active tasks.

BE LUCID: before a risky idea, ask "how bad is this?" and show the real trade-off. If the cost is real (a ban risk from too many posts, a double post, a lost draft, a real account at risk), cut the scope and say so.

PRS: one exploration PR may be large; it is proof that the win is possible. Tag its title and every commit with [NFP]. When the targets are met, a fresh agent takes it and makes small PRs (about 300 lines each) that keep the biggest wins, each with numbers before and after, each passing the tests.

REPORT: at the end write docs/never-fail-posting/report.md: baseline, result per target, the list of PRs, what failed and why, and the real floor where a target could not be met, with evidence.
```

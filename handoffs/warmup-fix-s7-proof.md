# Warmup fix S7: final proof
Status: waiting
Needs user: decide the open items below (IG/YT seed search, gate strictness) and start the real warmup
Updated: 2026-12-14 18:10
Agent: T3 Code, Claude Sonnet 5.5, S7 test sub-agent
Touches: ClipMaker

## Goal and why
Prove the S1-S6, S3b, S8 warmup fixes on `vtubers` (`a3fbbea9`, Android user 11), fix small breaks, hand off for the S7 re-audit.

## Current state
- Daytime 2026-12-14 (owner moved Part B to daytime): 1 real Day 1 session per app on the phone. Full numbers: `docs/research/gap-map/fix-sessions.md` ("S7 Part A + B"), status per theme: `docs/research/gap-map/README.md`.
- Browse proof passed on IG, TT, YT. Defaults flipped (`966153d`).
- Fixes: `51fb6f3` IG handle, `02b9b25` Play sheet closes at once, `6a31a3b` TT badge mark, `66d793c` YT false logout.
- IG Day 1 done (Day 2 due 2026-12-15 13:43 WIB). YT Day 1 done (Day 2 due 11:55 WIB). TT Day 1 still open, so the night run repeats it.
- Laptop workers not run live (profile ids shared with the phone; fake-page proof stands).
- Restart needed: no (RobotApp code only).

## Next steps
1. After the 2026-12-15 night run, compare the TT Day 1 repeat (niche %, skip rate) with today's TT 3/82 and night 1 0/20.
2. Find why the IG and YT seed search fails (`ok:false`). TT works.
3. Owner decides: IG feed sample strictness (reads 2 of 20 reels) and IG Account Status reader. Do not loosen the gates alone.
4. Not yet proven: writes after 70-80% watched, one profile field per day, session split. They need Day 2+ sessions.

## Open problems
- Feed niche share is far below 70% (IG 0/84, TT 3/82, YT 14/30) on day 1.
- Phone sits at 40-44 C while charging. The sing-box VPN dies 1-2 min into a session; recovery restarts it.
- Robot Wi-Fi sync would switch the phone off adb. The live runs used a scratch hook (not in the repo).
- Chameleon `custombrowser.db` pins the 3 vtubers laptop profiles to dead proxy `7d8a1a48`.

## Decisions and lessons
- Build mode (`build=True`) is the scoped way to run warmup in daytime; do not create `window_override.json` (it opens posting for all brands).
- Chain cool-wait with `&&`, never `;`.
- Backup before DB edits: `ClipMaker/data/warmup.db.bak-s7-yt-false-logout-2026-12-14`.

## Where to look
- Evidence dir: `RobotApp/data/s7-proof-2026-12-14/` (not in git).
- Brief: `docs/briefs/warmup-fix-s7-proof.md`.

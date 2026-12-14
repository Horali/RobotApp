# Warmup gap map: code vs Neon research (2026-12-13)

Target: `docs/research/warmup-recipes-2026.md`. Brief: `docs/briefs/warmup-gap-map-brief.md`.
Audit was read-only (code, presets, `ClipMaker/data/warmup.db` with `mode=ro`, robot logs). No phone run.
Auditors: 3 x GPT-6.2 Sol. Claude spot-checked the frozen plans, the waiver, the YT long-form cap and the 0-5 breaker.

| File | Scope | Findings | High | Medium | Low |
|---|---|---|---|---|---|
| [instagram.md](instagram.md) | Instagram (phone, posting browse, browser worker) | 60 | 21 | 28 | 8 |
| [tiktok.md](tiktok.md) | TikTok | 54 | 15 | 30 | 9 |
| [youtube-and-shared.md](youtube-and-shared.md) | YouTube + all cross-platform items | 66 | 29 | 31 | 6 |
| **Total** | | **180** | **65** | **89** | **23** |

(Matches are counted in "Findings". Instagram's 3 matches have no severity, so its severity columns add up to 57.)

## Cross-cutting themes (same root cause on every platform)
1. **Frozen old plans** (ALL-DB-1, IG-PLAN-1, TT-PLAN-3, YT-PLAN-1). All 15 profiles keep the day rows that were copied
   when they were enrolled (all on or before 2026-11-18). A preset edit never reaches them. The new research presets
   are loaded, but no account uses them. The `baseline_*_3day` names now label 5/6-day content, so the name does not
   show which version an account has.
2. **Warmup barely ran** (ALL-RUN-1..3). 89 logged sessions in November, 0 in December. The December robot runs were
   mostly short build-mode runs.
3. **No session split** (ALL-TIME-1..3, IG-SESSION-1, TT-TIME-1). One visit can use the full daily watch budget.
   No 2-3 visits, no 3 h gap. The only window is 00:00-04:45 WIB (12:00-16:45 New York).
4. **Niche steering too weak** (IG-NICHE-3, TT-NICHE-1..2). The robot quick-skips only 20% of off-niche items and at
   most 15% of the session (`plan.py plan_short_watch_s`). The research wants 30-40%. The robot uses timed watches
   and does not measure completion.
5. **Write guardrails exist only as data** (IG-WRITE-1/4/5). No 15 writes/session or hour cap. No one-comment cap.
   No check that 70-80% of a video was watched before a like or save.
6. **Gates missing or soft** (IG-GATE-1..3, TT-GATE-1..3, YT-GATE-1). No IG Like-Stick, niche-feed or Account Status
   check. No TikTok Account Check. The FYP and Like-Stick checks can pass with no data and do not block launch.
   The YT 70% feed check is not done.
7. **Profile setup stacks fields** (IG-PROFILE-1, YT-SETUP-1). One visit can edit several fields. The preset's
   one-field-per-day plan does not reach the phone worker.
8. **Missing recipe steps**: Google Search/Maps/Gmail (YT-GOOGLE-1..3); IG Story, Highlights, grid photo
   (IG-PROFILE-5..6); IG post-login settle (IG-PLAN-4).
9. **Search** (IG-SEARCH-2..5, TT-SEARCH-3..4, YT-FEED-1). IG phone search types a query and opens result tiles. It
   has no path that opens a creator profile on purpose (the browser worker has one). TikTok search failed 6 times on
   Dec 5, and no phone run proved the later fix. YouTube watches at most 2 long videos (60-165 s each), so Shorts take
   most of the session. The research gives counts only. It does not say how to search on IG or TikTok.
10. **Posting browse** (IG-FEED-1..2, TT-FEED-2). It goes to the IG Home feed. For TikTok it does not confirm the For
    You tab. It does no niche check. The 3-5 min length is the owner's balanced routine (deliberate).

## Deliberate owner deviations (listed, not bugs)
- Balanced routine: 3-5 / 2-4 min pre-browse, 3-5 min post-stay (`docs/debate/05-opus-reply.md` §4).
- Every-morning waiver for Speed, Timmy and G2G (`ClipMaker/data/phone_robot.json`, owner 2026-12-12). It skips the
  pacing and the 0-5 view rest (IG-POST-3, TT-GATE-6, ALL-REC-7).
- 0-5 views = 4-day rest, and new IG accounts get light likes on days 1-2 (`ClipMaker/docs/decisions.md`).
- Secondary spaces use the configured VPN tunnel (TT-ENV-2).

## Open questions for the owner (merged)
1. Frozen plans: re-copy the current preset for accounts that have not posted (vtubers), keep the old rows for
   graduated accounts, or migrate everything from a set day?
2. First post day for new plans: on the day marked `post: true` (TT day 4/6), or after all days are done?
3. Session split: split each day across 2-3 visits with a 3 h gap (needs a window wider than 00:00-04:45 WIB), or
   keep one visit?
4. IG/TikTok search: creator-name queries plus opening the creator's profile, or keyword result tiles? A traced
   live run would show which queries work.
5. Posting browse: IG Reels tab, Home, or both?
6. Gates (Like-Stick, Account Check, FYP/feed %, IG Account Status): block launch, ask a human, or advisory only?
7. Google Search/Maps/Gmail, Stories, Creator switch, grid photo: automate or manual checklist?
8. Waiver: should it still allow posting after a measured 0-5 result, and which rule wins inside a hard recovery pause?
9. Tier 2 recovery: what evidence of a fixed environment starts the clock?

## Status after S7 daytime proof (2026-12-14)
Evidence: `fix-sessions.md` ("S7 Part A + B"). "Proven" means seen on the real phone (vtubers, user 11).

| # | Theme | Status |
|---|---|---|
| 1 | Frozen old plans | Fixed in code (S1/S2); stamped plan reached all 3 sessions. Proven. |
| 2 | Warmup barely ran | 3 real sessions ran today (IG, TT, YT). Proven. |
| 3 | No session split | Code ready (S3). Not proven: one session per app today. |
| 4 | Niche steering too weak | Browse default flipped (`966153d`). Skip rate IG 40%, TT 46%, YT 17%. Feed niche IG 0/84, TT 3/82, YT 14/30. Partial. |
| 5 | Write guardrails | Code in place. Not proven: no write happened. |
| 6 | Gates | Gate reads run read-only. IG/TT unreadable or fail on day 1 (correct, never pass). Partial. |
| 7 | Profile setup stacks fields | Code in place. Not proven: no profile field on Day 1. |
| 8 | Missing recipe steps | Not done (owner choice). |
| 9 | Search | TT seed worked live. IG and YT seed search failed (`ok:false`). Open. |
| 10 | Posting browse | Passed on all 3 apps; default flipped. Proven. |

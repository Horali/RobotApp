# Brief: warmup gap map vs Neon research (2026-12-13)

Shared brief for 3 parallel auditors. Each auditor has ONE scope (see "Scopes"). Stay inside your scope.

## Job
READ-ONLY. Do not change code, presets or databases. Do not run warmup, post, adb or phone commands. Do not commit.
Your only output: ONE new markdown file (your scope's path) and a short final reply.
Map EVERY difference between the warmup research and what the code really does today. Cite file:line on both
sides for every claim. Do not guess: if you cannot verify a claim, mark it `not verified` and say what would verify it.

## Repos (Windows)
- RobotApp `C:\Users\child\PROJECTS\RobotApp` (Android phone robot, Python)
- ClipMaker `C:\Users\child\PROJECTS\ClipMaker` (schedule, presets, warmup DB, laptop browser workers)
- Chameleon browser `C:\Users\child\PROJECTS\CustomBrowser\app` (only if needed)
Skip: `RobotApp\data\chrome-prof`, `RobotApp\data\detect`, `node_modules`, `.venv`, `.claude\worktrees`, `pip-*`, `tmp*`.

## The target (research)
1. `RobotApp\docs\research\warmup-recipes-2026.md` (Neon). Read all of it. Sections 2-5, 7 = recipes, guardrails, recovery.
2. Extra rules may be in: `RobotApp\docs\research\desktop-vs-phone-hybrid-2026.md`, `zero-to-breakout-2026.md`,
   `RobotApp\docs\reddit-warmup-research.md`, `RobotApp\docs\plans\stealth-overhaul-master-plan.md`.
3. Owner decisions that change the research on purpose. Mark them `deliberate deviation` (still list them):
   `RobotApp\docs\debate\05-opus-reply.md` §4 + `06-neon-reply.md` (balanced routine: 3-5 / 2-4 min pre-browse,
   3-5 min post-stay); `ClipMaker\docs\decisions.md` (search: warmup, 0-5 views, 4 days, light likes, Instagram);
   `ClipMaker\docs\brief-warmup-modes.md`.

## The code (starting points; verify everything)
- Presets `ClipMaker\presets\warmup\*.json`. Only `baseline_*.json` load (`warmup_db.load_presets`); several are
  byte-identical copies of the research-named files (e.g. `baseline_instagram.json` == `instagram_safe_10day.json`).
- `ClipMaker\warmup_db.py`: `enroll_profile`, `resolve_day_targets` (~1183, has saves <= 35% likes for IG),
  `safety_caps` (~1008), `allowed_targets`, modes, recovery.
- `ClipMaker\tools\phone_warmup.py`: window 00:00-04:45 WIB, sessions per night, `_fit_watch_budget`, light warmup,
  targets / `search_queries` / `niche_keywords` (~1340-1425).
- `ClipMaker\tools\phone_robot.py` (~935 `upload_sandwich`), `ClipMaker\phone_posts.py` (pacing, 0-view rules,
  `instagram_zero_view_breaker`, cadence).
- `RobotApp\robotapp\warmup\{plan,base,instagram,tiktok,youtube,profile_setup}.py`. `plan.py plan_short_watch_s`:
  niche 18-44 s; off-niche quick-skip only 20% chance and max 15% of session, else 14-36 s.
- Posting browse: `RobotApp\robotapp\sitting.py` (~555-830 pre_browse / post_stay), `robotapp\engage.py`
  (`engage_detailed` ~474), each poster's `_back_to_feed` (e.g. `robotapp\post\instagram.py` ~1572 -> Home feed).
- Browser warmup: `ClipMaker\warmup_worker.py`, `warmup_worker_instagram.py`, `warmup_worker_tiktok.py`,
  `scheduler.py`. Brands with `warmup_by_phone` in `ClipMaker\data\phone_robot.json` skip the browser scheduler.
- Personas/queries: `ClipMaker\presets\warmup\personas.json`, `ClipMaker\niche.py`.
- Live data, READ-ONLY (sqlite uri `file:...?mode=ro`): `ClipMaker\data\warmup.db` (warmup_profiles, warmup_days
  target_json/resolved_json, warmup_sessions, baseline_schedules). Lead: every profile was enrolled on or before
  2026-11-18 and still holds the OLD 3-day plan days (IG day 1: 15-20 likes, 15-20 saves, 8-10 follows, 5-7 comments,
  profile setup); preset edits do not reach enrolled days. Last warmup_sessions row: 2026-11-20.
- Robot logs `RobotApp\data\logs\2026-12-*.log` (Dec 5-7: "tiktok warmup: search button not found; skipping search";
  Dec 10 thermal stop; Dec 11 window refusal). Lines with `creatorNN` / `prof-` are fake-test runs; ignore them.

## Dimensions (cover each that applies to your scope; add others you find)
1. Plan length, day phases, first post day, which plan an account really gets (preset vs frozen DB days).
2. Sessions per day, session length, gap (research: 2-3 x 10-15 min, >=3 h apart); time windows (research = New York
   time, robot = WIB; convert).
3. Feed surface (IG Reels/Home/Explore/Following; TikTok FYP; YT long-form vs Shorts, Home vs Search), for warmup AND
   posting browse.
4. Search: count/day, query type (creator name vs phrase), how results open, how many watched, how long. IG keyword
   search is weak (probe note in `warmup_worker_instagram.py`: "IShowSpeed travel" = No results, "IShowSpeed" = 21
   reels). Does the robot ever open a creator profile and watch its videos? Say where the research is SILENT.
5. Niche steering: detection method, full-watch ratio, quick-skip ratio + duration, rewatch, off-niche quota, re-search
   triggers. Research: full watch 60-70% niche (JSON 65-75%), 15-25% rewatch, quick-skip 1.5-4.5 s on 30-40% off-niche;
   IG 70-100% niche watch.
6. Watch durations per video and per day vs preset `watch_time_mins`.
7. Writes: likes, saves (<= 35% likes), follows, comments, shares/copy-link, LIVE watch, per-session/hour ceilings
   (<= 15), delays (15-45 s likes, 30-90 s follows, 60-120 s comments), like only after >= 70-80% watched.
8. Profile setup: fields by day, 14-day freeze, no bio link until day 14, Creator switch, Story, static photo.
9. Gates: Like-Stick, FYP >= 60%, Account Check, YT feed >= 70%, IG Account Status, 24 h view check.
10. YouTube Google ecosystem steps (Search/Maps/Gmail) and channel setup days.
11. Posting: pre-post browse, post-stay, window, weekly cadence, upload method, no delete within 24 h.
12. Recovery/guardrails: 4d vs 14d tiers, Phase 0-2, IP-switch 48 h cooldown, action-block breaker (48 h then 50%
    caps), 3-Reel 0-view breaker, login/CAPTCHA caps.
13. Environment pre-checks (VPN transport, timezone/language, GPS, SIM): only say if a check exists.
14. Browser (Chameleon) warmup vs research and vs phone; which brands use it now.
15. Extra behaviour the code does that the research does not mention.

## Scopes
- **A - Instagram**: dimensions 1-9, 11, 14, 15 for Instagram only (phone warmup, posting browse, browser IG worker,
  IG presets, IG DB rows). Output: `RobotApp\docs\research\gap-map\instagram.md`. Ids `IG-<AREA>-<n>`.
- **B - TikTok**: dimensions 1-9, 11, 13, 14, 15 for TikTok only. Output: `RobotApp\docs\research\gap-map\tiktok.md`.
  Ids `TT-<AREA>-<n>`.
- **C - YouTube + shared**: dimensions 1-11 for YouTube, PLUS all cross-platform items: frozen DB plans for every
  profile (table of each profile: platform, plan_name, enrolled, status, day targets vs current preset), session
  scheduling and windows in `phone_warmup.py`, recovery and guardrails (12), environment checks (13) for IG/YT,
  which brands are phone vs browser warmed, how often warmup really ran in Nov-Dec (DB + logs).
  Output: `RobotApp\docs\research\gap-map\youtube-and-shared.md`. Ids `YT-<AREA>-<n>` and `ALL-<AREA>-<n>`.

## Output format
- Top: 10-15 line summary of the biggest gaps, ranked by risk to account trust / reach.
- One section per dimension: table `| Id | Research says (file:line) | Code does (file:line) | Status | Severity | Notes |`.
  Status: match / partial / missing / contradicts / deliberate deviation / research silent / not verified.
  Severity: high / medium / low.
- Last section: "Open questions for the owner" (policy or taste choices).
- Style: plain simple English (ASD-STE100): short sentences, active voice. Code names, numbers, paths stay exact.

## Final reply
Output path, gap counts by status and severity, top 10 gaps (one line each). Under 40 lines.

# Copy-Pasteable `/goal` Starting Prompt for Next Fresh Session

*(Copy everything inside the fenced block below into a brand-new T3 Code session in `C:\Users\child\PROJECTS\RobotApp` with `/goal` enabled. Zero inherited chat context is needed — every file path, constraint, phase, and verification gate is self-contained.)*

```text
/goal Execute the complete 4-phase Stealth & Platform-Split Overhaul across RobotApp, ClipMaker, and Chameleon in exact dependency order without skipping any phase or verification gate.

## 1. Repos & Required Reading (Read These First, Before Writing Code)
- Primary repo: `C:\Users\child\PROJECTS\RobotApp` (branch `main`, GitHub account `Horali`)
- Linked repos:
  - `C:\Users\child\PROJECTS\ClipMaker`
  - `C:\Users\child\PROJECTS\CustomBrowser\app` (Chameleon)
- Read these files FIRST in exact order:
  1. `HANDOFF.md`
  2. `handoffs/full-stealth-overhaul.md`
  3. `docs/plans/stealth-overhaul-master-plan.md` (your complete 4-phase engineering spec & acceptance gates)
  4. `docs/research/community-intelligence-2026.md`
  5. `docs/research/warmup-recipes-2026.md`
  6. `docs/research/desktop-vs-phone-hybrid-2026.md`
  7. `docs/self-healing.md` (already-landed morning-run fixes — do NOT duplicate or regress them!)

## 2. Hard Safety & Engineering Constraints (NEVER VIOLATE)
- **Address the user as Queen Hora** and write all user-facing messages in **ASD-STE100** style.
- **Phone Safety (Infinix X6815D `192.168.1.52:38763` ONLY):**
  - `SM_S936B` (`192.168.1.17`) is strictly OFF-LIMITS — never contact it!
  - ALL `adb` commands MUST go through a Flash/cheap ADB worker subagent with explicit `-s <infinix_serial>` (never run raw `adb` from the main model).
  - ALWAYS acquire `PhoneLock` before touching the phone and release it in `finally`.
  - NEVER run live phone tests inside `06:00–10:00 WIB` (morning posting window) or `00:00–05:00 WIB` (night warmup window).
  - NEVER press Post / Share / Upload in any test or dry-run!
  - Always leave the phone on `User 0`, `Asia/Jakarta`, `stay_on_while_plugged_in=0`, `PhoneLock` free.
- **Git Discipline:**
  - Verify `gh auth status` is `Horali` before pushing.
  - Small, clean Conventional Commits per logical unit (`feat(...)`, `fix(...)`, `test(...)`, `docs(...)`). **Zero AI attribution** (`Co-Authored-By`, etc.).
  - Never commit `data/`, `.env`, `.venv/`, `node_modules/`, media, or screenshots.
  - Run `git pull --rebase origin main` before pushing; push every completed phase to `origin/main` in each repo you change.
  - Check `git status --short` before every commit so you never stage unrelated edits from another session.
- **Zero-Skip Iteration Rule:**
  - Execute strictly in order: **Phase 1 -> Phase 2 -> Phase 3 -> Phase 4** as specified in `docs/plans/stealth-overhaul-master-plan.md`.
  - If any unit test, live verification gate, or latency/stealth check fails, diagnose and iterate until it passes before advancing to the next phase.
  - Do NOT cut corners, mock away real behavior, or leave TODO stubs for later.

## 3. Summary of the 4 Phases (Full Details in `docs/plans/stealth-overhaul-master-plan.md`)
- **Phase 1 (P0 OS/Network/Radio/TZ/Media Stealth in `RobotApp`):**
  - Upstream `router_ssid` mode in `vpn.py` + hard-guard against `http_proxy` (`Is-Mockip: 1`) & warning for TikTok on `tun0`.
  - `am stop-user -f` on secondary Spaces before every timezone flip (`timezone.py`).
  - Airplane Mode ON + Wi-Fi ON, Location/Wi-Fi/BT scanning OFF, `time_12_24=12` (`spaces.py`), remove `svc power stayon true` (`sitting.py`), wireless-only `adb_enabled=0` check (`doctor.py`).
  - Android 13 `content call --method scan_volume` + `content query` assert + `DCIM/Camera/VID_*.mp4` + FFmpeg bitexact/SEI-strip/fresh-UTC-`creation_time` gate (`media.py`).
  - Gate: New unit tests + full `RobotApp` pytest suite + live non-destructive Infinix check via Flash worker -> commit & push.
- **Phase 2 (Warmup Presets, Tiered `4d/14d` Recovery & Upload Sandwich in `ClipMaker` + `RobotApp`):**
  - Replace dangerous `baseline_instagram_3day.json` (`68–118 writes/hr` Day 1 burst) with `instagram_mvp_6day.json` & `instagram_safe_10day.json` (`0` writes Day 1, 1 profile edit/day, `saves <= floor(likes * 0.35)`, Story Day 4–5, Reel Day 6/10, `3-Reel 0-view` circuit breaker).
  - Upgrade TikTok (`tiktok_lean_5day.json` & `tiktok_safe_7day.json` with 24h `静置` cool-in, 2–3 split sessions, Like-Stick Check, FYP >=60% gate) and YouTube (`youtube_safe_7day.json` + Google ecosystem steps + safe Week 1–4 pace: max `1/day` Weeks 1–3, max `2/day >=8–12h` Week 4+, never `3/day` fresh).
  - Upgrade flat 4-day rest -> Tiered `4d` (soft) / `14d` (hard: 7d silence + 7d clean re-warm) recovery.
  - Upgrade `robotapp/engage.py` with 4-regime bimodal dwell, reverse scroll, hold-to-pause, comment-drawer browse, per-account persona seeds, and Upload Sandwich (`pre_browse` + `post_stay`).
  - Gate: Both `ClipMaker` and `RobotApp` full test suites + `--fake` dry-runs -> commit & push.
- **Phase 3 (Zero-`uiautomator2` `VisionScreen` + Stealth Stock-Keyboard `mtk-tpd` Typing in `RobotApp`):**
  - Implement `VisionScreen(Screen)` (`screencap | gzip -1` -> OpenCV templates + `RapidOCR` + dHash stall/loop breaker + VLM fallback hook) routing all touches through `InputDriver` (`mtk-tpd` `/dev/uinput`) with zero `atx-agent`/`u2.jar` (`9008`/`7912`) running.
  - Implement one-time `RapidOCR` stock-keyboard calibrator + `mtk-tpd` key-by-key typing (`robotapp/keyboard.py`) + safe clipboard pill path for long/emoji captions, plus `clean_automation_traces` to verify/remove `com.github.uiautomator*` & `AdbKeyboard`.
  - Gate: Unit tests + live Infinix Flash-worker verification (zero `9008`/`7912`, `accessibility_enabled=0`, stock-keyboard test query typed via `mtk-tpd`, full `--dry-run` sitting on `vision` backend without pressing Post) -> commit & push.
- **Phase 4 (YouTube Post-20 Graduation & `Chameleon` Hardening in `ClipMaker` + `CustomBrowser`):**
  - Harden `CustomBrowser/app` (`gost-relay.ts` WebRTC/UDP posture, persistent profile launch option for automated Creator Studio runs, evaluate/migrate archived `camoufox-js@0.10.2` -> official `camoufox` pinned to `playwright-core < 1.63` if tests stay green).
  - Build YouTube Shorts Post-20 Graduation Gate + Data API v3 path (`<=1/day`, `private`/`unlisted` -> poll processing + 30–60m wait -> `public`, `thumbnails.set`, 5-post auto-rollback verifier) and enforce TikTok phone-only warmup in `ClipMaker`.
  - Gate: All 3 repos' test suites pass -> clean up `handoffs/full-stealth-overhaul.md` and update `HANDOFF.md` -> commit & push all changed repos to `origin/main` (`Horali`).

## 4. Done Criteria
You are DONE ONLY when ALL 4 phases pass every unit test and live non-destructive Infinix gate, every modified repo is cleanly committed and pushed to `origin/main` (`Horali`), the Infinix phone is left clean (`User 0`, `Asia/Jakarta`, `stay_on=0`, `PhoneLock` free), and you deliver a concise ASD-STE100 final summary with exact verification results and clickable file links.
```

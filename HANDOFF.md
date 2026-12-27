# HANDOFF — RobotApp

RobotApp drives a real Android phone (Infinix X6815D, Android 13) over adb + VisionScreen (or uiautomator2). It
posts clips through the phone's own Instagram / TikTok / YouTube apps (no web APIs) and reads
back post links. ClipMaker owns the schedule and hands RobotApp a JSON "sitting" job.
Repo: github.com/Horali/RobotApp, branch `main`.
## Entry points
- `.\.venv\Scripts\python.exe -m robotapp.cli <cmd>` (add `--fake` to run against the fake phone).
- Sandboxed harness: venv python can hit `0xC0000142`; run base Python 3.12 with `PYTHONPATH` set
  to the repo + `.venv\Lib\site-packages`, and `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
- Read `PLAN.md` first (Progress section = current state), then the task file.

## Hard rules
- vtubers (user 11) is a TEST brand (owner, 2026-12-15): no search, write or session caps on it, account risk accepted. All other brands keep every limit.
- Post only 06:00–10:00 WIB; warm up accounts 24 hours a day while `data/phone_all_day.json` is on (owner, 2026-12-24; set it to false before posting starts), else only 00:00–05:00 WIB (`04:45` launch cutoff, `04:55` hard stop). `WindowGuard(mode="warmup")` blocks all posting. `ROBOTAPP_BUILD_MODE=1` only for build/inspection, never posting. One-day exception: only on the owner's order, via the dated `window_override.json` (see ClipMaker `docs/decisions.md` 2026-12-11).
- Never press Post/Share/Upload twice (journal enforces one claim per upload).
- Never touch User 0, except: the G2G (f3a1aa5a) and Terribly Unprepared (21cc03be) brands, and (2026-12-28, the user said yes) `am kill` of idle owner apps before a session. Never force-stop or clear them. A frozen-app window closes with Wait, not Back (`health.leave_frozen_app`).
  Brand work in Users 10/11/12. Leave phone on User 0, Asia/Jakarta, lock=free.
- No rehearsal (dry run) inside 06:00-10:00: it takes the phone from the live run.
- Never solve CAPTCHAs: pause (NeedsHuman) and let Queen Hora type on the phone.
- GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce`) is off-limits.
- Git: account Horali, Conventional Commits, no AI attribution, never commit data/ .env media .venv.

## Current state (2026-12-11 15:30)
- Live morning runs post from ClipMaker's tick (`tools/phone_robot.py`); rehearsals use
  `tools/robot_rehearsal.py <brand> --requeue` (outside 06:00-10:00 WIB only).
- `2026-12-11` late run (override 11:00-14:00): 6 posts live; fixes after it (NOT yet proven live): lock in `AppData\LocalLow\PhoneLock` (venv python is Low integrity from the Codex sandbox label), `robot_watch` uses `ROBOTAPP_PREP_MODE` not BUILD MODE, adb push time sized to the clip + 2nd MediaStore try (`a26b6cb`), post_stay returns to the feed first (`f218da6`), stuck swipes log hash + caption (`b42bd47`).
- `2026-12-10` transport, VPN, budget, and morning-run fixes (all landed + proven live on Infinix Android 13):
  - Multi-transport ADB auto-switch (<10 s USB <-> Wi-Fi <-> mDNS/`:5555`), persistent `data/transports.json` + identity-verified LAN `:5555` fallback, passwordless Android Settings Wi-Fi sync (`wifi_sync.py`, proven live `Kos gk atas -> Pribadi` with `0.6 s` link switch), and 2-min link-loss clean stop without force-stopping uploads (`b91ad98`, `b5819ce`).
  - VPN speed/leak lockscreen unlock, unreadable-probe retry before `pm clear`, fail-closed lockdown in `setup_vpn()`, `/proc/net/dev` TUN fallback (`9a8546f`). Space 12 VPN rebuilt & verified live (`up=true`, `lockdown=true`, US `65.195.107.138`, `93.1 KB/s`).
  - Per-sitting time budgets & due-first brand ordering (ClipMaker `942fddc`, RobotApp `34facfc`); Remotion 2x auto-retry & ANSI-stripped error logs (ClipMaker `290e936`); all 7 morning-run fixes live-verified (`5763fea`, `ee0ef2d`).
- `2026-12-05` morning baseline: 7/8 posted (Speed 3/3, G2G 2/2, Timmy YT/TT posted + IG `@timmyclips92` relogged).
- Mathematical humanizer (`robotapp/human.py`) now drives `ui.py`, `engage.py`, and `adb.py`:
  - Cubic Bezier + sigmoid easing (`swipePoints`), Fitts's Law tap timing + Gaussian scatter + hold,
    log-normal watch dwell, and Gaussian per-char typing (`digraph speedup`, safe prose typos).
  - Verified with `152` passing tests across `14` files, live Space `12` `--dry-run`, and live Shorts swipe check.
- Native phone warmup (`robot warmup`, `robotapp/warmup/{plan,base,profile_setup,tiktok,instagram,youtube}.py`, `90` targeted tests passing):
  - Supports per-field `profile_setup` (cooldown tracking, PFP/banner/name/bio + `dry_run`), niche search (`SystemUI` nav guard, YT card filters, IG search), verified comment likes/posts, Guard 0 `ChallengeActivity` stop, `stop_file` soft-stop, and structured `reason_code` / `battery_temp_c`.
  - Review fixes landed (`6375f91` + ClipMaker `5df618b`); `vtubers` User 11 YT/TT reset to Day 1 for `2026-12-07 00:00 WIB` (`TT missing=['avatar']`, `--fake` Day 1 smoke passed); `@vtubersclips90` IG `warming` paused on `checkpoint` flag #11 for Queen Hora.
- Auto 24 h views (2026-12-06, RobotApp `a7aa942`, ClipMaker `2ed923a`): ClipMaker's tick runs `robot views`
  before `pp.due` for robot brands' TT/IG posts due a reading, saves it, and sends it to Telegram. Two misses = one
  Telegram ask. YouTube is still manual. NOT proven on the phone yet: check the IG Reels tab read and pinned tiles.
- 24 h views rule (user, 2026-12-06, ClipMaker `28d4258`): 0-5 views rests the account 4 days, any other number
  lets posting go on; no 1,000/200 bar, no "new account". The robot reads each account's latest TT/IG post.
- Phone account tools (`robot account login|signup|logout|switch|google-add`, `10:00-23:30 WIB`): Chameleon
  `--email`/`--profile-id` auto-lookup, `--ensure-gmail` + Gmail UI OTP reader, `--use-fallback-phone` (`.env`), `--dry-run`.
  Space 11 live + `--dry-run` verification complete (`54` offline tests pass; IG `@horalixscripts8`, YT `h8`/`h7` switch, TT `@vtubersclips70`, `h9` signup `--dry-run`, `h7`/`h8` login `--dry-run`; live IG `@vtubersclips90` skipped during appeal #11; `tt login h8` awaits laptop signup).
- Phone: Wi-Fi `ANSAFA` since 2026-12-24 (`192.168.110.162`, TLS port changes; `../AutoWirelessADB` reconnects it), before that `Pribadi` (`192.168.1.52:5555`); addresses auto-cached in `data/transports.json`, USB `0953925324001286`, User 0 (`stay_on=0`), `Asia/Jakarta`, `lock=free`.
- Stealth & Platform-Split Overhaul (2026-12-07, pushed on `main` across 3 repos; spec in `docs/plans/stealth-overhaul-master-plan.md`, corpus in `docs/research/*-2026.md`):
  - Input & P0/Warmup: Infinix `mtk-tpd` 240 Hz `/dev/uinput` clone (`raw_kernel <= 0.498`); Phase 1 `RobotApp` `8efc0de` (`router_ssid` mode, anti-`http_proxy`, `stop-user` before TZ, `stay_on=0`, Android 13 `scan_volume` + FFmpeg SEI strip); Phase 2 `ClipMaker` `d7525f2` + `RobotApp` `2d735f6` (safe 5d/6d/7d/10d warmup presets, Tiered `4d/14d` recovery, `AccountPersona`, 4-regime dwell, Upload Sandwich, Like-Stick/FYP `>=60%`).
  - Phase 3 (`RobotApp` `b24fcf6` + follow-ups): zero-`u2` `VisionScreen` (`ROBOTAPP_SCREEN_BACKEND=vision`; `u2` stays default until T4), calibrated `SimejiIME` `mtk-tpd` typer with `40-75 ms` bounded key-tap hold (stops `u->7`/`t->5` digit popups), `clean-traces`, neutral D1/T1 VPN notes (`vpn.py`/`doctor.py`); live Space 12 TT/IG/YT `--dry-run` passed.
  - Phase 4 (`CustomBrowser` `f06ad34`, `ClipMaker` `d46c35f`/`9ad2529`/`0f67629`): Chameleon WebRTC guard + SOCKS5 UDP + `pw_persistent` (`camoufox@0.5.9` deferred); YT Post-20 Data API v3 graduation strictly opt-in (`youtube_api_post_20: true` + `state='graduated'`, held for T5); warmup presets aligned with balanced routine (`3-5m`/`2-4m`/`3-5m`) + YT Month 1 (`1/day`) + T1 VPN non-blocking.
  - Test T2 (`docs/debate/08-test-T2.md`, 2026-12-07): Widevine L1 `deviceUniqueId` on Infinix X6815D is identical across User 0 & User 10 for the same APK (backs `2-3` TT brands/phone cap) and distinct across different APKs (`trill` vs `musically`). Optional OpenWrt router awaits Test T1.
## Linked projects
- ClipMaker (`../ClipMaker`, API http://localhost:8765) runs RobotApp as a subprocess and owns the
  schedule. It has a `--fake` mode for tests. It reads RobotApp `data/status.json` — keep that contract.
- Chameleon (`C:\Users\child\PROJECTS\CustomBrowser\app`, API http://127.0.0.1:38100) stores proxies
  and credentials. Unset `ELECTRON_RUN_AS_NODE` before launching Electron.

## Active tasks
- New brand wave: `../ClipMaker/handoffs/new-brand-wave.md` (sign-up slot jobs, space proxy check).
- Custom Colab GPU -> CPU ONNX ML Specialists (`M1` `ml/niche-specialist`, `M2` `ml/screen-guard`; task in ClipMaker): `../ClipMaker/handoffs/ml-colab-specialists.md`, spec `../ClipMaker/docs/ml-specialist-master-plan.md`.
- 2026-12-17 06:40: NSF2 landed on main (`7dc8a36`, from `explore/nsf2-integration` `c7929af`; 29/29 Tier A closed, 2312/2312 green, Tier A sweep green after merge). Rollback: `git revert -m 1 7dc8a36`. Still to land: `explore/night-dryrun` fixes after 09:00 WIB; Tier B on `fix/nsf2-tier-b`.
- Watch variety (task in ClipMaker): `../ClipMaker/handoffs/watch-variety.md`, branch `feat/watch-variety`.
- Brand files, no code edit per brand (Status: `waiting` on PM merge, ULTRA 2 Neon, worktree `RobotApp-brandfiles`, branch `feat/brand-files` pushed in 3 repos; touches ClipMaker, CustomBrowser): `handoffs/brand-files.md`.
- Devloop `@devloop.store` email codes & alias integration (branch `feat/devloop-email-codes`, Status: `waiting` on `wrangler login` deploy; touches Devloop, ClipMaker, CustomBrowser): `handoffs/devloop-email-codes.md`.
- TikTok Continue with Google (Status: `active`, ULTRA 2 Neon, worktree `RobotApp-ttgoogle`): `handoffs/tiktok-google-signin.md`.
- Phone health guard, low RAM and system ANR (Status: `active`, ULTRA 2 Neon, worktree `RobotApp-phonehealth`): `handoffs/phone-health-guard.md`.
- Proxy research for 6 new brands (Status: `active`, ULTRA 2 Neon, docs only): `handoffs/proxy-research.md`.
- Niche seed feed round 2 ([NSF2], branch `explore/niche-seed-feed-2`, worktree `RobotApp-nsf2`, Status: `active`; Astra orchestrator + Gemini workers, replaces the agent setup pilot): `docs/niche-seed-feed-2-goal-prompt.md`, task file `handoffs/niche-seed-feed-2.md` on the branch.
- Niche detection (Status: `active`, Neon thread mcp:4b7d4ef3, code on the NSF2 branch): `handoffs/niche-text-match.md`.
- NSF2 fixes (Status: `active`, ULTRA Neon, worktree `RobotApp-nsf2-fix`): `handoffs/nsf2-fixes.md`.
- NSF2 YouTube (Status: `waiting` on PM merge, 3/3 live streak done on `404ee84`, ULTRA 2 Neon, worktree `RobotApp-nsf2-yt`): `handoffs/nsf2-youtube.md`.
- Niche image check, Option 2 (Status: `active`, ULTRA Neon, worktree `RobotApp-imgcheck`): `handoffs/niche-image-check.md`.
- NSF2 integration and review (Status: `active`, ULTRA Neon, worktree `RobotApp-integ`): `handoffs/nsf2-integration.md`.
- NSF2 robustness (Status: `active`, ULTRA Neon, worktree `RobotApp-robust`): `handoffs/nsf2-robustness.md`.
- Shared niche module for phone and laptop (Status: `active`, worktree `RobotApp-shared`; task file in ClipMaker): `../ClipMaker/handoffs/laptop-warmup-parity.md`.
- S11 warmup search and gate repairs (Status: `active`; vtubers only): `handoffs/warmup-s11.md`.
- Warmup fix S7 final proof (Status: `waiting`; daytime 2026-12-14 sessions done, seed search and gate strictness open; touches ClipMaker): `handoffs/warmup-fix-s7-proof.md`.
- Warmup seed-and-steer exploration, branch `explore/warmup-seed-steer` ([SST], Status: `active`; touches ClipMaker read-only so far): `handoffs/warmup-seed-steer.md`.
- Never-fail posting exploration, branch `explore/never-fail-posting` ([NFP], Status: `active`; touches ClipMaker read-only): `handoffs/never-fail-posting.md`.
- Warmup vs Neon research gap map (Status: `active`, Wave 1 S1+S2 running; touches ClipMaker): `handoffs/warmup-research-gaps.md`.
- 2026-12-11 late-run fixes (Status: `waiting` on the 2026-12-12 live check): `handoffs/run-fixes-2026-12-11.md` (touches ClipMaker).
- 2026-12-10 morning-run fixes (Status: `waiting` on Queen Hora's decision on Private G2G YouTube Short `a8778a67b7194e45aa821801f5c3a587`): `handoffs/morning-run-2026-12-10.md` (touches ClipMaker).
- Phone uploader reliability and the morning posts: `handoffs/phone-robot-posting.md` (touches ClipMaker).
- Phone warmup review fixes (Status: `waiting` on Queen Hora; Step 8 live phone search optional): `../ClipMaker/handoffs/phone-warmup-fixes.md`.
- Android account login, signup, and logout (`robot account`): `handoffs/android-account-login.md`.
- Batch readiness: posting self-healing, warmup and detection fixes from the 2026-12-07 findings (Status: `waiting`): `handoffs/morning-run-fixes.md` (touches ClipMaker).
- Research debate: Rounds 1-3 (`04`-`07`) and Test T2 (`08-test-T2.md`) done; waiting on Queen Hora's decisions + Tests T1/T3/T4/T5: `docs/debate/README.md`.
- Zero-to-breakout research (2026-12-08, Status: `waiting` on Queen Hora's review + Tests Y1/Y2/Y3/T0/I1): `docs/research/zero-to-breakout-2026.md`.

## Where to look
- `../ClipMaker/docs/account-trust-lessons.md` — why accounts got 0 views; MUST rules for the next serious batch (read before new brands).
- `PLAN.md` — source of truth (Progress section first).
- `README.md` — commands, layout, tests.
- Old handoffs (kept for history, read newest first):
  - `docs/handoff-2026-11-24.md`, `docs/handoff-2026-11-23.md`, `docs/handoff-2026-11-21.md`
  - `docs/handoff-prompt.md`, `docs/proxy-udp-handoff-prompt.md`

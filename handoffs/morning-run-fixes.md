Status: waiting
Needs user: Confirm stale RobotApp/.env PHONE_SERIAL update (192.168.1.8:5555 -> current IP) and one final clean Space 12 dry sitting once phone cools under 38 C (with 20 min timeout).
Updated: 2026-12-07 12:58
Agent: T3 Code, gemini-4-neon, 5434f4f8-8fd7-47f7-919b-85c26e0a2022
Touches: ClipMaker (../ClipMaker), CustomBrowser (../CustomBrowser)

## Goal and why
Fix ALL items A-E in ONE session so the 4-brand phone posting pipeline runs alone every morning without 0-5 view limits.
Done = code + test per item, both suites pass, dry sitting run + fixes verified, `docs/self-healing.md` updated.

## Current state
- **ALL items A1-A6, B7, C8-C13, D14-D15 implemented, tested, committed & pushed to `Horali/*` `main`:**
  - `RobotApp`: `fb897a7` (A1 upload wait/hold), `d814b21` (A2 flush-space, A3 VPN upload floor), `07882b3` (A4 stale URL/phone IG views), `276f665` (A6 heat cool-down, `leave_space` finally, `fore_app` fallback, `screen --no-lock`, TikTok overlay popup), `eaf519c` (C9 W2 TikTok caps), `a6ec8d9` (D14 login policy: 1/account, 2/day, CAPTCHA stop, device lock), `e3295bf` (D15 TikTok pre-launch `InputDriver` start, `tap_xy`, reattach reuse), `fdfed00` (`docs/self-healing.md` §8), `f1908ff` (TikTok `EDITOR` rejects Camera/Gallery + retap gallery tile + 2 XML fixtures), plus YouTube `_next_to_details` gallery re-pick when `Next` is `enabled=false` (+ XML fixture).
  - `ClipMaker`: `14d92ef` (A2/A3), `789751f` (A4 laptop yt-dlp links/views + IG Chameleon fallback), `f780367` (A5 per-account UNSURE + 3h search), `7f82c0b` (A6 24/7 Chameleon watch + `ui.py` `scan_why`), `61f71ba` (B7 latest 2 posts verdict + unknown=ask), `21ba831` (C8 W1 hybrid phone start login/last day/light days 4-7), `6b229c1` (C9 W2), `42ffcfd` (C10 W3 real actions per day), `da0d735` (C11 W4 `profile_setup` retry/gate), `71f72dc` (C12 W5 proxy lock; Speed set to New York in `warmup.db` + `phone_robot.json`), `c6b01f4` (C13 doctor reason in `scheduler_runs.detail` + light warmup anchor/gap/hybrid fix), `cce3eda` (stub-conn/W2 test alignment).
  - `CustomBrowser`: `63e2159` (A6 daemon/bridge exit logging + tray restart; `npm run build` + `2/2` tests pass).
  - Windows Task `\ClipMaker robot watch` updated to 24/7 (`PT5M`, `PT23H55M`).
- **Tests:** `RobotApp` full suite `551/551` passed (+ `31/31` TikTok after `f1908ff` + `28/28` YouTube after disabled-`Next` fix -> `554` passing); `ClipMaker` `435/436` pytest tests passed (`+ 4/4 test_bridge_clipping.py`; only failure is pre-existing hardcoded-date `test_telegram_sends_once_and_replies_mark_the_post_and_its_views`; pre-existing `test_bridge.py` SSE test hangs & `test_upload.py` is standalone).
- **Dry sittings (Space 12 Timmy, `dry_run=True`, no Post press, clean return to User 0 + `Asia/Jakarta` + free lock):**
  - Run 1 (`12:04-12:11 WIB`): YT + IG reached Post (`2/3`), VPN `102.4 KB/s`, `PONG mtk-tpd`; caught TikTok `EDITOR`/Gallery bug -> fixed (`f1908ff`).
  - Run 2 (`12:31-12:46 WIB`): VPN rebuild -> `105.1 KB/s`; TikTok fix proved live (`open -> pick -> editor -> caption -> settings`, hit 15-min worker cap before finish); caught YT disabled-`Next` gallery stall -> fixed + XML fixture added. Phone cooled from `41.0 C`.

## Next steps
1. After the phone cools under `38 C` (and `RobotApp/.env` `PHONE_SERIAL` is refreshed), run one final Timmy Space 12 dry sitting (`tools/robot_rehearsal.py 42637bcb169a49798e1507ef3815d5be --requeue`) with a 20-min timeout outside `06:00-10:00 WIB` to log a single `3/3 CLEAN` pass.
2. Record the Batch TikTok test results below (Brand 1 first 3 posts 24 h views: all > 5 => spaces work; all 0-5 => move brand 2 TT to old phone owner user; YT/IG stay in spaces).

## Open problems
- `RobotApp/.env` pins stale `PHONE_SERIAL=192.168.1.8:5555` (phone `0953925324001286` was at `192.168.1.52:38763`).
- Timmy TT, Speed TT/IG limited (notes only). vtubers paused to `2026-12-14 05:00` (`robot_pause.json`).
- C13 light warmup root causes found & fixed: missing `views_24h` (never hit `paused`), `days_4_7` anchored on `activated_at` instead of `graduated_at`, hybrid robot brands excluded, and 4 `doctor --warmup` 120s timeouts discarded detail.

## Needs from Input Neon
- Log a warning in `U2Screen.tap_xy`/`swipe_curve` (`robotapp/ui.py`) whenever `InputDriver` fails and falls back to `u2`, so silent fallback cannot hide on TikTok posts. (Stock keyboard typing P0-3 and zero-`u2` foreground reads P0-2 remain on Input Neon / stealth-overhaul roadmap.)

## Decisions and lessons (keep)
- Never re-post a clip after an unsure post; bring its space forward first so a paused Android upload can finish.
- TikTok `EDITOR` signature must reject Camera (`Flip`/`CAMERA`) and Gallery (`Videos`+`Photos`/`Select multiple`) elements.
- Never press Post outside `06:00-10:00 WIB`. Keep skip switches (`skip_24h_check_until`) for test brands only.

## Where to look
- `docs/self-healing.md` (§8), `robotapp/{upload_watch,vpn,views,login_policy}.py`, `robotapp/post/tiktok.py`
- `../ClipMaker/{phone_posts,campaign_posts,warmup_db,profile_engine,scheduler}.py`, `../ClipMaker/tools/{phone_robot,phone_warmup,robot_watch,ui}.py`
- `../CustomBrowser/app/src/main/{lifecycle-log,bridge-supervisor,daemon-client,index}.ts`

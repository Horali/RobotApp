Status: waiting
Needs user: List of follow-up fixes Queen Hora wants from the 4-phase Stealth & Platform-Split Overhaul
Updated: 2026-12-07 17:58
Agent: T3 Code, gemini-4-neon, bd72cc69-d304-4f2d-b446-54718564a3fa
Touches: ClipMaker (../ClipMaker), CustomBrowser (../CustomBrowser/app)

## Goal and why
Apply Queen Hora's follow-up fixes and polish to the 4-phase Stealth & Platform-Split Overhaul shipped across `RobotApp`, `ClipMaker`, and `CustomBrowser`, starting cleanly in a fresh session without losing context or breaking concurrent work (`eb6764d`, `82aeb35`, `docs/debate/*`).

## Current state
- **Phase 1 (`RobotApp` `8efc0de`):** `router_ssid` proxy mode + anti-`http_proxy` guard (`vpn.py`), `am stop-user -f` before TZ switch (`timezone.py`), Airplane+Wi-Fi & `time_12_24=12` (`spaces.py`), `stay_on=0` (`sitting.py`), `adb_enabled=0` check (`doctor.py`), Android 13 `scan_volume` + `content query` + FFmpeg bitexact/SEI strip (`media.py`). Passed 566 pytest + live Infinix gate.
- **Phase 2 (`ClipMaker` `d7525f2`, `RobotApp` `2d735f6`):** 5d/6d/7d/10d warmup presets (`presets/warmup/*.json`), Tiered `4d/14d` recovery + IG 3-Reel breaker + YT W1–W4 pace caps (`phone_posts.py`), `AccountPersona` + 4-regime `bimodal_dwell` (`human.py`), `engage_detailed()` (`engage.py`), Upload Sandwich (`sitting.py`), Like-Stick & FYP `>=60%` (`warmup/{plan,base,tiktok}.py`).
- **Phase 3 (`RobotApp` `b24fcf6`):** zero-`u2` `VisionScreen` (`vision_screen.py`, opt-in via `ROBOTAPP_SCREEN_BACKEND=vision`; default stays `u2` in `config.py`), calibrated `SimejiIME` `mtk-tpd` typer (`keyboard.py`, live layout in gitignored `data/keyboard_layout_infinix_x6815d.json`), `keyboard-calibrate` & `clean-traces` CLIs (`cli.py`, `doctor.py`), IG/YT/SFA fixes (`post/{instagram,youtube}.py`, `spaces.py`). Passed live Space 12 TT/IG/YT `--dry-run` (`EXIT_CODE=0`, zero Post presses) + 594/594 pytest coverage.
- **Phase 4.1 (`CustomBrowser` `f06ad34`):** `gost-relay.ts` SOCKS5 UDP (`metadata: { udp: true }`), `proxy-check.ts` HTTP+SOCKS5 checks, `launch_manager.ts` WebRTC guard + `pw_persistent` (`firefox.launchServer`), `"playwright-core": "1.62.1"` pin. Passed `typecheck`, `build`, 75/75 tests (`tests/stealth-hardening.test.cjs` 12/12).
- **Phase 4.2 (`ClipMaker` `d46c35f`):** `youtube_graduation.py` (4-gate Post-20 Data API v3 graduation, `<=1/day`, `>=20h`, `private->30-60m->public`, 5-post auto-rollback), `campaign_posts.py` IG phone-primary (`instagram_desktop_post_21` opt-in), `bridge/uploads.py`, `scheduler.py`, `tools/phone_warmup.py`. Passed 301/301 tests.
- **Concurrent commits already on `main`:** `ClipMaker` `82aeb35` set `tiktok_phone_only` default back to `False` (W1 middle path) and `eb6764d` added balanced morning planner (`12-20m` brand gap); `RobotApp` `docs/debate/07-opus-closing.md` holds pending D1–D8 / T1–T5 owner choices.
- **Phone:** Infinix X6815D (`192.168.1.52:38763`) clean on `User 0`, `Asia/Jakarta`, `stay_on=0`, `ports=[]`, `accessibility=0`, `PhoneLock=free`. Never touch `SM_S936B` (`192.168.1.17`).

## Next steps
1. Ask Queen Hora for her exact list of follow-up fixes before editing any code.
2. Inspect the relevant Phase 1–4 files via `git show` or file reads; preserve concurrent `82aeb35` / `eb6764d` / `docs/debate/*` changes unless she explicitly asks to change them.
3. Implement each fix and run targeted tests:
   - `RobotApp`: base Python 3.12 (`C:\Users\child\AppData\Local\Programs\Python\Python312\python.exe`), `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `PYTHONPATH=C:\Users\child\PROJECTS\RobotApp;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`, and temp `ROBOTAPP_DATA` / `LOCALAPPDATA`.
   - `ClipMaker`: `pytest` on touched suites; never stage pre-existing dirty files (`plans/`, `renderer/edits/`, `.claude/launch.json`, `docs/change-log.md`).
   - `CustomBrowser/app`: `npm run typecheck`, `npm run build`, `node --test tests/stealth-hardening.test.cjs` (leave `chameleon-start.log` alone).
4. If live phone verification is needed, run outside `06:00–10:00` and `00:00–05:00` WIB with `PhoneLock`, `-s 192.168.1.52:38763`, `--dry-run`, and restore `User 0` / `Asia/Jakarta` / `stay_on=0` / lock free.
5. Commit on `Horali` (`main`, Conventional Commits, zero AI attribution), push, move lasting notes to `HANDOFF.md`, and retire this task file when done.

## Open problems
- **Stock keyboard long-press digits:** Live `SimejiIME` typing occasionally emitted top-row digits (`u->7`, `t->5`) from long `InputDriver.tap` hold times; cap tap press duration for keyboard keys in `robotapp/keyboard.py` / `input_driver.py`.
- **`VisionScreen` scope:** Default backend in `config.py` is still `u2` (awaiting T4); `VisionScreen` live-tested on TT/IG/YT posting `--dry-run`, while `robot warmup` and `robot views` under `vision` only have offline unit tests so far.
- **`camoufox@0.5.9` deferred:** Retained `camoufox-js@0.10.2` + `playwright-core@1.62.1` due to 4 verified blockers documented in `CustomBrowser/app/src/daemon/launch_manager.ts`.
- **OpenWrt router optional:** `router_ssid` mode is unit-tested; 24/7 zero-`VpnService` TikTok routing awaits T1 / optional `>=256MB RAM` OpenWrt router (`Cudy WR3000 v2.0` or `GL-MT3000 Beryl AX`).

## Decisions and lessons (keep)
- Keep `allow_typos=False` in `VisionScreen.set_text()` because predictive IME corrupts backspace corrections.
- In `instagram.py`, check `text` and `desc` separately (`Next →` concatenated >12 chars) and verify caption focus with `mInputShown` + OCR `focused_text()`.
- In `youtube.py`, run 2-pass `hide_keyboard()` and verify gallery markers before+after `Next` so promo dismissal never taps `Save draft`.
- Always check `git status` before staging; other sessions edit `RobotApp` and `ClipMaker` concurrently.

## Where to look
- `docs/plans/stealth-overhaul-master-plan.md` — full 4-phase engineering spec and acceptance gates
- `docs/debate/07-opus-closing.md` — interaction with balanced-routine and D1–D8 / T1–T5 test plan
- Commits: RobotApp `8efc0de`, `2d735f6`, `b24fcf6`; ClipMaker `d7525f2`, `d46c35f`, `82aeb35`; CustomBrowser `f06ad34`

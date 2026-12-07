Status: waiting
Needs user: Start a brand-new fresh session with the `/goal` prompt in `docs/plans/next-session-goal-prompt.md` (and optionally order an OpenWrt router such as `Cudy WR3000 v2.0` or `GL-MT3000 Beryl AX` to eliminate Android `VpnService` `Use-Vpn: 1` for TikTok).
Updated: 2026-12-07 12:15
Agent: T3 Code, gemini-4-neon, 2ec18bd0-e6c0-4717-a79d-5e962524ba6e
Touches: ClipMaker (../ClipMaker), CustomBrowser (../CustomBrowser/app)

## Goal and why
Execute the full 4-phase Stealth & Platform-Split Overhaul backed by our 20-agent multilingual research corpus (`docs/research/{community-intelligence-2026,warmup-recipes-2026,desktop-vs-phone-hybrid-2026}.md`) so RobotApp, ClipMaker, and Chameleon stop triggering TikTok `Use-Vpn` / Android 13 / Day-1 warmup shadowbans and safely offload mature YouTube Shorts channels off the single Infinix X6815D phone.

## Current state
- **Completed & pushed on `origin/main`:**
  - Live hardware-calibrated Infinix `mtk-tpd` 240 Hz `/dev/uinput` clone (`5fa43e4`, `4ef94d5`: `raw_kernel <= 0.498`, `expand_all <= 0.510`, bit-exact `InputDevice`, `MotionProbe.apk` uninstalled).
  - Morning-run self-healing A1–D15 (`276f665`..`fdfed00`: 1 login/account, 2/day cap, CAPTCHA halt, TikTok `InputDriver` wiring, TikTok W2 caps, heat cool-down).
  - All 20 multilingual research tracks synthesized into 3 master playbooks (`docs/research/`) + complete 4-phase engineering plan (`docs/plans/stealth-overhaul-master-plan.md`) + ready-to-paste fresh `/goal` prompt (`docs/plans/next-session-goal-prompt.md`).
- **Ready for fresh-session execution:** Zero code written yet for Phases 1–4.

## Next steps
1. **Phase 1 (`RobotApp` P0 Stealth):** `router_ssid` proxy mode + anti-`http_proxy` guard (`vpn.py`), `am stop-user -f` before TZ switches (`timezone.py`), Airplane+Wi-Fi + `time_12_24=12` (`spaces.py`), remove `svc power stayon true` (`sitting.py`), `adb_enabled=0` check (`doctor.py`), Android 13 `scan_volume` + `content query` + FFmpeg bitexact/SEI-strip (`media.py`). Test + live Infinix check.
2. **Phase 2 (`ClipMaker` + `RobotApp` Warmup & Behavior):** Replace harmful `baseline_instagram_3day.json` (`68–118 writes/hr` Day 1 burst) with 6-Day MVP / 10-Day Gold; upgrade TikTok (5d/7d + Like-Stick + FYP 60% gate) & YouTube (7d Google ecosystem + safe Week 1–4 pace); tiered `4d/14d` recovery; 4-regime dwell + Upload Sandwich in `engage.py`.
3. **Phase 3 (`RobotApp` Zero-`u2` Vision & Typing):** Build `VisionScreen(Screen)` (`screencap | gzip -1` + OpenCV + `RapidOCR` + dHash loop breaker) + stock-keyboard `mtk-tpd` typer (`keyboard.py`); kill `atx-agent`/`u2.jar` (`9008`/`7912`) & uninstall `AdbKeyboard`/`com.github.uiautomator*`. Live `--dry-run` gate (no Post press).
4. **Phase 4 (`ClipMaker` + `CustomBrowser` Platform Split):** Harden Chameleon (`gost-relay` UDP/WebRTC, persistent profile automation, `camoufox` package migration); add YT Post-20 Data API v3 graduation (`<=1/day`, `private -> 30–60m -> public`, 5-post auto-rollback); enforce TikTok phone-only warmup.

## Open problems
- Unrooted OS invariants remain (global TEE Widevine `MediaDrm` shared across Spaces `0/10/11/12` -> hard cap `2–3` TikTok accounts/phone; `development_settings_enabled=1` while ADB is on; zero MEMS IMU tap recoil).
- Hardware purchase needed for 24/7 zero-`VpnService` TikTok routing: 1 OpenWrt router (`>=256MB RAM / 128MB NAND`, e.g., `Cudy WR3000 v2.0` ~$45–$60 or `GL-MT3000 Beryl AX` ~$70–$90 — never 16MB Opal/Mango!).

## Decisions and lessons (keep)
- TikTok `VPNInterceptor.java` flags on-device `VpnService` (`Use-Vpn: 1`) AND Wi-Fi manual HTTP proxy (`Is-Mockip: 1`); only upstream router/hotspot transparent routing keeps Android on plain `TRANSPORT_WIFI`.
- YouTube Shorts (Post 21+, Advanced Features enabled) is the #1 platform to graduate off the phone to Desktop/Data API v3 (`<=1/day`, `private -> wait -> public`); TikTok must stay native physical Android; IG Reels stays phone primary (desktop loses Trial Reels & Trending Audio).
- Chameleon runs `camoufox-js` (C++-patched Firefox), already persists fingerprint seeds (`launch_manager.ts`), but `pw` mode uses ephemeral profiles and `gost-relay` is HTTP CONNECT TCP-only.

## Where to look
- `docs/plans/stealth-overhaul-master-plan.md` — full 4-phase engineering spec & gates
- `docs/plans/next-session-goal-prompt.md` — zero-context `/goal` prompt for the next session
- `docs/research/{community-intelligence-2026,warmup-recipes-2026,desktop-vs-phone-hybrid-2026}.md`
- `data/research_notes/01..20_*.md` (all 20 raw dossiers, gitignored)

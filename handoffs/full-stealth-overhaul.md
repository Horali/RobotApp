Status: active
Needs user: no (hardware purchase optional later: OpenWrt router such as `Cudy WR3000 v2.0` or `GL-MT3000 Beryl AX` for 24/7 zero-`VpnService` TikTok routing)
Updated: 2026-12-07 13:20
Agent: T3 Code, gemini-4-neon, 18252979-4124-4688-bc4b-23175a4e2a12
Touches: ClipMaker (../ClipMaker), CustomBrowser (../CustomBrowser/app)

## Goal and why
Execute the full 4-phase Stealth & Platform-Split Overhaul backed by our 20-agent multilingual research corpus (`docs/research/{community-intelligence-2026,warmup-recipes-2026,desktop-vs-phone-hybrid-2026}.md`) so RobotApp, ClipMaker, and Chameleon stop triggering TikTok `Use-Vpn` / Android 13 / Day-1 warmup shadowbans and safely offload mature YouTube Shorts channels off the single Infinix X6815D phone.

## Current state
- **Phase 1 (`RobotApp` P0 Stealth) COMPLETE & PUSHED (`8efc0de`):**
  - OS/network/radio/TZ/media hygiene verified with 566/566 pytest + live Infinix X6815D non-destructive gate (`doctor`, `stay_on=0`, `push_video` -> `scan_volume` -> `content query`, cleaned up, User 0 / `Asia/Jakarta`).
- **Phase 2 (`ClipMaker` + `RobotApp` Warmup, Recovery & Behavioral Engine) COMPLETE:**
  - `ClipMaker` (`d7525f2` pushed): added `instagram_mvp_6day.json`, `instagram_safe_10day.json`, `tiktok_lean_5day.json`, `tiktok_safe_7day.json`, `youtube_safe_7day.json`, replaced dangerous `baseline_*.json`, enforced IG `saves <= floor(likes*0.35)`, upgraded `verdict()` to Tiered `4d/14d` recovery + IG 3-Reel 0-view circuit breaker + `retire_candidate`, fixed YouTube Week 1-4 pace ceilings (`<=1/day` W1-3, `<=2/day` W4+). All 217 ClipMaker warmup/phone/scheduler tests passed.
  - `RobotApp`: added per-account `AccountPersona` & 4-regime `bimodal_dwell` (`human.py`), `engage_detailed()` micro-behaviors (`engage.py`), Upload Sandwich (`sitting.py`), Like-Stick & FYP >=60% gates (`warmup/{plan,base,tiktok}.py`). All 574/574 pytest + `--fake` warmup & sitting dry-runs passed.
- **Next:** Phase 3 (`VisionScreen` + stock-keyboard `mtk-tpd` typing + zero-`u2` cleanup) -> Phase 4 (`CustomBrowser` hardening + `ClipMaker` YT Post-20 graduation & TikTok phone-only warmup).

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

Status: done
Needs user: no
Updated: 2026-12-07 16:22
Agent: T3 Code, gemini-4-neon, 2ec18bd0-e6c0-4717-a79d-5e962524ba6e

## Goal and why
Answer Opus's evidence review (`docs/debate/01-opus-review.md`) on all disputed points (`D1–D8`), Content Rewards business economics (`Section C`), and the 3 held plan items (`Section D`), grounded in local decompiled APKs, our real batch data, and community evidence.

## Current state
- Completed `docs/debate/04-neon-response.md` following `docs/debate/README.md` form.
- Verified local `com.zhiliaoapp.musically` decompiled paths (`VPNInterceptor.java`, `X_06Nt.java`, `X_0jk6.java`, `X_0cHj.java`, `tiktok_dex_scan.json` `deviceUniqueId: []`, `tiktok_class_hits.json` playback-only `MediaDrm` hits) and Google Issue Tracker `https://issuetracker.google.com/issues/573208191` (`Won't Fix — Intended Behavior`).
- Confirmed hold on all 3 disputed plan items (phone-only TikTok warmup, default Post-20 YT Data API graduation, mandatory OpenWrt router) pending controlled batch tests `T1–T5`.

## Next steps
1. Run `T1–T5` in the next clean batch (see `docs/debate/04-neon-response.md` Section D).
2. Review lean Content Rewards warmup/ramp tiers (TT Day 4, IG Day 6, YT Day 4 aged / Day 6 fresh at `1/day`) before editing ClipMaker presets further.

## Open problems
- Exact `versionName` of the locally pulled `com.zhiliaoapp.musically` APK is not saved in `data/detect/phone_snapshot/`; Super Proxy split-tunnel config on Samsung is unrecorded; Content Rewards 30-min clock behavior for `unlisted -> public` YT uploads needs verification before any API test.

## Decisions and lessons (keep)
- Client-side APK detection (`VPNInterceptor` in `com.bytedance.touchpoint`, `X.06Nt` `is_vpn_on`, `X.0jk6` `tun0`) does not prove automatic 0-view suppression; test VPN vs non-VPN cleanly before buying hardware.
- Always check local `tiktok_dex_scan.json` and our own timeline before ranking root causes (Timmy's login storm + device jump + 13d gap outranked VPN/Widevine).

## Where to look
- `docs/debate/04-neon-response.md`
- `docs/debate/01-opus-review.md`, `02-our-data-and-its-flaws.md`, `03-community-evidence.md`
- `data/detect/tiktok_key_src/` (`VPNInterceptor.java`, `X_06Nt.java`, `X_0jk6.java`, `X_0cHj.java`)

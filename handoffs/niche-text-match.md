# Niche detection: catch more niche clips

Status: blocked
Needs user: Plug the Infinix phone into a charger (battery is 23%, unplugged; live probes require >= 26% and stop at < 25%). Also note on static saved feeds only 15/183 IG Reels are real VTuber clips (14/15 already caught; 24 hits is impossible on static dumps without false hits).
Updated: 2026-12-16 01:15
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh, thread mcp:4b7d4ef3, subagents allowed (phase 2)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
Catch far more niche FEED items on TikTok, Instagram, and YouTube for `vtubers` with zero paid runtime AI and zero new false hits. Phase 1 made seed strong, while live feed captions are `81-100%` truncated behind `…more`/`See more` or have sparse text.

## Current state
- Phase 1 complete (`1731ca6..5c3dd0c`).
- Phase 2 audit, code, unit tests, 6-root replay, and docs pushed on `RobotApp-nsf2` (`explore/niche-seed-feed-2`, `47611d0..ff58eb5` + updated replay doc):
  - Audited all 6 capture roots (`RobotApp-nsf2`, `RobotApp`, `RobotApp-niche`, `s11-2026-12-14`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`): ground-truth real VTuber items in saved feeds are `IG 15/183`, `TT 7/155`, `YT 7/59` (rest are cold-start lifestyle/Sanrio/off-niche), with `81%` TT and `100%` IG captions truncated.
  - `47611d0`: camelCase splitting (`plan.py`), auto-derived glued member roots + `bipsquamp` + OCR glyph-typo matching (`creators.py`), synced `seedbench.py` (`FROZEN_VTUBERS_SHA256 = 8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679`).
  - `084f69c`: fixed TT `_extract_meta` `:id/tv_upvote` & overlay leak, guarded TT `:id/psc` sound-owner handle (`38.1%` mismatch trap), fixed IG `_extract_meta` `Followed by`/`Template from` leak, added IG topic pills, TT `:id/elt` collab & `:id/dvc` subtitles, full-frame OCR extraction, and `merge_niche_signals()`.
  - `96fcbb2`: added `feed_enrich.py` (initial settle, safe 1-tap `…more`/`See more` caption expand + collapse + `press_back` self-heal, selective local RapidOCR) and wired `nichebench.py`, `tiktok.py`, `instagram.py`, `youtube.py`, `first_post.py`, `base.py`, `organic_feed.py`, `cli.py`.
  - `71d4ae0`: hardened `adb.py:start_app` cold secondary-user launch (`MAIN`/`LAUNCHER` resolve + `dumpsys package` verified fallback).
  - `ff58eb5`: added `tests/test_phase2_feed_detection.py` (`53` new tests); all `43` warmup/niche test files (`875` tests) pass; offline `nichebench --no-local` passes `legacy(modeled) 9/9`; 6-root replay (`tools/niche_detection_replay.py`) hits `242/617` (`IG feed 14/183` `93.3%` recall, `TT feed 7/155` `100%` recall, `YT feed 7/59` `100%` recall, `0` regressions, `0` false hits).
- Live `--feed-only` probes blocked at `01:14 WIB`: after `fx_b5_tt_10_4` and `yt_fx_6` (`thermal_pause`), Infinix is unplugged (`AC=false`, `USB=false`) at `23%` battery (`39.6 C`, User `0`, `Asia/Jakarta`, lock free).

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`.
- Task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Wait for Queen Hora to charge Infinix above `26%` (ideally `>= 35%`), and confirm phone lock is free (fixes and YouTube threads keep priority).
2. Run one live `--feed-only --sample-feed 20 --minutes 6` probe per app (`tt`, `ig`, `yt`: labels `nd2_tt_1`, `nd2_ig_1`, `nd2_yt_1`) on Infinix User 11 to prove Phase 2 live gains (`caption_expand`, `local_ocr`, `settle`, topic pills, camelCase, cold-user launch) with `0` false hits.
3. Re-run `tools/niche_detection_replay.py` with the new live captures, verify 20-item audit (`0` false hits), update `docs/niche-detection-findings.md` and this handoff, push, and finish Phase 2.

## Rules
- Generic gaming words stay excluded for vtubers. Zero paid runtime AI. No false hit is worth a new hit.
- Phone: fixes thread has priority, then YouTube, then niche. One probe at a time. Heat: start under `43 C`, stop at `45 C`. Battery `>= 26%` (`< 25%` hard stop). Never press Post/Share/Upload/Download, never type passwords/codes, never solve CAPTCHAs, never uninstall/clear data, never touch User 0, the Samsung, or GTA 6 Clips. No phone use `05:30-10:00 WIB`.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Phase 2 (owner, 2026-12-16 00:20): FEED niche detection
Done when: replay feed niche hits at least double on TT and IG with 0 new false hits, one live feed-only probe per app shows the gain, then report to Queen Hora.

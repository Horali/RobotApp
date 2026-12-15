# Niche detection: catch more niche clips

Status: active
Needs user: no
Updated: 2026-12-16 01:02
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh, thread mcp:4b7d4ef3, subagents allowed (phase 2)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
Catch far more niche FEED items on TikTok, Instagram, and YouTube for `vtubers` with zero paid runtime AI and zero new false hits. Phase 1 made seed strong, while feed captions are `81-100%` truncated behind `…more`/`See more` or have sparse text.

## Current state
- Phase 1 complete (`1731ca6..5c3dd0c`).
- Phase 2 audit, code, unit tests, 6-root replay, and docs pushed on `RobotApp-nsf2` (`explore/niche-seed-feed-2`, `47611d0..ff58eb5`):
  - Audited all 6 capture roots (`RobotApp-nsf2`, `RobotApp`, `RobotApp-niche`, `s11-2026-12-14`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`): ground-truth real VTuber items in saved feeds were `IG 15/183`, `TT 7/137`, `YT 5/52` (rest cold-start lifestyle/Sanrio/off-niche), with `81%` TT and `100%` IG captions truncated.
  - `47611d0`: camelCase splitting (`plan.py`), auto-derived glued member roots + `bipsquamp` + OCR glyph-typo matching (`creators.py`), synced `seedbench.py` (`FROZEN_VTUBERS_SHA256 = 8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679`).
  - `084f69c`: fixed TT `_extract_meta` `:id/tv_upvote` & overlay leak, guarded TT `:id/psc` sound-owner handle (`38.1%` mismatch trap), fixed IG `_extract_meta` `Followed by`/`Template from` leak, added IG above-author topic pills, TT `:id/elt` collab & `:id/dvc` subtitles, full-frame OCR extraction, and `merge_niche_signals()`.
  - `96fcbb2`: added `feed_enrich.py` (initial settle, safe 1-tap `…more`/`See more` caption expand + collapse + `press_back` self-heal, selective local RapidOCR for sparse/landscape/high-prior items) and wired `nichebench.py`, `tiktok.py`, `instagram.py`, `youtube.py`, `first_post.py`, `base.py`, `organic_feed.py`, `cli.py`.
  - `71d4ae0`: hardened `adb.py:start_app` cold secondary-user launch (`MAIN`/`LAUNCHER` resolve + `dumpsys package` verified fallback).
  - `ff58eb5`: added `tests/test_phase2_feed_detection.py` (`53` new tests); all `43` warmup/niche test files (`875` tests) pass; offline `nichebench --no-local` passes `legacy(modeled) 9/9`; 6-root replay (`tools/niche_detection_replay.py`) hits `221/582` (`IG feed 14/183`, `TT feed 7/146` `100%`, `YT feed 5/52` `100%`, `0` regressions, `0` false hits).

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`.
- Task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Wait for sibling phone threads (`RobotApp-nsf2-fix`, then `RobotApp-nsf2-yt`) to release the phone lock and cool under `43 C` (battery `>= 26%`).
2. Run one live `--feed-only --sample-feed 20` probe per app (`tt`, `ig`, `yt`) on Infinix User 11 to prove Phase 2 gains (`caption_expand`, `local_ocr`, `settle`, topic pills, camelCase) with `0` false hits.
3. Re-run 6-root replay including the new Phase 2 live probes, audit 20 items (`0` false hits), update `docs/niche-detection-findings.md` and this handoff, push, and report to Queen Hora.

## Rules
- Generic gaming words stay excluded for vtubers. Zero paid runtime AI. No false hit is worth a new hit.
- Phone: fixes thread has priority, then YouTube, then niche. One probe at a time. Heat: start under `43 C`, stop at `45 C`. Battery `>= 26%`. Never press Post/Share/Upload/Download, never type passwords or codes, never solve CAPTCHAs, never uninstall/clear data, never touch User 0, the Samsung, or GTA 6 Clips. No phone use `05:30-10:00 WIB`.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Phase 2 (owner, 2026-12-16 00:20): FEED niche detection
Done when: replay feed niche hits at least double on TT and IG with 0 new false hits, one live feed-only probe per app shows the gain, then report to Queen Hora.

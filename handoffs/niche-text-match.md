# Niche detection: catch more niche clips

Status: blocked
Needs user: Plug the Infinix phone into a charger (battery is 22%, unplugged; live probes require >= 26% and stop at < 25%). Also note only 15/183 saved IG feed Reels are real VTuber clips (14/15 caught; 24 hits on static dumps is impossible without false hits).
Updated: 2026-12-16 01:36
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh, thread mcp:4b7d4ef3, subagents allowed (phase 2)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
Catch far more niche FEED items on TikTok, Instagram, and YouTube for `vtubers` with zero paid runtime AI and zero new false hits. Phase 1 made seed strong, while live feed captions are `81-100%` truncated behind `…more`/`See more` or have sparse text.

## Current state
- Phase 1 complete (`1731ca6..5c3dd0c`).
- Phase 2 audit, code, hardening review fixes, unit tests, 6-root replay, and docs pushed on `RobotApp-nsf2` (`explore/niche-seed-feed-2`, `47611d0..c8c0886`):
  - Audited all 6 capture roots (`RobotApp-nsf2`, `RobotApp`, `RobotApp-niche`, `s11-2026-12-14`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`): ground-truth real VTuber items in saved feeds are `IG 15/183`, `TT 7/155`, `YT 7/59` (rest are cold-start lifestyle/Sanrio/off-niche), with `81%` TT and `100%` IG captions truncated.
  - `47611d0..8e5e3d2`: camelCase splitting (`plan.py`), auto-derived glued member roots + `bipsquamp` + OCR glyph-typo matching (`creators.py`), synced `seedbench.py` (`FROZEN_VTUBERS_SHA256 = 8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679`), TT `:id/tv_upvote` & `:id/psc` ownership fix, IG `Followed by`/`Template from` fix + topic pills, `feed_enrich.py` (settle, safe caption expand, selective local RapidOCR), `adb.py` cold User 11 launch fallback, and 6-root replay (`242/617`, `IG 14/183`, `TT 7/155`, `YT 7/59`, `0` regressions, `0` false hits).
  - `4ae1663..c8c0886` (adversarial review hardening): re-raise `_FATAL_STOP` (`SessionCutoff`/`NeedsHuman`/`NonRecoverableStop`/`OutsideWindow`/`LockHeld`/`AdbLinkLostError`) in `feed_enrich.py`; exact `(tx, ty)` tap on `…more`/`…`/`See more` avoiding `#`/`@` spans + unfiltered `com.android.systemui:` safety check; TT `…more | See original` + inline `Hide` collapse + IG `-30px` collapse + empty-dump guard; CamelCase/OCR/PTM/symbol-only/G2G false-hit guards; YT OCR `max_y_ratio=0.90`; `adb.py` `Hidden system packages:` filter & `am start` error check. All `407/407` targeted tests (incl. `75` Phase 2 tests in `tests/test_phase2_feed_detection.py`) and `6`-root replay pass (`0` failures, `0` false hits).
- Live `--feed-only` probes blocked at `01:36 WIB`: Infinix is unplugged (`AC=false`, `USB=false`) at `22%` battery (`33.5 C`, User `0`, `Asia/Jakarta`, lock free; sibling `nsf2-fixes` is also blocked on charging).

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`.
- Task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Wait for Queen Hora to charge Infinix above `26%` (ideally `>= 35%`), and respect phone priority (fixes, then YouTube, then niche).
2. Run one live `--feed-only --sample-feed 20 --minutes 6` probe per app (`tt`, `ig`, `yt`: labels `nd2_tt_1`, `nd2_ig_1`, `nd2_yt_1`) on Infinix User 11 to prove Phase 2 live gains (`caption_expand`, `local_ocr`, `settle`, topic pills, camelCase, cold-user launch) with `0` false hits.
3. Re-run `tools/niche_detection_replay.py` with the new live captures, verify 20-item audit (`0` false hits), update `docs/niche-detection-findings.md` and this handoff, push, and finish Phase 2.

## Rules
- Generic gaming words stay excluded for vtubers. Zero paid runtime AI. No false hit is worth a new hit.
- Phone: fixes thread has priority, then YouTube, then niche. One probe at a time. Heat: start under `43 C`, stop at `45 C`. Battery `>= 26%` (`< 25%` hard stop). Never press Post/Share/Upload/Download, never type passwords/codes, never solve CAPTCHAs, never uninstall/clear data, never touch User 0, the Samsung, or GTA 6 Clips. No phone use `05:30-10:00 WIB`.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Phase 2 (owner, 2026-12-16 00:20): FEED niche detection
Done when: replay feed niche hits at least double on TT and IG with 0 new false hits, one live feed-only probe per app shows the gain, then report to Queen Hora.

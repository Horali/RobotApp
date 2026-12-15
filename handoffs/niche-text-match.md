# Niche detection: catch more niche clips

Status: waiting
Needs user: no (waiting for PM to signal that the phone lock held by owner-hora is free so live --feed-only probes can run)
Updated: 2026-12-16 02:30
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh, thread mcp:4b7d4ef3, subagents allowed (phase 2)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
Catch far more niche FEED items on TikTok, Instagram, and YouTube for `vtubers` with zero paid runtime AI and zero new false hits. Phase 1 made seed strong, while live feed captions are `81-100%` truncated behind `…more`/`See more` or have sparse text.

## Current state
- Phase 1 complete (`1731ca6..5c3dd0c`).
- Phase 2 audit, code, adversarial hardening, live OCR/Unicode fixes, unit tests, 6-root replay, and docs are complete and pushed on `RobotApp-nsf2` (`explore/niche-seed-feed-2`):
  - Audited all 6 capture roots (incl. completed `yt_fx_7`/`yt_fx_8`): ground-truth real VTuber items in saved feeds are `IG 15/183`, `TT 7/155`, `YT 9/70` (rest are cold-start lifestyle/Sanrio/off-niche), with `81%` TT and `100%` IG captions truncated.
  - `47611d0..8e5e3d2`: camelCase splitting (`plan.py`), auto-derived glued member roots + `bipsquamp` + OCR glyph-typo matching (`creators.py`), synced `seedbench.py` (`FROZEN_VTUBERS_SHA256 = 8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679`), TT `:id/tv_upvote` & `:id/psc` ownership fix, IG `Followed by`/`Template from` fix + topic pills, `feed_enrich.py` (settle, safe caption expand, selective local RapidOCR), `adb.py` cold User 11 launch fallback.
  - `4ae1663..c8c0886`: adversarial review hardening — `_FATAL_STOP` propagation in `feed_enrich.py`, exact `(tx, ty)` tap on `…more`/`…`/`See more` avoiding `#`/`@` spans + unfiltered SystemUI guard, TT inline `Hide` & IG `-30px` collapse, CamelCase/OCR/PTM/symbol-only/G2G false-hit guards, YT OCR `max_y_ratio=0.90`, `adb.py` `Hidden system packages:` filter.
  - Latest fixes (`creators.py`, `youtube.py`, `niche_extract.py`, `seed_steer.py`, `tiktok.py`, `instagram.py`):
    - OCR sans-serif `I/l` skeleton, `d -> ol/lo` ligature, and 1-edit tolerance on `>= 8`-char VTuber roots (catches `yt_fx_7` `@lsakiRiona`/`踊#holoive` and `@hdoliveEnglish`, `0` false hits across `19,373` stdlib tokens).
    - Unicode YT Shorts `@handle` extraction (`@寝落の達人` + `"You're Under Arrest 【Gigi Murin] 【MMD"` from `yt_fx_8`), top-right OCR watermark guard (`@sleeping_zs`), and class-qualified `_META_*`/`_SHORTS_META_IGNORE` lookups across all 3 platforms.
  - Verification: `15` targeted niche/warmup/benchmark test files (`492/492`, incl. `78` tests in `tests/test_phase2_feed_detection.py`), offline `nichebench --no-local` (`legacy(modeled) 9/9`), and 6-root replay (`258/642`, `+183`, `0` regressions, `0` false hits; `IG feed 14/183` `93.3%`, `TT feed 7/155` `100%`, `YT feed 9/70` `100%`, `YT seed 44/44` `100%`) all pass.
- Phone paused per PM instruction (`02:06 WIB`): `owner-hora` holds the shared phone lock. Zero `adb` commands or live probes run until PM signals the phone is free.

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`.
- Task file in `C:\Users\child\PROJECTS\RobotApp` (`git commit -- handoffs/niche-text-match.md`).

## Next steps
1. Wait for PM to confirm the phone is free (`owner-hora` releases the lock), respecting phone priority (fixes, then YouTube, then niche) and heat (`< 43 C`) / battery (`>= 26%`).
2. Run one live `--feed-only --sample-feed 20 --minutes 6` probe per app (`tt`, `ig`, `yt`: labels `nd2_tt_1`, `nd2_ig_1`, `nd2_yt_1`) on Infinix User 11 to prove Phase 2 live gains (`caption_expand`, `local_ocr`, `settle`, topic pills, camelCase, OCR fuzzy, cold-user launch) with `0` false hits.
3. Re-run `tools/niche_detection_replay.py` with the new live captures, verify 20-item audit (`0` false hits), update `docs/niche-detection-findings.md` and this handoff, push, and finish Phase 2.

## Rules
- Generic gaming words stay excluded for vtubers. Zero paid runtime AI. No false hit is worth a new hit.
- Phone: fixes thread has priority, then YouTube, then niche. One probe at a time. Heat: start under `43 C`, stop at `45 C`. Battery `>= 26%` (`< 25%` hard stop). Never press Post/Share/Upload/Download, never type passwords/codes, never solve CAPTCHAs, never uninstall/clear data, never touch User 0, the Samsung, or GTA 6 Clips. No phone use `05:30-10:00 WIB`.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Phase 2 (owner, 2026-12-16 00:20): FEED niche detection
Done when: replay feed niche hits at least double on TT and IG with 0 new false hits, one live feed-only probe per app shows the gain, then report to Queen Hora.

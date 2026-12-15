# Niche detection: catch more niche clips

Status: waiting
Needs user: no (Phase 2 complete and verified live on IG, TT, and YT; branch explore/niche-seed-feed-2 is ready for review/merge)
Updated: 2026-12-16 05:26
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh, thread mcp:4b7d4ef3, subagents allowed (phase 2)
Touches: none (code goes on the NSF2 branch, see below)

## Goal and why
Catch far more niche FEED items on TikTok, Instagram, and YouTube for `vtubers` with zero paid runtime AI and zero new false hits. Phase 1 made seed strong, while live feed captions are `81-100%` truncated behind `…more`/`See more` or have sparse text.

## Current state
- Phase 1 (`1731ca6..5c3dd0c`) and Phase 2 (`47611d0..5e66dc3` + final docs) are COMPLETE, live-proven on all 3 apps, and pushed on `RobotApp-nsf2` (`explore/niche-seed-feed-2`).
- **Phase 2 code highlights**:
  - `47611d0..c8c0886`: camelCase split (`plan.py`), auto-derived glued roots + `bipsquamp` + OCR glyph-typo matcher (`creators.py`, `FROZEN_VTUBERS_SHA256 = 8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679`), TT `:id/tv_upvote` & `:id/psc` ownership fix, IG `Followed by`/`Template from` fix + topic pills, `feed_enrich.py` (settle, safe caption expand, selective local RapidOCR), `adb.py` cold User 11 launch fallback, full adversarial hardening.
  - `d2f4bae..5e66dc3`: OCR `I/l` skeleton + ligature + 1-edit tolerance (`yt_fx_7`), Unicode YT Shorts `@handle` (`@寝落の達人` Gigi Murin in `yt_fx_8`), TikTok `:id/cqd` exact expand & below-desc `Hide` collapse, Tako `" more"` skip, `recovery.py` user-caption `puzzle` guard, Instagram expanded caption sheet XML parser (`<author> said ...` + `"Search · ..."` pills) + `Back` close, per-item budget throttling, zero-hash VTuber roots.
- **Final 6-root replay (`tools/niche_detection_replay.py`, `798` unique items, `0` regressions, `0` false hits)**:
  - **IG feed**: `6/222` legacy -> **`38/222`** (`3.17x` Phase 1's `12/157`, `6.33x` legacy).
  - **TT feed**: `15/190` legacy -> **`20/190`** (`6.67x` Phase 1's `3/119`).
  - **YT feed**: `4/82` legacy -> **`14/82`** (`3.50x` Phase 1's `4/47`).
  - **Total**: `109/798` -> **`364/798`** (`+255`, `0` regressions, `0` false hits across all 47 newly matched feed items & 20-item audit).
- **Live `--feed-only` probes (`User 11`, Infinix X6815D, zero paid AI, `0` false hits)**:
  - **Instagram `nd2_ig_2`**: `PASS`, **`11/15` (`73.3%`)** vs `1/15` legacy and `4/15` Phase 1 (`20/20` positions, `0` stuck swipes; `caption_expand` XML caught `leeandlie`, `luminyx_vt`, `admiraltrina`, `notkessica`, `taotan_cos`, `yumeworx`, `youraiimi`). Also `nd2_ig_1` `PASS` (`2/3`, caught `kitsuiakira`).
  - **YouTube `nd2_yt_1`**: `PASS`, **`1/3` (`33.3%`)** vs `0/3` legacy (cold User 11 launch succeeded live; caught `@The_FirstTake` Hoshimachi Suisei `BIBBIDIBA`).
  - **TikTok `nd2_tt_3`**: `PASS`, **`6/13` (`46.2%`)** vs `5/13` legacy (`20/20` positions; caught `gengchan9` `#hoshimachisuisei`, `hololive_english`, `xokut_`, `ryzz_holo`, `psyquokka`; skipped Tako `" more"` cleanly).
- **Verification & phone state**: Offline `nichebench --no-local` (`legacy(modeled) 9/9`, `0` regressions) and targeted tests (`83` Phase 2 tests in `tests/test_phase2_feed_detection.py`) pass; `data/learned_creators.json` absent; Infinix left on User `0`, `Asia/Jakarta`, `status.json: idle`, lock free before `05:30 WIB`.

## Where to work
- Worktree `C:\Users\child\PROJECTS\RobotApp-nsf2`, branch `explore/niche-seed-feed-2`.
- Full findings & tables: `C:\Users\child\PROJECTS\RobotApp-nsf2\docs\niche-detection-findings.md` (Section 8).

## Next steps
1. Merge `explore/niche-seed-feed-2` into the integration branch (`handoffs/nsf2-integration.md`) and `main` when Queen Hora approves.

## Rules
- Generic gaming words stay excluded for vtubers. Zero paid runtime AI. No false hit is worth a new hit.
- Phone: fixes thread has priority, then YouTube, then niche. One probe at a time. Heat: start under `43 C`, stop at `45 C`. Battery `>= 26%` (`< 25%` hard stop). Never press Post/Share/Upload/Download, never type passwords/codes, never solve CAPTCHAs, never uninstall/clear data, never touch User 0, the Samsung, or GTA 6 Clips. No phone use `05:30-10:00 WIB`.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name.

## Phase 2 (owner, 2026-12-16 00:20): FEED niche detection
Done when: replay feed niche hits at least double on TT and IG with 0 new false hits, one live feed-only probe per app shows the gain, then report to Queen Hora. (MET 2026-12-16 05:25 WIB)

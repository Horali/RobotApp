# S11 warmup search and gate repairs

Status: active
Needs user: no
Updated: 2026-12-14 23:25 WIB
Agent: T3 Code, Gemini Neon, delegated S11 implementation
Hop: 3 (done)

## Goal and why

Fix Instagram and YouTube seed search, Instagram feed reads, and TikTok Account Check, with safe vtubers live proof before landing on `main`. See `docs/briefs/warmup-fix-s7-proof.md` and `docs/research/gap-map/fix-sessions.md`.

## Current state

- Live `main` code stays unchanged at `56797a5` (`6594d56` plus docs only). No code merged tonight, no process restarted, no DB edits. Infinix (`Infinix_X6815D`) is back on User `0` (`100%`, `37.3 C`), lock free, zero probe processes running.
- Branch `s11-wip` (`5cd9acc` on top of `8fc3062`) is pushed to `origin/s11-wip` from `C:\Users\child\PROJECTS\RobotApp-s11` (8 files: `robotapp/ui.py`, `robotapp/warmup/creators.py`, `robotapp/warmup/first_post.py`, `robotapp/warmup/instagram.py`, `robotapp/warmup/youtube.py`, plus 3 test files).
- Tests: RobotApp targeted (`tests/test_first_post_checks.py`, `tests/test_warmup_search_replay.py`, `tests/test_seedbench.py`, `tests/test_youtube_you_tab.py`) `78 passed in 37s`; ClipMaker `tests/test_warmup_gates.py` `22 passed in 3.44s`. Full RobotApp suite not yet run.
- Live probes (`vtubers`, User 11, zero writes; 2026-12-14 ledger counts IG `6/6`, TT `2/6`, YT `5/6`):
  - IG feed gate: **PASS (`20/20` real reels with real authors and captions under `horalixscripts8`)** — `data/s11-2026-12-14/ig-feed-s11d.run.log`, `data/s11-2026-12-14/ig-feed-s11d/result.json`.
  - IG seed: **FAIL (`0` watches)** — `ig-seed-s11d` hit photo-only `yukihanalamy_hololive`; `ig-seed-s11e` (IG `6/6`) hit `yukihanalamy_hololive` then `vpn_dropped` on Back. `creators.py` then dropped `yukihanalamy_hololive`, awaiting fresh-quota re-probe — `data/s11-2026-12-14/ig-seed-s11d.run.log`, `data/s11-2026-12-14/ig-seed-s11e.run.log`.
  - YT seed: **FAIL (`0` watches)** — `yt-seed-s11d` passed `ACCOUNT_GUARD` (`@vtubersclips90` via OCR); `yt-seed-s11e` applied Channel filter and OCR saw `@hololiveEnglish` under a Sponsored ad (`creators.py`/`youtube.py` updated after); `yt-seed-s11f` failed cold-start before search (`dump empty`, `You` tab missing, 0 searches spent) — `data/s11-2026-12-14/yt-seed-s11d.run.log`, `data/s11-2026-12-14/yt-seed-s11e.run.log`, `data/s11-2026-12-14/yt-seed-s11f.run.log`.
  - TT Account Check: **UNREADABLE (`health=''`, `checked=False`)** — `tt-health-s11c` reached Studio Posts tab (Lynx/promo UI only); `tt-health-ocr-s11e`/`s11f` OCR'd Studio scrolls 0-1 (Analytics, Monetization, Inspiration; no Account Check) before User 11 `sing-box` VPN dropped at scroll 2 — `data/s11-2026-12-14/tt-health-s11c.run.log`, `data/s11-2026-12-14/tt-health-ocr-s11e.run.log`, `data/s11-2026-12-14/tt-health-ocr-s11f.run.log`.

## Next steps

1. Re-probe IG seed and YT seed on fresh daily quota (`vtubers`, User 11, stable cold-start foreground wait for YT `You` tab) and verify real handle open plus playback-verified watches.
2. Probe TikTok Studio scrolls 2-3 with OCR (fast-swipe past scrolls 0-1 before User 11 VPN drops ~60s) to confirm Account Check row or confirm absence and implement the production OCR/conclusion in `first_post.py`.
3. Run the targeted suite plus full RobotApp pytest suite (with timeout) and ClipMaker `tests/test_warmup_gates.py`.
4. After all checks pass, rebase/cherry-pick `s11-wip` commits onto `main` as `Horali`, push outside warmup window, update `docs/research/gap-map/fix-sessions.md` and `docs/research/gap-map/README.md`, and remove this file plus its `HANDOFF.md` pointer.

## Open problems

- No live proof yet for IG seed watches (quota hit `6/6` on `s11e` before re-testing updated `creators.py`).
- No live proof yet for YT seed watches (`s11f` hit cold-start `You` tab failure before search).
- TT Studio Posts tab scrolls 2-3 unverified because User 11 `sing-box` VPN drops ~60s into heavy Studio OCR probes.
- Full RobotApp pytest suite still pending after targeted `78 passed`.

## Where to look

- Code branch: `origin/s11-wip` (`5cd9acc`), local detached checkout `C:\Users\child\PROJECTS\RobotApp-s11` (also holds untracked `data/s11_probe.py`).
- Probe evidence directory: `C:\Users\child\PROJECTS\RobotApp\data\s11-2026-12-14\`.

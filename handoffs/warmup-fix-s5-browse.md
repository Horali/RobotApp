# Warmup fix S5: posting browse
Status: active
Needs user: no
Updated: 2026-12-13 18:00
Agent: T3 Code, Claude Sonnet 5.5 high (S5 child of the warmup-research-gaps parent)
Touches: no other repo

## Goal and why
The browse before and after each post (the "upload sandwich") looks like a niche fan, not a Home-feed scroller.
Brief: `docs/briefs/warmup-fix-s5-browse.md`. Gap ids: IG-FEED-1..2, TT-FEED-1..3, YT-FEED-2..3 (posting part), YT-NICHE-3.

## Current state
- Read the brief, the code, S2's `warmup/rules.py` and `warmup/creators.py`. Baseline pytest runs in the background.
- Design (advisor-checked): one new module `robotapp/browse_surface.py`. The sitting calls it before `engage()`.
  It calls the poster's `_back_to_feed()` first, then taps the target tab and checks it. IG: bottom Reels.
  TT: top "For You" tab with `selected=True`. YT: bottom Shorts. On a failed check: old `_back_to_feed()` + log.
- Switch: sitting JSON `upload_sandwich.browse_surface` (string or per-platform dict) + env `ROBOTAPP_BROWSE_SURFACE`.
  Niche skip has its own switch: `upload_sandwich.browse_niche_skip` + env `ROBOTAPP_BROWSE_NICHE_SKIP`. Both default OFF.
- A dry run never runs the browse (`if not dry_run` in sitting.py), and `engage` stops outside 06:00-10:00 unless
  BUILD MODE is on. So a plain dry run is NOT proof. The proof is a browse-only entry:
  `python -m robotapp.browse_surface --platform X --user 11 --minutes 0.5` (BUILD MODE, never posts).

## Next steps
1. Task file + HANDOFF line (this commit).
2. `browse_surface.py` + sitting wiring + tests (IG, TT, YT) + switch.
3. Niche skip in `engage.py` behind the switch (lazy imports; OCR caption only; S2 gate for likes).
4. Full pytest, fake sitting, then the live browse-only proof on vtubers User 11 if the phone lock is free.
5. If proof passes on all 3 apps: default to the new surface. Else leave OLD and write the command for S7.
6. Finish: lessons to `docs/decisions.md`, "S5 done" note in `handoffs/warmup-research-gaps.md`, delete this file.

## Open problems
- (none yet)

## Decisions and lessons (keep)
- Do not edit `robotapp/post/*` (the NFP session works there). Use the posters' `_back_to_feed()` as is.
- Do not edit `config.py`/`cli.py`: the switch lives in the sitting JSON + env, read by `browse_surface.py`.
- Gap map says YT-FEED-3 is the desktop worker (S8). Search/long-form in YT-FEED-2 is a deliberate deviation:
  the balanced routine (05-opus-reply s4) is a feed scroll.

## Where to look
`robotapp/sitting.py` (pre_browse ~555-654, post_stay ~713-830), `robotapp/engage.py`, `robotapp/warmup/{rules,creators,plan}.py`.

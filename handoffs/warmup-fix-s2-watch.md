# Warmup fix S2: watch and actions
Status: active
Needs user: no
Updated: 2026-12-13 18:10
Agent: T3 Code, Claude Opus 5.5 (S2 child of the warmup-research-gaps parent)
Touches: ClipMaker (read only)

## Goal and why
Brief: `docs/briefs/warmup-fix-s2-watch.md`. The robot watches like a niche fan: long niche watches, fast off-niche
skips, writes only after 70-80% watched, inside safe caps. Gap ids: IG/TT/YT-WATCH-*, -NICHE-*, -WRITE-*, ALL-WRITE-1.

## Current state
- Read done (brief, gap map rows, research lines, plan/base/runners).
- Baseline test suite running.

## Next steps
1. rules module `robotapp/warmup/rules.py` (numbers + research line refs).
2. skip / full / rewatch plan; 3. creator lists `is_niche` + `seed_creators`; 4. watch-% log;
5. write gate + caps + gaps; 6. tests + suite; 7. finish handoff.

## Open problems
- none yet

## Decisions and lessons (keep)
- Owner is away: decide with the safest option and write the reason here.

## Where to look
- Gap map rows: `docs/research/gap-map/*.md`; research `docs/research/warmup-recipes-2026.md`.

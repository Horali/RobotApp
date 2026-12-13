# Warmup vs research gaps
Status: waiting
Needs user: answer the open questions in docs/research/gap-map/README.md before any fix
Updated: 2026-12-13 14:30
Agent: T3 Code, Claude Opus 5.5 (parent); 3 x GPT-6.2 Sol auditors
Touches: ClipMaker

## Goal and why
The owner found that the warmup (phone robot + Chameleon browser) does not follow Neon's research
(`docs/research/warmup-recipes-2026.md`). Map every difference first, then fix in an agreed order.

## Current state
- Gap map done (read-only audit): `docs/research/gap-map/` (README + instagram, tiktok, youtube-and-shared).
  180 findings, 65 high. Ids like IG-SEARCH-2, TT-GATE-3, ALL-DB-1.
- No code changed yet.

## Next steps
1. Owner answers the 9 open questions in `docs/research/gap-map/README.md`.
2. Order the fixes. Draft order: frozen plans (ALL-DB-1) -> skip ratio / niche steering -> IG creator search
   -> session split -> write caps and gates -> posting browse tab -> Google steps.
3. Make the fixes in small commits that cite gap ids. Prove search and feed tabs on the phone outside 06:00-10:00 WIB.

## Decisions and lessons (keep)
- Preset edits do not reach enrolled accounts: `warmup_days` rows are copied when an account is enrolled
  (`ClipMaker/warmup_db.py enroll_profile/resolve_day_targets`).
- Posting browse (`sitting.py` + `engage.py`) is separate from nightly warmup (`robotapp/warmup/*`). A posting
  test does not test the warmup.

## Where to look
- Brief: `docs/briefs/warmup-gap-map-brief.md`. Map: `docs/research/gap-map/README.md`.

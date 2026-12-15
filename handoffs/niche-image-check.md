# Niche detection: measure the gap, then maybe image checks (Option 2)

Status: waiting
Needs user: yes (start only after `handoffs/niche-text-match.md` is done; any paid API needs Queen Hora's yes)
Updated: 2026-12-15 03:10
Agent: T3 Code, not started (made by the Claude Opus PM thread "WARMUPPP FIXX")
Touches: none

## Goal and why
Text matching cannot see a clip with no useful text. Find out how many real vtuber clips the robot still misses after Option 1, and add image checks only if that number is large. Queen Hora is careful about cost.

## Next steps
1. Measure first: take a sample (about 50) of clips that the robot marked `off` or `unknown` after Option 1, from saved screen dumps or screenshots. Check them once (by hand or with one vision pass) and count the real vtuber clips. Report the miss rate.
2. If the miss rate is small (under about 10%), stop: write the result in `docs/decisions.md` and close the task.
3. If it is large, compare 2 options and give Queen Hora the numbers before you build:
   - A local vision model on the laptop (CPU only, Intel Ultra 7 255H, no NVIDIA GPU): seconds per clip, laptop heat, no money per clip.
   - A cloud vision model (for example Gemini Flash): check the real current price per image, multiply by the clips per day on 3 apps, and note that it needs an API key with billing.
4. Whichever is chosen: run it only on `unknown` clips (no text), never on every clip, and keep it behind an off switch.

## Done when
The miss rate is measured and written down, and Queen Hora has decided yes or no on image checks with the cost numbers in front of her.

## Where to look
`handoffs/niche-text-match.md`, `robotapp/warmup/base.py:449 clip_kind`, `data/nichebench/*`.

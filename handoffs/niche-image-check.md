# Niche detection: free local image check (Option 2)

Status: active
Needs user: no (local only; any PAID API needs Queen Hora's yes first)
Updated: 2026-12-16 02:15
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Option 1 (text niche detection, `handoffs/niche-text-match.md`) is done and its phase 2 (feed text and OCR) runs now. Text cannot see a clip with no useful text. Measure how many real vtuber clips are still missed, and test a FREE local image check (runs on this laptop: Intel Ultra 7 255H, 32 GB RAM, no NVIDIA GPU) on saved video frames. Zero paid AI, zero new false hits.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` (from `explore/niche-seed-feed-2`). Put the image code in new files (for example `robotapp/warmup/niche_image.py`); touch `creators.py`, `niche_extract.py` and runners only with a tiny hook, because the niche thread owns them. Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`.

## Next steps
1. Build a labelled set from saved frames: `RobotApp-nsf2*/data/nichebench/*/playback_crops/` and screens, plus `data/s11-2026-12-14/*`. Label niche / not niche by hand (vtuber avatar, anime model, hololive/nijisanji overlays). Count the text misses.
2. Research and test local options: CLIP/SigLIP-class zero-shot via ONNX on CPU, small image embeddings plus a nearest-neighbour set of known vtuber frames, perceptual hash of known creators' avatars. Measure speed per frame on this CPU and accuracy on the set.
3. If one option gives real gain with 0 false hits on a hand-checked 20, wire it behind an off switch (default off) and write `docs/niche-image-check-findings.md`. If not, write why and stop.
4. Live check only with the phone lock and lowest priority.

## Rules (owner)
- You run on Antigravity ULTRA (no quota limit) as Gemini 4 Neon xhigh. Subagents are allowed (Neon/Hydrogen workers) if you have the tool.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name, `git commit -- <paths>`. Commit small, push often.
- Update this task file after each step (Status, Updated, Current state, Next steps). Write it in the MAIN checkout named below.
- PHONE: only with the shared phone lock (`C:\Users\child\PROJECTS\RobotApp\data\phone.lock`; probes take it themselves). Priority: NSF2 fixes > NSF2 YouTube > niche detection > robustness > image check. If the lock is held (for example by `owner-hora`), do not touch the phone; do code work and try later. vtubers (user 11) is a TEST brand with no caps. Hard rules: never Post/Share/Upload/Download, never type passwords or codes, never solve a CAPTCHA, never uninstall or clear data, never touch User 0, the Samsung or GTA 6 Clips, heat start under 43 C and stop at 45 C, no phone use 05:30-10:00 WIB. Infinix serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`; never touch `192.168.1.67:39349`.

## Done when
The findings doc shows misses before/after and speed; the best option is behind an off switch with tests, or a clear "not worth it" result. Report to Queen Hora.

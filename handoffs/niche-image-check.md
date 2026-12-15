# Niche detection: free local image check (Option 2)

Status: waiting
Needs user: no (Done-when met on explore/niche-image-check; ready for Queen Hora review / NSF2 integration; live phone check optional after higher-priority phone threads finish)
Updated: 2026-12-16 03:08
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: none

## Goal and why
Measure how many real VTuber clips Option 1 text/OCR still misses, and test a free local CPU image check on this laptop (Intel Core Ultra 7 155H, 32 GB RAM, no NVIDIA GPU) with zero paid AI and zero new false hits.

## Current state
- Complete on worktree `C:\Users\child\PROJECTS\RobotApp-imgcheck`, branch `explore/niche-image-check` (`f963787..0fe1784`, pushed to `origin/explore/niche-image-check`):
  - Hand-labelled `157` unique saved items (`114` unique VTuber clips from `RobotApp-nsf2*` `playback_crops`, `42` real off-niche TikTok/IG/YT video frames incl. `taotan cos` Naruto/Baelz cosplay, full-res Chiikawa pop-up, Pixar 3D cartoon, Fortnite, BeamNG, plague doctor, pink-haired woman, plus Genshin Impact wallpaper and icon-free pure Genshin face).
  - Text misses before image check: full 6-root replay (`642` items) has `2` known real VTuber misses (`cakalanq` no frame saved, `holosolus` saved `playback_crops`) plus `20` sparse/truncated feed screens; on the `114` saved VTuber clips, caption-only (unknown clipper/indie VTuber stress test) catches only `49/114` (`65` missed, `55/65` visually clear).
  - Benchmarked 6 free local CPU options (`onnxruntime 1.32.0`, zero new pip packages): perceptual hashes (`0.09-0.30 ms`, `2.6-6.1%` LOCO recall — rejected), `DINOv2-small INT8` (`190 ms`, confused by Genshin anime), `SigLIP`/`SigLIP2 INT8` (`209-262 ms`), `CLIP ViT-B/32 INT8` (`62.0 ms` @ 6 threads), `WD-ConvNeXt-v3-q8` (`593 ms`, failed cosplay trap — rejected), and official `SmilingWolf/wd-vit-tagger-v3` (`838.9 ms` @ auto threads).
  - Selected winner: **2-stage cascade** (`CLIP ViT-B/32 INT8` @ 6 threads pre-gate -> `WD-ViT-Tagger-v3` @ auto threads with `131` audited VTuber character tags + 5 safety vetoes: `cosplay`, `realistic`, `no_humans`, `non_vtuber_char`, `no_avatar_subject`). Weighted feed latency `~185 ms/frame` (`7.6x` faster than RapidOCR); Stage 1 skips `84.8%` (`39/46`) of full-res off-niche clips.
  - Verified on production `LocalImageNicheClassifier`: **`0/46` full-res false hits** (`max_wd=0.0058`, `86x` below `0.50` threshold), **`0/44` 160px false hits**, **`0` false hits** on hand-checked 20-item audit; catches real miss `holosolus` (`vt=0.971`, `shirakami_fubuki=0.968`) and rescues `34/65` (`52.3%`) unknown-creator misses in 1 frame (`83/114`) and `43/65` (`66.2%`) across up to 3 frames (`92/114`).
  - Code wired behind default-OFF `ROBOTAPP_NICHE_IMAGE_CHECK=1` in `robotapp/warmup/niche_image.py` + `robotapp/data/niche_image_clip_prompts.npz` (28 KB), tiny pass-through hooks in `feed_enrich.py`, `base.py`, `instagram.py`, `tiktok.py`, `youtube.py`, `search_stream.py`, `first_post.py`, `nichebench.py`, `cli.py` (`creators.py` & `niche_extract.py` untouched). Weights (`467 MB`) pre-cached in `~/.cache/robotapp/niche_image` (`python -m robotapp.warmup.niche_image --download`).
  - Verification: `tests/test_niche_image.py` (`14/14` pass incl. real ONNX check), `tests/test_phase2_feed_detection.py` (`76/76`), `tests/test_first_post_checks.py` (`20/20`), platform & warmup regression suite (`201/201`), and `tools/nichebench.py --no-local` (`legacy(modeled) 9/9`) all pass. Findings written in `docs/niche-image-check-findings.md`.

## Next steps
1. Queen Hora / `NSF2 integration and review` reviews `explore/niche-image-check` and `docs/niche-image-check-findings.md`.
2. Optional live check with `ROBOTAPP_NICHE_IMAGE_CHECK=1` on User 11 only after higher-priority threads (`NSF2 fixes`, `NSF2 YouTube`, `niche detection`, `robustness`) finish with the phone lock.

## Where to look
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\docs\niche-image-check-findings.md`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\robotapp\warmup\niche_image.py`
- `C:\Users\child\PROJECTS\RobotApp-imgcheck\tests\test_niche_image.py`

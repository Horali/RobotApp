# S11 warmup search and gate repairs

Status: active
Needs user: no
Updated: 2026-12-14 19:24 WIB
Agent: T3 Code, Codex Sol, delegated S11 implementation
Hop: 3

## Goal and why

Fix Instagram and YouTube seed search, Instagram feed reads, and TikTok Account Check. Prove each with short vtubers checks. Read `docs/briefs/warmup-fix-s7-proof.md` and the S7 notes in `docs/research/gap-map/fix-sessions.md`.

## Current state

- Production code is still `6594d56` plus documentation. Patch checkpoint `8fc3062` is in detached `C:\Users\child\PROJECTS\RobotApp-s11`. No code moved to live `main` and no process restarted. Do not lose this checkout.
- IG searches `hololive`, waits for username rows, picks only the exact official or four allowlisted talent handles from the live results, excludes own and attempted handles, and records the chosen handle. It opens only exact profile Reels controls and verifies the player and author before a watch. Feed retries duplicate/unreadable dumps on the same reel and requires the player and author. Liked-item ID extraction and ClipMaker scoring are unchanged.
- YT handles an exact `:id/text` suggestion when IME submit leaves the editor open. It can swipe the chip bar to find Channels or use the existing filter menu. It preserves the verified-title fallback and checks playback controls before counting seed watches. TT accepts `Profile menu` above the profile and still requires an explicit Account Check result.
- Focused rerun passed five RobotApp replay tests (YouTube profile and two-long/three-Short seed and replay metrics for all three apps). The earlier RobotApp run had seven replay failures before the replay fix. The full targeted rerun is still due. ClipMaker `tests/test_warmup_gates.py` passed 22.
- Cheap Haiku diagnosed the Infinix (`192.168.1.8:43661`) at 42.0 C at 19:15. It released the lock. User 0 stayed active. The default post guard blocked its diagnostic. Scoped build mode is already in the probe below.
- Haiku live probe finished. User 11 VPN recovered with lockdown on. TT started at 39.8 C and ended at 41.2 C. IG started at 40.2 C. Both returned User 0 and freed the lock. No write taps were recorded.
- TT account matched. `tt-health-s11a/result.json` was empty. The reader reached Studio, then saw `Join Now`, `More ways to get paid`, and `Start creating`. No `Account Check` row appeared. Inspect `tt-health-s11a/read-001.json` through `read-008.json` and the run log. Guard the real Studio surface before any scroll and abort on promo or enrollment pages.
- IG `ig-seed-s11a.run.log` stopped at the account guard. No search, seed watch, or ledger entry. Check the expected handle from the spec against the brief (`horalixscripts8`). Add a redacted pre-guard diagnostic and verify the correct profile before retry. IG feed and YT did not run.

## Next steps

1. Finish replay coverage for the regression cases. Add exact alternate IG search from a placeholder dump, exact YT suggestion and hidden Channels chip, strict IG metadata and same-reel retry, and TT profile menu to an explicit Account Check. Test stopped/duplicate feeds. Keep the old IDs for the liked-items gate.
2. For live checks, use the required cheap worker for all adb. Run `RobotApp-s11/data/s11_probe.py <Infinix serial> youtube seed yt-seed-s11a` after the existing Haiku worker releases the lock. Use base `py -3.12` and `PYTHONPATH` as below. Do not exceed six searches per app per day or 20-minute spacing. Run only on Dec 14, vtubers Android User 11, locked, start <42 C, stop at 45 C, zero writes, no passwords/codes/CAPTCHA/Play Download, no full warmup, return User 0. Never touch Samsung, other brands, or `timezone.to_us`. No VPN reset or secret reads. The probe now wakes only the configured User 11 VPN and verifies lockdown.
3. Address any live mismatch from the saved safe UI labels. IG strict fixtures currently require `Reel by <handle>. Double tap to play or pause.` plus `clips_author_username`, and caption uses caption IDs. YT playback requires `Pause video` on `reel_play_pause_button` or `play_pause_button`. Verify actual device identifiers before changing the predicate. TT live result labels can differ. Never relax explicit result requirements.
4. Run RobotApp warmup, seed, gate, and popup tests, then full suite with time bound. Use `py -3.12 -m pytest -q` in detached checkout with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` and `PYTHONPATH=<detached checkout>;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages`. Avoid running phone-lock tests while a probe holds the lock.
5. Check `gh auth status` and use Horali. Rebase proven detached code over the newer docs commit on `main` or cherry-pick verified commits. Test before push and never leave half-edited code in live `main`. No push after 23:30 WIB unless tests pass. Stage by name and use `git commit -- <paths>`. No restart. No DB changes. Tonight TT Day 1 repeats, IG and YT skip until Day 2 due Dec 15 (IG 13:43, YT 11:55 WIB).
6. Update the gap-map README and `fix-sessions.md`, and remove this file and its pointer only when done. Final max 25 lines with commits, live exact IG/YT handles and watches, IG readable of 20, TT health, tests, tonight, restart needed, and ready yes/no with reasons.

## Open problems

- The scoped VPN recovery works. No seed or gate pass has live proof. The first TT probe at 19:10 stopped on VPN and released the lock. The second reached Studio but did not find a result.
- For captions with no visible text, a verified reel author can count once. A later same-author reel needs distinct evidence. If it remains unreadable, the feed sample must stop.
- Avoid saving unsafe raw dumps. ClipMaker has unrelated local changes. Leave them alone.

## Where to look

- RobotApp `data/s11-2026-12-14/` for saved IG search rows, YouTube editor/filter dumps, IG feed data and safe live probes.
- `RobotApp-s11/data/s11_probe.py` is scratch, outside git, and changed in Hop 2. A previous `data/s11_vpn_state.py` is unfinished and unused.
- ClipMaker `data/s11-wip/` has older patches; do not apply the Neon CLI hunks. They contain undefined variables in unrelated commands.

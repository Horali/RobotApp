# S11 warmup search and gate repairs

Status: active
Needs user: no
Updated: 2026-12-14 19:12 WIB
Agent: T3 Code, Codex Sol, delegated S11 implementation
Hop: 1

## Goal and why

Fix Instagram and YouTube seed search, Instagram feed reads, and TikTok Account Check before midnight WIB. Prove each with short, read-only vtubers checks. Read `docs/briefs/warmup-fix-s7-proof.md` and the S7 notes in `docs/research/gap-map/fix-sessions.md` first.

## Current state

- Production code remains at `6594d56`. The detached worktree at `C:\Users\child\PROJECTS\RobotApp-s11` is ready for edits. Work there and fast-forward live `main` only after tests. No production code edits yet.
- Saved patches and candidate tests: `C:\Users\child\PROJECTS\ClipMaker\data\s11-wip\`. The Neon patch has unsafe extra CLI edits, including references to undefined variables in VPN, account, sitting, and views cleanup. Use selected ideas only.
- Live evidence: `data/s11-2026-12-14/`. IG `ig1/fail_instagram_180708.json` and `ig2/find_*.json` show no `hololive_official`. The `hololive` search shows `robocosan_hololive`, `momosuzunene_hololive`, `yukihanalamy_hololive`, and `kureijiollie`. Placeholder rows can hide the first load, and real handles appear above the old 16% cutoff.
- YT `yt2/fail_youtube_182038.json` shows the editor still open with exact `hololive` suggestion (`:id/text`). `yt1/fail_youtube_181753.json` shows submitted results, a horizontal filter bar with Channels off-screen, and More options.
- IG `igfeed1/gate_feed_002.json` shows `clips_author_username` as `adigracee, Verified`, a `Reel by adigracee` player, and a caption container with only `See more`. The old extractor used navigation and avatar labels as caption. The next dump is blank. `igfeed2.log` shows stuck reads after VPN recovery, including a false author `Discover` on the wrong surface.
- TikTok's existing `tests/fixtures/accounts/tiktok_profile_menu.xml` shows `Profile menu` and a `TikTok Studio` menu row. The reader omits `Profile menu` and requires `Edit profile` on the profile.
- Cheap Haiku worker verified Infinix `192.168.1.8:43661` (Samsung separate) at 39.4 C. The first guarded TT probe at 19:10 started at 38.4 C but stopped because User 11 VPN stayed down. Its cleanup returned the phone to User 0 and released the lock. No gate result.

## Next steps

1. Implement IG exact allowlisted handles for the `hololive` query. Wait briefly for account rows. Use the actual chosen handle on the profile and in seed evidence. Exclude own and attempted accounts. Use exact profile Reels tabs and tiles. Verify the reel surface before counting a watch.
2. Implement YT exact autocomplete recovery in both search paths. Expose Channels with a bounded swipe across the filter bar or use the real filter menu. Verify the channel and count actual playback. Preserve the existing verified-title fallback for hidden handles.
3. Retry unreadable or duplicate IG dumps on the same reel. Require a real reel and author. Use actual caption text when present. Never sample past an unreadable reel or count any placeholder, duplicate, or app chrome. Preserve liked-item IDs. Keep ClipMaker scoring and NeedsHuman unchanged.
4. Use TikTok's exact `Profile menu` label and the real profile header, then verify the actual Account Check result. Add small replay tests for these specific cases. If reusing the Neon tests, add the missing `pick_seed_targets` import and drop any skip-past-unreadable test.
5. Use the required cheap worker for all adb. `RobotApp-s11/data/s11_probe.py` is a scratch probe with explicit handset, account, zero-write, lock, heat, and cleanup checks. Its current VPN check only observes. Diagnose or use the existing scoped User 11 recovery as permitted. Do not use `timezone.to_us()` for this proof since it also touches User 0 apps. Save only safe evidence. Start below 42 C, stop at 45 C. No full sessions, credentials, CAPTCHA, Play Download, account edits, or posts. Return to User 0. Keep the live six-search cap and 20-minute spacing unless the authorized date-and-brand-only override is needed and removed.
6. Run RobotApp warmup, seed, gate, and popup tests before push. Run the full suite with a time limit. Test ClipMaker scoring via `tests/test_warmup_gates.py`. Use each repo's Python environment. On Windows use base Python with the venv site-packages on `PYTHONPATH` if the venv cannot write pytest temp files.
7. Commit by exact path and push RobotApp main as Horali. Do not push after 23:30 WIB unless tests pass. Update the gap-map README and `fix-sessions.md` with the S11 evidence. Keep tonight TT Day 1 repeat, IG/YT skip (Day 2 due Dec 15). No DB edit without backup, and no process restarts. Remove this handoff and pointer when done.

## Open problems

- No live S11 passes yet. The User 11 VPN blocks the short TT gate probe.
- For IG, a verified handle with no visible caption can count as readable once. Repeated same-author reels need distinct evidence or the sample must stay unreadable.
- ClipMaker has unrelated local changes. Leave them alone. ClipMaker source did not change in this hop.

## Where to look

- `robotapp/warmup/{instagram,youtube,first_post,creators,seed_steer,search_budget}.py`, `tests/test_warmup_search_replay.py`, and `../ClipMaker/warmup_gates.py`.
- Scratch probe output under `RobotApp/data/s11-2026-12-14/`. Scratch probe file under `RobotApp-s11/data/`.

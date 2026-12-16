# RobotApp decisions

## 2026-12-13: Neon perf stack merged (#2-#10, main `e458bc6`)
- Merged after a supervised real post on the vtubers test accounts (space 11, new code from the PR tip): Instagram 1 Share tap, confirmed in 18 s; YouTube 1 Upload tap, ~30 s; TikTok 1 Post tap, ~94 s (TikTok "done" came from the 100%-no-traffic rule, not a screen). All 3 links new and unique in `robot.db`.
- Dry run (Timmy, space 12) CLEAN 3/3 before the merge. #7-#9 were merged through #10 (closed with a note).
- Main's `0972050` (feed passing as the editor, unproven YouTube You page) conflicted with the stack in `post/tiktok.py` and `post/youtube.py`. Resolution `482236d` keeps main's safety checks plus the stack's fresh reads and return values. Full suite passed. A dry run of the merged code reached Post on YouTube and TikTok (Instagram cut off by a manual stop at 05:59, not a failure).
- Default OFF until each passes a supervised "Run B" post (one gate at a time): `batched_upload_probe`, `skip_screen_check_between_posts`, `fast_upload_watch`, `youtube_chrome_link_fallback` (`robotapp/gates.py`, env `ROBOTAPP_<NAME>=1`). `adb_persistent_socket` stays OFF.
- Known gap: in a space, a link left on the clipboard by an earlier UNSURE post with no URL is not caught on TikTok/YouTube (Instagram's age check catches it).

## 2026-12-13: phone link lessons
- After a reboot or a Wi-Fi change, Wireless debugging turns itself off and port 5555 closes. `wifi_sync.py` only runs at the start of a robot job and needs a live adb link, so it cannot pull back a phone that already left the laptop's network. Fix: USB once, `adb tcpip 5555`, `adb connect <ip>:5555`.
- `doctor.disable_usb_adb_safely()` turns USB debugging off on purpose (stealth). With Wi-Fi debugging also off, nothing can reach the phone. Nothing calls it automatically.
- The vtubers YouTube channel "VTubers Clips" lives under Google account horalixscripts7 (not a "vtubersclips90" entry in the picker).

## 2026-12-13: warmup watch and write rules (S2)
- All warmup watch, skip and write numbers live in `robotapp/warmup/rules.py`, each with its research line
  (`docs/research/warmup-recipes-2026.md`) or the label "default (no research)". Standard library only: S8 copies it.
- Off-niche: quick-skip 1.5-4.5 s on 35% of readable off-niche clips. The old "never two skips in a row" rule and the
  15% session cap are gone (research silent; they held the rate at 15-20%). A 3-skip streak cap stays.
  Unreadable clips get a normal watch, no skip, no write.
- Niche: full watch on 65%, a 1.2-2x rewatch on 20% of those, partial watches for the rest.
- Watch % is an estimate: native apps show no progress bar. Length = an explicit `0:12 / 0:45` label, else a typical
  length per app set a bit long (IG 34, TT 38, YT 36 s). Each clip is logged as a `watch_item` event; `warmup_done`
  carries `watch_stats`, `writes` and `writes_refused`.
- Write gate (`WarmupSessionDriver.can_write`): IG 70%, TT 80%, YT 75% watched; YT long-form also passes after 3 min.
  Max 15 writes per session (comment hearts and subscribes count), max 1 comment, saves <= floor(likes done * 0.35)
  on every app, gaps in watch seconds (IG/YT like 15-45 s, TT like 60-90 s, follow 30-90 s, 60-120 s around a comment).
  Caps also apply in test mode; gaps do not. One session a day of <= 1 h with <= 15 writes keeps <= 15 writes/hour.
- Day-1 clamps outside test mode: TikTok 4 likes / 1 follow / 1 save / 0 comments; YouTube 0 writes. IG keeps the
  owner's New Account mode.
- Test mode (dry runs) uses a 6 s clip length and always full-watches niche clips, so a dry run still proves writes.
- Niche match per brand: `robotapp/warmup/creators.py` (`is_niche`, `niche_terms`, `seed_creators`). Generic gaming
  words count only for gaming brands (not G2G, not vtubers). Fan-page handles are empty until a traced live search
  verifies them; a handle that contains the main handle counts as a fan page.

## 2026-12-13: posting browse on the short-video surface (S5)
- The browse before and after each post (upload sandwich) can start on Reels (IG), For You (TT) or Shorts (YT)
  instead of Home. Code: `robotapp/browse_surface.py` (`start_browse`, `BrowseConfig`), niche watching in
  `robotapp/browse_niche.py` + `engage_detailed(niche=...)`. Times are unchanged (3-5 / 2-4 / 3-5 min).
- Order: the poster's own `_back_to_feed()` first, then tap the target tab and prove it (`selected` flag, else the
  label; IG label proof also needs the Home signature gone; TT never taps blindly). Any failure runs the old
  `_back_to_feed()` again and logs it: a broken surface step never stops a post. One `browse_surface` info event per phase.
- Switches, all default OLD until the live proof passes: `upload_sandwich.browse_surface` / `browse_niche_skip` in the
  sitting JSON; env `ROBOTAPP_BROWSE_SURFACE` (`new`, `old`, or `instagram=reels,...`), `ROBOTAPP_BROWSE_NICHE_SKIP`;
  defaults in `browse_surface.py` (`DEFAULT_SURFACES`, `DEFAULT_NICHE_SKIP`). Env wins over JSON.
- Niche watching reads the OCR caption of the clip on screen (never `screen.elements()`: engage keeps u2 detached).
  Unknown brand or thin caption = a normal watch, no skip, no like. Likes (pre-browse 0-2) pass the S2 gate: niche clip,
  watched % (IG 70, TT 80, YT 75) of the estimated length, like gap, 15-write cap.
- A `--dry-run` sitting does NOT run the browse, and `robot_rehearsal.py` stops at "still warming up" for a brand in
  warmup. Hook for proof: `ROBOTAPP_BROWSE_IN_DRY_RUN=1` (default off) runs the browse around the dry post. Browse-only
  proof tool: `tools/browse_proof.py` (user 11 only, no writes, refuses 05:30-10:00 and a down VPN).
- `robotapp.cli --fake sitting` stops at the leak check/VPN preflight, so the fake sitting proof is the in-process
  `sitting.run` tests in `tests/test_browse_surface.py`.

## 2026-12-15: niche seed-and-feed landing ([NSF])
- Release candidate `8a450c6` over `d792dbd` passed the full offline suite (`python -I -S data/offline_pytest.py -ra --durations=10`, **1,298 passed, 0 failed, 0 skipped, 0 exclusions**) and the opt-in `ROBOTAPP_S11_GATE_REPAIRS=1` subset (**75 passed**). `nichebench --app all` rose from `2/9` to `9/9`. `ClipMaker` warmup telemetry landed separately at `76f6f28`.
- Keep `WarmupSpec.search_stream` (`--search-stream`, literal JSON bool `true` only), `ROBOTAPP_IG_LOOKALIKE_ROTATION=1`, `ROBOTAPP_S11_GATE_REPAIRS=1` (experimental first-post readers and YouTube title-only fallback), and `--sample-feed-niche` **off by default** until live-verified. Existing gate evidence still feeds `feed_niche` to ClipMaker.
- Transport identity (`robotapp/reconnect.py`) must fail closed when `adb devices -l` lacks model metadata (never bypass for test doubles; Infinix `X6815D` pinned, `SM-*` refused; cache only verified Wi-Fi transports). User 11 VPN recovery hit **0 VPN drops across 17 live probes** (`docs/vpn-user11-root-cause.md`); late recovery past 10 s fails closed, though individual relink/U2 calls can exceed 10 s.
- Live seeding passed on IG (`kobokanaeru`, `moonahoshinova`, 100% watch share) and TT (`suisei_hosimati_hololive`, `hololive_official`, 100% watch share; 5m probe cut watch #3 at 19.36 s), with `13/13` swipe retries recovered (`docs/niche-seed-feed-report.md`).
- Offline test isolation: `tests/conftest.py` isolates `LOCALAPPDATA` and `ROBOTAPP_DATA` per test so offline runs never collide with `PhoneLock` or production `data/`.
- Delegation verdict (`docs/nsf-land-ab-report.md`): default to `codex` `gpt-6.2-sol` (`reasoningEffort=medium`; `high` only for risky untested gate repairs); use `opencode` `deepseek-v4.1-flash` (`variant=max`) for read-only audits, docs, or narrowly scoped fixes with explicit red-green specs.

## 2026-12-15: post-land live verification pass ([NSF], `main` `713e47a`)
- Ran the 2 remaining daily-budget User 11 live probes on `Infinix_X6815D` (no writes, `0` VPN drops on both; **19/19** cumulative NSF live probes with `0` VPN drops). TikTok was already at `6/6` daily searches for `2026-12-15` in `data/sst-tmp/live_search_ledger.json` and was not run; IG and YT also reached `6/6` after these two probes (resets `2026-12-16 00:00 WIB`).
- **IG lookalike rotation (`ROBOTAPP_IG_LOOKALIKE_ROTATION=1`, `postland_ig_rot`)**: `seed_ok=False` (`0/1`, `70.5 s`), `feed_niche=1/14 (7.1%)` (up from `0/58` overnight), swipes `19` (`3` not moved, `2` recovered), `recent_seed_misses.json` absent. Root causes in `data/nichebench/20261215-134100-736516-instagram-postland_ig_rot/screen-0018..0022.json`: (1) `_open_seed_accounts` tapped the non-clickable `igds_prism_chip_label` `"Accounts"` without verifying `selected=True` or retrying its clickable chip parent `[272,275,508,371]`, leaving `"For you"` selected; (2) on `"For you"`, 5 lookalike rows sat above Reels, so scrolling once gave `rows=[]` on `page=1` and `_find_seed_account` exited before `page == 2 and rows` could write `recent_seed_misses.json`.
- **YT opt-in `--search-stream` (`postland_yt_stream`)**: `search_stream_ok=False` (`0/3`, `44.3 s`), `feed_niche=0/0` (`20` positions read), swipes `19` (`1` not moved, `1` recovered). Root causes in `data/nichebench/20261215-134516-895795-youtube-postland_yt_stream/screen-0026..0038.json`: (1) after `Search filters -> Type: Shorts`, YouTube rendered a 2x2 Litho grid (`[0,254,539,1172]`, `[541,254,1080,1172]`, `[0,1176,539,2142]`, `[541,1176,1080,2142]`) with `clickable=False`, empty `text`/`desc`/`resource_id`, and no top `"Shorts"` chip, so `video_grid` returned `None`; (2) `sample_probe_feed` read `20` Shorts whose Litho player nodes exposed no accessibility author/caption text, yielding `0/0`.
- Keep `ROBOTAPP_IG_LOOKALIKE_ROTATION` and `WarmupSpec.search_stream` **off by default** until those two live UI gaps are fixed and re-verified after the daily cap resets.

## Open follow-ups (not started)
- A watcher that keeps the phone on the laptop's Wi-Fi between jobs and reopens 5555 over USB.
- Upload-sandwich browse: the new surface is built but its default is OLD until the live proof (`tools/browse_proof.py`, see S5 entry). Then flip `DEFAULT_SURFACES` / `DEFAULT_NICHE_SKIP`. Check the morning window still fits.
- Run B for the 4 gates.
- Fix `YouTubeWarmup._video_cards` on `Videos`-only channels (`r3b_yt` `ahoyvtuber`).
- Fix IG `_open_seed_accounts` (tap clickable parent & verify `selected=True`) and `remember_miss` on `rows=[]` exit, plus YT `--search-stream` Litho 2x2 Shorts grid / `sample_probe_feed` Shorts OCR fallback; then re-run live verification (IG lookalike, YT seed & `--search-stream`, TT `>= 6m`) once the daily search cap resets (`2026-12-16 00:00 WIB`).
- Bound VPN recovery/UI read latency within the 10-second recovery window.

## 2026-12-16: 6-brand warmup plan (owner decisions)
- Proxy: no budget now. All US brands share the 1 New York proxy (`dbe4201d`). The owner accepts this risk. The first buy when money comes: a separate US IP for Une's 2 brands.
- The Indo brand uses User 0 on the home Wi-Fi (no proxy).
- Instagram has no Google sign-up, so it uses email + code. Une's Instagram uses his Gmail address. The robot reads the code from the Gmail notification in the space. TikTok gets "Continue with Google" for Une's Gmails. YouTube uses the Gmail.
- The phone has no SIM. If an app asks for a phone number, the robot stops and the owner does that step.
- All brands use one gaming edit style. `feat/edit-variety` stays unmerged.
- The owner wants Une's Instagram password to be his Gmail password. Suggested instead: a separate password in the Chameleon secret store, or at least 2-Step Verification on the Gmail.
- Open (asked 2026-12-16): one brand per space, or the `switch` command on a time slot (8 brands on 4 spaces); retire G2G, Speed, Timmy and vtubers from the phone; Indo brand hours (evening suggested, because 00:00-05:00 WIB is night in Indonesia).

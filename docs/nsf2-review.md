# NSF2 Deep Code Review (Ranked)

Reviewed branch: `explore/nsf2-integration` (`04ceb09`) vs `origin/main` (`f75e898`).
Diff scope: `33` code files (`robotapp/`, `tools/`), `+16,457 / -677` lines, `43+` test files (`2042 passed, 14 failed` in full pytest suite).
Review date: `2026-12-16 02:55 WIB`. Every finding below was verified directly in the source files.

> **For the PM:** Findings in Sections 1–4 are introduced by the NSF2 branches and tagged with their owning branch (`explore/nsf2-fixes`, `explore/niche-seed-feed-2`, `explore/nsf2-youtube`, or `explore/nsf2-robustness`). Section 5 lists pre-existing `main` safety holes found while auditing modified files. Section 6 lists verified dead code, Section 7 lists high-risk test gaps, and Section 8 confirms which hard guards remain intact.

---

## 1. CRITICAL (Must Fix Before Landing on `main`)

### C1. `U2Screen.tap_xy()` retries clicks on transport drop, creating a double-`Post` / double-`Share` / double-`Upload` risk across all three posters
- **Where:** `robotapp/ui.py:433-450, 562-598` (interacts with `robotapp/input_driver.py:322-356` and `robotapp/post/{tiktok,instagram,youtube}.py`)
- **Owner:** `explore/nsf2-fixes` (`746c217`) + `explore/nsf2-robustness`
- **Failure scenario:** All three posters press the final `Post` / `Share` / `Upload Short` button via `screen.tap()` -> `U2Screen.tap_xy()` after `journal.claim_press()` and `_latch_publish()`. In `ui.py:579-597`, if `jsonrpc.click` / `device.click` raises a transient error (`ReadTimeout`, `RemoteDisconnected`, `ConnectionReset`, `BrokenPipe`), `tap_xy()` calls `_rebind_u2()`, sleeps `0.5s`, and executes the click a second time. If the phone received the first tap before the reply dropped, the robot presses `Post` twice. Compounding this, `ui.py:573` catches bare `Exception` around `InputDriver.tap()` (which itself retries once on timeout/EOF) and falls back to `u2` click (which retries once) — allowing up to 4 taps from one `screen.tap(post_btn)` call.
- **Fix direction:** Never retry `tap_xy()` automatically by default (or add `allow_retry: bool = False`, never enabled for publish taps). Never swallow `OutsideWindow` / `NeedsHuman` / `SessionCutoff` when falling back from `InputDriver` to `u2`.

### C2. `WatchEvidence` stays hooked during post-seed `sample_probe_feed(..., watch_niche=True)`, corrupting `playback_evidence.json` and failing `nsf2_evidence.py`
- **Where:** `robotapp/warmup/nichebench.py:469-492, 2108, 2158, 2447-2451, 2472-2487, 2600-2617`; `tools/nsf2_evidence.py:297-300`; `tools/nsf2_metrics.py:135-144`
- **Owner:** `explore/nsf2-fixes` (`0a75160`) + `explore/niche-seed-feed-2`
- **Failure scenario:** `run_live()` calls `watch.score(result)` at line `2475` and freezes `watch.nsf2_metrics`, but never unhooks `WatchEvidence` from `driver.watch_slice_loop`, `driver.begin_item`, and `driver.emit`. Line `2478` then runs `sample_probe_feed(..., watch_niche=True)`. Every watched feed clip triggers `PlaybackProofObserver` (3 extra screencaps) and pushes `watch.pending`. The next clip's `begin_item` calls `flush_pending()` (`469-492`), appending `{"phase": "feed", "eligible": True, "is_niche": None, "seconds": spent}` into `watch.metric_events`. Line `2610-2612` writes the mutated `watch.metric_events` next to the frozen `watch.nsf2_metrics`. `tools/nsf2_evidence.py:297-300` recomputes metrics from `metric_events`, sees `_sig(stored) != _sig(claimed)`, raises `metrics_mismatch` (`INTEGRITY`), and zeroes `bucket_floor`. If a feed clip shares a `video_id` with a seed watch, `is_niche=None` also triggers the conflict veto in `nsf2_metrics.py:135-144` and erases the seed watch credit.

### C3. `tools/nsf2_evidence.py` `_backed_proof()` omits `creator_handle` and `niche_extract` signals, rejecting valid `WatchEvidence` credits as `unbacked_credit`
- **Where:** `tools/nsf2_evidence.py:150` vs `robotapp/warmup/nichebench.py:448-456, 535-545`
- **Owner:** `explore/niche-seed-feed-2`
- **Failure scenario:** `WatchEvidence` computes `niche_hit` via `creators.is_niche(start_state["niche_text"], "vtubers", creator_handle=identity[0])` (using `seed_handle:` and `niche_extract` audio/display-name/topic signals). `tools/nsf2_evidence.py:150` re-verifies only `is_niche(" ".join(ident), "vtubers")` without `creator_handle` or saved `niche_text`. Verified example: official YouTube seed `@IRyS` returns `True` in `WatchEvidence` (`is_niche("irys happy friday!", "vtubers", creator_handle="irys")`), but `False` in `nsf2_evidence.py:150`, flagging valid watches as `unbacked_credit` (`INTEGRITY` -> `bucket_floor = 0`).

### C4. Wall-clock `watch_s` credits VPN / Play-sheet stalls as watched video and takes a screencap before the first `check_environment()`
- **Where:** `robotapp/warmup/base.py:920, 935-956`
- **Owner:** `explore/nsf2-fixes` (`8baabc1`)
- **Failure scenario:** On real `AdbPhone`, `watch_slice_loop()` records `loop_t0 = self.clock()` (line `920`) and immediately after `self.check_environment()` (line `940`) credits `(self.clock() - loop_t0) - spent` to `spent`, `self.watch_s`, and `self.item["watched_s"]` (lines `941-944`). If VPN drops on slice 0 (`ensure_vpn` + `_resume_app_after_vpn` takes ~25–35s) or TikTok's Play sheet covers the screen, that non-video downtime is credited as full watch time, breaking out of the loop with 0 actual watch slices, returning `full=True`, and bypassing `can_write()`'s 70–80% `min_watch_pct_before_write` gate. Separately, lines `935-936` run `tracker.sample(0.0)` (`phone.screencap_bytes()`) before the first `check_environment()` at line `940`, bypassing `stop_file`, deadline, battery/heat, and VPN guards before touching the phone.

### C5. `PlaybackProofObserver.observe_watch()` permanently leaks `observed_sleep` onto `driver.sleep`
- **Where:** `robotapp/warmup/playback_proof.py:1093-1104, 1136-1143`
- **Owner:** `explore/niche-seed-feed-2`
- **Failure scenario:** Line `1140` restores `driver.sleep = base_sleep` in `finally:` after `watch_fn(seconds)`. Line `1142-1143` then calls `capture_middle()` whenever `middle_attempted` is `False` (for example on short clips where `LiveClipLengthTracker` ends the watch before `0.4 * initial_seconds`). Inside `capture_middle()`, line `1104`'s `finally:` sets `driver.sleep = observed_sleep`, and nothing ever restores `base_sleep` afterwards. Later watches stack nested `observed_sleep` closures onto `driver.sleep`.

### C6. `niche_writes.py` weakens warmup write guards for NON-`vtubers` brands (`engage_after_s`, Day-1 follow ban, `is_own_account`, 100% first-write probability)
- **Where:** `robotapp/warmup/niche_writes.py:101-193`; callers `robotapp/warmup/tiktok.py:1057-1069`, `robotapp/warmup/instagram.py:1220-1228`
- **Owner:** `explore/nsf2-fixes` (`c5ed7c2`, `8baabc1`)
- **Failure scenario:** TikTok and Instagram call `maybe_like_current_niche_item()` and `maybe_follow_inline_niche_creator()` on every `full_watch` for **all** brands, not just `vtubers`:
  1. Neither helper checks `driver.watch_s >= worker.spec.engage_after_s` (180s warm-in). Non-`vtubers` brands like and follow on their very first ~25s seed clip.
  2. `maybe_follow_inline_niche_creator()` has no `day_index <= 1 and not is_vtubers_test_brand()` check (unlike profile follows at `tiktok.py:1122`, `instagram.py:1259`). Non-`vtubers` brands can follow inline on Day 1.
  3. `maybe_like_current_niche_item()` never checks `is_own_account`, risking self-likes on a brand's own clip.
  4. When `driver.likes == 0` / `count_done == 0`, lines `116` and `171` bypass `rng.random() >= prob` for all brands, deterministically front-loading writes at session start.
  5. **YouTube parity gap:** `youtube.py` never imports or calls `niche_writes` anywhere despite `niche_writes.py` implementing YouTube support and `nichebench.py:2394` setting `likes=10, subscribes=3` for YouTube `--allow-writes` probes.

### C7. Off-limits brand (`GTA 6 Clips` / `a71775cde9e44208b00c71b2be00fdce` / `gta6`) leaks through `creators.py` matchers
- **Where:** `robotapp/warmup/creators.py:455-469, 476-486, 601-653`; `robotapp/warmup/feed_enrich.py:542-595`
- **Owner:** `explore/niche-seed-feed-2` (`33a39d3`, `da75aa3`)
- **Failure scenario:** `_brand_entry()` returns `None` for off-limits brands (same as unknown brands) and does not check `"gta6"` / `"gta 6"` / `"grand theft auto"`. `niche_terms()` then returns `extra_keywords` at line `486`, and `niche_reason()` checks `learned_handles` (line `621`) and `ocr_text` against `extra` (line `627`). Verified: `creators.niche_reason("gta6 trailer", "a71775cde9e44208b00c71b2be00fdce", extra_keywords=["gta6"])` returns `"kw:gta6"` (`is_niche == True`). `WarmupSessionDriver.is_niche_text()` always passes `self.spec.niche_keywords`.

### C8. `feed_enrich.py` is blind to `com.android.systemui:` overlays on live `U2Screen` and taps ads / LIVE / non-player screens before ad checks run
- **Where:** `robotapp/warmup/feed_enrich.py:30-75, 135-166, 561, 651-715`; callers `robotapp/warmup/instagram.py:1451, 1459-1488`, `robotapp/warmup/tiktok.py:1348, 1352-1394`
- **Owner:** `explore/niche-seed-feed-2` (`96fcbb2`, `36d0bf6`)
- **Failure scenario:**
  1. Line `561` computes `raw_els = list(getattr(screen, "current", None) or elements)`. Neither `U2Screen` nor `VisionScreen` has a `.current` attribute, and both `instagram.py:1462` and `tiktok.py:1355` pass pre-filtered `app_els = filter_app_elements(els)` (which already stripped all `com.android.systemui:` banners and nav buttons). Thus `point_is_safe_to_tap()` is completely blind to SystemUI heads-up banners in production.
  2. TikTok and Instagram call `enrich_feed_niche()` *before* checking Sponsored/Ad/LIVE (`instagram.py:1482`, `tiktok.py:1377, 1389`), and `enrich_feed_niche()` never checks `_has_ad_or_search()` or `is_real_video_player()` before Step 2's tap (only after). `_element_is_forbidden_control` also omits `"Sponsored"`, `"Shop now"`, `"Learn more"`, `"Install"`, `"Buy now"`, `"Open link"`, `"TikTok Shop"`, `"Bookmark"`, `"Use template"`, `"Remix"`, and `"Watch LIVE"`. A Sponsored ad or LIVE preview with `"…more"` gets tapped directly into an ad/shop/browser/LIVE room.

### C9. Live `ProbeDriver` writes into production `data/learned_creators.json`, and `_read_store()` silently wipes the file on read/JSON error
- **Where:** `robotapp/warmup/learned_creators.py:62-74, 170-225`; `robotapp/warmup/nichebench.py:1721`; `robotapp/warmup/base.py:378-382`
- **Owner:** `explore/niche-seed-feed-2` (`33a39d3`, `966f988`)
- **Failure scenario:**
  1. `ProbeDriver.__init__` (`nichebench.py:1721`) sets `kwargs.setdefault("learned_creators_path", None)` intending to disable persistence, but `WarmupSessionDriver.__init__` (`base.py:378-382`) interprets `None` on real `AdbPhone` (with `test_mode=False`) as `DEFAULT_LEARNED_CREATORS_PATH`. Every live probe therefore reads and mutates the production `data/learned_creators.json`.
  2. `_read_store()` (`learned_creators.py:62-74`) catches `(OSError, UnicodeDecodeError, ValueError)` and returns `_empty_store()`. On a transient Windows `PermissionError` or JSON edit typo, `observe_matched_clip()` writes `_empty_store()` plus 1 entry via `_write_store()`, permanently destroying all approved and human-rejected handles.

### C10. Swallowed control-stop exceptions (`OutsideWindow`, `NeedsHuman`, `SessionCutoff`, `AdbLinkLostError`, `LockHeld`) across `base.py`, `tiktok.py`, `ui.py`, and `youtube.py`
- **Where:**
  - `robotapp/warmup/tiktok.py:348-359` (`except (TimeoutError, ScreenTimeout, RuntimeError)` swallows `SessionCutoff("search_guard")`, `OutsideWindow`, `NeedsHuman`, `AdbLinkLostError` — all inherit `RuntimeError` — and executes raw `adb shell input text` directly)
  - `robotapp/warmup/base.py:747-750` (`phone.battery()` catches bare `Exception`, swallowing `OutsideWindow` and `AdbLinkLostError`), `894-899` (`submit_search` `tap_xy` swallows hard stops and falls through to `keyevent 66`), `1116-1120` (`_feed_fingerprint` swallows hard stops and reports `moved=True`)
  - `robotapp/ui.py:502-506` (`_read_elements_once` only re-raises on `getattr(exc, "reason_code", "")`, which is absent on `OutsideWindow`, `LockHeld`, `NeedsHuman`, `NonRecoverableStop`, and `AdbLinkLostError` — so attempt 0 triggers `_rebind_u2()` + `sleep(2.0)` + retry)
  - `robotapp/warmup/youtube.py:299-301, 341-345, 647, 2803, 2947` (`except RuntimeError` / `except Exception` around `screen.elements(force_ocr=True)` swallows `GuardedScreen` thermal/window/CAPTCHA stops)
- **Owner:** `explore/nsf2-fixes` (`ui.py`), `explore/niche-seed-feed-2` (`youtube.py`), `explore/nsf2-robustness` (shared transport/guard layer), and pre-existing `main` (`tiktok.py:350`, `base.py:748,897,1118`)

### C11. YouTube `_recover_blank_shorts_grid_and_watch()` gets ZERO verified credit under real `WatchEvidence` (missing `seed_profile` + double watch events)
- **Where:** `robotapp/warmup/youtube.py:686-903` (lines `850-867, 884-890`) & `robotapp/warmup/youtube_route.py:497-796` vs `robotapp/warmup/nichebench.py:661-796`
- **Owner:** `explore/niche-seed-feed-2` (`069e088`) + `explore/nsf2-youtube`
- **Failure scenario:** Blank-grid recovery never emits `{"t": "seed_profile", ...}`, then lines `850-867` emit **both** `seed_watch` and `search_stream_item` for the same clip. Under real `WatchEvidence`, `seed_watch` fails profile attribution (`active_profile` and `opened_allowed` are unset), logs an ineligible seed watch, and clears `self.pending = None`; `search_stream_item` then sees `pending is None` and logs an unverified search-stream watch. Continuation into `_watch_seed_channel_long_session` (`line 884`) fails attribution for the same reason. Result: 0 verified watches and 2 poisoned failures per real watch.

### C12. `YouTubeWarmup.run()` never verifies `spec.account_handle` against the signed-in channel
- **Where:** `robotapp/warmup/youtube.py:228-232, 302-348`
- **Owner:** `explore/nsf2-youtube` / `explore/nsf2-robustness` (pre-existing gap in production `cmd_warmup`, outside `probe_device.verify_probe_account`)
- **Failure scenario:** `_read_you_channel_and_handle()` only uses `spec.account_handle` to decide whether to run OCR; it never compares the read handle against `spec.account_handle` or raises `NonRecoverableStop(kind="logged_out")`. If User 0 or a secondary space is signed into the wrong Google/YouTube account, `YouTubeWarmup.run()` proceeds to edit profile, search, watch, like, comment, and subscribe on the wrong account. (Also `instagram.py:207` skips strict check when `handle is None` even on `spec.user == 0`.)

---

## 2. HIGH (Bugs, Guard Holes, Loosened Gates & Integration Breaks)

### H1. Broad `vtubers` false-hit regressions in `creators.py`
- **Where:** `robotapp/warmup/creators.py:87, 152, 155, 162, 177-187, 269, 500-537, 544-555, 582-597`
- **Owner:** `explore/niche-seed-feed-2` (`33a39d3`, `47611d0`, `4ae1663`)
- **Verified false hits (`is_niche(..., "vtubers") == True`):**
  - Unanchored `fan_handle_patterns` (`L179, 181`): `stickerholo_id`, `kafeniji_id`, `3dholo_pro`, `myholo.ch`; also `#holofan` (3D hologram fan), `#holoedit` (CapCut), `#holocut` (vinyl), `#nijilive` (Love Live Nijigasaki).
  - Ambiguous keywords/compound roots (`L87, 152, 155, 162`): `"mikeneko"` (Japanese for calico cat -> `#mikeneko`), `"takamori"` (Japanese surname/town), `"holo"` (`#holo_foil`, `holo.taco` — `normalize_niche_text` splits `_`/`.` into spaces).
  - Everyday `cooccur_groups` (`L183-187`): `"Raden naik Honda Mio di Bandung"` (`mio+raden`), `"Vestito mio a polka dot"` (`mio+polka`), `"Gundam Suisei no Majo Mio edit"` (`mio+suisei`), `"okayu and choco korone bread"` (`korone+okayu`), `"Lamy fountain pen with raden lacquer"` (`lamy+raden`), `"Kiara wearing bijou jewelry #INA"` (`bijou+ina+kiara`), `"Skateboarding ollie with my dog Kaela"` (`kaela+ollie`), `"One Piece Gura Gura no Mi vs Mumei edit"` (`gura+mumei`).
  - Cross-platform `_seed_handle_set` (`L500-513, 615`): pools YT/IG/TT handles without platform filtering, so YT-only `@IRyS` matches unrelated IG/TT `@irys`.
  - Amplification: `WarmupSessionDriver.observe_niche_clip` (`base.py:511-533`) promotes any creator with 3 static hits into `learned_creators.json`.

### H2. Multi-app extraction contamination & ownership bypasses in `niche_extract.py`
- **Where:** `robotapp/warmup/niche_extract.py:13, 15-26, 132-152, 282-316, 423-466, 513-555`
- **Owner:** `explore/niche-seed-feed-2` (`d5c1cc7`, `084f69c`, `4ae1663`)
- **Verified failures:**
  1. IG `"Followed by kobokanaeru"` / `"Liked by ..."` at `x1=120..180` (next to avatar) passes `0.10w..0.28w` and leaks into `sig.audio`.
  2. IG has no audio ownership check (`"kobokanaeru · Original audio"` on an unrelated cooking Reel matches), and the topic-pill sweep (`L297-316`) misses `"Commented by"`, `"Shared by"`, `"Remix with"`, `"Ask Meta AI"`, `"Made with CapCut"`, `"Paid promotion"`.
  3. TikTok `_tt_sound_owned_by_creator` fails OPEN when `:id/title` is blank (`if not raw_title: return True`, `L135-136`) and accepts 3-char prefix matches (`"Anya"` -> `"anyamelfissa"`, `"Gigi"` -> `"gigimurin"`, `L148-151`).
  4. TikTok `:id/psc` without `" by "` (or spaced owner) leaves `psc_is_original=False` and appends to `sig.audio` (`L447`); `:id/ptm` with `"Contains: original sound - ..."` or localized `"suara asli - ..."` sets `ptm_is_original=False` and bypasses ownership (`L452`).
  5. YouTube `vision:ocr` loop (`L513-545`) never skips `resource_id == "vision:ocr"`, leaking OCR text like `"Credit @kobokanaeru"` into `sig.handles` (`seed_handle:`) and `"Follow @hololive_fan"` into `sig.extra` / `sig.text` despite the comment at `L547`.

### H3. `U2Screen._rebind_u2()` + `_sync_serial()` pins dead devices permanently and swallows `relink()` stops
- **Where:** `robotapp/ui.py:298-325, 452-488`
- **Owner:** `explore/nsf2-fixes` (`746c217`) + `explore/nsf2-robustness`
- **Failure scenario:** `_sync_serial()` overwrites `self.serial = live` (`L303`) *before* `_attach(u2, live)` (`L316`). If `_attach` fails (`L321`), `self.device` stays bound to the dead transport while `self.serial == live`. `_rebind_u2()` (`L462`) sees `live != prev_serial`, returns `True` on failure, and future `_sync_serial()` calls see `live == self.serial` and never rebind again. Also `L456-459` swallows `OutsideWindow` / `SessionCutoff` from `relink()`, ignores `relink() == False`, and attaches `u2` without `self.guard.check(...)`.

### H4. `AdbPhone.start_app()` silently returns failed/empty `am start` output as success and swallows hard stops
- **Where:** `robotapp/adb.py:1044-1052, 1089-1146`
- **Owner:** `explore/niche-seed-feed-2` (`71d4ae0`, `335a6b2`) + `explore/nsf2-robustness`
- **Failure scenario:** On the normal path (`verified_installed_cold == False`, `L1118-1129`), `am start` catches `AdbError` into `out = ""`, fails `_am_start_ok(out)`, and hits `if not verified_installed_cold: return out` (`L1128`), returning empty/error output as success. Cached-component launch (`L1044-1052`) swallows `AdbLinkLostError`/`OutsideWindow` and misses `"unable to resolve"`, `"not running"`, `"securityexception"`, and `""`. Resolve loop (`L1090-1095`) runs `pm install-existing --user {user}` even for `user == 0` and swallows `OutsideWindow`.

### H5. Stale pre-watch `elements` tapped by `niche_writes.py` (in `tiktok.py`, `instagram.py`, and `sample_probe_feed`)
- **Where:** `robotapp/warmup/niche_writes.py:121-136, 175-184`; `robotapp/warmup/tiktok.py:1065`, `robotapp/warmup/instagram.py:1226`, `robotapp/warmup/nichebench.py:2055, 2141-2152`
- **Owner:** `explore/nsf2-fixes` (`c5ed7c2`, `8baabc1`)
- **Failure scenario:** Callers pass `elements` captured 15–60s earlier (before `watch_niche_item`, or `pre_expand_els` from `feed_enrich`). Because `niche_writes` re-reads the screen only when `btn is None` (and line `177` skips re-read entirely when `elements` is non-empty), it taps stale coordinates without re-verifying player state, creator identity, or `check_environment(fresh_els)`. If the feed advanced or a popup appeared, it taps Like/Follow on the wrong clip (or a popup) while logging the old `target_id`.

### H6. `parse_ui_clip_len_s()` false-matches normal captions containing `"of <N> seconds/minutes/hours"`
- **Where:** `robotapp/warmup/clip_length.py:21, 37-60`; `robotapp/warmup/base.py:978-979`
- **Owner:** `explore/nsf2-fixes` (`b559bb6`)
- **Failure scenario:** `_SEEK_WORDS_OF_RE` matches bare `\bof\s+...` without requiring leading elapsed time, and `base.py:978` passes **all** element texts (including captions/comments). `"Best of 5 seconds"` on a 45s video returns `(5.0, "ui")`, disables `LiveClipLengthTracker`, watches only 3.5–6.5s, and unlocks `can_write()` at ~12% progress; `"Highlight of 10 minutes"` on a 15s Short stalls for `180s`.

### H7. `LiveClipLengthTracker` timestamps before slow `screencap_bytes()` / `elements()` calls, underestimating TikTok `:id/vxb` duration ~2x
- **Where:** `robotapp/warmup/clip_length.py:231-240, 262, 269-271, 336-386`
- **Owner:** `explore/nsf2-fixes` (`8baabc1`)
- **Failure scenario:** `__init__` stamps pre-captured `init_ms` (from elements read 1–4s earlier) with `clock()`, and `sample()` stamps `now_t` *before* `screencap_bytes()` (1–2.5s) and `screen.elements()` (1–3s). On a 45s TikTok clip, real elapsed playback is ~5.5s while `dt_first` reads ~2.5s -> `est ≈ 20.5s`, stopping watch at ~15s (~33% of clip) while reporting `>=70%`. Also when `init_ms == 0.0`, `last_tt_progress` permanently forces `skip_screencap = True` (`L271`), disabling visual-loop fallback if `:id/vxb` stays 0 or disappears.

### H8. `extract_player_time_s()` always returns `None` on real YouTube Shorts, misparses commas, and `evaluate_playback_proof()` false-rejects looping clips
- **Where:** `robotapp/warmup/playback_proof.py:87-90, 257-282, 834-836, 871-872`
- **Owner:** `explore/niche-seed-feed-2` + `explore/nsf2-youtube`
- **Failure scenario:** Line `272` requires `is_time_control` (`rid` in `_TIME_ID_HINTS`) for `_TIME_WORDS_RE`. On real Infinix YouTube Shorts (`tests/fixtures/warmup_search/yt_shorts_live.xml:195-196`), the `SeekBar` with `"0 minutes 30 seconds of 2 minutes 10 seconds"` has `resource_id=""`, so `extract_player_time_s()` always returns `None` (disabling `player_time_stalled`). `_TIME_WORDS_RE` also drops `"1 minute, "` when a comma is present, and `end_time_s > start_time_s` (`L836, 871`) has no wraparound allowance for a looping short clip (watching 95% of a 12s Short from `t=2s` ends at `1.4s <= 2.0s` -> false `player_time_stalled`).

### H9. Post-seed `sample_probe_feed` deadline overrun (`window_cutoff`) or caption-expand `write_guard` retroactively fails an already-passed seed probe
- **Where:** `robotapp/warmup/nichebench.py:2104, 2459-2493, 2560-2561`
- **Owner:** `explore/nsf2-fixes` (`0a75160`) + `explore/nsf2-youtube` (`591acc2`)
- **Failure scenario:** Seed phase catches `window_cutoff` at `seed_wall_deadline` (`2459-2471`), but `sample_probe_feed(..., watch_niche=True)` has no `window_cutoff` guard and only `watch_reserve_s = 6.0` on IG/TT (`2104`) while running `enrich_feed_niche` + `WatchEvidence` 3-crop captures. Crossing `deadline` or tripping `GuardedScreen` `write_guard` on an expand/collapse tap jumps to line `2488`, sets `reason`, and flips `result.passed = False` / `seed_ok = False`.

### H10. YouTube `non_niche_skips` shadows drift recovery and aborts the whole channel on off-niche drift
- **Where:** `robotapp/warmup/youtube.py:782-816, 1804-1838`
- **Owner:** `explore/nsf2-youtube` (`591acc2`, `d57542e`) + `explore/niche-seed-feed-2` (`6945a37`)
- **Failure scenario:** `not creators.is_niche(...)` runs *before* `is_ad` and `not is_creator` checks. On off-creator off-niche drift, `non_niche_skips` eats 6 swipes instead of leaving at 2 via `seed_drift`, then sets `budget_exhausted = True; break` (`L1810`, aborting the entire channel instead of returning to the Shorts tab). In `_recover_blank_shorts_grid_and_watch`, line `789` returns `False` immediately — throwing away already-watched clips and emitting a bogus `emit_search(query, ok=False)` after `ok=True` (`L848`, `L1381`).

### H11. Stale-screen metadata leak across ALL THREE feed loops when creator changes mid-watch
- **Where:** `robotapp/warmup/tiktok.py:1437-1453`, `robotapp/warmup/instagram.py:1541-1558`, `robotapp/warmup/youtube.py:2241-2254`
- **Owner:** `explore/niche-seed-feed-2` (`36d0bf6`)
- **Failure scenario:** When `same_creator` is `False` (video advanced mid-watch to a different off-niche creator whose `f_caption` is empty), `caption = f_sig.caption or f_caption or caption` still falls back to the previous clip's niche `caption`. That leaks the old niche caption onto the new off-niche creator, poisoning `learned_creators.json` and triggering `_maybe_engage` on an off-niche video. When `f_creator` is empty (popup/overlay), `same_creator` is `True` with no `check_environment(fresh_els)` or `is_real_video_player` check before engagement.

### H12. `PhoneLock` 30-minute lease expires mid-run on daytime `--vtubers-build-probe --minutes > 30`
- **Where:** `robotapp/warmup/nichebench.py:2194, 2220, 2240, 2658`; `robotapp/window.py:459, 493`
- **Owner:** `explore/niche-seed-feed-2` + `explore/nsf2-robustness`
- **Failure scenario:** `--vtubers-build-probe` lifts the 6-minute cap without passing `until=` to `lock.acquire()`. After 10:00 WIB, `PhoneLock` sets `until = now + 30m`. Any probe over 30m becomes stale while actively driving User 11, letting another job steal the lock and failing cleanup with `cleanup_error`.

### H13. `out.mkdir()` runs before `lock.acquire()`, letting queued/rejected runs break an active run's audit (`reservation_out_of_run`)
- **Where:** `robotapp/warmup/nichebench.py:2218-2219, 2240, 2614-2619`; `tools/nsf2_evidence.py:351-352, 458-460`
- **Owner:** `explore/niche-seed-feed-2`
- **Failure scenario:** A second probe invoked while Probe A holds `PhoneLock` creates a timestamped run dir before failing `LockHeld`, and writes a failed `vtubers_build_probe: True` `report.json`. `nsf2_evidence.py:459` truncates Probe A's end window to Probe B's timestamp, flagging Probe A's later search reservations as `reservation_out_of_run` (`INTEGRITY`) and consuming a slot in the 3-run streak window.

### H14. `probe_device.py` and `probe_recovery.py` cleanup / hardware-pin gaps (User 11 stop unverified before TZ restore; USB probe skips `guard.check` and `verify_hardware_identity`)
- **Where:** `robotapp/warmup/probe_recovery.py:349-356`; `robotapp/warmup/probe_device.py:744-798`; `robotapp/warmup/nichebench.py:1819-1820, 2282, 2294-2304`
- **Owner:** `explore/niche-seed-feed-2` + `explore/nsf2-robustness`
- **Failure scenarios:**
  1. `recover_probe_cleanup()` (`probe_recovery.py:351-355`) calls `phone.stop_user(11)` once without polling `phone.users()` to verify User 11 stopped before `timezone.set_zone(..., JAKARTA)` (12h TZ jump while User 11 can still be running).
  2. Non-build-probe `cleanup_probe()` (`nichebench.py:1819-1820`) runs `phone.stop_user(11)` even if `return_owner()` failed, and plain `--live` uses unpinned `select_serial` + stock `AdbPhone` (mutating shared `RobotApp/data/transports.json`).
  3. `open_pinned_usb_phone()` (`probe_device.py:744-798`, used for USB `--vtubers-build-probe` without `--verified-mdns`) skips `guard.check()`, skips `verify_hardware_identity()`, and leaves `verify_identity_on_relink=False`.

### H15. Instagram `_maybe_follow_seed_creator()` backs out of the Reels viewer early when `verified_count < target`
- **Where:** `robotapp/warmup/instagram.py:1229-1255`
- **Owner:** `explore/nsf2-fixes` + `explore/niche-seed-feed-2`
- **Failure scenario:** Line `1236` triggers `_maybe_follow_seed_creator(handle)` on `raw_full_watches + 1 >= target` *before* calling `record_full_watch()` (`L1245`). If any earlier watch failed playback proof (`verified_count < target`), `_maybe_follow_seed_creator` presses Back to the Profile page, `finished` is `False`, line `1254` calls `swipe_next_feed_item()` on the Profile page, and the loop aborts early.

### H16. YouTube `_subscribe_seed_channel()` runs after `driver.end_item()`, tripping `GuardedScreen` `write_guard`
- **Where:** `robotapp/warmup/youtube.py:1997-2011, 2061-2075`
- **Owner:** `explore/nsf2-youtube` / `main`
- **Failure scenario:** `finally: self.driver.end_item()` (`L2008`) clears `driver.item = None` before line `2011` calls `_subscribe_seed_channel()`. Under `GuardedScreen(allow_writes=True)`, `safe_tap(sub_btn)` calls `driver.can_write("subscribe")`, sees `self.item is None` (`base.py:697`), and aborts with `SessionCutoff("write_guard")`.

### H17. YouTube `youtube_route.py` breaks blank-Litho Shorts verification and fails to match 22/34 VTuber channels on Shorts shelves
- **Where:** `robotapp/warmup/youtube_route.py:311, 340-342, 488, 526-528`
- **Owner:** `explore/niche-seed-feed-2` (`069e088`) + `explore/nsf2-youtube`
- **Failure scenarios:**
  1. `_verify_shorts_player_post_state` (`L488`) calls `worker._seed_playing(cur, shorts=True)` instead of `worker._ensure_shorts_playing(cur)`, failing with `no_verified_player` on blank-Litho Shorts before OCR can run.
  2. `_match_authorized_shorts_shelf_handle` (`L311`) splits on `-`, breaking hyphenated titles (`hololive-EN`, `hololive-ID`, `hololive ホロライブ - VTuber Group`) and rejecting 22 of 34 VTuber channels.
  3. `_has_results_ad` (`L340-342`) rejects the entire results screen if any ad card or title containing `"download"`/`"install"`/`"sponsored"` appears inside `:id/results`, making per-card `sp_boxes` filtering dead.

### H18. YouTube `_run_search_stream()` falls through to unclickable blank Litho tiles under `GuardedScreen` + brittle `sys.modules` check
- **Where:** `robotapp/warmup/youtube.py:681-684, 910, 921-931`; `robotapp/warmup/youtube_route.py:235-239`
- **Owner:** `explore/niche-seed-feed-2` (`069e088`) + `explore/nsf2-youtube`
- **Failure scenario:** If even one clickable labeled element (header/filter row) sits inside `:id/results`, `is_blank_litho_shorts_grid()` returns `False`, falling through to `_litho_shorts_grid_tiles()` which yields unclickable blank tiles and trips `GuardedScreen.tap_xy` (`SessionCutoff("write_guard")`). Also `_uses_guarded_screen()` (`L681-684`) uses `sys.modules["robotapp.warmup.nichebench"].GuardedScreen` identity, which broke 3 tests in the full pytest run after `tests/test_nsf2_cleanup_integration.py:57` called `importlib.reload(bench)`.

### H19. `search_stream.py` bugs: mid-player ad/live/photo skips `press_back()` and aborts; `creator_stems` marks entire `"hololive"` grid watched after 1 clip
- **Where:** `robotapp/warmup/search_stream.py:251-253, 268-280, 302-313`
- **Owner:** `explore/nsf2-fixes` (`86e0be6`, `746c217`) + `explore/niche-seed-feed-2`
- **Failure scenarios:**
  1. After watching 1+ clips, swiping onto an ad, photo carousel, live preview, or loading spinner sets `playing=False` and breaks while still inside the player; line `302` assumes the grid tile failed to open, skips `press_back()`, reads `None` from `read_grid()`, and aborts `run_search_stream`.
  2. For `@hololive_official` / `@hololive`, `creator_stems` contains `"hololive"` (`L270-272`), so lines `274-280` mark every tile mentioning `"hololive"` as watched after 1 video — exhausting the entire default `"hololive"` grid immediately.

### H20. `feed_enrich.py` production issues: IG Step 1 settle defeated, triple OCR per YT Short, 45s+ OCR stall, `ScreenTimeout` swallowed, unsafe collapse
- **Where:** `robotapp/warmup/feed_enrich.py:21-29, 345, 440-513, 600-609, 676-713, 719`; `robotapp/warmup/instagram.py:1899-1905`; `robotapp/warmup/youtube.py:2166, 2180, 2242`; `robotapp/vision_screen.py:149-187`
- **Owner:** `explore/niche-seed-feed-2` (`96fcbb2`, `36d0bf6`) + `explore/nsf2-youtube`
- **Failure scenarios:**
  1. On unhydrated IG Reels, `InstagramWarmup._extract_meta()` returns `inline_follow_button`'s display name as `caption`, making `not sig.caption` (`feed_enrich.py:606`) `False` and defeating Step 1 zero-tap settle.
  2. `youtube.py:2166` runs OCR #1 (and discards `ocr_els`), `feed_enrich.py:345` runs OCR #2 on 100% of unmatched YT Shorts, and `youtube.py:2242` runs OCR #3 (discarding `ocr_els` again so `observe_organic_feed_item` drops blank-Litho Shorts).
  3. `capture_frame_adb()` can block up to `3 x 15s = 45s` without `guard.check()`, `_FATAL_STOP` excludes `ScreenTimeout`, and `feed_enrich` runs no `check_environment()` (`detect_non_recoverable`) before `_recover_if_left_player` sends `press_back()`.
  4. TikTok inline `Hide` (`L454`) mis-taps `"Hide | See original"` and wrapped `"...\nHide"`; IG scrim collapse (`L475-478`) taps `(0.50w, 0.24h)` even if no caption sheet opened; neither collapse verifies player state; and `not _same_creator` (`L676`) has no recovery branch.

### H21. `learned_creators.py` brand-key fragmentation (`a3fbbea9` vs `vtubers`), off-limits variants, display-name pollution, and race/temp-file bugs
- **Where:** `robotapp/warmup/learned_creators.py:39-55, 77-81, 154-224`
- **Owner:** `explore/niche-seed-feed-2` (`33a39d3`, `da75aa3`)
- **Failure scenario:** `_brand_key()` maps `"a3fbbea9b9fb493bb1473577aa94ad95"` -> `"a3fbbea9"` but `"vtubers"` -> `"vtubers"`, splitting buckets so a handle in `brands["a3fbbea9"]["rejected"]` is not blocked when callers pass `"vtubers"`. `_is_off_limits_brand()` misses `"gta_6"`, `"gta-6"`, `"gtavi"`, `"gta vi"`, and non-8/32-char UUID prefixes. `norm_handle` keeps spaces so display names (`"Anime Clips Daily"`) pollute approved handles, and no file lock guards read-modify-write (with PID-only `.tmp` filename colliding across threads).

### H22. Organic feed selection bias inflates `feed_niche` hit rate, and `organic_feed.py` drops pure-CJK/JP/KR creators
- **Where:** `robotapp/warmup/nichebench.py:2065-2069`, `robotapp/warmup/first_post.py:229-233, 265-269`; `robotapp/warmup/organic_feed.py:63, 211-224`
- **Owner:** `explore/niche-seed-feed-2` (`d5c1cc7`)
- **Failure scenarios:**
  1. `effective_caption = caption or ((sig.display_name or sig.audio or sig.search_topic) if reason else "")` admits captionless niche clips into `feed_hits` and `feed_total` while dropping identical captionless off-niche clips from `feed_total`, biasing `feed_niche` upward.
  2. `organic_feed._is_valid_creator()` requires ASCII `[A-Za-z0-9]` (`L218`), dropping all pure-CJK/JP/KR creators (e.g. `"ホロライブ切り抜き"`, `"兎田ぺこら"`, `"미어캣족장"`).

### H23. Loosened / conflicting `is_real_video_player` gates and `FROZEN_VTUBERS_SHA256` drift
- **Where:** `robotapp/warmup/seed_steer.py:429-432, 491-599`; `robotapp/warmup/seedbench.py:20-305, 329-336`
- **Owner:** `explore/niche-seed-feed-2` (`47611d0`, `ff58eb5`)
- **Details:**
  1. `is_real_video_player("instagram")` accepts paused/loading/photo/live Reels because `clips_viewer_container` always exposes `"Double tap to play or pause"`; YouTube `_AD_LABEL` is `^`-anchored (misses multiline `"Brand\nAd"`) and omits `"learn more"`/`"install now"`/`"download now"`; TikTok rejects bare `"live"` even when TikTok's top navigation bar exposes a `"LIVE"` tab.
  2. `FROZEN_VTUBERS_SHA256` expanded from 7 baseline terms (`cb07e085...`) to 272 terms (`8b57d8da...`) and still does not pin `compound_roots`, `fan_handle_patterns`, `cooccur_groups`, `_OCR_CONFUSABLE_ROOTS`, or `_seed_handle_set` used by `creators.is_niche()`.

### H24. `norm_handle` keeps Unicode bidi (`Cf`) and `\ufffc`, breaking `is_own_account`, `handle_verified_for_vtubers`, and seed matching
- **Where:** `robotapp/warmup/plan.py:95-111`; `robotapp/warmup/organic_feed.py:163`
- **Owner:** `explore/niche-seed-feed-2` / `main`
- **Failure scenario:** `norm_handle("\u200e@vtubersclips70\u2069")` fails `lstrip("@")`, and `norm_handle("@hololive_official\ufffc")` keeps TikTok's verified-badge `\ufffc`, bypassing `is_own_account()` and dropping verified handles in `organic_feed.py` and `creators.py`. Also `tiktok.py:1225, 1396`, `instagram.py:1490`, and `youtube.py:1015` check `own_handles` without merging `spec.account_handle`.

### H25. `_check_capture_guards` and passive `check_environment()` miss `ChallengeActivity` / checkpoint overlays
- **Where:** `robotapp/warmup/playback_proof.py:518-612`; `robotapp/warmup/base.py:763-767`
- **Owner:** `explore/niche-seed-feed-2`
- **Failure scenario:** `_check_capture_guards` calls `_run_driver_guard_readonly(driver)` with `elements=None` and checks only package name (`fore_app()`). Because IG/TT `ChallengeActivity` shares the app package name, `capture_central_crop()` captures and saves a PNG crop of the challenge/2FA screen before `read_state_safe()` runs `detect_non_recoverable`.

### H26. `NSF2_MAX_START_C=nan` disables startup heat guard; `run_seed_phase` ignores `spec.niche_searches == 1` on `<=6 min` vtubers probes; TikTok seed loop taps past `must_finish_by`
- **Where:** `robotapp/warmup/nichebench.py:2307-2309`; `robotapp/warmup/seed_steer.py:318-342`; `robotapp/warmup/tiktok.py:937-947`
- **Owner:** `explore/niche-seed-feed-2` (`e47af7a`) + `explore/nsf2-fixes` (`b559bb6`, `8baabc1`)
- **Details:**
  1. `min(float("nan"), 44.0)` returns `nan` in Python, so `battery.temperature_c >= max_start_c` is always `False`.
  2. On `<=6 min` vtubers build probes (`nsf2_long_session=False`, `niche_searches=1`), `_vtubers_build_probe_exempt` bypasses `live_search_allowed()`, so if target 0 fails, `run_seed_phase` loops up to 22 live searches.
  3. `tiktok.py:938` checks `clock() >= eff_deadline` with zero buffer before `safe_tap(tile)` + `sleep(2.0)`, causing `test_normal_seed_phase_respects_tight_must_finish_by_hard_deadline` to crash with `SessionCutoff("window_cutoff")`.

### H27. Stale `_last_feed_fp` and incomplete volatile seekbar filters break stuck-swipe detection
- **Where:** `robotapp/warmup/base.py:1082, 1110-1128`
- **Owner:** `explore/nsf2-youtube` (`d57542e`) + `explore/nsf2-fixes` (`86e0be6`)
- **Failure scenario:** `swipe_next_feed_item()` reuses `_last_feed_fp` from the previous swipe (`L1082`), so caption expansion or tapping Like makes a failed swipe look like `after_fp != before_fp` (`moved=True`). `_YT_ELAPSED_SEEK_RE` (`L1111`) filters only `e.desc` (not `e.text`) and misses `"5 seconds of 14 seconds"`, commas (`"1 minute, 2 seconds of ..."`), hours, `"0:05 / 0:17"`, and IG `desc="Seekbar"` without `:id/scrubber`.

### H28. TikTok `_extract_meta` breaks `SimpleNamespace` callers (`AttributeError`), and `_follow_creator()` always fails on real profiles (`:id/tf5`)
- **Where:** `robotapp/warmup/tiktok.py:1728-1752, 1808, 1816`
- **Owner:** `explore/niche-seed-feed-2` (`084f69c`) + `main`
- **Details:**
  1. `tiktok.py:1808, 1816` reads `self._META_NON_CAPTION_IDS` / `self._META_IGNORE_TEXT` instead of `TikTokWarmup._META_*`, failing `tests/test_nichebench.py:92`.
  2. `_follow_creator()` (`L1743`) checks `find_exact(p_els, "Following")` without excluding `:id/tf5` (the profile stats label present on every TikTok profile), so it always returns `False` on real phones; line `1736` also spins on `time.monotonic()` without `check_environment()`.

---

## 3. MEDIUM (Edge Cases, Parity Gaps & Harness Bugs)

1. **`GuardedScreen._forbidden` gaps (`robotapp/warmup/nichebench.py:1535-1547, 1603-1613` — `explore/niche-seed-feed-2`):** `PERMANENT_BLOCK` misses `"Create"`, `"Create a short"`, `"New post"`, `"Add to story"`. `OPTIONAL_WRITE` misses `"Subscribed"`, `"Following"`, `"Unlike"`, `"Remove like"`, `"Dislike"`, `"Remix"` (unblocked on YouTube Litho when `allow_writes=False`).
2. **`niche_writes.py` YouTube like matcher & IG follow check (`robotapp/warmup/niche_writes.py:33-47, 186-191` — `explore/nsf2-fixes`):** YouTube `_find_like_control` omits `clickable` and right-rail bounds, matching any caption containing `"liked"`/`"like this video"`. IG counts `_find_inline_follow_control(...) is None` as a confirmed follow even if the tap opened a popup/profile.
3. **Loosened `_has_confirmed_organic_feed_surface` & skipped `check_environment` in `sample_probe_feed` (`robotapp/warmup/nichebench.py:1861-1875, 1996-2001` — `explore/niche-seed-feed-2`):** Accepts creator seed players on IG and YT (does not require Reels/Shorts tab selected), and reusing `gate.screen.current` after a swipe skips `driver.check_environment(elements)` (missing Play-sheet popups).
4. **Custom `--out-dir` outside `ROOT/data/nichebench` fails all crops with `unsafe_save_path` (`robotapp/warmup/nichebench.py:2205-2212`; `playback_proof.py:116, 445-450` — `explore/niche-seed-feed-2`).**
5. **IEEE-754 float summation bug in `tools/nsf2_metrics.py:160-166` vs `tools/nsf2_evidence.py:214, 224` (`explore/niche-seed-feed-2`):** Summing `seconds` as binary `float` before `Fraction(...)` makes exact `90.0%` (`9 * 9.1s` vs `1 * 9.1s`) return `False` in `nsf2_metrics` while `nsf2_evidence` returns `True` (and vice versa near `90%`).
6. **`tools/nsf2_replay.py` loosened verdicts & double-wrapped overhead (`tools/nsf2_replay.py:640-669, 1427-1513, 1680-1715` — `explore/niche-seed-feed-2`):** Swallows post-seed `sample_probe_feed` exceptions (including `write_guard`/`NeedsHuman`) without failing `result.passed`; double-wraps `watch_slice_loop` (4 reads/watch); forces `is_niche=True` on attributed `seed_watch`; drops blank-Litho YT Shorts OCR frames from `idx.seed_playback`.
7. **Verdict / window mismatches across `nichebench.py`, `nsf2_evidence.py`, and `nsf2_local.py` (`explore/niche-seed-feed-2`):** `nsf2_evidence.py:378-399` omits `exact_ge_90 is False` from `rec["problems"]`; `run_live` passes with `vpn_drops > 0` while `nsf2_evidence` fails it; `nsf2_local.py:172-178` drops failed `--feed-only` captures so `--strict` exits `0`; `check_probe_window` (`nichebench.py:1458`) ignores `window_override()`.
8. **`feed_enrich.py` out-of-bounds tap coordinates & replay subclass bypass (`robotapp/warmup/feed_enrich.py:92, 288-318, 453-455, 516-539` — `explore/niche-seed-feed-2`):** Unclamped tap offsets on narrow TT/IG elements land outside the target box; `_REPLAY_SCREEN_CLASSES` checks exact class name instead of MRO (`FakeWarmupScreen`, `AuditedLegacyScreen`, `ChronologicalS11Screen` bypass it).
9. **`creators.py` `_ocr_fuzzy_hit` leaks VTuber roots to any non-VTuber brand with `compound_roots` (`robotapp/warmup/creators.py:429-431` — `explore/niche-seed-feed-2`).**
10. **`merge_niche_signals` clears `truncated=True` when keeping a longer truncated `base` caption (`robotapp/warmup/niche_extract.py:228-230` — `explore/niche-seed-feed-2`).**
11. **`tools/niche_detection_replay.py` inflates `Delta`, double-counts once merged to `RobotApp`, over-merges empty captions, and crashes on corrupt JSON (`tools/niche_detection_replay.py:23-30, 115-116, 143, 184-198, 323-347` — `explore/niche-seed-feed-2`).**
12. **`search_stream.py` omits `ocr_text`, rejects blank-Litho YT Shorts before OCR, and double-emits `emit_search(ok=False)` on IG fallback (`robotapp/warmup/search_stream.py:114, 138-143, 210-212, 239-251` — `explore/nsf2-fixes` / `explore/niche-seed-feed-2`).**
13. **`refresh_feed_tab()` issues (`robotapp/warmup/first_post.py:444-453, 479-542`; `tiktok.py:136`; `instagram.py:224, 233-235`; `youtube.py:246, 257-261, 2090-2100` — `explore/nsf2-fixes`):** Runs even when `niche_searches == 0` (breaking 5 `test_search_stream.py` tests and stamped passive light visits), ignores `el.clickable` in `_find_bottom_refresh_tab`, triple-taps Shorts on YouTube (`_open_shorts_tab` never checks `selected`), and mismatches YouTube bottom-bar y-bounds (`0.82h` vs `0.85h`).
14. **`ocr_text` and `niche_keywords` dropped across seed & search checks (`youtube.py:781, 785, 841, 1026, 1803, 1806, 1870, 1975`; `tiktok.py:1018, 1223`; `instagram.py:1140, 1160, 1411` — `explore/niche-seed-feed-2` / `explore/nsf2-youtube`).**
15. **Ad / `#sponsored` / photo-post inconsistencies across apps (`instagram.py:1482`; `youtube.py:779, 1801, 1973, 2167`; `tiktok.py:1001` — `explore/nsf2-youtube` / `explore/nsf2-fixes`):** `_LITHO_AD_RE` matches `"download"`/`"install"` inside organic VTuber Shorts captions; `"sponsored" in combined` false-positives on `#sponsored` / `"not sponsored"` while missing `"Paid partnership"`/`"Shop now"`; `_is_tiktok_photo_post` runs only in `seed and long_session`.
16. **Instagram passive light sessions falsely fail `niche_watch_budget` (`instagram.py:236-239, 1597-1598`), and TikTok `_feed_loop` passes `limit_s=None` in `seed_and_steer` (`tiktok.py:1407` — `explore/nsf2-fixes`).**
17. **Long-clip (>180s) `full=False` mismatch & `watch_stats["rewatch"]` permanently 0 (`base.py:629, 968-1029`; `plan.py:275-286` — `explore/nsf2-fixes`):** Capping `max_watch_s=180.0` on a 240–300s clip returns `full=False` and refuses writes after 3 min watched; routing all niche feed clips through `watch_niche_item` bypasses `plan_item_watch`'s 65% full / 20% rewatch / 35% partial regime.
18. **`organic_feed.py` drops truncated YouTube titles with ad/live keywords (`organic_feed.py:148-155, 267-286, 396`) and `playback_proof.py` misses Unicode `"loading…"` (`L69`) and ignores `ROBOTAPP_DATA` (`L320-326`) (`explore/niche-seed-feed-2`).**
19. **`probe_device.py` unconditional `finally: press_back()` (`L1081-1083`, runs even after `NeedsHuman`/`OutsideWindow`) and fail-open `verify_probe_account` when `am get-current-user` is empty (`L1139-1145`); `probe_recovery.py` calls `screen.detach()` instead of `screen.close()` (leaks `InputDriver`, `L269`) and uncaught `_assert_pinned()` skips writing `events.json`/`report.json` (`L206` -> `nichebench.py:2503`) (`explore/niche-seed-feed-2` / `explore/nsf2-robustness`).**
20. **`play_sheet.py` swallows hard stops on `start_app` (`L103`) and skips `clickable`/`area` checks in `dismiss_control` (`L34-49`); `post/tiktok.py:1713-1730` bypasses `close_play_sheet()` (`explore/niche-seed-feed-2`).**
21. **`popups.json:52-62` (`explore/nsf2-youtube` `c2c311f`):** `android_usb_chooser` now matches bare `"your phone is charging"` -> `action: "back"` (risks false Back if any screen shows that phrase).
22. **Unchecked `math.isfinite` on IG scrubber `float(raw_val)` (`clip_length.py:87-91` — `explore/nsf2-fixes`) and `find_profile_follow_button` missing upper-screen y-bounds (`seed_steer.py:622-664`).**
23. **TikTok `seen_fyp_texts` pollutes `fyp_niche_min_60pct` with LIVE/ads/own accounts and drops `creator`/`ocr_text` matches (`tiktok.py:1374-1375, 1534-1543`).**
24. **Missing `check_environment()` inside multi-second retry/nav loops (`youtube.py:281-301, 456-519, 1256-1377, 1488-1528, 2077-2149, 2619-2714`; `tiktok.py:1280-1297, 1737-1741`; `instagram.py:257-268`).**
25. **`learned_creators.py` unbounded `clip_ids`, redundant full-file rewrites on duplicate clips, and lost match provenance (`learned_creators.py:188-222` — `explore/niche-seed-feed-2`).**
26. **Accounting edge cases:** `youtube.py:727-734` ignores `seed_deadline_t` when `long_session=False`, omits `record_seeded_handle()` on recovery (`L897-902`), and emits a late `seed_search_attempt` (`L1378`); `tiktok.py:469`/`instagram.py:571`/`youtube.py:1179` burn `take_niche_search()` before `reserve_live_search()`; `tiktok.py:672` records `first` instead of secondary `nxt` when `first` yielded 0 watches; `youtube.py:312` checks `current` instead of `els` inside the OCR lambda.

---

## 4. LOW (Minor Bugs & Cleanup Items)

- `robotapp/warmup/probe_recovery.py:370-371, 411`: clearing `reason = ""` after an earlier `detach` error yields `reason="cleanup_incomplete"` instead of `"detach_error"`; docstring (`L3-4`) says "Not yet wired into `nichebench.py`" despite being wired at `nichebench.py:2503`.
- `robotapp/warmup/probe_device.py:969-970`: duplicate consecutive declaration `elements: list[Element] | None = None`.
- `robotapp/warmup/nichebench.py:2383, 2445` vs `base.py:383, 450`: `spec.targets["watch_time_s"]` mutated after `ProbeDriver` snapshots `_base_targets`. Both `robotapp/warmup/nichebench.py` and `tools/nichebench.py` have a UTF-8 BOM (`U+FEFF`).
- `robotapp/warmup/nichebench.py:262`: returning old `elements` when YouTube Shorts OCR fails `playback_identity` drops `vision:ocr`, causing `feed_enrich` to re-run RapidOCR.
- `tools/nichebench.py:31`: `"--live" in raw_argv` misses `--live=ig`.
- `tools/nsf2_replay.py:647, 2356-2361`: hardcoded `width=1080` instead of `max_x`; non-matching dir names bypass `--app` filter. `tools/nsf2_local.py:372` omits `by_source["local"]` from per-source tables.
- `robotapp/warmup/niche_extract.py:169, 268-273, 579-591`: right-edge OCR cutoff `0.88w` (`950px`) overlaps right rail (`x1=940`); IG `"Follow back"` extracts `display_name="back"`; `"ig"`/`"tt"`/`"yt"` aliases not normalized (also `feed_enrich.py:210`).
- `robotapp/warmup/seed_steer.py:501-503`: missing `None` guards on `el.resource_id` / `value`; `playback_proof.py:736-754`: `IndexError` on `<5x5` non-canonical `CropFrame`; `seedbench.py:601`: appends only first handle of `seeded_handles`; `base.py:764`: duplicates `dumpsys battery`; `plan.py:132`: seeds `GAMING_WORDS` for unknown brands.
- `robotapp/warmup/tiktok.py:415, 480, 676, 1024`; `instagram.py:1146`; `youtube.py:429-436, 1098`: off-by-one `max_non_niche_skips` parity (TT/IG 6 vs YT 5), IG skipped reels not added to `seen_reels`, `_tap_user_row` out-of-bounds tap on narrow/right rows, `_find_search_button_with_ocr` skipping `_with_optional_ocr`, TT passing total `watch_s` to `seed_watch_budget_s` while IG/YT pass `niche_watch_s`.

---

## 5. Pre-Existing `main` Safety & Reliability Holes (Surfaced in Modified Files)

These were NOT introduced by NSF2, so they do not block NSF2 branch-to-branch merges, but they affect modified files (`post/tiktok.py`, `adb.py`, `ui.py`, `cli.py`, `popups.json`, `warmup/{tiktok,instagram,youtube}.py`) and should be tracked for `explore/nsf2-robustness` or dedicated fixes on `main`:

1. **HIGH — `_open()` force-stops apps before `_guard_no_prior_publish()` checks for active uploads (`robotapp/post/tiktok.py:337-345, 667`; same in `post/instagram.py:299-309, 608` and `post/youtube.py:294-304, 584`):** Violates the hard rule against `force-stop` on an `unsure_after_post` upload in flight; `_guard_no_prior_publish` only reads post-open notifications, never `_baseline_notif.active`.
2. **HIGH — Over-broad `SYSTEM_AUTO_HEAL_RULE_IDS` rules in `robotapp/popups.json:15-50, 81-114, 177-189` (`ui.py:540-556`):** `"has stopped"`, `"not responding"`, `"display over other apps"`, and `"get notifications"` run on every `U2Screen.elements()` read with no dialog check and `fallback_back: true` (or tap `"Skip"`/`"Cancel"`), risking exiting a Post composer or video if caption text contains those phrases.
3. **HIGH — `AdbLinkLostError` swallowed by `except AdbError:` in 4 core methods (`robotapp/adb.py:831, 934, 949, 987`):** `online()`, `fore_app()`, `package_version()`, and `focused_window()` mask the 2-minute dead-link hard stop. Also `_shell_via_persistent` / `_shell_via_socket` (`adb.py:485-582, 841`) can replay mutating shell commands on socket drop, and `focused_window()` (`L989`) returns `mCurrentFocus=null` instead of line 1.
4. **HIGH — Missing GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce`) and non-G2G User 0 guards in `cmd_login`, `cmd_post`, and `cmd_sitting` (`robotapp/cli.py:1073-1237, 1662-1734, 1961-2130`; `robotapp/sitting.py:96-178`).**
5. **HIGH — `cmd_setup_next()` compares `int` user IDs against `set[str]` brand IDs (`robotapp/cli.py:1031-1037`), reassigning already-occupied spaces; `_tap_start_if_present()` always raises `AttributeError` on `phone.fore_app().lower()` (`cli.py:891-903`).**
6. **MEDIUM — `U2Screen` missing `WindowGuard` checks (`clear_field`, `press_back`, `hide_keyboard`, `swipe_up` UHID, `size`, `clipboard`, `focused_text`), User 0 `XOSLauncher` force-stop (`ui.py:222-223`), and `press_back`/`swipe_curve` double-retry (`ui.py:917-973`).**
7. **MEDIUM — Spurious `POSTED` journal row written before `UNSURE` when TikTok link is unreadable (`robotapp/post/tiktok.py:504-508`), incomplete `_cleanup_space` / `leave_space` in `cli.py:926, 1236, 1575, 1733`, Instagram `"Save"` matching `"Save to device"` (`instagram.py:1781`), YouTube `_search_and_watch_long` tapping stale `cards[1:]` without `end_item()` (`youtube.py:981-1040`), YouTube `_find_video_like` substring false-matching `"liked"` in titles (`youtube.py:2374-2386`), and comment-like matching `"unlike this comment"` (`tiktok.py:1662`, `youtube.py:2442`).**

---

## 6. Verified Dead Code

- `robotapp/warmup/creators.py:540-541`: `_fan_page_hit()` (0 callers).
- `robotapp/warmup/niche_extract.py:599-614`: `extract_niche_text()` (0 production callers; 1 test call).
- `robotapp/warmup/clip_length.py:17, 241, 243, 309-310, 317-318`: `NICHE_WATCH_FACTOR` unused; `LiveClipLengthTracker.ref_crop` and `max_ref_mad` write-only.
- `robotapp/warmup/plan.py:257`: `_SEEK_RE` unused.
- `robotapp/warmup/base.py:446-447, 962`: `recovery_cap_factor()` unused; ternary on line `962` is a no-op identical to `max(spent, refined)`.
- `robotapp/warmup/seedbench.py:16, 29`: unused import `niche_terms`, unused `LEGACY_VTUBERS_SHA256`.
- `robotapp/warmup/first_post.py:15`: unused import `extract_niche_signals`.
- `robotapp/warmup/nichebench.py:7, 39`: unused imports `logging`, `stable_target_id`.
- `robotapp/warmup/tiktok.py:10, 15, 29, 50, 1042-1043`: unused imports (`Any`, `HOME`, `niche_match`, `MAX_SEED_PHASE_S`) and no-op float reassignment at lines `1042-1043`.
- `robotapp/warmup/instagram.py:10, 17`: unused imports (`time`, `HOME`, `PROFILE`).
- `robotapp/warmup/youtube.py:17, 25, 2042-2059, 2414`: unused imports (`HOME`, `niche_match`), unused `is_shorts` param, dead `short=True` / `allow_subscribe=True` branches in `_watch_seed_item`.
- `robotapp/warmup/youtube_route.py:348, 358, 364, 389, 428`: unreachable `sp_boxes` filtering when `res_box` exists; `find_authorized_retained_target` has 0 production callers.
- `tools/nsf2_metrics.py:9`: `_REQUIRED_BOOL_FLAGS` unused.
- `tools/nsf2_evidence.py:227-236, 310-311`: `_opened_handles` duplicates `_opened_profiles` (return value discarded).
- `tools/nsf2_replay.py:41, 49, 61, 84, 204-206`: unused imports (`BRAND`, `USER`, `real_feed_text`, `normalize_apps`) and unused `_s11_has_modeled_prefix`.
- `robotapp/cli.py:1031, 1033, 1239, 1768`: unused `free`, `taken`, `_BLOCKED_PROFILE_ID`, `save_screen`.
- `robotapp/post/tiktok.py:1354-1360`: `_hashtag_suggestion()` (0 callers).

---

## 7. High-Risk Test Gaps

1. **No end-to-end test of `run_live(..., vtubers_build_probe=True, sample_feed>0)` with real `WatchEvidence` + real `sample_probe_feed(..., watch_niche=True)` -> `tools/nsf2_evidence.audit()`** (hid C2, C3, H9).
2. **Zero `run_live(..., allow_writes=True)` tests, zero YouTube `niche_writes` tests, and zero non-`vtubers` Day-1 / `engage_after_s` runner tests for `niche_writes`** (hid C6, H5).
3. **Zero tests for `U2Screen._rebind_u2`, `tap_xy` double-tap risk on disconnect, `_read_elements_once` propagating `OutsideWindow`/`NeedsHuman`/`AdbLinkLostError`, or `adb.py` cold-secondary-user `start_app` fallback** (hid C1, C10, H3, H4).
4. **Zero tests for `watch_slice_loop` on `AdbPhone` (`is_adb=True`), `PlaybackProofObserver` when `middle_attempted=False`, `ChallengeActivity` during crop capture, or `extract_player_time_s` on real `yt_shorts_live.xml` (`resource_id=""`) and looping clips** (hid C4, C5, H8, H25).
5. **Zero tests for off-limits GTA 6 Clips with `extra_keywords`/`learned_handles`, `ProbeDriver` + `AdbPhone` isolation from `data/learned_creators.json`, corrupt-file preservation in `learned_creators.py`, or `feed_enrich` on `U2Screen` (no `.current`) with pre-filtered `app_els` and ads/LIVE** (hid C7, C8, C9, H21).
6. **Zero real `WatchEvidence` integration tests for YouTube blank-grid recovery, 2+ consecutive off-niche off-creator Shorts drift, or YouTube `_subscribe_seed_channel` under `GuardedScreen(allow_writes=True)`** (hid C11, H10, H16).
7. **Zero tests for `NSF2_MAX_START_C=nan`, `PhoneLock` lease expiry at >30 min, concurrent `run_live` + `nsf2_evidence.audit()`, `probe_recovery` leaving User 11 running before TZ restore, or `same_creator=False` with empty caption across TT/IG/YT** (hid H11, H12, H13, H14, H26).
8. **Zero tests for `parse_ui_clip_len_s` caption false matches (`"Best of 5 seconds"`), `LiveClipLengthTracker` latency skew, `search_stream` `@hololive_official` `creator_stems` / mid-player ad, `organic_feed` pure-CJK creators, or `tools/niche_detection_replay.py`** (hid H6, H7, H19, H22).

---

## 8. Verified Hard Guards (Checked & Intact)

- **Samsung (`192.168.1.67:39349`) / non-Infinix isolation:** Zero hardcoded Samsung serials/IPs in `robotapp/`; `probe_device.py` pins `10912313CA000836` / `Infinix X6815D`, rejects Wi-Fi/IP serials, and restricts verified mDNS; `reconnect.py` rejects wrong hardware.
- **Session write cap & search-ledger exemption scoping:** `WarmupSessionDriver.is_vtubers_test_brand()` (`base.py:473-481`) and `_vtubers_build_probe_exempt()` (`seed_steer.py:364-388`) restrict the 15-write session cap and search-ledger exemptions strictly to `vtubers` (`user == 11`, `build_mode`, Infinix, non-`SM-`, active probe tag). (Note: C6 shows inline write *entry* guards in `niche_writes.py` are not similarly scoped.)
- **Play sheet Download block:** `play_sheet.py:43-44` explicitly excludes any `"download"` control and never opens Play settings.
- **Warmup spec & probe blackout guards:** `WarmupSpec.from_json` (`base.py:160-163`) and `cmd_account` (`cli.py:1248-1255`) reject GTA 6 Clips and non-G2G User 0; `probe_device.py` and `probe_recovery.py` enforce the `05:30-10:00 WIB` blackout.
- **ClipMaker `status.json` contract:** `journal.write_status` schema in `cli.py:2822, 2841` is unchanged; `playback_proof.py:329-341` is read-only.

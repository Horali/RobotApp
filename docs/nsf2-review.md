# NSF2 FINAL Ranked Code Review & `main` Landing Plan (Cycle 19)

- **Integrated branch:** `explore/nsf2-integration` (`6eda114`, merging all 5 final branch heads)
- **Diff vs `origin/main` (`78b7098`):** `109` files changed, `+52,756 / -1,260` lines, `242` commits ahead of `origin/main`.
- **Merge-tree check vs `origin/main` (`78b7098`):** **`0` code conflicts** (`1` doc conflict in `HANDOFF.md` only). `python -B -m compileall -q robotapp tools tests` exited `0`.
- **Full test suite (base Python 3.12, `23m 11s` on `4a545d8`; `a63d66b` docs-only):** **`2181 passed, 0 failed, 0 skipped, 0 errors`** (`EXIT_CODE=0` — **6th consecutive 100% GREEN** full-suite run across all 5 merged branches).
- **Review date:** `2026-12-17 01:22 WIB`. Every finding and line number below was directly cross-verified in `C:\Users\child\PROJECTS\RobotApp-integ` at `6eda114`.
- **Landing Verdict:** **HOLD `main` MERGE FOR HARDENING PASS (Tier A Blockers).** All 5 branches merge cleanly with `2181/2181` green tests and strong live proof on `vtubers`, and **`explore/niche-image-check` (`a63d66b`) is READY NOW** (`0` CRITICAL / `0` HIGH, default-OFF, live IG proof passed). However, the integrated diff still carries **`16` open CRITICAL blockers** and **`13` safety/hard-boundary HIGH blockers** (Tier A) that risk Guard 0 CAPTCHA/2FA blindness, direct ADB taps bypassing `GuardedScreen`, double-taps on `Post`/`Share`/`Upload`, GTA 6 Clips leakage, weakened write caps on real brands, and swallowed hard stops. Fix Tier A in a focused hardening pass on `explore/nsf2-integration` before landing on `main`.

---

## 1. Per-Branch Final Readiness & Live Proof Summary

| Branch | Final Tip | Live Proof Status | Full Suite Failures | Open CRITICAL | Open Safety HIGH (Tier A) | Open Quality HIGH (Tier B) | Landing Readiness |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **`explore/niche-image-check`** | `a63d66b` | **IG `img_ig_2` PASS** (`2/8 -> 4/8` recall, `@cyannicavt` `0.94`, `@lollipawpup` `0.63/0.79`, `0/8` FP) + **Integrated TT `integ_img_tt_2` PASS** (`account_guard 1/1`, `image_used=true` on `5/5`, `0/5` FP, `0` VPN/cleanup errors) | `0` (`35/35` `test_niche_image.py`) | **`0`** | **`0`** | **`0`** | **READY** (default OFF; `0` CRITICAL/HIGH; live IG + integrated TT proven; only minor `cli.py:2524/3024` MEDIUM/LOW) |
| **`explore/nsf2-youtube`** | `404ee84` | **3/3 PASS in a row** (`yt_fx_41` `6/7`, `yt_fx_42` `3/5`, `yt_fx_43` `6/7`; `100%` share, `0` VPN/ANR/cleanup errors) | `0` | **`2`** (`C11`, `C12`) | **`4`** (`H-C17-1`, `H-C17-2`, `H-C12-3`, shared `H-C11-1`) | **`3`** (`H-N10`, `H17`, `H18` partial) | **BLOCKED (Tier A)** — fix `C11`/`C12` + `H-C17-1..2`/`H-C12-3` |
| **`explore/nsf2-fixes`** | `30e2e7d` | **IG 3/3 + TT 3/3 + 10/10 + `fx_c10_ig_2` PASS + `fx_c10_tt_2` 9/9** (`fx_c10_tt_3` stopped safely on logged-out screen; `H5` fixed in `30e2e7d`) | `0` | **`4`** (`C2`, `C4`, `C6`, `C10` TT/IG/nichebench) | **`3`** (`H-C12-1`, `H-C12-2`, `H-C12-4`) | **`4`** (`H6`/`H7`, `H9`, `H27`/`H28`) | **BLOCKED (Tier A)** — fix `C2`/`C4`/`C6`/`C10` + `H-C12-1..4` |
| **`explore/nsf2-robustness`** | `5d0cde9` | **TT `robust_tt_3` PASS** (`verified_mdns`, dead-SFA restarted, `account_guard` `1/1`, `0` cleanup errors) | `0` | **`4`** (`C-N2`, `C-N3`, `C-N5`, `C-C10-2` + `C10` `recovery`/`vpn`) | **`8`** (`C-N4`, `H-C11-1`, `H-C3-3`, `H-N4`, `H-N5`, `H-N6`, `H-N7`, `H-N8`, `H14`, `H4`) | **`0`** | **BLOCKED (Tier A)** — fix `C-N2`/`C-N3`/`C-N5`/`C10` + infra HIGHs |
| **`explore/niche-seed-feed-2`** | `fddd6a7` | **IG `nd2_ig_2` `11/15`, TT `nd2_tt_3` `6/13`, YT `nd2_yt_1` `1/3` PASS** (`0` FP; 6-root replay `364/798`) | `0` | **`7`** (`C-N1`, `C3`, `C5`, `C7`, `C8` partial, `C9`, shared `C11`) | **`1`** (shared `H-C11-1`) | **`7`** (`H-N1`/`H1`, `H2`, `H8`, `H-N9`, `H11`, `H13`, `H17`/`H18`) | **BLOCKED (Tier A)** — fix `C-N1`/`C7`/`C8`/`C9`/`C3`/`C5` |

> **Integrated Live TikTok Image Check (`integ_img_tt_2`) — PASSED (`2026-12-17 01:48:55–01:52:22 WIB`):**
> Ran `--live tt --feed-only --vtubers-build-probe --verified-mdns --sample-feed 10 --minutes 6 --label integ_img_tt_2` on `explore/nsf2-integration` (`528759e`, `ROBOTAPP_NICHE_IMAGE_CHECK=1`, `NSF2_MAX_START_C=43`, start `42.1 C`, `100%` battery, after politely waiting for `watch-variety-live` to release `%LOCALAPPDATA%\PhoneLock\phone.lock`; `integ_img_tt_1` had safely aborted on `LockHeld` at `01:23:31 WIB`).
> - **Result:** **`PASSED` (`exit=0`, `207.0 s`)**, `transport_kind=verified_mdns`, dead SFA cleanly restarted -> `vpn ok` (`vpn_drops=0`), **`account_guard 1/1` PASSED** (confirming the merged `nsf2-fixes`/`nsf2-robustness` TikTok `PROFILE`/Play-sheet fix resolves `img_tt_2`'s failure), `organic_feed_confirmed=true`, `10` positions read, `5` unique items, `1/1` stuck swipe recovered, `0` searches, `0` writes, `0` cleanup errors.
> - **Image check proof (`8f772ff` SystemUI chrome fix active live):** `image_used=true` on **`5/5` (`100%`)** unique TikTok items (`4/5` also ran OCR), **`0/5` false positives** — cleanly rejected non-VTuber clips including POP MART vinyl blind-box figures (`POPFUNCLUB`), K-pop idols (`bestie_official75`, `ILLIT x BESTie`), `T_zie`, `Kat | MomVibez Growth Coach`, and `julia....♀️`.
> - **Post-run hardware check (read-only):** `current_user=0`, `persist.sys.timezone=Asia/Jakarta`, User 11 stopped (`UserInfo{11:US 1:410}`), battery `100%`, temp `42.8 C`, all 4 `PhoneLock` paths ABSENT.

---

## 2. TIER A — HARD LANDING BLOCKERS (Must Fix Before Merging to `main`)

### A1. CRITICAL Landing Blockers (16 Open — Must Fix Before `main`)

1. **`C-N1` (`explore/niche-seed-feed-2`) — Guard 0 CAPTCHA / 2FA / password / logged-out dialogs blinded across all apps**
   - **Where:** `robotapp/recovery.py:66-76, 182-198`
   - **Proof & impact:** `_USER_CONTENT_IDS` includes `":id/desc"` (`L67`) and `":id/title"` (`L68`), and `L182` strips them unconditionally from `non_content` before checking all four Guard 0 wordlists (`CAPTCHA_WORDS`, `PASSWORD_WORDS`, `CODE_WORDS`, `LOGGED_OUT_WORDS`, `L183-198`). Real modal dialogs in TikTok/IG/GMS/Android using `:id/title` or `:id/desc` become invisible.
   - **Minimal fix:** Remove generic `":id/title"` and `":id/desc"` from `_USER_CONTENT_IDS`, or scope caption stripping strictly to TikTok/IG player caption IDs when `_has_active_short_video_player()` is true and NO modal dialog/alert container is present, and restrict the `"puzzle"` exemption to `CAPTCHA_WORDS` only.

2. **`C-N2` (`explore/nsf2-robustness`) — `android:id/` matches `android:id/content` (45/45 real XMLs), enabling unguarded direct ADB taps**
   - **Where:** `robotapp/popups.py:41-51, 368-375, 410-436, 439-465`
   - **Proof & impact:** `_SYSTEM_DIALOG_RES_MARKERS` includes `"android:id/"` (`L411`), so `_is_system_dialog_tree()` (`L432-433`) returns `True` on every normal Android app tree containing `android:id/content`. `execute_known()` (`L369-375`) then runs raw `target_phone.shell(f"input tap {cx} {cy}")` for all 7 `_DIRECT_ADB_TAP_RULE_IDS` (`L41-51`), bypassing `GuardedScreen` on captions mentioning `"has stopped"` / `"not responding"` / `"get notifications"`.
   - **Minimal fix:** Replace broad `"android:id/"` with explicit dialog IDs (`"android:id/alertTitle"`, `"android:id/aerr_"`, `"android:id/parentPanel"`, `"android:id/button1"`, `"android:id/button2"`, `"android:id/resolver_list"`) and require `focused_window()` to confirm a system/ANR window before firing direct ADB taps.

3. **`C-N3` (`explore/nsf2-robustness`) — `bufsize=1` flushes stroke bytes before `dispatched=True` (up to 3x tap risk on `Post`/`Share`/`Upload`)**
   - **Where:** `robotapp/input_driver.py:211-219, 259-291, 338-368`; `robotapp/ui.py:766-775, 818-836`
   - **Proof & impact:** `_start_backend()` opens `stdin` with `text=True, bufsize=1` (`L216-218`), so `proc.stdin.write(payload)` (`L262`) flushes lines to the daemon *before* `dispatched = True` (`L264`). A broken pipe mid-write leaves `_stroke_dispatched` unset -> `execute_stroke()` (`L338-368`) retries and `ui.py:771` falls back to `u2` `_do_tap()` (up to 3 taps on `Post`/`Share`/`Upload`). Also `U2Screen.long_press()` (`ui.py:835`) still passes `retries=1`.
   - **Minimal fix:** Set `dispatched = True` immediately *before* `proc.stdin.write(payload)` (or use unbuffered single-syscall `os.write`), and set `retries=0` on `U2Screen.long_press()`.

4. **`C-N5` (`explore/nsf2-robustness`) — YouTube `You`-tab OCR & lookalike normalization can overwrite a confirmed wrong account handle**
   - **Where:** `robotapp/warmup/probe_device.py:968, 976-1012, 1258-1273, 1314-1322, 1378-1391`
   - **Proof & impact:** `_extract_youtube_handle_robust` (`L1258-1273`) applies `_OCR_LOOKALIKE_TRANS` (`0->o`, `1/i/|->l`, `5->s`, `8->b`) even to plain accessibility handles (up to `0.60h`), and `_read_youtube_identity_only` (`L1378-1391`) falls back to `You`-tab OCR whenever `norm_handle_strict(yt_handle) != want` and overwrites a confirmed wrong accessibility handle (`@wrongaccount`) if any bio/header text mentions `want`.
   - **Minimal fix:** Never run OCR fallback or lookalike normalization when accessibility already returned an unambiguous `@handle` (`yt_handle` non-empty and `!= want` -> fail closed as wrong account immediately); restrict lookalike normalization strictly to `vision:ocr` nodes.

5. **`C-C10-2` (`explore/nsf2-robustness`) — `_read_screen_ocr` swallows all hard stops (`OutsideWindow`/`LockHeld`/`AdbLinkLostError`/`NonRecoverableStop`/`SessionCutoff`)**
   - **Where:** `robotapp/warmup/probe_device.py:1015-1029` (`youtube.py` half CLOSED in Cycle 13 `129d030`)
   - **Proof & impact:** `_read_screen_ocr()` wraps `worker._with_optional_ocr(...)` (`L1018-1022`) and `screen.elements(force_ocr=True)` (`L1023-1028`) in bare `except Exception: pass`, swallowing CAPTCHA/heat/blackout/link-loss stops raised by `GuardedScreen` or `youtube.py`.
   - **Minimal fix:** Re-raise `_is_fatal_stop(exc)` / `_is_fatal_adb_guard(exc)` plus `(AbortPost, RobotError)` at `probe_device.py:1021, 1027`.

6. **`C10` (`explore/nsf2-fixes` + `explore/nsf2-robustness`) — Remaining bare exception handlers swallow hard stops across TikTok, Instagram, Recovery, VPN, and Nichebench**
   - **Where:**
     - `robotapp/warmup/tiktok.py:156-161, 348-360, 418-425` (`L350` catches `RuntimeError` — matching `OutsideWindow`/`LockHeld`/`SessionCutoff`/`NonRecoverableStop`/`AdbLinkLostError`/`NeedsHuman` — and runs raw `phone.shell("input text ...")` bypassing `GuardedScreen`; `L156` & `instagram.py:269-274` convert hard stops into `failed`; `L421` `_in_tiktok_app` swallows all stops).
     - `robotapp/recovery.py:158-172, 292, 316, 372-389, 409-415, 441, 458-486, 491-518` (`stage_2d` and helpers have zero `_is_fatal_guard_error` checks).
     - `robotapp/vpn.py:344-456, 932-1267` (`sfa_import`, doze/lockdown/reset, speed/proxy/Wi-Fi helpers lack `_is_fatal_adb_guard`).
     - `robotapp/warmup/nichebench.py:2281-2287, 2724, 2753` (post-expand `gate.screen.elements()` bare `except Exception: pass` proceeds into `watch_niche_item()`).
     - *(Note: `base.py:1364-1369, 1500-1506` and ALL `youtube.py` sites are **CLOSED**.)*
   - **Minimal fix:** Guard every catch site above with `_is_fatal_stop(exc)` / `_is_fatal_adb_guard(exc)` (and never fall back to raw `phone.shell("input text ...")` on fatal stops).

7. **`C7` (`explore/niche-seed-feed-2`) — Off-limits brand `GTA 6 Clips` leaks through `creators.py` when `extra_keywords` / `learned_handles` / `ocr_text` are passed**
   - **Where:** `robotapp/warmup/creators.py:527-570, 673-704`
   - **Proof & impact:** `_brand_entry()` returns `None` for `a71775cde9e44208b00c71b2be00fdce` (`L532-533`) without denying `"gta6"`/`"gta 6"` brand slugs, so `niche_terms()` returns `extra` unfiltered (`L557-558`) and `niche_reason()` still matches via `extra_keywords`, `learned_handles` (`L693-696`), and `ocr_text` (`L698-700`).
   - **Minimal fix:** Add an explicit `_is_off_limits_brand(brand)` check at the top of `niche_terms()` and `niche_reason()` returning `()` / `""` unconditionally for `a71775cde9e44208b00c71b2be00fdce` and `"gta6"` / `"gta 6"` variants.

8. **`C6` (`explore/nsf2-fixes`) — `niche_writes.py` weakens write guards for non-`vtubers` brands (and YouTube seed loops remain unwired)**
   - **Where:** `robotapp/warmup/niche_writes.py:196-304`; `robotapp/warmup/tiktok.py:1118-1129`; `robotapp/warmup/instagram.py:1277-1284`; `robotapp/warmup/youtube.py:2013-2042, 2138-2163`
   - **Proof & impact:** `maybe_like_current_niche_item` and `maybe_follow_inline_niche_creator` bypass `engage_after_s`, the Day-1 follow ban, and probabilistic roll on the first write (`L211, 271`) for *all* brands (not just `vtubers`), omit `is_own_account` on likes (`L196-243`), and are still never wired into YouTube's seed watch loops.
   - **Minimal fix:** Restrict relaxed first-write/Day-1/engage-after rules strictly to `driver.is_vtubers_test_brand()`, enforce `is_own_account` on `maybe_like_current_niche_item()`, and wire YouTube seed loops with parity.

9. **`C9` (`explore/niche-seed-feed-2`) — Live `ProbeDriver` mutates production `data/learned_creators.json`, and `_read_store()` wipes the store on JSON error**
   - **Where:** `robotapp/warmup/nichebench.py:1758-1759`; `robotapp/warmup/base.py:391-395`; `robotapp/warmup/learned_creators.py:62-81, 170-222`
   - **Proof & impact:** `ProbeDriver.__init__` passes `kwargs.setdefault("learned_creators_path", None)` (`nichebench.py:1758`), which falls into `base.py:393-394` (`DEFAULT_LEARNED_CREATORS_PATH`) on live `AdbPhone` runs when `not spec.test_mode`. Meanwhile `_read_store()` returns `_empty_store()` on `(OSError, UnicodeDecodeError, ValueError)` (`L67-68`), and `observe_matched_clip()` (`L171, 222`) atomically overwrites the file with `os.replace()`, permanently wiping learned creators.
   - **Minimal fix:** Point `ProbeDriver` to a run-scoped or temp path (never production `DEFAULT_LEARNED_CREATORS_PATH`) unless explicitly requested; in `_read_store()`, refuse to overwrite an unreadable/corrupt existing file (back it up or return read-only failure).

10. **`C8` (PARTIAL — `explore/niche-seed-feed-2` + `explore/nsf2-fixes`) — `feed_enrich.py` is SystemUI-blind on `U2Screen` and lacks internal pre-tap ad/LIVE guards**
    - **Where:** `robotapp/warmup/feed_enrich.py:137-168, 668, 767-781`; `robotapp/warmup/instagram.py:1513-1528`
    - **Proof & impact:** Caller-side pre-enrich ad/LIVE checks were added on TT/`first_post`/`nichebench` (closing half of `C8`), but `U2Screen` has no `.current` attribute (`robotapp/ui.py`), so `feed_enrich.py:668` falls back to callers' pre-filtered `app_els` (blinding `L139` to `com.android.systemui:` overlays!), Step 2 (`L767-781`) still lacks an internal `_has_ad_or_search`/`is_real_video_player` pre-tap check, and `instagram.py:1513-1528` checks only `"sponsored"` (omitting `"paid partnership"`/`"advertisement"`/LIVE).
    - **Minimal fix:** Pass unfiltered `raw_els` (or add a raw-elements hook on `U2Screen`) into `enrich_feed_niche()`, add an internal ad/LIVE/real-player check before Step 2 expand taps, and expand IG's pre-enrich ad/LIVE check.

11. **`C2` (`explore/nsf2-fixes` + `explore/niche-seed-feed-2`) — `WatchEvidence` stays hooked during post-seed `sample_probe_feed(..., watch_niche=True)`**
    - **Where:** `robotapp/warmup/nichebench.py:470-495, 808-819, 2289-2343, 2658-2698, 2838-2851`
    - **Proof & impact:** `WatchEvidence` never unhooks `driver.watch_slice_loop`/`emit`/`begin_item` (`L808-818`), so post-seed `sample_probe_feed(..., watch_niche=True)` (`L2689-2698`) appends `"phase": "feed"` watches and `playback_proof` rows (`L484-493, 559`) after `watch.score(result)` (`L2686`), while `L2839-2850` writes stale pre-feed `watch.nsf2_metrics` beside mutated `metric_events`.
    - **Minimal fix:** Add `watch.detach()` (restoring original `driver` methods) right after `watch.score(result)` before `sample_probe_feed()` runs, or isolate feed-phase watches from seed `WatchEvidence` metrics.

12. **`C3` (`explore/niche-seed-feed-2`) — `tools/nsf2_evidence.py:173` omits `creator_handle` / `niche_extract`, rejecting valid credits as `unbacked_credit`**
    - **Where:** `tools/nsf2_evidence.py:152-183` (specifically `L173`)
    - **Proof & impact:** `_backed_proof()` calls `is_niche(" ".join(ident), "vtubers")` (`L173`) without `creator_handle=ident[0]` or `niche_extract` signals, rejecting valid seed-handle (`@IRyS`, etc.) or audio/topic-matched `WatchEvidence` credits as `unbacked_credit` (`L362-363`).
    - **Minimal fix:** Pass `creator_handle=ident[0]` (when `@handle` / creator is present) and structured metadata signals into `is_niche(...)` inside `_backed_proof()`.

13. **`C4` (`explore/nsf2-fixes`) — Wall-clock `watch_s` credits VPN/Play-sheet stalls as watched video and runs `screencap_bytes()` before `check_environment()`**
    - **Where:** `robotapp/warmup/base.py:1311-1333`
    - **Proof & impact:** On `AdbPhone`, `watch_slice_loop()` calls `tracker.sample(0.0, allow_screen_read=False)` (`screencap_bytes()`) at `L1313` before the first `self.check_environment()` (`L1317`), and `L1315, 1319, 1326, 1333` credit raw wall-clock `(self.clock() - loop_t0) - spent` right after `check_environment()`, counting VPN rebuilds / Play-sheet dismissals / overlay recoveries as watched video seconds.
    - **Minimal fix:** Run `self.check_environment()` *before* `tracker.sample(0.0)`, and exclude time spent inside `self.check_environment()` from `loop_t0` / `_credit()`.

14. **`C5` (`explore/niche-seed-feed-2`) — `playback_proof.py` permanently leaks `observed_sleep` onto `driver.sleep`**
    - **Where:** `robotapp/warmup/playback_proof.py:1093-1105, 1138-1146`
    - **Proof & impact:** After `finally:` restores `driver.sleep = base_sleep` (`L1142`), `L1145-1146` calls `capture_middle()` when `not middle_attempted`, whose `finally:` at `L1104` permanently overwrites `driver.sleep = observed_sleep`.
    - **Minimal fix:** Move the `if not middle_attempted: capture_middle()` call *inside* the `try:` block before `finally:` restores `driver.sleep = base_sleep` (or save/restore `prev_sleep` inside `capture_middle()`).

15. **`C11` (`explore/niche-seed-feed-2` + `explore/nsf2-youtube`) — YouTube blank-grid recovery yields `0` verified credit under real `WatchEvidence`**
    - **Where:** `robotapp/warmup/youtube.py:788-1005` (`L807-816, 952-969`)
    - **Proof & impact:** `_recover_blank_shorts_grid_and_watch()` never emits a `"seed_profile"` event for `res.verified_handle` (leaving `WatchEvidence._active_profile`/`opened_allowed` empty -> `0` verified credit) and emits *both* `"seed_watch"` (`L952-961`) and `"search_stream_item"` (`L962-969`) per clip.
    - **Minimal fix:** Emit `"seed_profile"` on verified channel entry and emit only `"seed_watch"` (not duplicate `"search_stream_item"`) during seed recovery.

16. **`C12` (`explore/nsf2-youtube`) — `YouTubeWarmup.run()` never verifies `spec.account_handle`**
    - **Where:** `robotapp/warmup/youtube.py:256-260, 302-379`
    - **Proof & impact:** `YouTubeWarmup.run()` assigns `self.driver.handle = yt_handle` (`L259`) with zero comparison against `spec.account_handle`, allowing warmup/writes on a wrong signed-in YouTube channel if `run()` is called outside `nichebench`'s external `account_guard`.
    - **Minimal fix:** Compare `norm_handle(yt_handle)` against `norm_handle(spec.account_handle)` when `spec.account_handle` is set and abort cleanly (`SessionCutoff("wrong_account", ...)` / `NonRecoverableStop`) on mismatch.

---

### A2. Safety & Hard-Boundary HIGH Landing Blockers (13 Open — Must Fix Before `main`)

1. **`H-C11-1` (Shared `recovery.py`):** `robotapp/recovery.py:136-152, 180` — `detect_non_recoverable()` `batch_shell` path reads only `batched[1].splitlines()[0]` (`L152`), missing `mFocusedWindow=ChallengeActivity` on line 1 when line 0 is `mCurrentFocus=null` (unlike fixed `adb.py:1070-1076`).
2. **`H-C17-1` (`explore/nsf2-youtube` `1ba90c1`):** `robotapp/warmup/base.py:315-325, 941-958, 966-991` + ~55/65 filtered `check_environment(els)` sites (22/23 in YT, incl. `youtube.py:451-455, 535, 550`) — `filter_app_elements()` strips `com.android.systemui:*` before `_detect_focus_hijack()` checks `screen_locked`, reducing lockscreens to `[]` (skipping `focused_window()` fallback because `[] is not None`), while `watch_slice_loop` `L979-990` requires `u<spec.user> <pkg>/<act>` and misses `u0 NotificationShade`/keyguard.
3. **`H-C17-2` (`explore/nsf2-youtube` `1ba90c1` + `spaces.py`):** `robotapp/spaces.py:117-236`; `robotapp/warmup/base.py:941-957, 1024-1034` — `wake_screen_stealth()` swallows fatal stops (`spaces.py:121, 127, 196, 215, 220, 233`), runs up to 76–171 s with no `_remaining_window_s()`/`must_finish_by` clamp, matches PIN/bouncer `keyguard_*` with no `user == 0` or `NeedsHuman` fail-closed guard (up to 12 blind swipes), and chains `"cmd statusbar collapse ; input swipe 540 1900 540 600 250 ; input keyevent KEYCODE_MENU"` (plus broad `"showing=true"` at `L137, 182`) onto unlocked notification shades.
4. **`H-C12-3` (`explore/nsf2-youtube` `84f3005`, `404ee84`):** `robotapp/warmup/youtube.py:2769-2948`; `robotapp/warmup/base.py:1016` — `_open_channel_filter()` sleeps up to ~26 s across 3 `More options` retries + filter sheet + Back cleanup with zero `check_environment()` or deadline checks, checks broad `"com.google.android.gms:"` (risking Back on Sign-in/reCAPTCHA), and omits GMS Help checks after tapping `"Search filters"` (`L2867`).
5. **`H-C12-4` (`explore/nsf2-fixes` `db8b175`):** `robotapp/warmup/base.py:1082-1097` & `robotapp/warmup/first_post.py:560-672` — `_dismiss_foreign_pip()` fails open into `force_stop()` on empty/truncated `dumpsys notification` (`L1093`) and misses `"Sharing to Reels"` / `unsure_after_post`; `refresh_feed_tab()` `_in_target_app()` (`L577, 582`) fails open on empty `pkg`, ignores `user`, leaves pre-loop `_back_to_feed()` unchecked, and returns `False` on Launcher exit without `check_environment()`.
6. **`H-C12-1` (`explore/nsf2-fixes` `db8b175`):** `robotapp/warmup/nichebench.py:1843-1855` — `_mkdir_with_retry()` rewrites `path` on final-attempt `FileExistsError` and returns an uncreated path, crashing at `L2412` / `L2841`.
7. **`H-C12-2` (`explore/nsf2-fixes`):** `robotapp/warmup/nichebench.py:2281-2287` & `robotapp/warmup/tiktok.py:418-425` — bare `except Exception` swallows fatal stops (also tracked under `C10`).
8. **`C-N4` (PARTIAL — `explore/nsf2-robustness`):** `robotapp/ui.py:835, 1164-1168, 1182-1268` — entry `guard.check()` & `_is_fatal_guard_error` re-raises are fixed, but `swipe_curve` (`L1197`), `swipe_up` (`L1230`), and `drag` (`L1251`) still omit `_stroke_dispatched` before u2 fallback, and `press_back` (`L1167`), `swipe_curve` (`L1217`), and `long_press` (`L835`) still use `retries=1`.
9. **`H-N4` (`explore/nsf2-robustness`):** `robotapp/cli.py:786-788, 823-830` — `setup_vpn()` `finally:` calls `always_on(phone, user)` outside `with _phone_cleanup(phone):`, stranding the US space unlocked on `OutsideWindow`.
10. **`H-N5` & `H-C3-3` (`explore/nsf2-robustness`):** `robotapp/adb.py:195-214, 227-235, 579-638, 905-911` — `_adb_read_shell_v2()` treats EOF as exit `0` (`L199-204`); `_shell_via_socket_once()` lacks a dispatched/mutating guard (`L579-638`); `_MUTATING_ADB_SHELL_RE` (`L227-235`) omits `cmd wifi`/`cmd vpn`/`cmd appops`/`cmd notification`/`cmd deviceidle`/`appops`/`settings delete`/`content`/`setprop`/`sh -c`/`kill`/`pkill`/`echo ... >`. *(Clarification verified at `adb.py:547-552`: `TimeoutError` in `_shell_via_persistent` does NOT replay — it raises `subprocess.TimeoutExpired` immediately, merely skipping `_mark_link_lost()`.)*
11. **`H-N6` & `H4` (`explore/nsf2-robustness`):** `robotapp/vpn.py:602-626, 688-725, 748-768`; `robotapp/adb.py:1162-1262` — `vpn.py` enforces 1.0–2.5 s `max(...)` timeout floors overrunning tight caller deadlines and `start_recovery_app` (`L693, 722`) checks only `"error:"`/`"does not exist"` without invalidating stale component cache on `AdbError`; `adb.py:1169, 1202, 1218, 1260-1262` `saw_clean_shell` masks later `am start` `AdbError`s as `"<pkg> is not installed"`.
12. **`H-N7` (`explore/nsf2-robustness`):** `robotapp/reconnect.py:84-101, 116-155, 295-338, 394-422` — Samsung denylist omits `sm_`/`sm-`/`galaxy` prefixes, transport cache never strips forbidden targets, `_matches_this_phone` (`L330-333`) runs `shell getprop` before checking `_is_forbidden_target`, and `find_on_lan_5555` (`L395-415`) skips mDNS exclusion when `usb_serial=""`.
13. **`H-N8` & `H14` (`explore/nsf2-robustness`):** `robotapp/window.py:377-400` (`_pid_alive` missing 64-bit `ctypes` `argtypes`/`restype`); `robotapp/warmup/probe_device.py:783-805` (`open_pinned_usb_phone` omits `verify_identity_on_relink=True` and `verify_hardware_identity()`); `robotapp/warmup/probe_recovery.py:155-176` (`_stop_user11_verified` fails open on bare `except Exception` / empty `cmd user list` / unparseable `parse_users`).

---

## 3. TIER B — QUALITY / PRECISION HIGH ITEMS (Fix Before Real-Brand Rollout; Non-Blocking for `vtubers` Staging)

1. **`H-N1` / `H1` (`explore/niche-seed-feed-2` — `robotapp/warmup/creators.py:87, 177-191, 468-524`):** 1-edit Levenshtein on all `>=8`-char roots (`sololive`/`halolive`/`ironhouse`/`ytuber_clips`/`holocute`), `d->ol/lo` substring match (`hd_olive_oil`), broad `"holo"`, `"vallure"` in `compound_roots`, and loose 2-token `cooccur_groups`.
2. **`H2` (`explore/niche-seed-feed-2` — `robotapp/warmup/niche_extract.py:13, 132-152, 284-298, 449-491, 538-572`):** IG audio captures `"Followed by ..."` noise; TT `_tt_sound_owned_by_creator` returns `True` on blank `title_display` / 3-char prefix and leaks viral audio on `:id/psc`/`:id/ptm`; YT `_extract_youtube_signals` leaks `vision:ocr` into `sig.handles`/`sig.extra`.
3. **`H6` & `H7` (`explore/nsf2-fixes` — `robotapp/warmup/clip_length.py:21, 37-60, 228-242, 347-412`, `base.py:1356-1357`):** Caption prose `"of 5 seconds"` matches `_SEEK_WORDS_OF_RE` as `len_src="ui"`; XML-dump latency skews `dt` estimates between pre-dump/post-dump timestamps on TT `:id/vxb` & IG scrubber.
4. **`H8` (`explore/niche-seed-feed-2` — `robotapp/warmup/playback_proof.py:257-282, 834-836, 871-872`):** `extract_player_time_s()` returns `None` on real YT Shorts seekbars (`resource_id=""`), and `evaluate_playback_proof()` falsely rejects looped clips (`end_time_s <= start_time_s`) as `"player_time_stalled"`.
5. **`H9` (`explore/nsf2-fixes` — `robotapp/warmup/nichebench.py:2077-2103, 2347-2350`):** `check_environment()`, `refresh_feed_tab()`, `_back_to_feed()`, and `gate.tap()` run before the `try:` block catching `SessionCutoff("window_cutoff")`.
6. **`H-N9` (`explore/niche-seed-feed-2` — `robotapp/warmup/feed_enrich.py:452-577, 765-869`):** `_is_optional_tap_guard_cutoff()` swallows `write_guard`/`search_guard` cutoffs, and `expand_min_s`/`ocr_min_s` (`114.5–160.5 s` on 20-item feeds) starve expand & OCR inside `65–105 s` `feed_reserve_s`.
7. **`H-N10` (`explore/niche-seed-feed-2` — `robotapp/warmup/youtube.py:70-71, 3078-3095`):** Accepts 1-char `@9` handles and omits `_YT_CTA_WATERMARK_RE` on the primary creator match (`y >= 0.60h`).
8. **`H11` (`explore/niche-seed-feed-2` — `tiktok.py:1537-1547`, `instagram.py:1627-1637`, `youtube.py:2418-2428`):** Post-watch loops copy the previous clip's caption onto a drifted creator (`same_creator=False`) when `f_caption` is empty.
9. **`H13` (`explore/niche-seed-feed-2` — `robotapp/warmup/nichebench.py:2405-2431`):** `run_live` creates the run directory before acquiring `PhoneLock` / checking `WindowGuard`, leaving orphan empty dirs on `LockHeld`/`OutsideWindow`.
10. **`H17` & `H18` (PARTIAL — `explore/niche-seed-feed-2` + `explore/nsf2-youtube` — `youtube_route.py:211-260, 311-315, 450-475, 513-715`, `youtube.py:1023-1033, 2951-2960`):** `is_blank_litho_shorts_grid()` returns `False` when any ad/clickable node sits in `:id/results`; `recover_from_blank_shorts_grid()` omits user check, passes filtered elements, uses stale `post_page`, and rejects >1 `@handle`; `youtube_route.py:311` still breaks non-branch hyphenated titles like `"hololive ホロライブ - VTuber Group"` (20 `-EN`/`-ID` titles rescued via `youtube.py:2957`).
11. **`H27` / `H28` (`explore/nsf2-fixes` — `robotapp/warmup/tiktok.py:1837-1861`):** `_follow_creator()` matches profile stat counter `:id/tf5` (`"Following"`), uses wall-clock `time.monotonic()` with zero `check_environment()`, and never verifies the opened profile handle.

---

## 4. TIER C — MEDIUM & LOW FOLLOW-UPS (Non-Blocking for Landing)

1. **`M-C19-1` (NEW from `30e2e7d` — `explore/nsf2-fixes` + `explore/nsf2-youtube`):**
   - `robotapp/warmup/nichebench.py:2323`: `write_author = creator or creator_ref` prefers TikTok `:id/title` display name over `sig.primary_handle` (`creator_ref`), recording `handle:@<display name>` in `has_engaged` / `is_own_account`.
   - `robotapp/warmup/niche_writes.py:63-67, 128-142, 216, 275`: `_read_live_write_elements()` falls back to stale `fallback_elements` when live filtered `raw` is empty (e.g., stripped lockscreen) and callers discard `_is_live`; YT `_find_like_control()` omits `e.clickable` and caption exclusions.
2. **`M-C17-1` (`explore/nsf2-youtube` `0212683`, `404ee84`):** `youtube.py:550-564` passes filtered `cur` to `check_environment(cur)`, uses 8 s-throttled `check_environment()` after `press_back()`, and skips focus check on `attempt == 2`; `youtube.py:1616-1681` `_find_channel_results` lacks `check_environment()` and Shorts player (`:id/reel_recycler`) back-out.
3. **`M-C16-1` (`explore/nsf2-youtube` `07396cd` + `explore/nsf2-fixes` `30e2e7d`):** `niche_writes.py:92-102` `_author_matches()` fails open when live creator `got` is empty (e.g., handleless ad overlay).
4. **`M-C15-1` (`explore/nsf2-youtube` `b3dbe8d`):** `ui.py:928, 935, 1052-1067` `_write_with_self_heal` checks 5-tuple instead of `_is_fatal_guard_error(exc)` (masking `SessionCutoff` as `TimeoutError`); `_tap_u2_field` catches bare `Exception`.
5. **`M-C13-1` (`explore/nsf2-youtube` `129d030`):** `base.py:888-894, 971-972, 1008-1023` — `has_os_dialog_id` matches `android:id/statusBarBackground` / `navigationBarBackground`, `gms_help_overlay` emits `"focus recovered"` without verifying target app returned, and `phone.focused_window()` defaults to `timeout=20`.
6. **`M-C12-1..4` & `cli.py:2524, 3024`:** `nichebench.py:2039` IG edittext ID typo (`_multiline`), `tiktok.py:608-1167` `long_session` spin when remaining `< min_watch_s`, `youtube.py:2990` OCR-only caption canonicalizer, `cli.py:2524` plain `NeedsHuman` caught as warning during `--sample-feed-niche`, and `cli.py:3024` missing `except LockHeld:` returning `EXIT_LOCKED` (LOW).
7. **`M-C11-1..3`, `M-C10-6(c)/(d)`, `M-C3-1`:** `recovery.py:78-102` generic `:id/view_pager` & empty-ID overlay; `nichebench.py:2705-2714` pre-cleanup order; `clip_length.py:356-391` stale `last_tt_progress` on drop to `0.0`; `base.py:1280-1291` `_playback_proof_active` skips `u2.detach()` on long-form YT watches; `ui.py:654-670` `_shorts_ocr_y_range` crops top 40% on all fullscreen YT Shorts OCR calls.
8. **Pre-existing `main` safety holes (not introduced by NSF2 branches; track separately):** `_open()` force-stop before `_guard_no_prior_publish`, missing GTA 6 / User 0 guards in `cmd_login`/`cmd_post`/`cmd_sitting`, and `U2Screen` User 0 `XOSLauncher` force-stop.

---

## 5. Cycle 1–19 Resolution Tracker (Closed Findings)

| Closed Finding | Fixed In | Verification Summary |
| --- | --- | --- |
| **All 22 -> 0 test failures** | Cycles 2–19 | Progressed `2102/2124` (22 fail) -> `2116/2134` (18 fail) -> `2164/2167` (3 fail) -> **`2181/2181` (0 fail, 6 consecutive 100% green runs)** |
| **ALL `explore/niche-image-check` CRITICAL/HIGH/MEDIUM (`C-N6`, `H-N3 #1–#4`, `H-C10-3..6`, `M-C10-3..5`, `M-C12-5`, `8f772ff`)** | `8bc0106`, `7c86f1a`, `28b100d`, `fa8feaf`, `a888c1c`, `6ebc4f6`, `8f772ff` | **`0` open CRITICAL, `0` open HIGH**; `35/35` `test_niche_image.py`, live `img_ig_2` doubled recall with `0/8` FP; `_has_blocking_systemui_overlay` verified across 56 real XML fixtures (`55/56` benign chrome pass, `1/56` keyguard blocks) |
| **Cycle 1 `H5` (stale pre-watch bounds before writes)** | `07396cd` (`nsf2-youtube`), `30e2e7d` (`nsf2-fixes`) | Live `screen.elements()` + YT Litho OCR + `_author_matches()` before Like/Follow/Subscribe across all 3 platforms (minor edge cases in `M-C16-1` & `M-C19-1`) |
| **`C10` (`base.py` & `youtube.py`) + `C-C10-1` + `C-C10-2` (YT half)** | `781fe0d`, `129d030` | Verified `_is_fatal_stop` / `_is_youtube_fatal_stop` at `base.py:1366-1368, 1503-1505` and all `youtube.py` catches |
| **`C1` (`U2Screen.tap_xy` no-retry), `C-C3-1`, `C-C3-2` (User 0 & notif), `H-C10-1`, `H-C10-2`, `H-C10-7`, `H-C10-8`, `H-C3-1`, `H-C3-2`, `H-C3-4`, `H3`, `H12`, `H15`, `H26`, `Main #3/#4`, `H-N11`** | Cycles 3–14 | All closed and covered by passing unit tests |

---

## 6. `main` Landing Plan for the PM (Do Not Merge Directly Yet)

Because `explore/nsf2-integration` (`6eda114`) already resolves every cross-branch conflict cleanly (`0` code conflicts vs `origin/main` `78b7098`, `2181/2181` tests green), the safest, fastest landing path is a **2-option staged plan**:

### Option A (Recommended): One Hardening Pass on `explore/nsf2-integration`, Then Single Clean Landing on `main`
1. **Optional immediate win (Stage 0 — zero blockers):** `explore/niche-image-check` (`a63d66b`, default OFF behind `ROBOTAPP_NICHE_IMAGE_CHECK=1`) already has **`0` CRITICAL and `0` HIGH blockers** plus live IG (`img_ig_2`) and integrated TT (`integ_img_tt_2`) proof, and can land independently at any time if desired.
2. **Three zero-overlap hardening work packages on `explore/nsf2-integration`** (can run in parallel, ~1–2 hours total, zero phone use until final smoke):
   - **WP1 — Core Safety & ADB/UI/VPN (`robotapp/{recovery.py, popups.py, input_driver.py, ui.py, adb.py, vpn.py, reconnect.py, window.py, cli.py, spaces.py}` + `probe_device.py`/`probe_recovery.py`):**
     Close `C-N1`, `C-N2`, `C-N3`, `C-N5`, `C-C10-2`, `C10` (`recovery`/`vpn`), `H-C11-1`, `H-C17-2` (`spaces.py`), `C-N4`, `H-N4`, `H-N5`, `H-C3-3`, `H-N6`, `H4`, `H-N7`, `H-N8`, `H14`.
   - **WP2 — Warmup Guards & Focus/Writes (`robotapp/warmup/{base.py, niche_writes.py, first_post.py, tiktok.py, instagram.py, youtube.py}`):**
     Close `C4`, `C6`, `C10` (`tiktok`/`instagram`), `C11`, `C12`, `H-C17-1`, `H-C17-2` (`base.py`), `H-C12-2` (`tiktok.py`), `H-C12-3`, `H-C12-4`.
   - **WP3 — Nichebench, Evidence, & Creators Isolation (`robotapp/warmup/{nichebench.py, playback_proof.py, creators.py, feed_enrich.py, learned_creators.py}` + `tools/nsf2_evidence.py`):**
     Close `C2`, `C3`, `C5`, `C7`, `C8`, `C9`, `C10`/`H-C12-2` (`nichebench.py`), `H-C12-1`.
3. **Add regression tests for the Cycle 3–19 test gaps:**
   - `screen_locked` through `filter_app_elements()` / `youtube.py` / `watch_slice_loop`, PIN/bouncer fail-closed, unlocked Notification Shade, and `wake_screen_stealth()` fatal-stop propagation (`H-C17-1`, `H-C17-2`).
   - `recovery.py:152` `mCurrentFocus=null` + `ChallengeActivity` line 1 (`H-C11-1`) and modal `:id/title`/`:id/desc` Guard 0 (`C-N1`).
   - `popups.py` `android:id/content` non-match (`C-N2`), `input_driver.py` pre-write `dispatched=True` (`C-N3`), `probe_device.py` wrong-handle non-overwrite (`C-N5`).
   - `creators.py` GTA 6 Clips deny with `extra_keywords`/`learned_handles` (`C7`), `ProbeDriver` store isolation + corrupt-JSON non-wipe (`C9`), `WatchEvidence` post-seed detach (`C2`), `playback_proof.py` `driver.sleep` restore (`C5`).
   - `_dismiss_foreign_pip` empty `dumpsys`, `_mkdir_with_retry` final `FileExistsError`, `refresh_feed_tab` empty `fore_app()` / Launcher exit, `_open_channel_filter` deadline & GMS Help on `"Search filters"` (`H-C12-1..4`).
4. **Pre-landing gate commands (exact):**
   - `python -B -m compileall -q robotapp tools tests` -> exit `0`
   - `git merge-tree --write-tree --name-only origin/main HEAD` -> verify `0` code conflicts (resolve only `HANDOFF.md` by keeping `main`'s current Active Tasks table)
   - Full Python 3.12 pytest (`PYTHONPATH=...`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`): `pytest --tb=short` -> `100%` pass (`0` failures)
   - 1 post-hardening live smoke per platform (`tt`, `ig`, `yt` on `vtubers` User 11, outside `05:30-10:00 WIB`, `< 43 C`, shared `PhoneLock`, verifying clean User 0 / `Asia/Jakarta` / `PhoneLock` release)
5. **Merge to `main` (PM executes):**
   - `git checkout main && git pull --ff-only origin main`
   - `git merge --no-ff explore/nsf2-integration` (keeping `main`'s `HANDOFF.md` during conflict resolution)
   - Re-run `compileall` + targeted smoke tests (`test_nsf2_robust_*.py`, `test_niche_image.py`, `test_nsf2_allow_writes.py`, `test_recovery.py`, `test_popups.py`)
   - Push `main` under `Horali`, keep `ROBOTAPP_NICHE_IMAGE_CHECK` OFF by default, and schedule Tier B items (`H-N1`/`H1`, `H2`, `H6`–`H9`, `H-N9`, `H-N10`, `H11`, `H13`, `H17`/`H18`, `H27`/`H28`) before expanding warmup writes beyond `vtubers`.
   - **Rollback guardrail:** Because `main` lands via a single `--no-ff` merge commit, `git revert -m 1 <merge_sha>` restores pre-NSF2 `main` cleanly in one step if any morning run regresses.

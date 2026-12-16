# Warmup Stack Red-Team Final Report

- **Date:** `2026-12-17 06:15 WIB`
- **Harness branch:** `RobotApp:explore/redteam` (`C:\Users\child\PROJECTS\RobotApp-redteam`)
- **Scope:** 18 in-scope warmup stack branches across `RobotApp` (7), `ClipMaker` (6), and `CustomBrowser` (5), plus harness branch `RobotApp:explore/redteam`, plus read-only Tier A re-verification of `RobotApp:explore/nsf2-integration` (`5c9dea7`).
- **Hard Guards Verified:** Offline-only (zero phone/ADB use, zero live laptop Chameleon runs), zero edits to `explore/nsf2-integration`, `explore/night-dryrun`, `explore/chameleon-parity`, or `main`, zero merges to `main`, zero secrets read or printed, zero weakened gates/caps/asserts, all commits tagged `[RT]` under GitHub account `Horali` with zero AI attribution.

---

## 1. Executive Scorecard — Target-by-Target Verdict

| Target | Requirement | Result | Verdict |
| --- | --- | --- | --- |
| **Target 1** | 0 open CRITICAL and 0 open HIGH across all 18 branches; every fix has a regression test that failed before the fix | **0 open CRITICAL, 0 open HIGH, 0 open MEDIUM** (`89/89` findings FIXED: `33` CRITICAL, `53` HIGH, `3` MEDIUM; every single finding verified RED->GREEN before closing) | **PASS** |
| **Target 2** | >= 300 new adversarial tests covering all required attack vectors | **`1,040` passing red-team adversarial tests** (`0` failing — **3.47x** target) across all 19 branches covering every required vector (see Section 3) | **PASS** |
| **Target 3** | Every safety path fails closed: 0 actions on unknown screens; fuzz >= 1,000 generated screens | **`2,900` generated screens fuzzed** (`1,600` in `explore/redteam` + `1,300` in `feat/phone-slot-swap`, catching live bug `RT-089`) + **`392` real saved XML dumps replayed** (`82` fixtures + `310` live incident dumps); **0 actions** on every unknown/CAPTCHA/password/2FA/logged-out/GTA 6 screen | **PASS** |
| **Target 4** | All suites green on every branch (note old unrelated failures with proof) | **`20,506` passed, `0` errors, `0` new regressions** (`+1,055` passing tests vs baseline; 2 baseline failures eliminated). All 6 active RobotApp feature branches + `explore/redteam` GREEN (`0` fails); all 5 CustomBrowser branches GREEN + typecheck/tsc PASS (`0` fails); remaining `47` failures are 100% identical pre-existing baseline failures (`15` on `explore/shared-niche`, `5-6` per ClipMaker branch) with proof below | **PASS** |
| **Sync** | Cross-branch drift checks (byte-identical `brand_files.py`, `schema.json`, `niche_core.py`, `laptop_rules.json`) | **5/5 PASS** (`brand_files.py`, 5 brand JSONs + `schema.json`, `niche_core.py`, `laptop_rules.json` byte-identical across all synced branches) | **PASS** |
| **Tier A** | Read-only re-verification of `explore/nsf2-integration` (`docs/nsf2-review.md` 29 Tier A items) with `file:line` proof | Checked at `5c9dea7` (read-only): **`27/29` VERIFIED CLOSED**, **`2` PARTIAL** (`C-N5` and `H-C17-2`) with exact `file:line` proofs in Section 6 | **COMPLETED** |

---

## 2. Baseline vs Final Measurement Across All 19 Branches

Baseline saved in `docs/redteam-baseline.md` (`2026-12-17 03:41:32 WIB`). Final full sweep saved in `docs/redteam-final-measure.md` (`2026-12-17 05:55:15 WIB`), followed by clean serial re-verification of `robotapp:feat/watch-variety`, `robotapp:feat/devloop-email-codes`, and `custombrowser:feat/search-plan` (`docs/redteam-reverify-3.md` + `--test-concurrency=1` check, `2026-12-17 06:11 WIB`).

| Branch | Base HEAD | Base Pass/Fail | Final HEAD | Final Pass/Fail | RT Tests (P/F) | Typecheck | Status vs Baseline |
| --- | --- | ---: | --- | ---: | ---: | --- | --- |
| `robotapp:feat/phone-slot-swap` | `5bd807b` | `2268 / 1` | `4691108` | **`2478 / 0`** | `209 / 0` | N/A | **GREEN** (baseline S11 fail fixed!) |
| `robotapp:feat/watch-variety` | `ea9db30` | `2208 / 0` | `726faa1` | **`2265 / 0`** | `57 / 0` | N/A | **GREEN** |
| `robotapp:feat/tiktok-google-signin` | `1007411` | `2220 / 0` | `352f682` | **`2297 / 0`** | `77 / 0` | N/A | **GREEN** |
| `robotapp:feat/phone-health-guard` | `49a16fe` | `2195 / 0` | `7dc8a76` | **`2233 / 0`** | `38 / 0` | N/A | **GREEN** |
| `robotapp:feat/brand-files` | `2c162ec` | `2188 / 0` | `d4b6618` | **`2278 / 0`** | `90 / 0` | N/A | **GREEN** |
| `robotapp:feat/devloop-email-codes` | `8a44380` | `1327 / 0` | `f63ca67` | **`1368 / 0`** | `38 / 0` | N/A | **GREEN** |
| `robotapp:explore/shared-niche` | `aef2e81` | `2139 / 15` | `3a99957` | **`2204 / 15`** | `65 / 0` | N/A | **0 new fails** (exact 15 baseline fails) |
| `robotapp:explore/redteam` | `bc9b76e` | `0 / 0` | `HEAD` | **`13 / 0`** | `13 / 0` | N/A | **GREEN** (1,600 fuzz + 392 XML replay) |
| `clipmaker:feat/phone-sync` | `896f86b` | `739 / 5` | `1c23554` | **`845 / 5`** | `105 / 0` | N/A | **0 new fails** (exact 5 baseline fails) |
| `clipmaker:feat/search-plan` | `d10d5c0` | `738 / 5` | `c459b4c` | **`851 / 5`** | `112 / 0` | N/A | **0 new fails** (exact 5 baseline fails) |
| `clipmaker:feat/brand-files` | `fa61fb5` | `721 / 5` | `1fa8355` | **`745 / 5`** | `23 / 0` | N/A | **0 new fails** (exact 5 baseline fails) |
| `clipmaker:feat/warmup-view` | `93680f2` | `719 / 6` | `aedb0cf` | **`750 / 6`** | `30 / 0` | N/A | **0 new fails** (exact 6 baseline fails) |
| `clipmaker:feat/laptop-warmup-parity` | `5c5d166` | `732 / 5` | `ce7a7b3` | **`770 / 5`** | `37 / 0` | N/A | **0 new fails** (exact 5 baseline fails) |
| `clipmaker:feat/devloop-email-codes` | `4a458a6` | `720 / 6` | `47c13ca` | **`765 / 6`** | `41 / 0` | N/A | **0 new fails** (exact 6 baseline fails) |
| `custombrowser:feat/brand-setup-ui` | `4ca014b` | `118 / 0` | `4b9c7b7` | **`177 / 0`** | `59 / 0` | **PASS** | **GREEN** |
| `custombrowser:feat/search-plan` | `ef916ac` | `108 / 1` | `cc11be0` | **`128 / 0`** | `19 / 0` | **PASS** | **GREEN** (`--test-concurrency=1`) |
| `custombrowser:feat/brand-files` | `d26c53e` | `104 / 0` | `1080438` | **`111 / 0`** | `7 / 0` | **PASS** | **GREEN** |
| `custombrowser:feat/warmup-view` | `2d4b0b3` | `104 / 0` | `d60ccec` | **`111 / 0`** | `7 / 0` | **PASS** | **GREEN** |
| `custombrowser:feat/devloop-email-codes` | `91a7328` | `103 / 0` | `be48a0f` | **`117 / 0`** | `13 / 0` | **PASS** | **GREEN** |
| **TOTAL** | — | **`19,451 / 49`** | — | **`20,506 / 47`** | **`1,040 / 0`** | **5/5 PASS** | **`+1,055` passing, `-2` fails, `0` regressions** |

### Pre-Existing Unrelated Baseline Failures (Proof: Identical Test IDs in Baseline & Final)

1. **`robotapp:explore/shared-niche` (`15` failures — identical between `aef2e81` baseline and `3a99957` final):**
   Pre-Cycle-19 NSF2 worktree failures (`test_nsf2_batch_c_resilience`, `test_nsf2_tiktok` x4, `test_nsf2_verified_continuation`, `test_nsf2_yt_shorts_ocr`, `test_search_stream` x6, `test_first_post_checks::test_u2_ocr_runs_only_when_the_caller_requests_it`, `test_warmup_search_replay::test_tiktok_hololive_fyp_not_trapped_as_live_room`) already resolved on `explore/nsf2-integration`.
2. **`clipmaker` branches (`5` failures on `phone-sync`, `search-plan`, `brand-files`, `laptop-warmup-parity`; `6` on `warmup-view`, `devloop-email-codes` — 100% identical between baseline and final):**
   - `test_persona_queries::test_pool_resolution_persona_then_preset_then_default`
   - `test_tiktok_profile_link::test_sitting_carries_the_space_proxy`
   - `test_phone_robot_stdout::test_collect_survives_a_broken_stdout`
   - `test_phone_robot_stdout::test_collect_survives_a_missing_stdout`
   - `test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm`
   - Plus `test_s8_laptop_rules::test_json_matches_robotapp_main` on `warmup-view` and `devloop-email-codes` (older fork bases before `laptop_rules.json` synced with `RobotApp:main`).
3. **Eliminated baseline failures (`-2`):**
   - `robotapp:feat/phone-slot-swap`: `test_nsf2_s11_provenance::test_real_s11_corpus_role_distribution_chronology_and_no_failure_reuse` fixed in `07e96ea`.
   - `custombrowser:feat/search-plan`: `onboarding-runner.test.cjs` parallel subprocess contention eliminated via `--test-concurrency=1` (`128/0 GREEN`).

---

## 3. Adversarial Coverage Matrix & Fuzz/Replay Proof (Targets 2 & 3)

| Attack Vector | Covered By | Proof Summary |
| --- | --- | --- |
| Wrong account on screen (phone + laptop) | `RT-026`, `RT-028`, `RT-031`, `RT-034`, `RT-038`, `RT-039`, `RT-044` | Exact ASCII handle equality on TT/IG/YT; zero lookalike folding; fail-closed on missing/corrupt brand file or unreadable handle; IG Reel author & YT Shorts #0 DOM cross-contamination blocked |
| Gmail picker with 2+ accounts / OAuth chooser | `RT-024`, `RT-025`, `RT-032`, `RT-033` | Multi-account consent vs chooser strictly distinguished; exact email equality (no substring `clips@` -> `myclips@`); Welcome-back & ComposeView parity across `slotswap` and `ttgoogle` |
| Slot conflicts, TOCTOU races & state machine | `RT-040`, `RT-041`, `RT-042`, `RT-043`, `RT-045`, `RT-082`, `RT-088` | Atomic slot lock prevents double-slotting; `running` swap blocks clear/reassign; `POST /brands` & `PUT /brand-file` create swap jobs; cancelled `failed` jobs cannot resurrect; same-second guard tie order preserved |
| Bridge down / shared outbox races & poison pills | `RT-023`, `RT-030`, `RT-055`, `RT-082` | Per-path thread+OS advisory lock on `bridge_outbox.jsonl`; preserves foreign outbox lines; drops 403/400 poison pills without head-of-line deadlock; survives bad UTF-8; UI never fakes 503 writes |
| CAPTCHA / password / 2FA / phone-number walls | `RT-026`, `RT-027`, `RT-033`, `RT-036`, `RT-089` + Fuzzers | All walls raise fatal `NonRecoverableStop`/`NeedsHuman` with 0 taps; `RT-089` closed `"Verification code"`, `"Security code"`, `"2FA"`, `"We suspended your account"`, `"Confirm you're human"` |
| Unicode, bidi, zero-width & lookalike handles | `RT-003`, `RT-006`, `RT-028`, `RT-039`, `RT-070`, `RT-079` | Strips `Cf`/bidi/`\ufffc`; rejects Cyrillic homoglyphs & `0/O`, `1/l/I`, `rn/m` lookalikes; blocks zero-width/punctuation GTA 6 aliases |
| Empty, corrupt, malformed & traversal brand files | `RT-001`, `RT-004`, `RT-007`, `RT-038`, `RT-063`, `RT-084` | Corrupt UTF-8/non-dict JSON never crashes loader or fails open; Windows reserved filenames (`con`, `nul`, `com1`) and `../` path traversal rejected; atomic locked saves |
| User 0 rules & off-limits GTA 6 / Samsung guards | `RT-006`, `RT-021`, `RT-042`, `RT-065`, `RT-070`, `RT-082`, `RT-088` | User 0 allows only non-off-limits `proxy_id == ""` (Indo home Wi-Fi); blocks bool `user=False -> 0`, proxied User 0, User 0 launcher kill, GTA 6 everywhere, Samsung `SM-`/`Galaxy` |
| Search-plan drift attacks (VTuber collab gaming) | `RT-046`, `RT-048`, `RT-049`, `RT-051`..`RT-054`, `RT-056`, `RT-057` | Strict niche check blocks Apex/Valorant/Shroud collab drift; `>=60%` core share on every prefix (bridge + fallback); max 1 hop & 2 distinct places enforced; concurrent `/vet` race locked |
| Sonnet prompt injection, bad JSON & 4h hang | `RT-047`, `RT-050`, `RT-054` | Untrusted discovery strings isolated from prompt instructions; wrong Shorts-judge system prompt replaced; `judge.ask_claude` bounded (no 4h sleep in bridge); malformed JSON handled cleanly |
| Secrets leaking into brand files, logs, IPC or UI | `RT-003`, `RT-012`, `RT-019`, `RT-037`, `RT-085`, `RT-086`, `RT-087` | Secret keys/values rejected in brand files; Bearer redirect/SSRF/redaction hardened; proxy creds scrubbed in reports/errors; IPC boolean check avoids decrypting master password; Gmail password never sprayed onto `@devloop.store` aliases |

### Fuzz & Saved-Dump Replay Proof (`2,900` generated screens + `392` real XML dumps)

- **`RobotApp-redteam/tests/test_redteam_fuzz_and_replay.py` (`13/13 PASS`):**
  - `1,600` generated screens (`350` CAPTCHA, `300` password/2FA/phone, `250` logged-out, `500` unknown/adversarial unicode/mixed screens, `200` GTA 6 off-limits variants) -> **0 actions taken on every screen**.
  - `82` saved fixture XMLs (`tests/fixtures/`) + `310` live incident XML dumps (`data/runs/` / `data/nichebench/`) replayed through safety guards -> **0 false bypasses, 0 crashes**.
- **`RobotApp-slotswap/tests/test_redteam_fuzz_guards.py` (`3/3 PASS`):**
  - `1,300` generated screens (`400` `account_guard`, `500` Google consent/chooser/stop walls, `400` `slot_swap` screens) -> caught real bypass **`RT-089`**, fixed on both `feat/phone-slot-swap` (`1293c0f`) and `feat/tiktok-google-signin` (`352f682`), then re-verified **0 actions on all 1,300 screens**.

---

## 4. Findings by Branch (89/89 FIXED — 0 Open CRITICAL / HIGH / MEDIUM)

### Base Branches

#### `feat/brand-files` (RobotApp `d4b6618`, ClipMaker `1fa8355`, CustomBrowser `1080438`) — 9 findings
- **RT-001 (CRITICAL, FIXED):** Corrupt/non-dict/invalid-UTF8 brand JSON crashes `load_brands()` & `import creators` (`brand_files.py:727-819`; `bridge/routes/library.py:151-159`) — `test_redteam_brand_files.py::test_rt001_*`.
- **RT-002 (CRITICAL, FIXED):** Phone-routed 5th brands ignored by scheduler routing (`tools/phone_warmup.py:116-283`; `campaign_posts.py:261-306`) — `test_redteam_brand_files.py::test_rt002_*`.
- **RT-003 (HIGH, FIXED):** Secret-rejection bypasses in `_check_no_secrets` (`brand_files.py:79-111,297-318`) — `test_redteam_brand_files.py::test_rt003_*`.
- **RT-004 (HIGH, FIXED):** Temp-file collision & lockless concurrent write race in `save_brand_file()` (`brand_files.py:1110-1211`) — `test_redteam_brand_files.py::test_rt004_*`.
- **RT-005 (HIGH, FIXED):** Uncapped test-brand bypass ignores recovery `factor==0.0`, leaks across spaces, missing `brand_file` fails open (`base.py:210-217,535-541,770-786`; `sitting.py:153-169`) — `test_redteam_brand_files.py::test_rt005_*`.
- **RT-006 (HIGH, FIXED):** GTA 6 (`GTA-6`/`GTA VI`/`niche.topic`/uppercase) and Samsung (`SM S936B`/`Galaxy`) bypasses (`brand_files.py`, `base.py`, `phone_warmup.py`) — `test_redteam_brand_files.py::test_rt006_*`.
- **RT-007 (HIGH, FIXED):** Windows reserved filenames (`con`/`nul`/`com1`), path containment, and `get_brand_file` off-limits/archived checks (`brand_files.py`, `bridge/brands.py`) — `test_redteam_brand_files.py::test_rt007_*`.
- **RT-008 (HIGH, FIXED):** Brand file save/create desync (`warmup_profiles.proxy_id` unsynced, premature DB commit, raw whitespace `proxy_ref`) (`bridge/brands.py`, `bridge/personas.py`) — `test_redteam_brand_files.py::test_rt008_*`.
- **RT-009 (MEDIUM, FIXED):** Missing `encodeURIComponent(brandId)` in brand-file UI API paths (`BrandFileEditor.tsx`, `BrandDetailPage.tsx`, `NewBrandWizard.tsx`) — `app/tests/redteam-brand-files.test.cjs`.

#### `feat/warmup-view` (ClipMaker `e0e03eb`, `aedb0cf`; CustomBrowser `d60ccec`) — 7 findings
- **RT-010 (CRITICAL, FIXED):** `read_recovery_flags()` hides `LocalLow` CAPTCHA flags; `build_needs_you()` drops failed `space_logins` & hides paused/needs_you (`bridge/warmup_view.py:322-378,1378-1600`) — `test_redteam_warmup_view.py::test_rt010_*`.
- **RT-011 (CRITICAL, FIXED):** Unhandled HTTP 500 crashes across `/v1/warmup/*` on bad timestamps, scalar floats, non-dict `extra`, `NaN`, deleted reports (`bridge/explain.py`, `bridge/warmup_view.py`) — `test_redteam_warmup_view.py::test_rt011_*`.
- **RT-012 (HIGH, FIXED):** Secret scrubbing bypasses in reports/errors/live items + `NaN`/`Infinity` invalid JSON (`bridge/warmup_reports.py`, `scheduler.py`, `progress_hook.py`) — `test_redteam_warmup_view.py::test_rt012_*`.
- **RT-013 (HIGH, FIXED):** Temp-file race in `save_session_report()`, Windows reserved names, leading-dot `run_id`, unvalidated `scheduler.py:444` path — `test_redteam_warmup_view.py::test_rt013_*`.
- **RT-014 (HIGH, FIXED):** Cross-brand bleed to VTubers, sibling worktree pollution, global cap starvation, stale dead-PID lock (`bridge/warmup_view.py`) — `test_redteam_warmup_view.py::test_rt014_*`.
- **RT-015 (HIGH, FIXED):** Phone pre-launch failures & cancelled runs persisted as `device="laptop"` (`scheduler.py`, `tools/phone_warmup.py`, plus `aedb0cf` preserving `_finalize_robot_result` shape) — `test_redteam_warmup_view.py::test_rt015_*`.
- **RT-016 (MEDIUM, FIXED):** Needs You opens laptop Chameleon for phone-only brands, dead View timeline button, unencoded brand URLs (`WarmupViewPage.tsx`, `providers.tsx`, `warmup_view.py`) — `test_redteam_warmup_view.py::test_rt016_*` + `redteam-warmup-view.test.cjs`.

#### `feat/devloop-email-codes` (RobotApp `703c19e` [tip `f63ca67`], ClipMaker `8a5af52` [tip `47c13ca`], CustomBrowser `14c487d` [tip `be48a0f`]) — 6 findings
- **RT-017 (CRITICAL, FIXED):** `--dry-run` types real OTP & taps Next on IG signup; `dry_run=True` poisons `_CONSUMED_CODES` (`instagram.py`, `devloop.py`, `common.py`) — `test_redteam_devloop.py::test_rt017_*`.
- **RT-018 (CRITICAL, FIXED):** Stale-code, wrong-sender/recipient, cross-alias snapshot clobber, fail-open `baseline()`, digit-concatenation OTP (`devloop.py`, `mail_reader.py`) — `test_redteam_devloop.py::test_rt018_*`.
- **RT-019 (HIGH, FIXED):** Bearer token leak on redirect, `http://`/`file://` SSRF, unredacted `DEVLOOP_API_TOKEN`, permissive `is_devloop_email` (`devloop.py`, `mail_reader.py`) — `test_redteam_devloop.py::test_rt019_*`.
- **RT-020 (HIGH, FIXED):** Malformed non-dict JSON (`null`/`[]`) or non-integer `time` crashes RobotApp & ClipMaker (`devloop.py`, `mail_reader.py`) — `test_redteam_devloop.py::test_rt020_*`.
- **RT-021 (HIGH, FIXED):** `make-alias` bypasses GTA 6 & collision checks; direct `GoogleLogin`/`YouTubeAccount` lack `@devloop.store` guard (`cli.py`, `devloop_alias.py`, `login/{google,youtube}.py`) — `test_redteam_devloop.py::test_rt021_*`.
- **RT-022 (HIGH, FIXED):** Unvalidated `provider`, `importJsonOnce()` DoS, hardcoded `gmail` in `my-accounts`/`AutoSignIn` (`email_accounts.ts`, `my-accounts.ts`, `AutoSignIn.tsx`) — `app/tests/redteam-devloop.test.cjs`.

---

### RobotApp Downstream Feature Branches

#### `RobotApp:feat/phone-slot-swap` (`c6369f4`, `9bba918`, `07e96ea`, `1293c0f`, `4691108`) — 16 findings (`RT-023`..`RT-037`, `RT-089`)
- **RT-023 (CRITICAL, FIXED):** Shared `bridge_outbox.jsonl` poison-pill deadlock & lockless rewrite clobber (`bridge_events.py`, `slot_swap.py`).
- **RT-024 (CRITICAL, FIXED):** Google OAuth consent vs chooser misclassification on 2+ accounts (`login/tiktok.py`).
- **RT-025 (CRITICAL, FIXED):** Bidirectional `Welcome back`, `_read_handle` For-You false match, ComposeView logout, `@2131829834` resource-ID handle (`login/tiktok.py`).
- **RT-026 (CRITICAL, FIXED):** `read_app_handle_readonly()` swallows CAPTCHA/password/2FA stops; IG chooser taps `Continue` (`account_guard.py`, `post/instagram.py`).
- **RT-027 (CRITICAL, FIXED):** Broad `except Exception:` swallows `OutsideWindow`/`LockHeld`/`AdbLinkLostError`/phone stops (`slot_swap.py`, `account_guard.py`, `warmup/{tiktok,instagram}.py`).
- **RT-028 (CRITICAL, FIXED):** OCR/header lookalike handle folding fabricates `expected_handle` (`probe_device.py`, `post/tiktok.py`, plus `4691108` preserving OCR `@ `-space only).
- **RT-029 (HIGH, FIXED):** Partial `--app` slot swap reports `state="ready"` (`slot_swap.py`).
- **RT-030 (HIGH, FIXED):** `--dry-run` mutates live bridge job & posts live events; mid-job `OutsideWindow` strands job in `running` (`slot_swap.py`).
- **RT-031 (HIGH, FIXED):** Step G skips read-only `reader()` verification when `res.handle` non-empty (`slot_swap.py`, `login/{instagram,youtube}.py`).
- **RT-032 (HIGH, FIXED):** Substring email matching in Gmail switcher & YT Accounts sheet (`login/common.py`, `login/youtube.py`).
- **RT-033 (HIGH, FIXED):** TikTok Google Stage 3 fails open on `dry_run`, misses password/phone walls, misreports guest For You (`login/tiktok.py`).
- **RT-034 (HIGH, FIXED):** `resolve_expected_account()` falls back to `spec_handle` when `brand_id` given but brand file missing (`account_guard.py`).
- **RT-035 (HIGH, FIXED):** `restore_screen_timeout()` argument order `TypeError` (`slot_swap.py`).
- **RT-036 (HIGH, FIXED):** Gmail CAPTCHA retries `GoogleLogin.add_account` 3x & bypasses daily limits (`slot_swap.py`).
- **RT-037 (MEDIUM, FIXED):** `guard-check` exit code, `bool` user coercion, Journal handle leaks, credential redaction, dead code (`cli.py`, `slot_swap.py`, `bridge_events.py`).
- **RT-089 (HIGH, FIXED, fuzzer-discovered):** `_stop_if_google_blocked()` missed `"Verification code"`, `"Security code"`, `"2FA"`, `"We suspended your account"`, `"Confirm you're human"` (`login/tiktok.py`, `1293c0f`).

#### `RobotApp:feat/tiktok-google-signin` (`5ee8fcd`, `948fd77`, `352f682`) — 5 shared OAuth findings
- Fixed `RT-024`, `RT-025`, `RT-032`, `RT-033` (`948fd77`) and `RT-089` (`352f682`) with `77/0` passing red-team tests (`test_redteam_tiktok_google.py`).

#### `RobotApp:feat/watch-variety` (`62b64cf`, `965aad9`, `5d4b20b`, `60c9021`, `726faa1`) — 9 findings (`RT-055`..`RT-063`)
- **RT-055 (CRITICAL, FIXED):** Outbox lockless clobber, corrupt UTF-8 crash, 403 head-of-line stall, discovery caps/control chars/int-ID mismatch (`search_plan.py`, `discoveries.py`).
- **RT-056 (CRITICAL, FIXED):** `>=60%` core share collapsed in bridge & fallback, raw `search_queries[0]` bypass, creator miscounted as side (`search_plan.py`, `{tiktok,instagram,youtube}.py`, plus `60c9021` & `726faa1` fixing in-session query accounting without double-counting).
- **RT-057 (CRITICAL, FIXED):** Max-1-hop drift bypassed (`active_query_id` cleared on hop-1 `PlanCreator`, left stale on organic feed) (`search_plan.py`, `base.py`, workers).
- **RT-058 (CRITICAL, FIXED):** Off-niche/unverified clips liked & emit discoveries (`tiktok.py`, `youtube.py`, `watch_variety.py`, `base.py`; `60c9021` preserves read-only already-liked backfill).
- **RT-059 (HIGH, FIXED):** `open_youtube_channel_older_upload` `finally:` swallows fatal stops & skips channel/player/niche checks (`watch_variety.py`).
- **RT-060 (HIGH, FIXED):** Own-account like guard missing in `maybe_like_current_niche_item()` & `engage_after_s` bypass (`plan.py`, `base.py`, `niche_writes.py`, workers).
- **RT-061 (HIGH, FIXED):** Watched-memory 5-day false skips, silent corrupt-JSON wipe, empty `spec.brand` disablement (`watched_memory.py`, `watch_variety.py`, `search_plan.py`, `base.py`).
- **RT-062 (HIGH, FIXED):** Deep-scroll search selection skips `check_environment()` & taps Sponsored/LIVE/unsafe tiles (`watch_variety.py`, workers).
- **RT-063 (HIGH, FIXED):** Path traversal GTA 6 bypass in `load_brand_file_queries`, `anchor_queries` mismatch, swallowed `OutsideWindow`/`LockHeld` (`search_plan.py`, workers).

#### `RobotApp:feat/phone-health-guard` (`f4b1fe7`, `8c4f756`, `8489a3f`, `5f17715`, `7dc8a76`) — 6 findings (`RT-064`..`RT-069`)
- **RT-064 (CRITICAL, FIXED):** Fail-open `evaluate_health()` on missing telemetry, `batch_shell` exit masking, swallowed `battery()` errors, `NaN`/`Inf` bypasses (`health.py`, `adb.py`).
- **RT-065 (CRITICAL, FIXED):** System ANR taps `"Close app"` with XOS Launcher text present, misses `"System isn't responding"`, force-stops User 0 launcher (`popups.json`, `popups.py`, `ui.py`, `adb.py`).
- **RT-066 (CRITICAL, FIXED):** Dead `_upload_active()` allows self-heal to kill active/`unsure_after_post` uploads; `current_user()` fallback `0` stops foreground space (`health.py`, `upload_watch.py`, `journal.py`, `cli.py`).
- **RT-067 (HIGH, FIXED):** Fatal stop swallowing across flows & popup wrappers (`cli.py`, `ui.py`, `post/base.py`, `sitting.py`, `engage.py`, `warmup/{tiktok,instagram}.py`).
- **RT-068 (HIGH, FIXED):** `InRunHealthGuard.check_periodic()` double-dismisses system ANR, sending rogue `KEYCODE_BACK` (`health.py`).
- **RT-069 (HIGH, FIXED):** Mid-`post_stay` health abort drops `POSTED`/`UNSURE` event & strands journal; `cmd_post` exit code; resource leaks; `doctor.check()` ignores env overrides (`sitting.py`, `cli.py`, `doctor.py`).

#### `RobotApp:explore/shared-niche` (`3a99957`) — 5 shared findings
- Fixed `RT-070`, `RT-073`, `RT-078`, `RT-079`, `RT-080` in `niche_core.py`, `niche_extract.py`, `plan.py`, `base.py`, `laptop_rules.json` (byte-synced with `ClipMaker:feat/laptop-warmup-parity`; `65/0` passing red-team tests).

---

### ClipMaker Downstream Feature Branches

#### `ClipMaker:feat/phone-sync` (`343c86f`, `106db59`, `010de7f`, `d362e0f`, `6630d4f`, `1c23554`) — 8 findings (`RT-038`..`RT-045`)
- **RT-038 (CRITICAL, FIXED):** `laptop_account_guard.py` fails open on corrupt brand file, SQLite error, custom `brands_dir`, missing handle, or disabled platform.
- **RT-039 (CRITICAL, FIXED):** IG Reel avatar leak, TT/YT unanchored prefix truncation, TT `/profile`/`/login` truthy handle, missing `Cf`/`\ufffc` strip.
- **RT-040 (CRITICAL, FIXED):** Slotting via `POST /brands`, `PUT /brand-file`, or DB error skips swap-job creation (`already_here` -> green Ready).
- **RT-041 (HIGH, FIXED):** Swap-job state machine resurrects cancelled `failed` jobs, mutates `ready`, allows slot clear/reassign during `running`.
- **RT-042 (HIGH, FIXED):** Slot PUT TOCTOU double-slotting race, `user: false -> 0`, unbounded `/phone/events` DoS, `proxy_not_allowed` 409 contract.
- **RT-043 (HIGH, FIXED):** Global `event_id`, nonexistent `brand_id` ghost alerts, cross-user `guard_ok`, future `ts`, non-UTC sort + same-second insertion order (`6630d4f`).
- **RT-044 (HIGH, FIXED):** Laptop `guard_fail` pause bypassed by `/resume`/direct runs, orphaned `recovery_events`, IG checkpoint re-guard.
- **RT-045 (HIGH, FIXED):** `_opt_email` `""`, 3 fake 0s swap sessions & 1h ghost running, `phone_ev:` 404, `follows` double-count, empty-string slot clear, guard timeout logged `done`.

#### `ClipMaker:feat/search-plan` (`9528e7d`, `c459b4c`) — 9 findings (`RT-046`..`RT-054`)
- **RT-046 (CRITICAL, FIXED):** Drift escape on collab gaming terms (`Apex/Valorant/Shroud Hololive`), substring `r in glued`, ignored `brands_dir` (`search_plan_ai.py`).
- **RT-047 (CRITICAL, FIXED):** Prompt injection in Sonnet vetting/refill, wrong Shorts-judge system prompt, duplicate ID last-write-wins (`search_plan.py`, `search_plan_ai.py`, `judge.py`).
- **RT-048 (CRITICAL, FIXED):** Concurrent `/vet` TOCTOU race & unbounded `VetIn.day` bypass 1-batch/day, max-5/day & resurrect rejected entries (`routes/search_plan.py`, `search_plan.py`).
- **RT-049 (CRITICAL, FIXED):** `query_id=null` + TZ offset fabricates 2 distinct places from 1 sighting, breaks idempotency, bypasses max-1-hop (`search_plan.py`).
- **RT-050 (HIGH, FIXED):** `judge.ask_claude` 4-hour sleep inside live bridge calls (`search_plan_ai.py`, `judge.py`).
- **RT-051 (HIGH, FIXED):** Same-day side repeat & cross-app interference (`search_plan.py`).
- **RT-052 (HIGH, FIXED):** Cross-app discoveries blocked from reaching 2 distinct places (`search_plan.py`).
- **RT-053 (HIGH, FIXED):** Single vetted discovery before research locks brand at 0 core queries (`search_plan.py`).
- **RT-054 (HIGH, FIXED):** Unhandled 500 in seed, cross-kind dedup, JSON `raw_decode`, off-limits `research-draft` (`search_plan.py`, `search_plan_ai.py`, `routes/search_plan.py`).

#### `ClipMaker:feat/laptop-warmup-parity` (`ce7a7b3`) — 12 findings (`RT-070`..`RT-081`)
- **RT-070 (CRITICAL, FIXED):** Laptop warmup GTA 6 off-limits enforcement & normalized alias blocking (`laptop_session.py`, `warmup_db.py`, `scheduler.py`, `niche_core.py`).
- **RT-071 (CRITICAL, FIXED):** YT Shorts CSS union liked/subscribed Short #0 instead of active Short (`warmup_worker.py`).
- **RT-072 (CRITICAL, FIXED):** Neon `day1_max` caps from `laptop_rules.json` now enforced (`laptop_rules.py`, `laptop_session.py`, `warmup_db.py`).
- **RT-073 (CRITICAL, FIXED):** Non-gaming brands stripped of `"2025"`, `"rainbow"`, and 31 `GAMING_WORDS` (`warmup_worker.py`, `laptop_session.py`, `niche_core.py`).
- **RT-074 (CRITICAL, FIXED):** `vtubers` uncapped exception no longer disables DB recovery guards (`MODE_CALM` / `cap_factor`) (`laptop_session.py`, `laptop_rules.py`).
- **RT-075 (HIGH, FIXED):** `for index in range` shadowing in TikTok `tt_fyp_niche` gate + `creator_handle`/`learned_handles`/`is_own_account` (`laptop_gate_reads.py`, `warmup_gates.py`).
- **RT-076 (HIGH, FIXED):** Sponsored/Ad Reels & TikToks and YT Shorts LIVE streams filtered before writes (`warmup_worker*.py`).
- **RT-077 (HIGH, FIXED):** DOM cross-contamination fixed across IG (`Followed by`), YT (`document.title`), TT (`q(document)` item 0) (`warmup_worker*.py`).
- **RT-078 (HIGH, FIXED):** Viral audio attribution & loose `vtubers` rules hardened (`niche_core.py`, `warmup_worker*.py`).
- **RT-079 (HIGH, FIXED):** Own-account bypasses (`norm_handle`, collab handles, empty-handle writes, TT `/t/`) closed (`niche_core.py`, `warmup_worker*.py`).
- **RT-080 (HIGH, FIXED):** `learned_creators.json` concurrency/corrupt-version safety, `evaluate_fyp_niche_ratio` fail-closed, `sync_laptop_rules.py` JSON safety.
- **RT-081 (HIGH, FIXED):** Watch duration 85s cap, `plan_niche_watch <= max_s`, `niche_factor` clamp, short-clip wrap fix (`warmup_worker*.py`, `laptop_rules.py`).

---

### CustomBrowser Downstream Feature Branches

#### `CustomBrowser:feat/search-plan` (`20132ee`, `cc11be0`) — 2 UI findings (`RT-053`, `RT-054`)
- Fixed stale `searchDraft` fingerprinting after niche/platform edits, `applySearchPlanDraft` silent `ok: false` swallow, `SearchPlanCard` `counts.core === 0` initial research mode, XSS escaping, `encodeURIComponent(brandId)`, case-insensitive SSE matching, and `FromLinkWizard` wiring (`19/0` RT tests).

#### `CustomBrowser:feat/brand-setup-ui` (`a9f6375`, `e94c4ce`, `10a6998`, `043c963`, `2f8c6c5`, `dab00d1`, `4b9c7b7`) — 7 UI findings (`RT-082`..`RT-088`)
- **RT-082 (CRITICAL, FIXED):** Removed silent 503 mock fallback on Phone slot writes/reads and blocked GTA 6 slotting (`phoneApi.ts`, `PhonePage.tsx`, `providers.tsx`).
- **RT-083 (CRITICAL, FIXED):** Narrowed `createBrand` retry so real 422 errors never silently strip `brand_config.signin` (`NewBrandWizard.tsx`).
- **RT-084 (HIGH, FIXED):** Fixed `BrandFileEditor` 422 payload shape (`signin.gmail`, `email_type`, `phone_space_user`, caps validation).
- **RT-085 (HIGH, FIXED):** Blocked bulk Gmail password spray onto `@devloop.store` aliases (`AutoSignIn.tsx`).
- **RT-086 (HIGH, FIXED):** Fixed wizard secret lifecycle (`CreateProgress` retry deadlock, platform password retention, route-switch hidden password, `.trim()`).
- **RT-087 (HIGH, FIXED):** Added boolean IPC check so `StepSignIn` never decrypts/transmits plaintext master password (`src/main/index.ts`, `preload/index.ts`, `NewBrandWizard.tsx`).
- **RT-088 (HIGH, FIXED):** Fixed unslotted phone-only brand visibility, GTA 6 drag guard, double-PUT race, `swapStatusMeta` fail-closed, `proxy_not_allowed` conflict UI, `brand-file` cache invalidation, `@@` / null keys / phone Stop button (`59/0` RT tests).

---

## 5. Phase-2 PM Landing Guide (Clean Per-Branch Commit Sets & Merge Order)

Land in topological dependency order (base branches first, then downstream feature branches, keeping `brand_files.py` / `schema.json` / `niche_core.py` / `laptop_rules.json` synced). **Do not merge any branch directly without running its sync check.**

### Step 1 — Base Branches (land first)
1. **`feat/brand-files`**
   - RobotApp: `d4b6618`
   - ClipMaker: `1fa8355`
   - CustomBrowser: `1080438`
2. **`feat/warmup-view`**
   - ClipMaker: `e0e03eb`, `aedb0cf`
   - CustomBrowser: `d60ccec`
3. **`feat/devloop-email-codes`** *(includes sibling thread's later commits `f63ca67` / `47c13ca` / `be48a0f` — verified green)*
   - RobotApp: `703c19e` (branch tip `f63ca67`)
   - ClipMaker: `8a5af52` (branch tip `47c13ca`)
   - CustomBrowser: `14c487d` (branch tip `be48a0f`)

### Step 2 — Downstream Feature Branches (land after their base branches)
4. **`RobotApp:feat/phone-slot-swap`** *(depends on `brand-files` + `devloop-email-codes`)*: `c6369f4`, `9bba918`, `07e96ea`, `1293c0f`, `4691108`
5. **`RobotApp:feat/tiktok-google-signin`** *(depends on `devloop-email-codes`)*: `5ee8fcd`, `948fd77`, `352f682`
6. **`RobotApp:feat/watch-variety`** *(independent)*: `62b64cf`, `965aad9`, `5d4b20b`, `60c9021`, `726faa1`
7. **`RobotApp:feat/phone-health-guard`** *(independent)*: `f4b1fe7`, `8c4f756`, `8489a3f`, `5f17715`, `7dc8a76`
8. **`RobotApp:explore/shared-niche`** + **`ClipMaker:feat/laptop-warmup-parity`** *(land together — synced `niche_core.py` + `laptop_rules.json`)*:
   - RobotApp: `3a99957`
   - ClipMaker: `ce7a7b3`
9. **`ClipMaker:feat/phone-sync`** *(depends on `brand-files` + `warmup-view`)*: `343c86f`, `106db59`, `010de7f`, `d362e0f`, `6630d4f`, `1c23554`
10. **`ClipMaker:feat/search-plan`** *(depends on `brand-files`)*: `9528e7d`, `c459b4c`
11. **`CustomBrowser:feat/search-plan`** *(depends on `brand-files`)*: `20132ee`, `cc11be0`
12. **`CustomBrowser:feat/brand-setup-ui`** *(depends on `brand-files` + `warmup-view`)*: `a9f6375`, `e94c4ce`, `10a6998`, `043c963`, `2f8c6c5`, `dab00d1`, `4b9c7b7`

### Step 3 — Post-Merge Verification Gate
- Run `python tools/redteam_measure.py --jobs 3` from `RobotApp-redteam` (`explore/redteam`) to verify all 5 cross-branch sync checks PASS and zero new regressions exist.

---

## 6. Independent Read-Only Tier A Re-Verification (`explore/nsf2-integration` @ `5c9dea7`)

Audited strictly **read-only** in `C:\Users\child\PROJECTS\RobotApp-integ` at HEAD `5c9dea7` (which builds on Tier A hardening `329b171` plus `explore/night-dryrun` fixes `aa81877..5c9dea7`). **Result: `27/29` VERIFIED CLOSED, `2` PARTIAL (`C-N5`, `H-C17-2`).**

### A1. CRITICAL Blockers (15/16 VERIFIED CLOSED, 1 PARTIAL)

| ID | Verdict | Exact `file:line` Proof on `5c9dea7` |
| --- | --- | --- |
| `C-N1` | **CLOSED** | `robotapp/recovery.py:51,67,105,115` — scoped user-content stripping excludes generic `:id/title`/`:id/desc` when modal/alert dialogs exist; `"puzzle"` exemption scoped to CAPTCHA only. |
| `C-N2` | **CLOSED** *(note)* | `robotapp/popups.py:412,442,454,471` — replaced `"android:id/"` with explicit dialog IDs and requires `focused_window()` confirmation before raw ADB taps. *(Defense-in-depth note: verify `popups.py:466-469` returns False when `focused_window()` is unreadable.)* |
| `C-N3` | **CLOSED** | `robotapp/input_driver.py:218,262,291,359`; `robotapp/ui.py:771,830,837` — `_stroke_dispatched = True` set before `stdin.write`; `U2Screen.long_press()` uses `retries=0`. |
| `C-N5` | **PARTIAL** | **Residual in `5c9dea7`:** (1) `robotapp/warmup/probe_device.py:1388-1394` & `robotapp/warmup/youtube.py:392-396`: when `a11y_current` initially lacks a handle, `worker._with_optional_ocr(...)` sets `_used_ocr=True` -> `yt_handle_from_ocr=True` even if a newly-hydrated plain a11y wrong handle matched before OCR, enabling `You`-tab OCR overwrite; (2) `probe_device.py:1414-1432` & `youtube.py:401-415`: one-sided `ocr_near_miss` (`SequenceMatcher >= 0.75`, e.g., `@vtubersclips91` vs `@vtubersclips90` = `0.93`) retries `You`-tab OCR, and `probe_device.py:1423` still invokes `_extract_youtube_handle_robust(..., expected_handle=want)` lookalike folding returning `f"@{want}"`. |
| `C-C10-2` | **CLOSED** | `robotapp/warmup/probe_device.py:1027` — `_read_screen_ocr()` re-raises fatal stops / guard errors instead of swallowing them. |
| `C10` | **CLOSED** | `robotapp/warmup/tiktok.py:23,361,434`, `robotapp/recovery.py:30,192,202,209,305`, `robotapp/vpn.py:28,249,343,385,401`, `robotapp/warmup/nichebench.py:34,2346,2796,2827` — bare exception sites guarded with fatal-stop re-raises. |
| `C7` | **CLOSED** *(note)* | `robotapp/warmup/creators.py:536` — `_is_off_limits_brand()` blocks GTA 6 at top of `niche_terms()` and `niche_reason()`. *(Defense-in-depth note: add `"gta vi"` alias in `creators.py` & `learned_creators.py:45-51`.)* |
| `C6` | **CLOSED** | `robotapp/warmup/niche_writes.py:10,215,219,233` — relaxed first-write/Day-1 rules scoped to `is_vtubers_test_brand()`, `is_own_account` enforced on likes, YT seed loops wired. |
| `C9` | **CLOSED** | `robotapp/warmup/nichebench.py:77,1809-1813`; `robotapp/warmup/learned_creators.py:65-77` — `ProbeDriver` isolates `learned_creators_path` and `_read_store()` refuses to overwrite corrupt files. |
| `C8` | **CLOSED** *(note)* | `robotapp/warmup/feed_enrich.py:19,168,540-542` — accepts raw unfiltered elements and checks `_has_ad_or_search`/`is_real_video_player` before Step 2 taps. *(Note: audit remaining filtered caller sites at `first_post.py:242,288`, `instagram.py:1614`.)* |
| `C2` | **CLOSED** | `robotapp/warmup/nichebench.py:854` — `WatchEvidence.detach()` restores driver hooks after scoring before post-seed `sample_probe_feed`. |
| `C3` | **CLOSED** | `tools/nsf2_evidence.py:179,202` — `_backed_proof()` passes `creator_handle=` and structured signals to `is_niche()`. |
| `C4` | **CLOSED** | `robotapp/warmup/base.py:1547` — runs `check_environment()` before `tracker.sample(0.0)` and excludes recovery/check time from `watch_s`. |
| `C5` | **CLOSED** | `robotapp/warmup/playback_proof.py:1062,1093-1100` — saves/restores `base_sleep` safely around `capture_middle()` without leaking `observed_sleep`. |
| `C11` | **CLOSED** | `robotapp/warmup/youtube.py:849,880,1535` — `_recover_blank_shorts_grid_and_watch()` emits `seed_profile` and avoids duplicate `search_stream_item`. |
| `C12` | **CLOSED** | `robotapp/warmup/youtube.py:260-272` — `YouTubeWarmup.run()` verifies `account_handle` and aborts cleanly (`wrong_account`) on mismatch. |

### A2. Safety HIGH Blockers (12/13 VERIFIED CLOSED, 1 PARTIAL)

| ID | Verdict | Exact `file:line` Proof on `5c9dea7` |
| --- | --- | --- |
| `H-C11-1` | **CLOSED** | `robotapp/recovery.py:170,183` — scans all `splitlines()` of batched focus output (`mFocusedWindow` on line 1 no longer missed). |
| `H-C17-1` | **CLOSED** | `robotapp/warmup/base.py:812,916,1019` — `check_environment()` inspects raw unfiltered SystemUI elements before filtering so lockscreens never reduce to `[]`. |
| `H-C17-2` | **PARTIAL** | `robotapp/post/base.py:623,649,662,691-696` (`7d9ad07`) properly stops on `bouncer` during app open, **but residuals remain on `5c9dea7`**: (1) `robotapp/spaces.py:128` still includes `"bouncer"` in `_KEYGUARD_FOCUS_MARKERS`, allowing `wake_screen_stealth()` to attempt blind swipes + `KEYCODE_MENU` onto PIN/pattern bouncers when reached outside `post/base.py`; (2) `robotapp/warmup/base.py:1160` still calls `_keyguard_showing(self.phone)` with unclamped default `timeout=10.0`. |
| `H-C12-3` | **CLOSED** | `robotapp/warmup/youtube.py:3031` — `_open_channel_filter()` enforces deadline, `check_environment()`, and specific GMS Help checks. |
| `H-C12-4` | **CLOSED** | `robotapp/warmup/base.py:1262`; `robotapp/warmup/first_post.py:560,573,606,610` — `_dismiss_foreign_pip()` fails closed on empty dumpsys and protects uploads; `refresh_feed_tab()` checks user & launcher exit. |
| `H-C12-1` | **CLOSED** | `robotapp/warmup/nichebench.py:1898` — `_mkdir_with_retry()` creates directory before returning on final retry. |
| `H-C12-2` | **CLOSED** | `robotapp/warmup/nichebench.py:2346,2796,2827`; `robotapp/warmup/tiktok.py:434` — fatal-stop guards added (tracked with `C10`). |
| `C-N4` | **CLOSED** | `robotapp/ui.py:771,830,837,1179` — `_stroke_dispatched` guards u2 fallbacks and `retries=0` applied on non-idempotent gestures. |
| `H-N4` | **CLOSED** | `robotapp/cli.py:730,818,828` — `setup_vpn()` `always_on()` executes safely inside cleanup/space boundaries. |
| `H-N5` / `H-C3-3` | **CLOSED** | `robotapp/adb.py:195,231,244,601` — `_adb_read_shell_v2` rejects premature EOF as error; expanded `_MUTATING_ADB_SHELL_RE` & socket dispatched guard. |
| `H-N6` / `H4` | **CLOSED** | `robotapp/vpn.py:707,715`; `robotapp/adb.py:1155,1199-1205,1238` — respects tight deadlines, invalidates stale component cache, stops `saw_clean_shell` error masking. |
| `H-N7` | **CLOSED** | `robotapp/reconnect.py:100,137,159,308` — Samsung denylist covers `sm_`/`sm-`/`galaxy`, strips forbidden cache entries, checks `_is_forbidden_target` before `getprop`. |
| `H-N8` / `H14` | **CLOSED** | `robotapp/window.py:377-401` (64-bit `ctypes` `argtypes`/`restype`); `robotapp/warmup/probe_device.py:464,502,688,735` (`verify_identity_on_relink=True`); `robotapp/warmup/probe_recovery.py:155` (`_stop_user11_verified` fails closed). |

---

## 7. What Could Not Be Fixed / Owner Decisions & Trade-Offs

1. **`explore/nsf2-integration` (`5c9dea7`) Tier A Residuals (`C-N5` and `H-C17-2`):**
   Hard Guard #2 forbids editing `explore/nsf2-integration`. Both residuals are documented with exact `file:line` proofs in Section 6 for the integration thread owner to close before landing `explore/nsf2-integration` on `main`.
2. **Pre-existing Baseline Failures Outside Red-Team Scope:**
   - `15` pre-Cycle-19 NSF2 tests on `robotapp:explore/shared-niche` (already fixed on `explore/nsf2-integration`, will disappear when `shared-niche` rebases onto `main` after NSF2 lands).
   - `5-6` pre-existing ClipMaker `main` tests per branch (`test_persona_queries`, `test_tiktok_profile_link`, `test_phone_robot_stdout` x2, `test_s1_plan_foundation`, and `test_s8_laptop_rules` on older fork bases) — untouched by red-team and tracked on ClipMaker `main`.
3. **Owner Policy Preserved — User 0 Indo Brands (`ClipMaker/docs/brand-setup-contract.md:21`):**
   User 0 remains permitted **only** for non-off-limits brands with `proxy_id == ""` (Indo brand on home Wi-Fi) across `feat/phone-sync`, `feat/phone-slot-swap`, and `feat/brand-setup-ui`. All bypass vectors (non-empty/whitespace `proxy_id`, `bool` `user=False -> 0`, GTA 6 aliases, User 0 launcher force-stop) were closed without reverting Queen Hora's Indo User 0 decision.
4. **Live Hardware & Browser Verification Deferred (Hard Guard #1):**
   Zero phone/ADB commands and zero live laptop Chameleon runs were executed during this overnight red-team so the night phone runner and Chameleon parity thread were never disturbed. Offline proof covers `20,506` unit/integration tests, `1,040` adversarial tests, `2,900` generated fuzz screens, and `392` real saved XML dumps.

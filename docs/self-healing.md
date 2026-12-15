# Self-Healing Phone Uploader Design

This document defines the self-healing design for `RobotApp` before implementation starts.
It replaces scattered single-screen workarounds with one step/recovery engine, one pop-up table, incident capture, and offline XML replay tests on `FakePhone` and `FakeScreen`.

---

## 1. Goal and Current Gaps

Over the last 40 commits, most fixes patched a single failure mode in one poster (`instagram.py`, `tiktok.py`, or `youtube.py`) or one retry inside `adb.py` / `ui.py`. When a different dialog, focus drop, VPN drop, or slow load appears the next morning, the next step times out and aborts or becomes stuck.

### What already exists in the codebase
- **Pop-up rules (`robotapp/ui.py`, `robotapp/adb.py`, `docs/popups.md`, and the 3 posters)**:
  - `AdbPhone.close_system_dialogs()` clears ANR/USB choosers before `U2Screen.connect()` attaches.
  - `ui.clear_blockers()` handles ANR (`Wait`), media/location vs notification permissions, Play "additional files", TikTok "Add to desktop", draft dialogs, USB chooser, IG templates, and `_SAFE_DISMISS`.
  - Existing bug found in review: `ui.py:438` lists `"discard"` inside draft-ask recovery, `ui.py` lacks `"save draft"` for TikTok's `"Continue editing this post?"`, and `ui.py`'s `_NEVER` list omits `"allow"`, `"sign out"`, `"buy"`, `"subscribe"`, `"pay"`, `"report"`, and `"block"`.
  - Platform posters also duplicate dialog handlers (`InstagramPoster._clear_dialog`, `InstagramPoster._screen_past_sheets`, `TikTokPoster._clear_dialog`, `TikTokPoster._dismiss_popups`, `TikTokPoster._handle_play_sheet`, `YouTubePoster._clear_dialog`).
- **Environment & VPN checks (`robotapp/cli.py`, `robotapp/sitting.py`, `robotapp/adb.py`)**:
  - `adb.AdbPhone._run()` reconnects a lost Wi-Fi adb serial once (`_relink()`) and retries the adb command.
  - `cli.ensure_vpn()` + `sitting.run()` check the space VPN before a sitting, between posts, and every 60 s inside `sitting.hold()`.
  - Gap: step waits inside `ui.wait_for()` and poster methods do not re-check VPN, foreground user, screen wake state, foreground app, or `U2Screen` attachment when a step stalls.
- **Upload hold & 20-minute queue unblock (`robotapp/sitting.py`, `ClipMaker`)**:
  - `sitting.hold()` keeps the brand's Android space in front for up to 20 minutes until ClipMaker writes the release file.
  - ClipMaker's `phone_posts.expire_out()` expires stale `UNSURE:` or claimed robot rows after 20 minutes (`UNSURE_TIMEOUT`), and `tools/phone_robot.py` (`tick()`, `settle()`, `is_live()`) reads public TikTok and Instagram links automatically.
- **Post-once protection (`robotapp/journal.py`)**:
  - `Journal.claim_press(job_id, upload_id, platform)` enforces one claim per `upload_id` forever in SQLite WAL (`synchronous=FULL`).
- **Human-stop gap (`robotapp/errors.py`, `robotapp/cli.py`, `ClipMaker/tools/phone_robot.py`)**:
  - `NeedsHuman` exists for login commands, but `cmd_sitting()` and posters do not uniformly detect CAPTCHAs, password/2FA prompts, logged-out accounts, or mid-sitting thermal/battery failures (`>= 42.0 C` or `< 30 %`) to pause cleanly per brand or phone-wide with a Telegram alert.

---

## 2. Step and Expected-Screen Model (`robotapp/recovery.py`)

Every action inside `InstagramPoster`, `TikTokPoster`, and `YouTubePoster` becomes a declared `Step` executed by one shared `StepRunner`.

```python
@dataclass
class Step:
    name: str
    expect_before: Signature | None
    expect_after: Signature | None
    action: Callable[[], T]
    phase: Literal["pre_post", "press_post", "post_press"]
    budget: int = 3                      # max recovery cycles before failing safely
    keep_labels: tuple[str, ...] = ()    # expected-screen labels recovery must never tap
    allow_unknown_dismiss: bool = True   # False on sheets whose backdrop is labeled "Dismiss"
    restart_from_home: Callable[[], None] | None = None
```

### Step execution loop (`StepRunner.run(step)`)
1. **Guard 0 (Non-recoverable check — 0 retries)**: inspect current elements and battery/thermal state (`battery.level < 30` or `battery.temperature_c >= 42.0`, or CAPTCHA / password / 2FA / logged-out screen). If triggered, capture an incident bundle and raise `NonRecoverableStop` immediately.
2. **Pre-condition check (`expect_before`)**: if `expect_before` is set and does not match the current screen (after a short settle wait), run the recovery pipeline (up to `budget`) until `expect_before` is back. Never run `step.action()` while off the expected screen.
3. **Run action (`step.action()`)**:
   - Execute `step.action()`.
   - If a recoverable UI/adb error occurs (`ScreenTimeout`, `AdbError`, detached uiautomator2 server, element gone) **and** `phase != "press_post"` **and** (for `pre_post`) `not journal.pressed()`, consume 1 recovery attempt, run recovery, and retry when `expect_before` holds.
   - Inside `phase == "press_post"`, **after `journal.claim_press()` succeeds, no retry ever re-taps Post/Share/Upload** (`budget = 0` after claim).
4. **Post-condition check (`expect_after`)**: if `expect_after` is set and does not match after normal settle wait, run recovery (up to `budget`) until `expect_after` matches. If recovery restores `expect_before` (e.g., closing a pop-up or Backing out of a sheet) and `phase != "press_post"`, the loop may re-run the idempotent `step.action()`.
5. **Budget exhausted**: capture an incident bundle (Section 5) and raise `StepFailed` so the poster terminates the post safely (`failed_before_post` before `claim_press()`, `unsure_after_post` after `claim_press()`).

### Pre-post restart rules (Stage 2c)
- Steps rooted at the app's home screen (`check_account`, `create`, `read_link`, `back_to_feed`) provide `restart_from_home` (press `Back` up to feed / tap Home tab, or resume/re-open the app cleanly).
- Mid-composer `pre_post` steps (`pick_video`, `editor`, `caption`, `settings`) may trigger **at most 1** clean pre-post restart from `open_app` ONLY when `phase == "pre_post"` and `not journal.pressed(job_id, upload_id)`.

---

## 3. Recovery Order and Honest Safety Refinements

When a step fails a screen check or hits a recoverable error, `RecoveryEngine.recover(step, elements, exc)` runs this exact order, logging every attempt into the incident:

### Guard 0: Non-recoverable stops (ALWAYS FIRST, 0 retries)
Check BEFORE any recovery tap or Back press:
- Phone battery `< 30 %` or temperature `>= 42.0 C` -> `scope="phone"`.
- CAPTCHA, human verification puzzle/slider, video selfie check -> `scope="brand"`.
- Password prompt, 2FA/SMS/email verification code prompt -> `scope="brand"`.
- Logged-out screen (e.g. IG `LOGIN`, TikTok `Log in` / `Sign up`, YouTube `Sign in` blocking channel/create) -> `scope="brand"`.

### Guard 0.5: Fast transport & focus sanity check (BEFORE tapping anything)
Prevent blind taps in the wrong user, sleeping screen, or wrong app when an exception or non-target screen caused the miss:
- If `elements()` failed (`AdbError`, `TimeoutError`, dead `U2Screen`): reconnect Wi-Fi adb once, run `close_system_dialogs()`, re-attach `U2Screen.connect()`, wake screen (`KEYCODE_WAKEUP` + `svc power stayon true`).
- Ensure `phone.current_user() == self.user` (switch back if drifted).
- If another app owns the foreground and is **not** an expected system/Play overlay (`com.android.vending`, permission controller, system USB/ANR dialog that Stage `2a` knows how to close cleanly): wake screen and bring `self.package` forward before reading pop-ups.

### Stage 2a: Known pop-ups table (`robotapp/popups.json`)
All existing pop-up rules move into one JSON table (`robotapp/popups.json`) loaded by `robotapp/popups.py`, replacing scattered rules across `ui.py` and the three posters (`ui.clear_blockers()` delegates to it).

Rule fields:
- `id`: stable identifier (e.g., `tiktok_continue_editing`)
- `platforms`: list of `android`, `instagram`, `tiktok`, `youtube` (`["*"]` for shared)
- `match_any`: substrings (`" " .join(text + desc)` lowercase, normalized `’` -> `'`) where any match triggers the rule
- `match_all`: substrings that must all appear
- `exclude_if`: substrings that suppress the rule (e.g., `"notification"` excluded from `android_perm_media`)
- `action`: `tap_label` (with ordered candidate `labels`), `tap_desc_prefix`, `open_and_back` (tap label, sleep, press Back — used for TikTok `"Allow precise location"` -> `"Open settings"` + `Back`), or `back`
- `after`: optional `"leave_play"` or `"resume_app"`
- `max_per_post`: optional cap (e.g., `4` for Play's `additional files` sheet before failing safely with bundle install instructions)

Migrated table rules:

| ID | Platforms | Screen Trigger | Safe Action | Post-Action |
|---|---|---|---|---|
| `android_anr` | `*` | `"isn't responding"` | `tap_label`: `Wait` | — |
| `android_usb_chooser` | `*` | `"use usb for"`, `"usb preferences"` | `back` | — |
| `android_perm_media` | `*` | `"allow "` + (`"while using the app"` / `"don't allow"`), exclude `"notification"` | `tap_label`: `While using the app` | — |
| `android_perm_notif` | `*` | `"notification"` + `"don't allow"` (or `"send you notifications"`) | `tap_label`: `Don't allow` | — |
| `play_additional_files` | `tiktok` | `"additional files"`, `"download from play"`, `"dismiss update dialog"` | `tap_label`: `Dismiss update dialog`, `Dismiss`, `Close`, `Not now`, `Cancel`, else `back` | `leave_play` (`max_per_post: 4`) |
| `tiktok_continue_editing` | `tiktok` | `"continue editing"` | `tap_label`: `Save draft` | — |
| `tiktok_precise_location` | `tiktok` | `"allow precise location"` | `open_and_back`: `Open settings` | `resume_app` |
| `tiktok_add_to_desktop` | `tiktok` | `"add to desktop"`, `"add to home"`, `"shortcut"` | `tap_label`: `Cancel`, `Not now`, `No thanks`, `Later`, `Close`, `Dismiss`, `Deny`, else `back` | — |
| `tiktok_agree_continue` | `tiktok` | `"agree and continue"` + privacy/terms words | `tap_label`: `Agree and continue` | — |
| `ig_keep_editing_draft` | `instagram` | `"keep editing"`, `"start new video"` | `tap_label`: `Start new video`, `Start new` | — |
| `ig_templates_sheet` | `instagram` | `"browse"` + `"saved"`, or `"recommended for you"` | `back` | — |
| `ig_one_time_info` | `instagram` | `"shared as reels"` or `"download and share your reels"` | `tap_label`: `OK`, `Got it`, `Continue`, `Not now` | — |
| `yt_fullscreen_promo` | `youtube` | YouTube promo/banner outside expected screen | `tap_desc_prefix`: `close`, `dismiss` (excluding systemui) | — |
| `yt_draft_picker` | `youtube` | `"close draft picker"` | `tap_desc_prefix`: `close draft picker` / `tap_label`: `Close draft picker` | — |
| `yt_shorts_consent` | `youtube` | `"i agree"` on first Shorts editor consent | `tap_label`: `I agree` | — |

Note: the pre-fix `"discard"` option in `ui.py:438` is removed permanently; drafts never tap `Discard`.

### Stage 2b: Unknown dialog — SAFE list, DENY list, and DENY-context guard
If Stage `2a` finds no match and `step.allow_unknown_dismiss` is `True`:

- **SAFE list (ordered priority)**:
  `Not now`, `Skip`, `No thanks`, `Maybe later`, `Later`, `Cancel`, `Got it`, `Dismiss`, `Close`, `X`, `OK`
- **Honest catch 1 — `"Save draft"`**:
  `"Save draft"` is **NOT** in the generic SAFE list, because YouTube's Shorts `DETAILS` screen shows `"Save draft"` beside `"Upload Short"`. If `"Save draft"` were on the generic SAFE list, any stray wait on `DETAILS` could discard the active upload flow into drafts. `"Save draft"` stays restricted strictly to `tiktok_continue_editing` in `popups.json`.
- **DENY list (never tap — exact match or whole-word match inside button label)**:
  `Post`, `Share`, `Upload`, `Publish`, `Discard`, `Delete`, `Remove`, `Allow`, `Log out`, `Sign out`, `Buy`, `Subscribe`, `Pay`, `Report`, `Block`, plus `Next`, `Send`, `Confirm`, `Install`, `Update`, `Yes`, all labels in `step.keep_labels`, and any element where `is_system_nav(e)` (`com.android.systemui:*`).
- **Honest catch 2 — DENY-context guard for `"OK"` / `"Got it"`**:
  If any destructive/publishing DENY word (`discard`, `delete`, `remove`, `log out`, `sign out`, `buy`, `subscribe`, `pay`, `post`, `share`, `upload`, `publish`) appears anywhere in the dialog text, Stage `2b` **refuses `"OK"` and `"Got it"`** and only allows negative dismissals (`Not now`, `Skip`, `No thanks`, `Maybe later`, `Later`, `Cancel`, `Dismiss`, `Close`, `X`) or pressing `Back`.
- **When only DENY buttons exist (or no SAFE button is found)**: press `Back` once.
- **Automatic learning log**: every Stage `2b` dismissal (whether SAFE tap or `Back`) verifies on the next read whether the screen changed/recovered and appends one record to `data/incidents/new_popups.jsonl`.

### Stage 2c: Back and re-open from known start point
If Stage `2a` and `2b` did not restore the expected screen:
1. Press `Back` (up to twice), pause briefly, check if target screen returned.
2. Resume `self.package` via `start_app(self.package, self.user)`.
3. If `step.restart_from_home` is set, run it to return to `HOME` / step start and re-enter cleanly.
4. Otherwise, if `step.phase == "pre_post"` and `not journal.pressed(job_id, upload_id)` and the post's `1`-restart allowance has not been spent, restart the post flow once from `open_app` (`force_stop` -> `start_app` -> home). Never allow this after `claim_press()`.

### Stage 2d: Environment checks inside recovery
When UI recovery (`2a`–`2c`) still leaves the step off-screen or hitting errors:
1. Check/restore adb (`phone.online()` -> `adb reconnect` / `_relink()` once + re-attach `U2Screen`).
2. Wake screen (`svc power stayon true`, `KEYCODE_WAKEUP`).
3. Verify `phone.current_user() == self.user` and switch user back if drifted.
4. Ensure `self.package` is in front (`fore_app()` -> `start_app`).
5. **Space VPN check & rebuild (`user != 0` only)**: call existing VPN check/rebuild (`ensure_vpn` / `setup_vpn`); **never touch VPN on `user == 0` (G2G)**.

---

## 4. Post-Once Invariant

1. `Journal.claim_press(job_id, upload_id, platform)` stays the single source of truth (`robot.db`, WAL + `synchronous=FULL`, unique per `(event="post_pressed", upload_id)` across all jobs).
2. Before calling `claim_press()`, **all 3 platforms** must locate and verify the enabled `"Post"` / `"Share"` / `"Upload Short"` control on screen (extending `YouTubePoster`'s pre-claim check to `InstagramPoster` and `TikTokPoster`).
3. If the tap itself raises after `claim_press()`, mark `UNSURE` (`post_pressed` stays claimed), save incident bundle, never re-tap.
4. During `phase == "post_press"` (`wait_for_upload`, `read_link`, `pinned_comment`, `engage`), `StepRunner` may recover pop-ups, `Back`, focus, adb, and VPN, and re-read Profile / You tabs, **but can never invoke Create or tap Post/Share/Upload**.

---

## 5. Incident Bundles, `new_popups.jsonl`, CLI `incidents`, and Replay Fixtures

### Incident folder layout (`data/incidents/<YYYY-MM-DD>/<HHMMSS>-<platform>-<step>/`)
Captured whenever recovery runs OR a step/post fails or hits a `NonRecoverableStop`:
- `screenshot.png`: PNG screenshot from `screen.screenshot()` (fallback `phone.screencap()`).
- `hierarchy.xml`: raw uiautomator XML from the most recent `screen.elements()` dump (`U2Screen.last_xml` cached on every dump; `FakeScreen.dump_xml()` builds synthetic XML in tests). Zero extra adb UI dump calls needed when already captured.
- `incident.json`:
  ```json
  {
    "ts": "2026-12-03T06:14:22+07:00",
    "job_id": "clipmaker-...",
    "upload_id": "...",
    "brand": "...",
    "user": 10,
    "platform": "instagram",
    "step": "editor",
    "phase": "pre_post",
    "expected_screen": "instagram editor",
    "trigger": "ScreenTimeout",
    "attempts": [{"stage": "2a", "rule": "ig_templates_sheet", "action": "back", "recovered": true}],
    "result": "recovered",
    "reason": ""
  }
  ```

### Unknown pop-up log (`data/incidents/new_popups.jsonl`)
Appended every time Stage `2b` acts on an unknown dialog:
```json
{"ts": "...", "platform": "tiktok", "step": "caption", "incident_dir": "data/incidents/2026-12-03/061422-tiktok-caption", "texts": ["..."], "buttons": ["Allow", "Not now"], "action": "tap:Not now", "worked": true}
```

### Read-only CLI command: `python -m robotapp.cli [--json] incidents`
- Flags: `--since YYYY-MM-DD` (default: last 7 days), `--platform {instagram,tiktok,youtube}`.
- Reads `data/incidents/**/incident.json` and `data/incidents/new_popups.jsonl` directly from disk.
- Works outside `06:00-10:00 WIB` without `ROBOTAPP_BUILD_MODE=1` and never touches the phone or takes `PhoneLock`.
- Prints a concise summary table (counts by platform/step/result, paths to bundles, and unpromoted entries from `new_popups.jsonl`) or structured JSON with `--json`.

### Permanent XML replay tests (`tests/fixtures/incidents/`)
- Every real incident that caused a fix gets its `hierarchy.xml` copied into `tests/fixtures/incidents/<date>-<platform>-<step>.xml` (anonymized/checked to ensure zero credentials).
- `ui.load_xml_fixture(path) -> list[Element]` parses Android XML hierarchies into `Element` objects.
- Each regression test loads the real XML into `FakeScreen` + `FakePhone` and asserts either safe recovery (`popups.py` / `StepRunner`) or clean refusal (`failed_before_post` / `NonRecoverableStop`).

---

## 6. Safe Failure, Queue Flow, and Non-Recoverable Stops (Rules 5 & 6)

### Per-post outcomes and ClipMaker handling
- **`failed_before_post`**: nothing pressed -> ClipMaker (`settle()`) unclaims the row so it stays queued cleanly without blocking other brands.
- **`unsure_after_post`**: Post/Share/Upload was pressed, link unknown -> `sitting.hold()` holds the space up to 20 min while ClipMaker checks public profiles; ClipMaker `phone_posts.expire_out()` unblocks the queue after 20 min (`UNSURE_TIMEOUT`), and `phone_robot.py` checks public profiles before later ticks.
  - Note for ClipMaker follow-up commit: review `expire_out()` vs `tick()` so expired `UNSURE:` TikTok/Instagram links can still be reconciled from public profile scrapes before sending manual alerts.
- **`needs_human` (non-recoverable stops — Rule 6)**:
  - **`scope="brand"`** (CAPTCHA, password prompt, 2FA code prompt, logged-out account):
    - Robot emits `{"t": "needs", "kind": "human", "scope": "brand", "why": ..., "screenshot": ...}`, keeps `post_pressed` untouched, stops remaining posts for this brand **only**, leaves remaining posts `queued`.
    - ClipMaker sends one Telegram alert with screenshot path/reason and marks a per-brand pause/cooldown flag for the rest of the current window so `tick()` moves on to the next brand after the 30-min brand gap rules cleanly allow.
  - **`scope="phone"`** (phone temperature `>= 42.0 C` or battery `< 30 %`):
    - Robot emits `{"t": "needs", "kind": "human", "scope": "phone", "why": ...}`, stops the sitting immediately, keeps unpressed rows `queued`, leaves User `0`, `Asia/Jakarta`, and releases `PhoneLock`.
    - ClipMaker sends one Telegram alert and skips phone sittings until `doctor_ok()` turns green again.

---

## 7. Staged Implementation and Verification Plan

Each change ships as a small, tested commit on `Horali` (Conventional Commits, no AI attribution, `pytest` run cleanly on `FakePhone`/`FakeScreen` after every commit):

1. **Commit 1 — Pop-up table & SAFE/DENY classifier (`robotapp/popups.json`, `robotapp/popups.py`, `robotapp/ui.py`)**:
   - Move all known pop-up rules into `popups.json`; enforce strict SAFE/DENY/DENY-context rules; remove `"discard"`; route `ui.clear_blockers()` through `popups.py`.
   - Unit tests verifying every migrated rule, `"Save draft"` safety on YouTube `DETAILS`, DENY refusal, DENY-context `"OK"` refusal, and `Back` fallback when only DENY buttons appear.
2. **Commit 2 — Incident bundles, `new_popups.jsonl`, XML loader, and `cli.incidents` (`robotapp/incidents.py`, `robotapp/ui.py`, `robotapp/fake.py`, `robotapp/cli.py`)**:
   - Cache `last_xml` in `U2Screen.elements()`, add `FakeScreen.dump_xml()` + `ui.load_xml_fixture()`, implement `incidents.save_incident()`, `incidents.log_unknown_popup()`, and `robotapp.cli incidents`.
   - Tests verifying bundle layout, `new_popups.jsonl` schema, CLI `--since`/`--platform`/`--json` output, and XML parsing.
3. **Commit 3 — Shared step & recovery engine (`robotapp/recovery.py`, `robotapp/errors.py`)**:
   - Implement `Step`, `StepRunner`, `RecoveryEngine` (Guard `0` -> Guard `0.5` -> `2a` -> `2b` -> `2c` -> `2d`), `NonRecoverableStop` (`brand` vs `phone`), and recovery incident logging.
   - FakePhone/FakeScreen tests covering retry budgets, exact recovery order, VPN/adb/focus repair, immediate stops on CAPTCHA/logged-out/heat/battery, and the post-once invariant (zero second presses even under faults).
4. **Commit 4 — Sitting integration & ClipMaker Rule 6 handling (`RobotApp`: `sitting.py`, `cli.py`; `ClipMaker`: `tools/phone_robot.py`, `phone_posts.py`)**:
   - Wire `ensure_vpn` / adb reconnect callbacks into `sitting.run()` for step-level `2d` recovery.
   - Teach `cmd_sitting()` + `phone_robot.py` to stop cleanly on `scope="brand"` vs `scope="phone"` `needs_human`, alert Telegram once, keep queued rows intact, and advance to other brands safely.
5. **Commit 5 — Migrate `robotapp/post/youtube.py` onto `StepRunner` + XML replay tests**.
6. **Commit 6 — Migrate `robotapp/post/instagram.py` onto `StepRunner` (pre-claim Share button check included) + XML replay tests**.
7. **Commit 7 — Migrate `robotapp/post/tiktok.py` onto `StepRunner` (pre-claim Post button check included) + XML replay tests**.
8. **Real-phone validation (OUTSIDE `06:00-10:00 WIB` only)**:
   - Verify WIB clock and phone temperature (`< 40 C`) before each run; cool 8–10 min between rehearsals.
   - Run ClipMaker's rehearsal (`tools/robot_rehearsal.py <brand id> --requeue`, Post disabled) until achieving **3 clean rehearsals in a row** per active brand (`G2G` and `Speed`, plus `Timmy` if confirmed by user).
   - After every rehearsal, inspect `python -m robotapp.cli incidents`, inspect every saved incident bundle and `new_popups.jsonl` entry, add each real incident XML fixture under `tests/fixtures/incidents/`, and add its regression test before re-running.

---

## 8. Morning-Run Resilience, Views Gate, Warmup, and Detection Rules (2026-12-07)

Extensions landed across `RobotApp`, `ClipMaker`, and `CustomBrowser` to resolve morning-run problems `P1`–`P11`, warmup gaps `W1`–`W5`, and detection rules:

1. **Upload completion and extending hold (`A1` / `P1`, `P4`)**:
   - After pressing Post/Share/Upload, `InstagramPoster`, `TikTokPoster`, and `YouTubePoster` wait for upload completion (in-app progress bar or Android notification) before `engage`, the next app, or `leave_space`.
   - `robotapp/upload_watch.py` tracks network TX byte movement and extends the wait and post-sitting hold (`sitting.hold()`) up to a hard cap while bytes still move.
2. **Unsure-today resume and VPN speed floor (`A2`, `A3`)**:
   - ClipMaker never re-queues an account whose post of the day is `unsure`: `robotapp.cli flush-space` brings the brand's space to the front first so a paused Android upload can finish.
   - `robotapp/vpn.py` measures space VPN upload speed (`ensure_vpn_speed`) at sitting start. Below the floor, it rebuilds the VPN once; if still slow, it skips the brand and emits a `vpn_slow` alert.
3. **Laptop links/views and Instagram views reader (`A4` / `P2`, `P8`, `P11`)**:
   - ClipMaker reads public post links and TikTok views on the laptop via `yt-dlp`.
   - Phone Instagram views reader (`robotapp/views.py`) retries/parses Reels views cleanly and ClipMaker falls back to the laptop Chameleon session when phone reading fails.
   - Stale URLs are stripped from `done` events so one platform's URL never leaks onto another post.
4. **Per-account unsure isolation (`A5` / `P3`)**:
   - `ClipMaker/phone_posts.py` scopes an `UNSURE:` row to its own account only (`_out`) and searches for its live link for up to 3 hours before timing out.
5. **Thermal, Chameleon, space cleanup, and ADB/UI resilience (`A6` / `P5`–`P10`)**:
   - Heat check runs before each app (`>= 42.0 C` triggers screen-off cool-down on live sittings); `leave_space` runs in `finally` on every command that enters a space.
   - `CustomBrowser` logs lifecycle/exit reasons and `ClipMaker/tools/robot_watch.py` keeps Chameleon/bridge healthy 24/7 while keeping phone checks inside `05:35–10:05 WIB`.
   - `adb.fore_app()` falls back cleanly across dumpsys formats, `cli screen --no-lock` reads without colliding with `PhoneLock`, TikTok overlay pop-ups live in `popups.json`, and `ClipMaker/tools/ui.py` guards missing `scan_why`.
6. **Views gate (`B7` / `P11`)**:
   - `ClipMaker/phone_posts.py` evaluates `verdict()` on the latest 2 posts (`VERDICT_RECENT_POSTS = 2`), not the best post ever. An unread or failed 24 h views check returns `ask` (`unknown=True`), never `cleared`.
7. **Warmup rules (`C8`–`C13` / `W1`–`W5`)**:
   - **W1**: one phone space login at warmup start; the last warmup day and light warmup days 4–7 run on the phone (`ClipMaker/tools/phone_warmup.py`, `scheduler.py`).
   - **W2**: TikTok warmup forbids comments on days 1–2 and caps follows at 5/day in both `ClipMaker` and `RobotApp`.
   - **W3**: a warmup day closes only after real engagement actions; the posting gate checks every warmup day's real actions.
   - **W4**: failed `profile_setup` retries automatically; the posting gate blocks the first post until `profile_setup` succeeds.
   - **W5**: one proxy from warmup to posting (`space_proxy_mismatch` refuses sittings, VPN rebuilds, and phone warmup on proxy mismatch).
   - **Night warmup**: exact `robot doctor --warmup` failure reasons are stored in `scheduler_runs.detail`; light warmup anchors `days_4_7` from `graduated_at`, adds `gap_recovery`, and includes hybrid robot brands.
8. **Detection rules (`D14`, `D15`)**:
   - `robotapp/login_policy.py` enforces 1 login per account (`--force` required for re-login), max 2 login tries per day, immediate stop on CAPTCHA, and strict device/space binding (`account_devices` table).
   - `TikTokPoster` starts Input Neon's `InputDriver` before `am start` (no `/dev/uinput` hot-plug mid-session), routes all coordinate taps through `screen.tap_xy` -> `InputDriver`, and `cmd_sitting` preserves the live `InputDriver` across screen re-attaches and closes it once on exit.
9. **2026-12-10 All-Around Morning-Run Resilience Audit (Commits `38182bf`–`125925c` + ClipMaker `596ef80`)**:
   - **ADB transport auto-switch (`38182bf`)**: `Reconnector.find_phone()` and `AdbPhone._relink()` auto-switch live across configured serial -> `<host>:5555` -> USB (`PHONE_USB_SERIAL` filtered) -> mDNS `_adb-tls-connect._tcp` & `_adb._tcp` on `offline` / `closed` / `not found` / `no devices` / `unauthorized`, including `screencap` (`VisionScreen`) and `U2Screen`/`InputDriver` serial sync; `InputDriver` -> `u2` fallbacks log warnings instead of failing silently.
   - **Window-safe teardown & TZ order (`f2dca63`)**: `WindowGuard.cleanup()` allows `leave_space`, `stayon=0`, and Jakarta TZ restore past `10:00`/`05:00`/`23:30` while keeping `check_post()` strictly blocked; shared `_cleanup_space()` in `cli.py` ALWAYS switches to User 0 and stops secondary spaces BEFORE restoring `Asia/Jakarta`.
   - **Secondary-space unlock, XOS `com.hoffnung` overlay, & VPN (`d2376a1`)**: `wake_screen_stealth()` swipes away sticky keyguards and runs inside `enter_space()`; `com.hoffnung` is in `SYSTEM_POPUP` and `EXPECTED_OVERLAYS` and uses direct `adb shell input tap` (bypassing XOS `rejectTime` on virtual touches); `_tap_start_if_present()` protects overlay dialogs and refocuses `sing-box` on focus drift; `ensure_vpn()` retries taps across polls; `sfa_alive()` handles both numeric UIDs and `u<N>_a...` usernames.
   - **All-3-platform double-publish & resumed-upload guard (`a6a0079`)**: shared `detect_resumed_upload()` and `PossiblePublish` in `post/base.py`, with `publish_latch` + notification/banner checks wired across TikTok, Instagram, and YouTube in `sitting.py`.
   - **Recovery & 3-platform poster parity (`7b3cc1f`)**: `RecoveryEngine.guard_transport()` assigns the returned fresh `ctx.screen`; Guard 0 runs 1x pre-post screen-off `cool_down` on heat before aborting; `popups.json` broadens `play_additional_files` to `["*"]`, adds `play_edits_install` and OCR `"Savedraft"`; IG & YT start `InputDriver` pre-launch, dismiss sticky keyboards before Share/Upload, IG repicks on disabled `Next`, and `_back_to_feed()` on all 3 platforms leaves Profile/Channel pages onto the real feed tab before `engage()`.
   - **Login launch focus & clean incident logs (`125925c`)**: TikTok and Instagram login launch waits detect launcher/wrong-user foreground and relaunch the target app instead of timing out 60 s on the home screen; `tests/conftest.py` isolates default `data/incidents/` writes during pytest runs.
   - **Notification & media permission auto-heal and pre-grant**: `android_perm_notif` and `android_perm_media` now run inside `SYSTEM_AUTO_HEAL_RULE_IDS` on every `U2Screen`/`VisionScreen` read with direct `adb shell input tap` fallback (bypassing XOS/PermissionController touch rejection); `screen_text()` excludes SystemUI status bar notifications so status bar text never poisons permission rules; `POST_NOTIFICATIONS` is pre-granted in `spaces.py`, `vpn.reset_sfa()`, `YouTubePoster._open()`, `sitting.py` pre-browse, and `login/{tiktok,instagram}.py`.
   - **ClipMaker watcher & manual runner parity (`596ef80`)**: `tools/robot_watch.py` allows USB cable fallback in `check_phone`, verifies `leave-space` exit code + refreshed `doctor()` before reporting `fixed`, and waits up to 25 s for `-m bridge` after restarting Chameleon; `tools/robot_now.py` checks `journal_pressed()` before unclaiming crashed rows and checks Chameleon `:38100` before starting.



## 9. Late-Run Fixes (2026-12-11)

Each fix covers every platform (TikTok, Instagram, YouTube), every space and every flow that has the same pattern.

| Fault seen | Root cause | Self-healing now |
|---|---|---|
| `cannot write the phone lock` on every robot command | The Codex sandbox gives the project folders a Low mandatory label, so the venv `python.exe` runs at Low integrity and cannot write `%LOCALAPPDATA%` | The lock falls through to `AppData\LocalLow\PhoneLock\phone.lock` (Low-writable, logged at info); every reader (RobotApp `PhoneLock`, ClipMaker `phone_warmup._phonelock_paths`) checks it |
| BUILD MODE warnings at 05:35-05:55 | `robot_watch` ran its pre-flight with BUILD MODE, which also allows a Post press | `ROBOTAPP_PREP_MODE=1`: non-post phone commands only, 30 min before to 5 min after the post window; `check_post` never honors it. BUILD MODE stays only for human `--phone`, warmup, login and rehearsal runs (warmup and account guards block Post anyway) |
| `the clip never reached the space's Downloads` (12 min lost) | On slow Wi-Fi adb the MediaStore stage failed in silence, then the slower Chrome fallback timed out | `adb push` time = 60 s + size at 40 KB/s (300 s min); `content write` 300 s; every failure logged; a quick failure (<120 s) gets a 2nd MediaStore try before Chrome, a slow one goes straight to Chrome. Same retry for profile images |
| `screen did not change after swipe` -> `screen_stuck` | pre_browse and post_stay swiped on the app's resumed or own post/upload/profile page, not the feed; warmup had no check | pre_browse and post_stay call the platform's `_back_to_feed` first (post_stay skips it after a latch refusal and brings the app back to the front after). Warmup: 3 same screens -> one Back; still stuck after 2 Backs -> `SessionCutoff("feed_stuck")` (an infra stop in ClipMaker). Stuck warnings log the hash distance and caption |
| A missed morning | Owner away | One-day override file `window_override.json` (owner's order only; see ClipMaker `docs/decisions.md`) |

## 10. Morning-Run Fixes (2026-12-12)

7 of 8 accounts posted. One post (G2G TikTok) and three links failed for the same family of reasons: a screen check that was too loose, and no way back to a known screen. Each fix covers TikTok, Instagram and YouTube.

| Fault seen | Root cause | Self-healing now |
|---|---|---|
| G2G TikTok: `the 'Next' button is not on screen` (07:36, 07:48) | `EDITOR` matched the For You feed: every feed video says `Sound: ...`, and the share route had ended on the feed after a Chrome tab (m.facebook.com) opened over TikTok. The step "pick video" passed on a feed, so no retry ran. | `Signature.none_of` (exact labels of the app's own elements, never the status bar). `EDITOR` of TikTok, Instagram, YouTube and the sound-panel copies reject the feed, profile, inbox and history pages. |
| Same | The share route had no way back to the camera route | `_share_reached_editor`: if the feed stays up 3 reads after 8 s, the camera route runs. `_left_the_app` also backs out of a Chrome tab. |
| TikTok link read: `'Profile' is not on screen` (Speed 08:29) | The phone sat on TikTok's Search page (no bottom bar) and the read gave up after one Back | `_open_profile` calls `_back_to_feed` before it looks again. |
| YouTube link read: `waited 20s for 'share sheet'` (Timmy 06:11) | The You page had no channel entry yet, the code went on, tapped a row of the watch history and a 24 min video played | The read waits for `View channel` / `Your videos`, never acts on an unproven page, and backs out of the watch history. |
| Instagram link read: `device '...:5555' not found` (Speed 08:52) | One 9 s relink round failed, the link came back 10 s later | `AdbPhone._relink_rounds`: up to 3 rounds while the 2 min limit is not reached. A "not found" command never reached the phone, so a retry cannot repeat an action. |

Open: single `screen did not change` stops in pre_browse (6 in the run, `dhash bits=0` with a fixed caption) are not explained yet. The Chrome tab that opened over G2G TikTok at 07:35 has no known trigger.

## 11. Morning-Run Fixes (2026-12-13)

7 of 8 posted (Timmy x3, G2G TikTok, Speed YouTube, Speed TikTok, G2G YouTube unconfirmed). Speed Instagram: Share pressed, never confirmed. The 2026-12-12 fixes held: G2G TikTok posted, no share-route loop, no watch-history error.

| Fault seen | Root cause | Self-healing now |
|---|---|---|
| YouTube link read: `waited 20s for 'share sheet'` (G2G 07:15, Speed 08:00) | After the Share tap the sheet never came: the menu was still open (080016) or gone (071504). The tap landed while the sheet slid in. The code then waited 20 s on a screen that could not change. | `_open_share_sheet`: re-read the menu after 0.6 s, tap Share, give the sheet 6 s, tap the row middle if the menu is still open, else start the menu again. Three tries. |
| YouTube link retry: `the You page has no 'View channel' entry` (071921, 080410) | The retry always assumed the You page. It started on the channel page (tapping "You" does nothing there) and on a Short player. | `_reach_channel_page` looks first: on the channel grid it acts at once, on the You page it taps the entry, anywhere else it opens the You tab or presses Back. It never taps a row of a page it did not prove. |
| Instagram `the share did not finish` (Speed 08:41-08:58) | The wait pressed Back on the Reel editor. Back there asks "Save draft? ... you will lose this draft". The share never started (no traffic, status bar `No connection`, VPN lockdown after 4 failed VPN rebuilds). | The wait never presses Back while the Share button or caption box is up. If the discard-draft dialog shows it taps `Keep editing` (never Start over / Save draft). |
| `stdout unavailable ... [Errno 22]` (05:30, 08:xx) | Every robot event was dropped when stdout was closed, including `vpn not up` + detail. The cause of the 4 failed VPN rebuilds cannot be read. | `cli.emit` writes the event to the log (`event: {...}`) when stdout fails. |

Not a bug: the 05:30-06:00 `BUILD MODE` warnings come from ClipMaker's night-shift warmup and rehearsal dry runs (`phone_warmup.py`, `robot_rehearsal.py` set `ROBOTAPP_BUILD_MODE=1`). Dry runs press nothing.

Lesson (manual requeue): a row put back to `queued` by hand must also clear `sent_at` and `started_at`. A stale `sent_at` makes `phone_posts.expire_out` mark it "UNSURE: claimed over 20 min ago" after 20 minutes. Check the journal first: `post_pressed` absent = safe to requeue.

Added for diagnosis (2026-12-13, owner's order "just make it log"):
- VPN: `ensure_vpn` and `setup_vpn` now write `vpn not ready (user N): up=... lockdown=... sfa_alive=... detail=...`, each rebuild try, and `the VPN did not come up` to the log file (not only to stdout). Grep `vpn not ready|vpn rebuild|VPN did not come up`.
- Foreign app in front: `post/base.trace_foreign_front` logs the resumed activity, `launchedFromPackage`, `dat=` and `cmp=` once a minute when another app (Chrome over TikTok, 12-12 07:35) covers a poster. Grep `foreign app in front`.

Open:
- Why the Speed space VPN died at about 08:45 and four rebuilds failed. Read the next `event:` lines in the log.
- G2G YouTube 2026-12-13: the journal says posted (07:19) but the video is not in the public channel list (yt-dlp, 12:50). It may be Private or still processing; the Chameleon profile `71ec1838` is signed out of Google, so Studio could not be read (owner logs in). Speed Instagram 2026-12-13: the Chameleon profile `983e746b` shows no new Reel (newest is `Dg1KiDFSblq` of 12-12): the share most likely never happened. Do not requeue that row (journal has `post_pressed`).
- Single `screen did not change` stops in engage, and the Chrome tab over G2G TikTok on 12-12, are still unexplained (the new `foreign app in front` log line will name the launcher).
- TikTok and YouTube waits were not changed: no draft-discard Back was seen there.

## 12. Morning-Run Fixes (2026-12-14)

Result: 8 of 8 posted with links (first full run). Two `unexpected error` crashes in `push_video` (06:17, 06:32) cost about 40 minutes.

Root cause: ClipMaker `.robot.mp4` clips are `yuvj420p` 60 fps, so `sanitize_video_for_upload` cannot remux and re-encodes (56 s 1080x1920 at the default x264 preset). The sitting's background prep waited only 120 s, then `push_video` started a second ffmpeg for the same clip. Both used the same temp file name (`.<stem>.<pid>.tmp.mp4`), and the 300 s timeout raised `subprocess.TimeoutExpired` out of `push_video`. The third try at 06:44 passed from the cache. Not an adb fault (the link drops in the log were a side effect).

Fixes (all platforms and spaces use `push_video`, so one place):
- `media.py`: re-encode uses `-preset veryfast`; one ffmpeg per clip (lock, then cache re-check); unique temp file per attempt; a timeout retries at `ultrafast` with 600 s; `push_video` catches a failed sanitize, logs `sanitize failed for ...`, and pushes the original clip.
- `sitting.py`: `_wait_clip_prep` waits up to 900 s in 60 s slices and logs `still preparing <clip>` (the stall watch reads the log).
- Tests: `tests/test_morning_run_2026_12_14.py` (7 tests, all fail on the old code).

Check next run: no `unexpected error` in `push_video`; grep `sanitize failed`, `still preparing`, `ffmpeg sanitize timed out`.

## 13. Instagram link read: wrong screens (2026-12-15)

- Symptom: `instagram link: no menu/share on screen` with the Edit profile Gender picker or a Chrome page on screen. Cause: a blind tap on a screen that only looked like the profile.
- Fix: `_on_edit_or_foreign_screen` / `_leave_wrong_screen` in `robotapp/post/instagram.py` leave such screens with Cancel or Back (4 steps max, never Done). The blind taps run only on the real profile. `_on_profile_page` is false on those screens.
- TikTok: `link_author_ok` already refused another account's video. No change.
- Open: `/share/<code>` links are still refused by `is_post_link`. ClipMaker then reads the link from the public profile. Grep: `wrong screen (edit profile / Chrome)`, `no blind tap`.

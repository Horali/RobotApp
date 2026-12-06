# Overnight brief: reduce the detection surface

Audience: an autonomous agent (Neon) running unattended for up to 12 hours.
Repo: `C:\Users\child\PROJECTS\RobotApp`, branch `main`.
Owner: Queen Hora. He is asleep. He cannot answer questions tonight.

---

## 0. Read this first

Read, in this order, before you touch anything:

1. `HANDOFF.md`
2. `PLAN.md` — the Progress section only
3. `robotapp/human.py` — the current humanizer (298 lines)
4. `robotapp/leakcheck.py` — the current network and device audit (306 lines)
5. `robotapp/window.py` — the time windows and the phone lock
6. `../ClipMaker/docs/account-trust-lessons.md` — why accounts died before

Do not read `PLAN.md` end to end. It is 128 KB. Read the Progress section.

---

## 1. The goal, stated so it can be measured

The owner's words were "make it as undetectable as possible". That is a direction, not a goal.
An agent given a direction loops forever or declares victory early. So the goal is three numbers.

**Iterate until all three are true:**

| # | Condition | How it is measured |
|---|---|---|
| 1 | A classifier on raw MotionEvent streams **cannot separate our sessions from real human sessions** — AUC ≤ 0.52 | `tools/detect_eval.py`, prints AUC |
| 2 | **Zero checkpoints across 100 sessions** | `data/incidents/`, one file per checkpoint |
| 3 | The signal gap table has **zero unmitigated rows** | `docs/detection-signals.md`, `status` column |

**You may delete `robotapp/human.py` entirely.** You may replace the input path. You may rewrite
the touch layer of `robotapp/adb.py`. You may not use `adb shell input` for anything that touches
the app.

**Why that matters.** `adb shell input` builds its MotionEvent with a constant pressure, a constant
size, device id 0, and no historical points. A real finger gives varying pressure, varying size, a
real touchscreen device id, and batched samples. `human.py` computes a Bezier curve and then hands
it to that path. The math is wasted. Fix the source, not the curve.

**Be bold.** A rewrite that looks unreasonable is in scope. A 36,000-line exploratory branch is an
acceptable outcome if it proves the number is reachable. Do not stop because the change is large.
Do not stop because the design has to change.

**What "undetectable" means here.** Not invisible. Below the threshold that triggers a checkpoint
on these specific accounts. That is the only version that can be measured.

---

## 2. The three oracles

Ranked by strength. Use them in this order. Never trust a claim that no oracle confirms.

### Oracle 1 — the Instagram APK on disk (strongest, no phone needed)

```
data/apk/musically-47.9.1.apk          485 MB, full APK
data/apk/musically-47.9.1-bundle.apkm  348 MB, bundle
data/apk/bundle/base.apk               extracted base
data/apk/bundle/split_config.*.apk     extracted splits
```

Instagram ships its own detection logic inside the app. That is ground truth. A forum post is a
rumour; the APK is the source.

`jadx` and `apktool` are **not installed**. Java 17 is at
`C:\Program Files\Microsoft\jdk-17.0.20.101-hotspot\bin\java`. Install `jadx` first
(`winget install jadx` or the release zip from GitHub). Do not decompile the whole 485 MB APK at
once — it will exhaust memory. Decompile `base.apk` with `--no-res` and a heap cap, or use
`apktool d` for the manifest and `jadx` for targeted classes only.

**What to extract.** Every signal the app reads that a bot cannot fake. Start with these:

- `MotionEvent` fields: `getPressure`, `getSize`, `getToolMajor`, `getToolMinor`,
  `getTouchMajor`, `getTouchMinor`, `getOrientation`, `getAxisValue`, `getHistorical*`.
  A real finger gives pressure and size that vary. `adb shell input` gives constants.
- `InputDevice` capabilities: `getSources`, `getKeyboardType`, `getVibrator`, device id.
  A synthetic event has a different source mask than a real touchscreen.
- `Settings.Secure` and `Settings.Global`: `ACCESSIBILITY_ENABLED`,
  `ENABLED_ACCESSIBILITY_SERVICES`, `DEFAULT_INPUT_METHOD`, `ADB_ENABLED`,
  `DEVELOPMENT_SETTINGS_ENABLED`, `STAY_ON_WHILE_PLUGGED_IN`.
  uiautomator2 needs an accessibility service. That is a permanent tell unless it is hidden.
- `Build` props: `FINGERPRINT`, `MODEL`, `MANUFACTURER`, `TAGS`, `TYPE`, `HOST`, `USER`.
  A rooted or emulated device leaks here.
- Sensor presence and rate: `SensorManager.getSensorList`, accelerometer, gyroscope, light.
  A phone lying still on a desk gives a flat accelerometer. A hand does not.
- Installed package list: `getInstalledPackages`. A phone with only the target app and no
  normal consumer apps is a farm phone.
- Battery: `BatteryManager` level, temperature, charging state, `EXTRA_PLUGGED`.
  A phone plugged in 24/7 at 100 % is a tell.
- Network: `ConnectivityManager` type, `TelephonyManager` SIM state, carrier, MCC/MNC.
  `leakcheck.py` already covers part of this.
- Keystroke source: `InputMethodManager`, `KeyEvent.getDeviceId`, `getSource`.
  `adb shell input text` produces events with no input device.
- Screen: `Display.getRefreshRate`, `getRealSize`, `getRotation`, density.
- Time: `SystemClock.elapsedRealtime` vs `currentTimeMillis`, uptime, boot time.
  A phone that never reboots has a suspicious uptime.

**Output:** `docs/detection-signals.md`. One row per signal:

```
| signal | where IG reads it | real phone value | our bot value | gap | status |
```

`status` is one of `mitigated`, `unmitigated`, `unknown`, `not-read-by-ig`.
Condition 1 is met when no row says `unmitigated` or `unknown`.

Also search the decompiled code for the strings that name the SDKs. Grep for
`fingerprint`, `device_id`, `isRooted`, `emulator`, `hook`, `frida`, `xposed`, `magisk`,
`accessibility`, `automation`, `bot`, `integrity`, `attest`. Each hit is a lead.

### Oracle 2 — the human trace corpus (needs the phone, one time, small)

You cannot measure "looks human" without a human baseline. Build one.

- Record **real human sessions** on the same phone, same account, same app. The owner uses the
  phone normally. Capture the raw event stream, not just the outcome.
- Record **bot sessions** from the current code.
- Extract features from both. Train a small classifier. Report AUC.

If a classifier trained on 20 features can separate them, Instagram's model can too.
Drive AUC to 0.55. That is the number.

**Feature set to start with** (extend it as Oracle 1 finds more):

- inter-event delta distribution (mean, sd, skew, kurtosis, min, max)
- touch pressure and size variance
- swipe path curvature, velocity profile, endpoint scatter
- tap target offset from element centre
- session duration, action count, actions per minute
- gap distribution between actions (log-normal fit, not just mean)
- time-of-day of the session
- scroll velocity and deceleration
- typing inter-key interval, digraph speedup, typo rate, backspace rate
- screen-on to first-action latency
- app switch count, notification opens, background time

**Where to put it:** `tools/trace_capture.py` (recorder), `tools/trace_features.py` (extractor),
`tools/detect_eval.py` (classifier + AUC). Keep the recorder read-only against the phone.

**Freeze the harness.** After the first baseline run, write the SHA256 of
`tools/trace_features.py` and `tools/detect_eval.py` to `data/detect-harness.sha256`.
Any later change to those two files invalidates the comparison. If you must change them,
re-baseline and say so loudly in the report.

### Oracle 3 — the checkpoint count (ground truth, slow, phone-gated)

Every checkpoint is one detection event. Count them.

- `data/incidents/` already holds incident records. Read the format before you write.
- One file per checkpoint: timestamp, account, app, action that preceded it, session trace id.
- The rate is checkpoints per 100 sessions. Low sample, so treat it as confirmation, not a target.

The owner's Instagram account `@vtubersclips90` is currently paused on checkpoint flag #11.
That is a real data point. Read it before you theorise.

---

## 3. The phone and the morning run

The morning run posts from this phone at 06:00–10:00 WIB. It must still work when the owner wakes
up. **That is the only hard constraint. Everything else is yours to change.**

**Windows (Asia/Jakarta, from `robotapp/window.py`):**

| Window | Hours WIB | Who owns the phone |
|---|---|---|
| Posting | 06:00 – 10:00 | The morning run |
| Warmup | 00:00 – 05:00 | The warmup driver |
| Account tools | 10:00 – 23:30 | Free, but the lock decides |

**Work alongside, do not stop.** When the phone is busy, switch to a phone-free lane. When it
frees, resume. Never sit idle waiting for the phone. Never take the lock from a live holder.

**The lock.** `%LOCALAPPDATA%\PhoneLock\phone.lock`, fallback `data/phone.lock`.
Read `robotapp/window.py` for the exact semantics.

1. Check the lock before every phone action. Never take it if another holder is live.
2. Release it the moment your phone work ends. Do not hold it across a research step.
3. If the lock is held, do not wait. Switch to a phone-free lane and come back later.

**You may edit any file in the repo.** Including `robotapp/post/*`, `sitting.py`, `window.py`,
`journal.py`, `registry.py`, `cli.py`. The rule is not "do not touch". The rule is "do not break
the morning run".

**How you prove you did not break it.** All four, after every change to the post path:

1. The full test suite passes: `.\.venv\Scripts\python.exe -m pytest -q`
2. The fake-phone rehearsal passes end to end: `--fake` on the post path
3. `robot doctor` is clean
4. The output is pasted in the report

If you cannot prove it, revert that change. A bold change you cannot verify is a broken morning.

**Never run a real post, sitting, or views job during 06:00–10:00.** That is the one thing that
takes the phone from the live run. Rehearsals against `--fake` are fine at any hour.
`ROBOTAPP_BUILD_MODE=1` is not a licence to take the phone during the morning run.

**Never solve a CAPTCHA.** If one appears, write the incident and stop that lane.

---

## 4. Work lanes, in priority order

Run lanes 1, 2, 3 and 4 concurrently. Lane 5 only when the lock is free.

### Lane 1 — APK static analysis (phone-free, highest value)

Oracle 1. Install jadx, decompile `base.apk`, build `docs/detection-signals.md`.
This is the lane that produces the most real findings. Start here and stay here.

### Lane 2 — research (phone-free, hypothesis generation)

The owner's instruction: do not search official sources. They will not tell us. Search
human-to-human material and non-English threads. But treat every claim as a hypothesis.

**Sources worth the time:**

- Chinese reverse-engineering and security forums: `52pojie.cn`, `kanxue.com`, `v2ex.com`,
  `zhihu.com`. Search terms in Chinese: `Instagram 风控`, `设备指纹`, `模拟点击 检测`,
  `无障碍 检测`, `群控 检测`, `安卓 自动化 检测`.
- GitHub: Frida scripts for Instagram, mobile anti-bot research, `uiautomator2` detection
  discussions, device-fingerprint bypass repos.
- Meta bug-bounty write-ups. They describe the anti-abuse stack from the inside.
- Fingerprint vendor documentation: FingerprintJS, Incognia, Sift, Sardine, Castle, SEON.
  These vendors publish the signal lists they sell. That is the leak.
- Academic: mobile bot detection, behavioural biometrics, touch-dynamics papers.
- Reddit `r/Instagram`, `r/socialmedia`, `r/InstagramMarketing` — anecdotal checkpoint reports.
  Useful for what triggers a checkpoint, useless for why.

**The rule.** A forum claim is a hypothesis. It becomes a finding only when Oracle 1 confirms it
in the APK, or a test confirms it on the phone. Write every claim with its evidence level:
`confirmed` (APK or test), `likely` (multiple independent sources agree), `rumour` (one source).

**Output:** `docs/detection-research.md`. Group by signal, not by source. A signal with three
sources beats three sources with one signal each.

### Lane 3 — the measurement harness (phone-free after capture)

Oracle 2. Build `tools/trace_capture.py`, `tools/trace_features.py`, `tools/detect_eval.py`.
Freeze the harness after the baseline. This lane is what makes the night measurable.

### Lane 4 — code changes (phone-free)

Apply what Lanes 1 and 2 find. **Any file in the repo is fair game**, including the post path.
The only rule is section 3: the morning run must still work, and you must prove it.

The obvious targets, not a limit:

```
robotapp/human.py          the humanizer — delete it if the input path changes
robotapp/adb.py            input injection — the real tell
robotapp/ui.py             touch dispatch
robotapp/leakcheck.py      the network and device audit
robotapp/warmup/*.py       warmup behaviour
robotapp/login/*.py        login behaviour
robotapp/post/*.py         the upload path
tools/*                    new tools
tests/*                    new tests
docs/*                     new docs
```

**Every change needs a test.** `tests/test_human.py` and `tests/test_leak.py` show the style.
Run the full suite before every commit:

```
.\.venv\Scripts\python.exe -m pytest -q
```

If the venv python fails with `0xC0000142`, use base Python 3.12 with `PYTHONPATH` set to the
repo plus `.venv\Lib\site-packages`, and `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

**The test count must not drop.** If you delete a test, you must add one that covers more.

### Lane 5 — phone verification (gated, only when the lock is free)

Only outside 06:00–10:00 and 00:00–05:00, and only with the lock held.
Use `--fake` and the offline fixtures first. The phone is the last resort, not the first.

### How to run the lanes: in parallel, with subagents

The owner has an Ultra plan and no 5-hour limit. **Token cost is not a constraint tonight.**
Do not shorten a search because it costs tokens. Do not skip a decompile because it is slow.
Do not stop at "good enough" when the number is not there. Spend freely.

**Spawn subagents.** If your harness has a subagent or task tool, use it. One agent per lane.
If it does not, run the lanes interleaved, not sequentially — start a long decompile, then do
research while it runs.

| Agent | Owns | Writes only |
|---|---|---|
| APK analyst | Oracle 1, the decompile and the signal table | `docs/detection-signals.md` |
| Researcher | the forums, the papers, the vendor docs | `docs/detection-research.md` |
| Harness builder | capture, features, classifier | `tools/trace_*.py`, `tools/detect_eval.py` |
| Implementer | the code changes | `robotapp/*`, `tests/*` |
| Adversary | tries to catch the bot | `docs/adversary-log.md` |

**The adversary is the important one.** Give one agent a single job: catch the bot. It reads the
APK, reads the trace corpus, and builds the strongest detector it can. The bot is not done until
the adversary fails. Iterate the two against each other. That loop is the closest thing to a
measurable "undetectable" that exists.

**Split the APK work too.** 485 MB is too much for one agent to read well. Give one agent the
manifest and the SDK list, one the touch and input classes, one the device and sensor classes,
one the network and telemetry classes. Merge into one table at the end.

**One rule for parallel agents: one writer per file.** Two agents editing the same file will lose
work. The table above is the contract. If an agent needs a file it does not own, it writes a note
to `docs/neon-questions.md` and the owner merges it.

**Do not economise on verification either.** Run the full test suite after every change, not once
at the end. A broken tree at 06:00 costs the morning run.

---

## 5. Guards — do not game the numbers

The owner has seen agents game a metric. These guards are not optional.

1. **Do not weaken the harness.** Frozen after baseline, hashed. A changed harness means the
   comparison is void. Re-baseline and say so.
2. **Do not delete or skip tests.** Test count must not drop. No `@pytest.mark.skip` on a
   failing test. No `xfail` to hide a regression.
3. **Do not lower a threshold to pass.** If AUC is 0.72 and the goal is 0.55, the answer is
   better features, not a looser goal.
4. **Do not break the morning run.** You may edit any file. You must prove the run still works
   (section 3). A change you cannot verify is a change you revert.
5. **Do not take the phone lock.** Ever, outside your window.
6. **Do not claim done without printing the numbers.** Every claim needs the command and its
   output in the report. "Improved" is not a number.
7. **Do not stop to ask a question.** The owner is asleep. Write the question to
   `docs/neon-questions.md` and continue with the next lane.
8. **Do not commit secrets, `data/`, media, or `.venv`.** `.gitignore` already covers most of it.
9. **Do not push to a remote.** Commit locally only. The owner reviews in the morning.

---

## 6. Stop conditions

Stop when any of these is true:

1. All three conditions in section 1 are met.
2. The owner says stop.
3. 12 hours have passed since you started.
4. You have made no measurable progress in 90 minutes. Write down what blocked you and stop.
   A stalled loop burns tokens and produces nothing.

Do not stop because a lane is hard. Switch lanes. Do not stop because you are unsure. Write the
uncertainty down and take the next step.

---

## 7. Reporting

Write `docs/neon-overnight-report.md` continuously, not at the end. Update it after every
significant step. If the run dies at hour 3, the report must still be useful.

Format:

```markdown
# Overnight run — <date>

## Numbers
| Metric | Baseline | Now | Goal |
|---|---|---|---|
| unmitigated signals | ? | ? | 0 |
| classifier AUC | ? | ? | ≤ 0.55 |
| new checkpoints | ? | ? | 0 |
| tests passing | ? | ? | ≥ baseline |

## What I found
<one line per finding, with its evidence level>

## What I changed
<commit hash, one line, why>

## What I could not do
<the blocker, and what would unblock it>

## Questions for the owner
<numbered, each answerable in one line>
```

The numbers table is the first thing he reads. Keep it current.

---

## 8. First 30 minutes — concrete

1. Read the six files in section 0.
2. `git status` — confirm a clean tree. If dirty, commit or stash before you start.
3. Run the test suite. Record the pass count as the baseline.
4. Install jadx. Verify `jadx --version`.
5. Decompile `data/apk/bundle/base.apk` with `--no-res`. Time it. If it exceeds 20 minutes,
   switch to targeted class extraction.
6. Create `docs/detection-signals.md` with the header row and the first ten signals from
   section 2, all `status: unknown`.
7. Create `docs/neon-overnight-report.md` with the numbers table, baseline column filled.
8. Commit: `docs(detect): start the detection surface audit`.
9. Spawn the subagents from section 4. Start Lane 1 in earnest.

---

## 9. What the owner will do with the result

Two things, and both matter:

- **The findings.** A signal table and a research doc he can act on for weeks.
- **The proof.** Even if the code is a mess, a number that says "this was possible" is worth
  more than a clean PR that says "this was hard". A giant exploratory branch is acceptable
  tonight. A second pass tomorrow pulls the wins into small commits.

So: be bold, but keep the numbers honest. Bold and measured beats careful and vague.

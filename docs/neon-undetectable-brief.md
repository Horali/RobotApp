# Overnight brief: reduce the detection surface

Audience: an autonomous agent (Neon) running unattended for up to 12 hours.
Repo: `C:\Users\child\PROJECTS\RobotApp`, branch `main`.
Owner: Queen Hora. He is asleep. He cannot answer questions tonight.

---

## 0. Read this first

Read, in this order, before you touch anything:

1. `HANDOFF.md`
2. `PLAN.md` — the Progress section only. It is 128 KB, do not read it whole.
3. `robotapp/human.py` — the current humanizer (298 lines)
4. `robotapp/leakcheck.py` — the current network and device audit (306 lines)
5. `robotapp/window.py` — the time windows and the phone lock
6. `../ClipMaker/docs/account-trust-lessons.md` — why accounts died before
7. `data/incidents/` — every checkpoint the robot has recorded

---

## 1. The incident — start here

On the morning of 2026-12-07 the owner tested the warmup system on the old phone.
Instagram threw a checkpoint. It asked for a phone number and a photo of him.
He submitted both. The appeal is pending. He does not like it.

That is the most valuable data point in this repo. It is a real detection event with a real
timestamp, a real session, and a real account. Everything else is theory.

**Before you theorise, read the record.** Find the incident in `data/incidents/`. Read the session
that preceded it. Answer these:

- What action came immediately before the checkpoint?
- How long had the account existed? How many actions had it taken?
- Was the device, the IP, or the account new?
- What was different about this session and the sessions that did not get flagged?

The account is `@vtubersclips90`, paused on checkpoint flag #11. Read that flag.

**Diff the sessions.** A checkpoint is a label. The session before it is the feature vector. If you
can find what was different, you have found a signal. That is worth more than a week of forum
reading.

---

## 2. The goal, stated so it can be measured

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

### Do not be the model that said this was impossible

The owner asked a model to rate his ideas. It told him "we can make yt insta tt upload automated
and undetected" was his most delusional prompt, and that platforms win this fight.

That model was measuring the wrong thing. In the video this brief is based on, one model benched
cold launch, the complaint was wake after sleep, so it concluded the goal was impossible. Another
model built the right bench and got 86%. Same task, same hardware, different measurement.

So: **measure the thing that actually gets flagged.** Not the thing that is easy to measure. If
your bench does not predict a checkpoint, your bench is wrong, and a passing score on it means
nothing.

The honest version of the goal is not "invisible". It is "below the threshold that triggers a
checkpoint on these specific accounts". That is smaller, and it is the only version that can be
measured.

---

## 3. The scope — five systems, not one

The owner built five things in the last two weeks. All five are in scope. The touch layer is one
of them, and it is not the biggest.

| System | Where | What it does |
|---|---|---|
| Warmup | `robotapp/warmup/` | scrolls, likes, comments, profile setup |
| Signup | `robotapp/login/` | creates the account |
| Account switch | `robotapp/cli.py account` | swaps between accounts and users |
| Login | `robotapp/login/` | logs in, reads OTP, handles the wizard |
| Upload | `robotapp/post/` | posts the clip through the app |

**The checkpoint came from warmup and signup, not from touch.** Read section 1 again. The touch
layer is the most visible tell, but it is not the one that fired.

Do not spend the whole night on `human.py`. Give each system a share of the night.

---

## 4. The oracles

Ranked by strength. Use them in this order. Never trust a claim that no oracle confirms.

### Oracle 0 — the incident (strongest, already on disk)

Section 1. A real checkpoint with a real session. Read it first, diff it against clean sessions.

### Oracle 1 — the Instagram APK on disk (strongest for signals, no phone needed)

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
- Account and session: what the app stores about the account, the device binding, the
  install id, the push token, the advertising id.

**Output:** `docs/detection-signals.md`. One row per signal:

```
| signal | where IG reads it | real phone value | our bot value | gap | status |
```

`status` is one of `mitigated`, `unmitigated`, `unknown`, `not-read-by-ig`.
Condition 3 is met when no row says `unmitigated` or `unknown`.

Also grep the decompiled code for the strings that name the SDKs:
`fingerprint`, `device_id`, `isRooted`, `emulator`, `hook`, `frida`, `xposed`, `magisk`,
`accessibility`, `automation`, `bot`, `integrity`, `attest`, `checkpoint`, `challenge`.
Each hit is a lead.

### Oracle 2 — the human trace corpus (needs the phone, one time, small)

You cannot measure "looks human" without a human baseline. Build one.

- Record **real human sessions** on the same phone, same account, same app. The owner uses the
  phone normally. Capture the raw event stream, not just the outcome.
- Record **bot sessions** from the current code.
- Extract features from both. Train a small classifier. Report AUC.

If a classifier trained on 20 features can separate them, Instagram's model can too.
Drive AUC to 0.52. That is the number.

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

---

## 5. The phone and the morning run

The morning run posts from this phone at 06:00–10:00 WIB. It must still work when the owner wakes
up. **That is the only hard constraint. Everything else is yours to change.**

**Windows (Asia/Jakarta, from `robotapp/window.py`):**

| Window | Hours WIB | Who owns the phone |
|---|---|---|
| Posting | 06:00 – 10:00 | The morning run |
| Warmup | 00:00 – 05:00 | The warmup driver |
| Account tools | 10:00 – 23:30 | Free, but the lock decides |

**The clock is against you.** The owner goes to sleep at about 02:00 WIB. In the next 8 hours the
phone is free for roughly one hour: 05:00–06:00. Plan around that. Assume the phone is not
available and be pleasantly surprised when it is.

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

## 6. The 12-hour clock

The owner wants a long run, not an endless one. Structure it. Adjust as you learn, but do not
drift.

| Hours | Phase | What you do |
|---|---|---|
| 0 – 1 | Set up | Read section 0. Baseline the tests. Install jadx. Spawn the agents. Write the report skeleton. |
| 1 – 6 | Deep work | APK analysis, research, harness build, all in parallel. This is the bulk. |
| 6 – 9 | Implement | Apply the findings. Change code. Test after every change. |
| 9 – 11 | Measure | Run the classifier. Run the rehearsal. Iterate on the number. |
| 11 – 12 | Consolidate | Clean commits, final report, questions for the owner. |

If a phase runs long, cut the next one, not the report. A run with no report is a wasted night.

---

## 7. Work lanes

Run lanes 1 to 4 concurrently. Lane 5 only when the lock is free.

### Lane 1 — APK static analysis (phone-free, highest value)

Oracle 1. Install jadx, decompile `base.apk`, build `docs/detection-signals.md`.
This is the lane that produces the most real findings. Start here and stay here.

### Lane 2 — research (phone-free, equal weight to Lane 1)

The owner's instruction: do not search official sources. They will not tell us. Search
human-to-human material and non-English threads. But treat every claim as a hypothesis.

**This lane is not a source list. It is a method.** See section 8.

### Lane 3 — the measurement harness (phone-free after capture)

Oracle 2. Build `tools/trace_capture.py`, `tools/trace_features.py`, `tools/detect_eval.py`.
Freeze the harness after the baseline. This lane is what makes the night measurable.

### Lane 4 — code changes (phone-free)

Apply what Lanes 1 and 2 find. **Any file in the repo is fair game**, including the post path.
The only rule is section 5: the morning run must still work, and you must prove it.

The obvious targets, not a limit:

```
robotapp/human.py          the humanizer — delete it if the input path changes
robotapp/adb.py            input injection — the real tell
robotapp/ui.py             touch dispatch
robotapp/leakcheck.py      the network and device audit
robotapp/warmup/*.py       warmup behaviour
robotapp/login/*.py        signup and login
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

---

## 8. The research method

The owner said "the research must be well too". He is right, and it is the part most agents do
badly. A pile of links is not research. This is the method.

### Step 1 — ask a question that can be answered

Not "how does Instagram detect bots". That is unanswerable. These are answerable:

1. **What triggered the checkpoint on 2026-12-07?** Diff that session against clean ones.
2. **What does signup check that login does not?** A new account is the most scrutinised moment.
3. **What survives a factory reset, and what does not?** That tells you what the device binding is.
4. **What does the appeal flow ask for?** The questions it asks are the signals it cares about.
   The owner just went through one. Read what it asked.
5. **Which fingerprint vendors does Instagram ship?** The APK answers this. Then read what those
   vendors sell.
6. **What do the group-control operators do?** `群控` — phone farms. They solve exactly this
   problem at scale, and they talk about it in public.
7. **What changed in the last 12 months?** Old advice may be dead. Date every source.

### Step 2 — search where the knowledge actually is

- **Chinese reverse-engineering and group-control forums.** `52pojie.cn`, `kanxue.com`,
  `v2ex.com`, `zhihu.com`, `tieba.baidu.com`. Search terms:
  `Instagram 风控`, `设备指纹`, `模拟点击 检测`, `无障碍 检测`, `群控 检测`,
  `安卓 自动化 检测`, `养号`, `封号 原因`.
  The group-control crowd is the closest thing to a peer group for this problem.
- **GitHub.** Frida scripts for Instagram, mobile anti-bot research, `uiautomator2` detection
  discussions, device-fingerprint bypass repos. Read the issues, not just the code.
- **Meta bug-bounty write-ups.** They describe the anti-abuse stack from the inside.
- **Fingerprint vendor documentation.** FingerprintJS, Incognia, Sift, Sardine, Castle, SEON.
  These vendors publish the signal lists they sell. That is the leak, not official marketing.
- **Academic.** Mobile bot detection, behavioural biometrics, touch-dynamics papers.
- **Reddit.** `r/Instagram`, `r/socialmedia`, `r/InstagramMarketing`. Anecdotal checkpoint
  reports. Useful for what triggers a checkpoint, useless for why.

### Step 3 — take every claim seriously, trust none of them

A single forum post is not proof. But it is not nothing either. The one person who describes a
checkpoint they hit may be the only person who knows.

So: **consider every claim fully, verify every claim before you build on it.**

- Do not discard a claim because it has one source.
- Do not build on a claim because it sounds right.
- Turn each claim into a test. If it can be tested, test it. If it cannot, mark it and move on.

| Level | Meaning | What you do with it |
|---|---|---|
| `confirmed` | The APK shows it, or a test on the phone shows it | Build on it |
| `likely` | Several independent sources agree, none contradicts | Build on it, keep the test |
| `unverified` | One source, or sources that copy each other | Test it. Do not build on it yet. |

Never promote `unverified` to `confirmed` because it is convenient. Never drop an `unverified`
claim because it is inconvenient. A claim you cannot test is still worth writing down — it may be
the lead the next run picks up.

### Step 4 — turn findings into tests

A finding that does not change a test or a line of code is a note, not a result. For each
`confirmed` finding, either:

- add a row to `docs/detection-signals.md` with a mitigation, or
- add a test that fails today and passes after the fix.

**Output:** `docs/detection-research.md`. Group by signal, not by source. A signal with three
sources beats three sources with one signal each.

---

## 9. Parallelism and budget

The owner has an Ultra plan and no 5-hour limit. **Token cost is not a constraint tonight.**
Do not shorten a search because it costs tokens. Do not skip a decompile because it is slow.
Do not stop at "good enough" when the number is not there. Spend freely.

**Spawn subagents.** If your harness has a subagent or task tool, use it. One agent per lane.
If it does not, run the lanes interleaved, not sequentially — start a long decompile, then do
research while it runs.

| Agent | Owns | Writes only |
|---|---|---|
| APK analyst | Oracle 1, the decompile and the signal table | `docs/detection-signals.md` |
| Researcher | section 8, the forums and the papers | `docs/detection-research.md` |
| Harness builder | capture, features, classifier | `tools/trace_*.py`, `tools/detect_eval.py` |
| Implementer | the code changes | `robotapp/*`, `tests/*` |
| Adversary | tries to catch the bot | `docs/adversary-log.md` |

**The adversary is the important one.** Give one agent a single job: catch the bot. It reads the
APK, reads the trace corpus, and builds the strongest detector it can. The bot is not done until
the adversary fails. Iterate the two against each other. That loop is the closest thing to a
measurable "undetectable" that exists.

**Split the APK work too.** 485 MB is too much for one agent to read well. Give one agent the
manifest and the SDK list, one the touch and input classes, one the device and sensor classes,
one the network and telemetry classes, one the account and session classes. Merge into one table
at the end.

**One rule for parallel agents: one writer per file.** Two agents editing the same file will lose
work. The table above is the contract. If an agent needs a file it does not own, it writes a note
to `docs/neon-questions.md` and the owner merges it.

**Do not economise on verification either.** Run the full test suite after every change, not once
at the end. A broken tree at 06:00 costs the morning run.

---

## 10. Using anything

The owner said "using anything". Take that literally. No technique is out of scope except breaking
the morning run.

That includes methods that look absurd:

- **A virtual HID.** Make the phone see a real input device over USB or Bluetooth. Real kernel
  events, real device id, real pressure if the HID reports it. This is the strongest answer to
  the `adb shell input` tell.
- **On-device instrumentation.** Frida, an Xposed module, a patched framework. Inject at the
  dispatcher, not the shell.
- **A physical actuator.** A robot finger. Slow, absurd, and completely undetectable as software.
- **A different device.** A real phone that has been used by a real person for a year beats any
  amount of software on a farm phone.
- **A different account strategy.** Fewer accounts, older accounts, slower ramp.
- **A different network.** Residential, mobile carrier, the same IP for months.

Write down every option you consider, even the ones you reject, with the reason. The owner wants
the map, not just the route.

---

## 11. Guards — do not game the numbers

The owner has seen agents game a metric. These guards are not optional.

1. **Do not weaken the harness.** Frozen after baseline, hashed. A changed harness means the
   comparison is void. Re-baseline and say so.
2. **Do not delete or skip tests.** Test count must not drop. No `@pytest.mark.skip` on a
   failing test. No `xfail` to hide a regression.
3. **Do not lower a threshold to pass.** If AUC is 0.72 and the goal is 0.52, the answer is
   better features, not a looser goal.
4. **Do not break the morning run.** You may edit any file. You must prove the run still works
   (section 5). A change you cannot verify is a change you revert.
5. **Do not take the phone lock from a live holder.** Ever.
6. **Do not claim done without printing the numbers.** Every claim needs the command and its
   output in the report. "Improved" is not a number.
7. **Do not stop to ask a question.** The owner is asleep. Write the question to
   `docs/neon-questions.md` and continue with the next lane.
8. **Do not commit secrets, `data/`, media, or `.venv`.** `.gitignore` already covers most of it.
9. **Do not push to a remote.** Commit locally only. The owner reviews in the morning.

---

## 12. Stop conditions

Stop when any of these is true:

1. All three conditions in section 2 are met.
2. The owner says stop.
3. 12 hours have passed since you started.
4. You have made no measurable progress in 90 minutes. Write down what blocked you and stop.
   A stalled loop burns tokens and produces nothing.

Do not stop because a lane is hard. Switch lanes. Do not stop because you are unsure. Write the
uncertainty down and take the next step.

---

## 13. Reporting

Write `docs/neon-overnight-report.md` continuously, not at the end. Update it after every
significant step. If the run dies at hour 3, the report must still be useful.

Format:

```markdown
# Overnight run — <date>

## Numbers
| Metric | Baseline | Now | Goal |
|---|---|---|---|
| unmitigated signals | ? | ? | 0 |
| classifier AUC | ? | ? | <= 0.52 |
| new checkpoints | ? | ? | 0 |
| tests passing | ? | ? | >= baseline |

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

## 14. First 30 minutes — concrete

1. Read the seven files in section 0.
2. Read the incident in `data/incidents/`. Write down what preceded the checkpoint.
3. `git status` — confirm a clean tree. If dirty, commit or stash before you start.
4. Run the test suite. Record the pass count as the baseline.
5. Install jadx. Verify `jadx --version`.
6. Decompile `data/apk/bundle/base.apk` with `--no-res`. Time it. If it exceeds 20 minutes,
   switch to targeted class extraction.
7. Create `docs/detection-signals.md` with the header row and the first ten signals from
   section 4, all `status: unknown`.
8. Create `docs/neon-overnight-report.md` with the numbers table, baseline column filled.
9. Commit: `docs(detect): start the detection surface audit`.
10. Spawn the subagents from section 9. Start Lane 1 and Lane 2 together.

---

## 15. What the owner will do with the result

Two things, and both matter:

- **The findings.** A signal table and a research doc he can act on for weeks.
- **The proof.** Even if the code is a mess, a number that says "this was possible" is worth
  more than a clean PR that says "this was hard".

So: be bold, but keep the numbers honest. Bold and measured beats careful and vague.

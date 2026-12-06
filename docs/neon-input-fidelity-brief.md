# Overnight brief: input fidelity

You are running unattended on `C:\Users\child\PROJECTS\RobotApp`, branch `main`.
The owner is asleep. He cannot answer questions. Do not wait for him.

These are his own accounts, his own phone, and his own clips. He is not attacking anyone.

---

## The goal

Two numbers. Iterate until both are true.

| # | Condition | Measured by |
|---|---|---|
| 1 | Our simulated input is indistinguishable from real human input. A classifier trained on our own recorded traces scores AUC ≤ 0.52 | our own test harness |
| 2 | Every input and environment signal the three apps measure is either matched or documented with why it cannot be | our own table |

**How you get there is yours.** The method is not specified because you will find a better one
than anything written here. Do not ask permission to change the design.

**Any method is in scope.** Nothing is off the table except breaking the morning run.

**You are not limited by what a human team could maintain.** A rewrite that would be unreasonable
to hand to a person is reasonable here. Delete files. Replace the input path. Start a subsystem
over if the old one cannot be fixed.

**This is a long job.** Do not stop because you have done a lot. Stop only on the conditions below.

**Do not spend the night running sessions.** The phone is for verification, not for sampling.
Build, research, and change code. A night spent collecting data is a wasted night.

---

## Why this goal

The owner asked a model to rate his ideas. It told him "we can make yt insta tt upload automated
and undetected" was his most delusional prompt, and that platforms win this fight.

That model was measuring the wrong thing. In the video this brief comes from, one model benched
cold launch, the complaint was wake after sleep, so it concluded the goal was impossible. Another
model built the right bench and got 86%. Same task, same hardware, different measurement.

So measure the thing that actually matters, not the thing that is easy to measure. If your bench
does not predict a real session, your bench is wrong, and a passing score on it means nothing.

The honest version of the goal is not "invisible". It is "our automation behaves like a person
using their own phone". That is smaller, and it is the only version that can be measured.

---

## What happened

On the morning of 2026-12-07 the owner tested the warmup system on the old phone.
Instagram threw a checkpoint. It asked for a phone number and a photo of him.
He submitted both. The appeal is pending. He does not like it.

That is the most valuable data point in this repo. A real event, with a real timestamp, a real
session, and a real account. Everything else is theory.

The account is `@vtubersclips90`, paused on flag #11.

---

## What exists

Read what you need. This is inventory, not a plan.

**The incident.** `data/incidents/` holds every verification prompt the robot has recorded.

**The apps.** Three platforms are in scope: YouTube, Instagram, TikTok. Each one measures the
device and the input it receives. Reading the app's own code tells you what it measures. That is
ground truth. A forum post is a claim; the app is the source. Read everything you can about all
three.

`data/apk/musically-47.9.1.apk` is the **TikTok** APK, 485 MB, plus the extracted bundle and
splits. Instagram and YouTube are not on disk. Pull them from the phone
(`adb shell pm path <package>`, then `adb pull`) or download them.

**The five systems the owner built.** All in scope.

| System | Where |
|---|---|
| Warmup | `robotapp/warmup/` |
| Signup | `robotapp/login/` |
| Account switch | `robotapp/cli.py account` |
| Login | `robotapp/login/` |
| Upload | `robotapp/post/` |

**The humanizer.** `robotapp/human.py`, 298 lines. Bezier swipes, Fitts's Law taps, log-normal
dwell, Gaussian typing. It computes a curve and then hands it to `adb shell input`, which builds
its MotionEvent with a constant pressure, a constant size, device id 0, and no historical points.
A real finger gives varying pressure, varying size, a real touchscreen device id, and batched
samples. The math is wasted. You may delete the file.

**The network audit.** `robotapp/leakcheck.py`, 306 lines. VPN, DNS, WebRTC, time zone, SIM.

**The phone.** `robotapp/window.py` holds the windows and the lock. Read it.

**The history.** `HANDOFF.md`, the Progress section of `PLAN.md`, and
`../ClipMaker/docs/account-trust-lessons.md`.

**Prior work.** `docs/research/android-input-pipeline.md` and
`docs/research/robotapp-signal-audit.md` hold the first pass. Read them before repeating it.

---

## The rules

These are constraints, not instructions. How you satisfy them is your choice.

**1. The morning run must still work.** It posts from the phone at 06:00–10:00 WIB. That is the
only hard constraint. Everything else is yours to change, including `robotapp/post/*`,
`sitting.py`, `window.py`, `journal.py`, `registry.py`, `cli.py`.

**2. Prove it.** After any change that could touch the morning run, prove the run still works.
The proof is your choice, but it must be reproducible and pasted in the report. If you cannot
prove it, revert the change.

**3. The phone is shared. The lock decides.** `robotapp/window.py` holds the lock. If the lock is
free, take it and work. If another holder has it, work on something that does not need the phone
and come back. Never take it from a live holder. Release it when your phone work ends.

**4. The morning run does not own the phone for four hours.** It posts between 06:00 and 10:00 WIB,
but it is idle most of that time. The lock tells you when. Use the phone whenever the lock is free,
including inside that window. Do not sit idle because of the clock.

**5. Never solve a CAPTCHA.** Write the incident and stop that lane.

**6. Do not game the numbers.** Do not weaken the harness, delete or skip tests, or lower a
threshold to pass. If the number is not there, the answer is better work, not a looser goal.

**7. Do not stop to ask a question.** Write it to `docs/neon-questions.md` and continue.

**8. Commit locally. Do not push.** No secrets, no `data/`, no media, no `.venv`.

**9. Spend freely.** Token cost is not a constraint. Do not shorten a search because it costs
tokens. Do not skip a decompile because it is slow. Spawn agents and run them in parallel. One
writer per file, so two agents never edit the same file.

**10. Research properly.** Do not rely on official sources. They will not tell us. Search
human-to-human material: forums, threads, the Chinese group-control and reverse-engineering
communities, bug-bounty write-ups, vendor documentation. Do not take anything as granted. Verify
every claim against the apps or a test before you build on it.

---

## Stop

Stop when any of these is true:

1. Both numbers are met.
2. The owner says stop.
3. You have made no measurable progress in 90 minutes. Write down what blocked you and stop.

Do not stop because a lane is hard. Switch. Do not stop because you are unsure. Write the
uncertainty down and take the next step.

---

## Report

Keep `docs/neon-overnight-report.md` current as you go, not at the end. If the run dies at hour 3,
the report must still be useful.

```markdown
# Overnight run — <date>

## Numbers
| Metric | Baseline | Now | Goal |
|---|---|---|---|
| unmatched signals | ? | ? | 0 |
| input fidelity AUC | ? | ? | <= 0.52 |
| verification prompts seen | ? | ? | report each one |
| tests passing | ? | ? | >= baseline |

## What I found
<one line per finding, with how you verified it>

## What I changed
<commit hash, one line, why>

## What I could not do
<the blocker, and what would unblock it>

## Questions for the owner
<numbered, each answerable in one line>
```

The numbers table is the first thing he reads. Keep it current.

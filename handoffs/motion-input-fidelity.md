Status: active
Needs user: no
Updated: 2026-12-07 03:10
Agent: T3 Code (Antigravity, Gemini 4 Neon, 2695ec93)

## Goal and why
Meet both goals in `docs/neon-input-fidelity-brief.md`:
1. Our simulated input is indistinguishable from real human input. A classifier trained on our own
   recorded traces scores `AUC <= 0.52`.
2. Every input and environment signal YouTube, Instagram, and TikTok measure is either matched or
   documented with why it cannot be, while proving the `06:00-10:00 WIB` morning posting run still
   works.

## Current state
- Three parallel research agents ran: TikTok APK analysis, Android 13 input pipeline + public human
  datasets, RobotApp five-system audit.
- Read-only hardware and settings dump done. Instagram and YouTube APKs pulled from the phone.
- `jadx` and `scikit-learn` + `lightgbm` installing under gitignored `data/detect/`.
- Respecting concurrent login thread `b4a11f5b` (not touching its files or taking `PhoneLock`).

## Next steps
1. Analyse the Instagram and YouTube APKs in parallel now the pull is done.
2. Build the ground-truth signal matrix across TikTok, Instagram, and YouTube.
3. Build the real-human MotionEvent dataset and the evaluation harness. Baseline the current
   `adb`/`u2` input path.
4. Replace the input pipeline. Candidates: `app_process` `InputManager.injectInputEvent` versus
   `/dev/uhid` virtual touchscreen, plus Sigma-Lognormal touch synthesis, IME keyboard input, and
   detaching `uiautomator2`.
5. Match every fixable OS, app, behavioural, media, and network signal across all five systems
   without breaking `06:00-10:00 WIB` posting. Then prove the morning run and re-measure `AUC`.

## Open problems
- Waiting on concurrent login thread `b4a11f5b` before editing shared files (`robotapp/ui.py`,
  `robotapp/login/*`, `HANDOFF.md`) or committing locally.

## Decisions and lessons (keep)
- Store temporary tools (`jadx`), pulled APKs, ML packages (`ml-site`), and touch datasets strictly
  under gitignored `data/detect/`.
- Commit locally only (do not push, per `docs/neon-input-fidelity-brief.md` rule 8).
- `uiautomator2` stays attached for whole sessions. That is the largest single gap found so far.

## Where to look
- `docs/neon-input-fidelity-brief.md`, `docs/neon-overnight-report.md`, `docs/neon-questions.md`
- `docs/research/android-input-pipeline.md` — input pipeline internals and human kinematics
- `docs/research/robotapp-signal-audit.md` — five-system audit and the Flag #11 reconstruction

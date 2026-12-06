# Overnight run — 2026-12-07

## Numbers
| Metric | Baseline | Now | Goal |
|---|---|---|---|
| unmatched signals | TBD (auditing 3 apps + 5 systems) | auditing | 0 |
| input fidelity AUC | TBD (building real-human harness) | building | <= 0.52 |
| verification prompts seen | 1 historical (`@vtubersclips90`, IG flag #11) | 0 new | report each one |
| tests passing | running baseline pytest | running | >= baseline |

## What I found
- Active concurrent session (`b4a11f5b`, Phone Account Login) is live on Space 11; honoring `PhoneLock` and avoiding its files (`robotapp/login/*`, `robotapp/ui.py`, `tests/test_account_flows.py`) until it finishes.
- Code audit preview (pre-APK decompile): `spaces.py` sets `screen_brightness=1`, `screen_brightness_mode=0`, `screen_off_timeout=1800000`, disables `com.facebook.services`/`com.facebook.appmanager`; `ui.py` injects taps/swipes via `UiAutomation` (`jsonrpc.click`/`swipePoints`) and per-char `ACTION_SET_TEXT`; `warmup/instagram.py` keeps `uiautomator2` attached for the entire 30-40 min Reels session and runs `adb shell input keyevent 84/66`.
- Local toolchain confirmed: Android SDK + Build-Tools 35/36 (`d8`, `dexdump`, `aapt2`), NDK `29.0.13846066`, Java 17, `androguard 4.1.4`, `numpy 2.4.6`, `scipy 1.18.1`, `scrcpy 3.3.3`; downloading `jadx 1.5.7` and installing `scikit-learn` + `lightgbm` into gitignored `data/detect/`.

## What I changed
- (No commits yet — research, APK reverse engineering, and baseline harness in progress.)

## What I could not do
- None yet.

## Questions for the owner
- See `docs/neon-questions.md`.

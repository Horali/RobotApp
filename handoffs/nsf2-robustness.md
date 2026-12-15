# NSF2 robustness: runs must not die

Status: waiting
Needs user: no (waiting for higher-priority phone queue — NSF2 fixes, NSF2 YouTube, niche detection — to clear so robustness can run 1 live Infinix verification probe)
Updated: 2026-12-16 04:04
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: ClipMaker (read-only: VPN problem #10 in `../ClipMaker/docs/handoff.md`)

## Current state
- Step 1 complete (`7575a6f`): audited 60 live probe runs across `RobotApp-nsf2`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`, `RobotApp`, plus ClipMaker `#10`, `docs/vpn-user11-root-cause.md`, and `yt_fx_10` mDNS drop. Root causes & fix matrix in `docs/nsf2-robustness-findings.md`.
- Step 2 + adversarial hardening + `nsf2-review.md` items complete and pushed on `origin/explore/nsf2-robustness` (`e2c7aaa..483c4d6` + M19):
  - ADB / mDNS / `u2` / `input_driver` / `start_app` / ANR (`test_nsf2_robust_adb_u2.py` 17/17): pre-dispatch attach with `retries=0` on touch dispatch (`C1` no double-tap on `Post`/`Share`/`Upload`), explicit Samsung denylist before `adb connect`, `TimeoutExpired` dead-link timer, system-dialog resource-ID guard on ANR auto-dismiss, `H4` `start_app` cache/`user==0` fixes.
  - VPN false-drop prevention & in-run/rebuild recovery (`test_nsf2_robust_vpn.py` 10/10): tight-deadline retry, `2.5 s` Windows ADB floor + deadline clamping, cleared sticky `user_not_in_foreground`, fatal guard propagation.
  - Cleanup, User 0 verification, `PhoneLock` ownership, & report writes (`test_nsf2_robust_cleanup_lock.py` 10/10): `_pid_alive` fail-safe, `H12` `PhoneLock` lease `until=` for >30 min build probes, `H26` `NSF2_MAX_START_C=nan` guard, verified User 0 before `stop_user`/`to_jakarta`, `g2g` `_safe_force_stop`, `OutsideWindow` propagation, `phone.close()`, `M19` cleanup report preservation & hardware-mismatch immediate abort.
  - TT/IG/YT `account_guard` stabilization (`test_nsf2_robust_account_guard.py` 7/7): TikTok `PROFILE` excludes `For You` & bare `Edit` substring (no false `PossiblePublish` on `EDITOR`), rejects `@<digits>` resource IDs, YouTube active-only `Accounts` sheet fallback & skip Back on fatal guards, IG settle + OCR, `H14`/`M19` `open_pinned_usb_phone` guard & fail-closed `am get-current-user`.
  - Full combined offline sweep: **456/456 passed** across 22 test files (strictly infra/doc/test files vs base `c8c0886`, zero watch/feed/niche/app-runner edits).
- Step 3 (live Infinix probe on `vtubers`, User 11): paused at `Status: waiting` because higher-priority threads (`NSF2 fixes` holding `PhoneLock` on `fx_done_ig_2b` with `fx_done_ig_3` + `fx_done_tt_1..3` queued; `NSF2 YouTube` queued for `yt_fx_12..14`; `niche detection` queued for `nd2_yt_1`) have priority before `05:30 WIB`. Ready to run 1 live probe as soon as PM signals our turn.

## Goal and why
Live warmup runs die on infrastructure, not on logic. 2026-12-15 live loop (15 probes): adb `RemoteDisconnected` ended a TikTok run (pm_tt_stream_1912); VPN dropped twice (1819, 1849); a cleanup error at the end (pm_tt_seed_1849); `account_guard` could not confirm the vtubers account (TT 1753). Real brands also lose their space VPN (ClipMaker open problem #10). Make runs survive or recover from these, so no run is lost.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-robust`, branch `explore/nsf2-robustness` (from `explore/niche-seed-feed-2`). Focus files: `robotapp/adb.py`, `robotapp/vpn.py`, u2/uiautomator binding, cleanup in `robotapp/warmup/nichebench.py` (finally blocks), account verify. Do NOT edit watch, feed, niche or app runner logic (other threads own it). Task file in the main checkout `C:\Users\child\PROJECTS\RobotApp`.

## Next steps
1. Read the logs: `C:\Users\child\PROJECTS\RobotApp-nsf2\data\nichebench\pm-live-log.md` and the run folders it names (`events.json`, `report.json`), plus newer runs in `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt` data folders. Find the root cause of each failure type. Write them in `docs/nsf2-robustness-findings.md`.
2. Fix each: reconnect and resume after `RemoteDisconnected` (mDNS re-resolve), VPN recovery that keeps the run, a cleanup that always restores User 0 front and releases the lock, a stable account check. Small unit test per fix.
3. Live check at the end, only with the phone lock and lowest priority.

## Rules (owner)
- You run on Antigravity ULTRA (no quota limit) as Gemini 4 Neon xhigh. Subagents are allowed (Neon/Hydrogen workers) if you have the tool.
- No secrets in files. No AI attribution in commits. Conventional Commits. Stage by name, `git commit -- <paths>`. Commit small, push often.
- Update this task file after each step (Status, Updated, Current state, Next steps). Write it in the MAIN checkout named below.
- PHONE: only with the shared phone lock (`C:\Users\child\PROJECTS\RobotApp\data\phone.lock`; probes take it themselves). Priority: NSF2 fixes > NSF2 YouTube > niche detection > robustness > image check. If the lock is held (for example by `owner-hora`), do not touch the phone; do code work and try later. vtubers (user 11) is a TEST brand with no caps. Hard rules: never Post/Share/Upload/Download, never type passwords or codes, never solve a CAPTCHA, never uninstall or clear data, never touch User 0, the Samsung or GTA 6 Clips, heat start under 43 C and stop at 45 C, no phone use 05:30-10:00 WIB. Infinix serial `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`; never touch `192.168.1.67:39349`.

## Done when
Each failure type has a root cause, a fix with a test, and a live probe where the recovery works or the failure does not recur. Report to Queen Hora.

# NSF2 robustness: runs must not die

Status: active
Needs user: no
Updated: 2026-12-16 02:58
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: ClipMaker (read-only: VPN problem #10 in `../ClipMaker/docs/handoff.md`)

## Current state
- Step 1 complete (`7575a6f`): audited 60 live probe runs across `RobotApp-nsf2`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`, `RobotApp`, plus ClipMaker `#10` and `docs/vpn-user11-root-cause.md`. Root causes recorded in `docs/nsf2-robustness-findings.md`.
- Step 2 complete (`e2c7aaa`, `b8e93bc`, `a1709da`, `4d4e159`, `31b0d89`, pushed to `origin/explore/nsf2-robustness`):
  - ADB / mDNS / `u2` / `start_app` / ANR (`e2c7aaa`, `test_nsf2_robust_adb_u2.py` 14/14).
  - VPN false-drop prevention & in-run/rebuild recovery (`b8e93bc`, `test_nsf2_robust_vpn.py` 9/9).
  - Cleanup, User 0 verification, `PhoneLock` ownership, & report writes (`a1709da` + `31b0d89`, `test_nsf2_robust_cleanup_lock.py` 9/9).
  - TT/IG/YT `account_guard` stabilization (`4d4e159` + `31b0d89`, `test_nsf2_robust_account_guard.py` 5/5).
  - Broad offline regression suites green (`112/112` core/nichebench/live-entry/cleanup + `69/69` lock/window/sitting + `114/114` post/probe/yt + `73/73` vpn + `279/279` adb/u2/popups; only pre-existing `c8c0886` `tiktok.py` stub failure fixed upstream on `explore/niche-seed-feed-2`).
- Adversarial diff review running (`c8c0886..HEAD`, strictly 20 infra/doc/test files, zero runner/niche/feed edits).
- Step 3 (live Infinix probe on `vtubers`, User 11): waiting for higher-priority `nichebench-live` (`fx_b5_tt_10_6` / fixes > YT > niche > robustness) to release `PhoneLock`.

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

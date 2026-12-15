# NSF2 robustness: runs must not die

Status: active
Needs user: no
Updated: 2026-12-16 02:30
Agent: T3 Code, Antigravity ULTRA gemini-4-neon xhigh
Touches: ClipMaker (read-only: VPN problem #10 in `../ClipMaker/docs/handoff.md`)

## Current state
- Step 1 complete: audited all 60 live probe runs across `RobotApp-nsf2`, `RobotApp-nsf2-fix`, `RobotApp-nsf2-yt`, and `RobotApp`, plus ClipMaker `#10` and `docs/vpn-user11-root-cause.md`.
- Root causes documented in `docs/nsf2-robustness-findings.md` (5 failure types: `RemoteDisconnected`/u2 & mDNS self-ban, VPN false drops & sub-second Windows ADB timeouts & `start_app` false not-installed, cleanup/User 0/lock theft, `account_guard` TT `@2131829834`/YT stale OCR/IG retry, and Android ANR virtual-tap rejection).
- Starting Step 2: implementing fixes + targeted unit tests in `RobotApp-robust` on `explore/nsf2-robustness` (phone untouched while `owner-hora` holds lock).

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

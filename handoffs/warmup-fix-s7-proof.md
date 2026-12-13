# Warmup fix S7: final proof
Status: waiting
Needs user: reconnect Infinix ADB by USB or turn on Wireless Debugging on Pribadi (192.168.1.52)
Updated: 2026-12-14 01:55
Agent: T3 Code, GPT-6.2 Sol, S7
Touches: ClipMaker

## Goal and why
Prove S1-S6, S3b, and S8 warmup fixes end-to-end on `vtubers` (`a3fbbea9`, Android user 11) and laptop workers, fix small breaks, update `docs/research/gap-map/README.md`, and hand off for S7 re-audit.

## Current state (Part A offline complete; live phone blocked at 01:11:28 WIB)
- **A.1 Fake night + sitting (`629a121`):** 3 direct `cli --fake warmup` runs passed (`IG 1230s/0w`, `TT 1095s/3w`, `YT 920s/0w`); `phone_warmup run-once --fake` on copy DB passed IG settle check, 3x Day 1, and TT Day 2 (`max_fields=1` avatar). Fixed `cli.py cmd_sitting` `--fake` skipping `ensure_vpn`/cooling (`111/111` tests in 8 files, CLI `--fake sitting` rc=0).
- **A.2 Browse proof:** NOT RUN; defaults in `robotapp/browse_surface.py` stay OFF (`home`, `niche_skip=False`). `vpn-check --user 11` ran `wifi_sync` (`Kos gk atas` -> `Pribadi`, `192.168.1.52`) at `01:11:28 WIB`, dropping `192.168.1.8:36377` with Wireless Debugging off on `Pribadi`.
- **A.3 Gates (`ClipMaker 9c359e6`):** Fixed `warmup_gates.py` ignoring pre-activation Nov `uploads` rows (`profile_for_gate`, `schedule_repeat`, `notify_pending`; `22/22` gate tests + `23` phone_warmup + `5` posting_gate + `47` bridge + `3` RobotApp gate tests passed; pre-existing clock flake in `test_s1_plan_foundation::test_no_profile_edit_in_the_checkpoint_calm` past `00:30 WIB`). Copy-DB proof wrote 7 rows in `warmup_first_post_gates` and queued `NeedsHuman` once on `unreadable` (`notify_pending=2, repeat=0`). Live `PhoneGateReader` blocked by offline phone.
- **A.4 Laptop S8:** `21/21` `test_s8_laptop_workers.py` passed. The fake pages supplied playback positions and verified the watch calculation, frozen-video block, and seek rejection. Caps held (15 writes, 1 comment, 40 min, 1 field and 1 session per WIB day). The flag tests checked the live file read and simulated stops and half caps.
- **ADB recheck (01:55 WIB):** PhoneLock free. No Infinix USB or mDNS device. Pribadi replied to ping, but port 5555 refused the ADB connection. Both old endpoints timed out. See `transport-recheck.log`.
- **S7 restart needed:** No. Both ClipMaker processes restarted at 01:23 WIB, after `9c359e6`. There is one UI parent and child pair. Later S9 ClipMaker code landed after this restart.

## Next steps
1. After Infinix USB or Wireless Debugging reconnects, verify the device and wait for the phone lock. Disable `wifi_sync` for this check. Check the User 11 VPN, then run `tools/browse_proof.py --platform instagram tiktok youtube --minutes 0.8` and read-only `PhoneGateReader` in the allowed window. Flip `browse_surface.py` defaults only if all three pass. Check the real handle before saving gate rows.
2. Part B (after 2026-12-15 00:00-04:55 WIB run): inspect `warmup_sessions`/logs, compare next-20 feed niche % vs Night 1, update `docs/research/gap-map/README.md`, leave commit/evidence list for Sol re-audit.

## Open problems
- Infinix ADB offline on `Pribadi` (`192.168.1.52`); `wifi_sync` switching SSIDs drops Wireless Debugging when `:5555` is closed.
- Chameleon `custombrowser.db` pins all 3 `vtubers` profiles to dead proxy `7d8a1a48` (`health=fail`) vs `warmup.db` `dbe4201d` (`ok`).
- Phone IG space 11 showed `horalixscripts8` while DB `account_handle` says `vtubersclips90`. `first_post` requires a match before it accepts account evidence.

## Decisions and lessons
- Ran all 3 S8 laptop workers in fake-page mode (safest): TT/YT already ran S3 Night 1; IG `499b269e` was in settle until `08:06 WIB` with dead Chameleon proxy `7d8a1a48`.
- Ran A.3 DB persistence/NeedsHuman verification on a copy DB (`warmup-gates-proof.db`) rather than polluting pending Days 4-6 on live `warmup.db`.

## Where to look
- Evidence dir: `RobotApp/data/s7-proof-2026-12-14/` (`fake_*.log`, `gates_db_rows.json`, `laptop_s8_proof.log`, `clipmaker_gates_pytest.log`).
- Commits: `RobotApp 629a121`, `ClipMaker 9c359e6`. Brief: `docs/briefs/warmup-fix-s7-proof.md`.

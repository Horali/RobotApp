# Phone health guard: catch low RAM and system ANR before a run

Status: waiting
Needs user: no
Updated: 2026-12-16 20:02
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
On 2026-12-16 the Infinix showed "Process system isn't responding" 83 times in one run (yt_fx_26). Cause: User 0 was out of RAM (76 MB free, MemAvailable 2.57 GB of 7.57, swap 1.9 GB used, load 34, system_server 112% CPU) from the owner's own apps (adware com.hoffnung, SHAREit, a screen translator), plus a 2.8-day uptime. The PM removed the junk (owner OK), but the robot must detect this itself before and during runs and stop or heal instead of failing runs.

## Current state
- All 5 steps DONE and pushed on `feat/phone-health-guard` (`49a16fe`); ready for PM review/merge to `main`.
- Merged `origin/explore/nsf2-youtube` (`b3dbe8d` + `5e4385d`) into `feat/phone-health-guard` (`e513981`), built `robotapp/health.py` + `Settings.health` (`4f9095b`), wired preflight/in-run guard + Wait-only system ANR counter + `robot health` CLI across all flows (`2315043`), added 23 offline tests (`80af5fe`), and fixed whole-line `batch_shell` markers + calibrated real Infinix MediaTek thresholds (`49a16fe`).
- Full pytest suite: **2,195/2,195 green** on `49a16fe` (19m57s, 0 failures), including all 23 new tests in `tests/test_phone_health_guard.py`.
- Live read-only preflight on Infinix X6815D passed cleanly under shared `PhoneLock` (report attached below).

## Live read-only preflight report (2026-12-16 19:41:23 WIB)
- Serial: `adb-0953925324001286-5g4Eab._adb-tls-connect._tcp` (Infinix X6815D), `PhoneLock` acquired/released cleanly, strictly read-only (`healed_actions=[]`).
```text
health     OK
memory     MemAvailable 3379 MB / 7567 MB (44.6%), MemFree 387 MB
swap       used 1208 MB / 4145 MB (29.1%)
loadavg    18.13 21.51 23.98 (cpu_busy 5.4%)
uptime     0.11 d (2.6 h)
battery    73%, 39.8 C
focus      mCurrentFocus=Window{42db133 u11 io.nekohasekai.sfa/io.nekohasekai.sfa.compose.MainActivity}
users_up   u0
top_cpu    u0 system_server (13.3% CPU, 471 MB), u0 com.whatsapp (3.3% CPU, 210 MB), u0 com.app.hider.master.dual.app (3.3% CPU, 149 MB), u0 hif_thread (3.3% CPU, 0 MB), u0 main_thread (3.3% CPU, 0 MB)
thresholds MemAvail>=1536.0MB(20.0%), Swap<2560.0MB(70.0%), Load1m<32.0, Load5m<30.0, CpuBusy<85.0%, SysSrv<75.0%, Temp<45.0C, WarnTemp>=43.0C, Bat>=25%, ANRLimit=3, RebootHint>48.0h
decision   OK (attempts=1)
```

## Decisions and lessons
- Single config place: `HealthConfig` (`robotapp/health.py` / `Settings.health`), serialized in every report (`thresholds`).
- Real Infinix X6815D calibration: MediaTek D-state kernel threads keep resting `loadavg` at `18-26` even at `5.4%` CPU busy (`94.6%` idle), and ZRAM/MemFusion (`4145 MB`) normally uses `1.2-1.6 GB`. Calibrated to `MemAvail>=1536 MB (20%)`, `Swap<2560 MB (70%)`, `Load1m<32` / `Load5m<30`, `CpuBusy<85%` (Toybox `top`), `system_server<75%`, `Temp<45 C (warn>=43 C)`, `Bat>=25%`, `ANR limit=3`, `reboot hint>48h` (advisory only, never auto-reboots).
- Live bug caught and fixed (`49a16fe`): `top` echoed parent `sh -c "... echo __RB_BSEP_*__"` inline, breaking substring splits in `batch_shell`; fixed with whole-line marker matching and running `top` outside `batch_shell`.
- Hard safety kept: never touches User 0 or User 999 (Ruang Ganda), never taps "Close app" on system ANR (Wait/Back only), never force-stops SFA VPN or active/`unsure_after_post` uploads.

## Next steps
1. PM reviews and merges `origin/feat/phone-health-guard` (`49a16fe`) into `main`.

## Done when
Preflight + in-run guard + report lines built, tests green, one live preflight report attached in this file, branch pushed. (ALL MET)

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-phonehealth`, branch `feat/phone-health-guard`.

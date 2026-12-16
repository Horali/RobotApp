# Phone health guard: catch low RAM and system ANR before a run

Status: active
Needs user: no
Updated: 2026-12-16 19:10
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
On 2026-12-16 the Infinix showed "Process system isn't responding" 83 times in one run (yt_fx_26). Cause: User 0 was out of RAM (76 MB free, MemAvailable 2.57 GB of 7.57, swap 1.9 GB used, load 34, system_server 112% CPU) from the owner's own apps (adware com.hoffnung, SHAREit, a screen translator), plus a 2.8-day uptime. The PM removed the junk (owner OK), but the robot must detect this itself before and during runs and stop or heal instead of failing runs.

## Current state
- Merged `origin/explore/nsf2-youtube` (`b3dbe8d` + `5e4385d`) into `feat/phone-health-guard` (`e513981`).
- Built `robotapp/health.py` and wired `HealthConfig` into `robotapp/config.py` (`4f9095b`, pushed to `origin/feat/phone-health-guard`).
- Next: wire preflight, in-run periodic guard, system ANR Wait-only/count/abort, and reports across all flows (`popups`, `vision_screen`, `adb`, `engage`, `recovery`, `sitting`, `warmup`, `nichebench`, `doctor`, `cli`).

## Decisions and lessons
- Single config place: `HealthConfig` in `robotapp/health.py`, attached as `Settings.health` in `robotapp/config.py` and serialized into every report (`thresholds`).
- Defaults calibrated for 8 GB Infinix X6815D Android 13: `MemAvailable >= 1536 MB` (or `>= 20%`), `SwapUsed < 1536 MB` (or `< 70%`), `loadavg 1m < 10.0` / `5m < 8.0`, `system_server < 75% CPU`, `Temp < 45.0 C` (`warn >= 43.0 C`), `Battery >= 25%`, `max_system_anrs_per_run = 3`, `in_run_check_interval_s = 30s`, `in_run_unhealthy_limit = 3`, `cooldown_attempts = 2` x `15s`, `reboot_suggest_uptime_hours = 48h` (advisory only, never auto-reboots).
- Strict safety: never touch User 0 or User 999 (Ruang Ganda); allowed self-heal stops only idle robot spaces `(10, 11, 12)` and non-protected apps in the target robot space (never SFA VPN or active uploads).
- Toybox `top` glues `S[%CPU]`; header parser splits `X[Y]` tokens and strips ANSI escapes.

## Next steps
1. Wire preflight + in-run guard + Wait-only system ANR counting across all platforms, spaces, and flows (`popups`, `adb`, `engage`, `recovery`, `sitting`, `warmup`, `nichebench`, `doctor`, `cli`).
2. Add comprehensive offline unit/integration tests with fake ADB outputs and verify full pytest suite green.
3. Wait for `PhoneLock` free (lowest priority, temp < 43 C, outside 05:30-10:00 WIB), run one live read-only preflight on the Infinix, attach report here, and push.

## Done when
Preflight + in-run guard + report lines built, tests green, one live preflight report attached in this file, branch pushed.

## Where to work
Worktree `C:\Users\child\PROJECTS\RobotApp-phonehealth`, branch `feat/phone-health-guard`. Hard rules: never ask questions; never touch User 0, Samsung, or GTA 6 Clips; live check only on Infinix (`adb-0953925324001286-5g4Eab._adb-tls-connect._tcp`) under shared `PhoneLock`; never edit other tasks' handoffs.

"""Phone health guard: preflight and in-run RAM, load, ANR, and thermal checks.

Catches low-RAM / swap-thrashing / high-load / system-ANR states before and during runs so the
robot stops cleanly or heals inside robot spaces instead of looping on "Process system isn't
responding" dialogs (2026-12-16 yt_fx_26: 83 system ANRs from User 0 RAM exhaustion).

Hard safety rules enforced here:
- Never stop, kill, clear, disable, or uninstall any User 0 app (owner-only).
- Never touch non-robot secondary users such as User 999 (Ruang Ganda / Dual Apps).
- Never reboot the phone automatically (only suggest a reboot in reports when uptime > 2 days
  and health is bad).
- On a system ANR dialog, tap "Wait" (or safe Back) — NEVER "Close app" on system / SystemUI.
- Never force-stop a package with an active upload or in ``protected_packages`` (``unsure_pkgs`` /
  ``publish_latch``).
"""

from __future__ import annotations

import logging
import math
import os
import re
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator

from .adb import ABORT_TEMP_C, MAX_TEMP_C, AdbError, AdbLinkLostError, AdbPhone, Battery, _read_active_user, batch_shell
from .errors import NonRecoverableStop

log = logging.getLogger("robotapp")

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
_MEMINFO_LINE_RE = re.compile(r"^(MemTotal|MemFree|MemAvailable|SwapTotal|SwapFree):\s+(\d+)\s*kB", re.M)
_UID_PREFIX_RE = re.compile(r"^u(\d+)_")
_SYSTEM_USER_NAMES: frozenset[str] = frozenset(
    {
        "root",
        "system",
        "shell",
        "radio",
        "media",
        "audioserver",
        "cameraserver",
        "graphics",
        "bluetooth",
        "wifi",
        "logd",
        "lmkd",
        "keystore",
        "webview_zygote",
        "nobody",
        "statsd",
        "incidentd",
        "mediacodec",
        "mediaextractor",
        "mdnsr",
        "network_stack",
        "credstore",
        "gpuservice",
        "surfaceflinger",
        "drm",
        "media_rw",
        "tombstoned",
        "u0",
    }
)
_IGNORED_PROBE_CMDS: frozenset[str] = frozenset(
    {
        "top",
        "ps",
        "sh",
        "toybox",
        "grep",
        "head",
        "cat",
        "adbd",
        "dumpsys",
    }
)
_SYSTEM_ANR_FOCUS_U0_ANDROID_RE = re.compile(r"\bu0\s+android(?:\s*\}|\s*$)", re.I)
_SYSTEM_ANR_FOCUS_DIALOG_RE = re.compile(
    r"(?:application\s+not\s+responding\s*:\s*(?:system|process\s+system|android|com\.android\.systemui|system\s*ui)\b"
    r"|u0\s+application\s+not\s+responding\b"
    r"|process\s+system\s+isn'?t\s+responding"
    r"|system\s*ui\s+isn'?t\s+responding"
    r"|\bsystem\s+isn'?t\s+responding"
    r"|\bandroid\s+isn'?t\s+responding)",
    re.I,
)
_ACTIVE_ANR_TRUE_RE = re.compile(r"\b(?:m?notresponding|showinganr)\s*=\s*true\b", re.I)
_ACTIVE_ANR_REPORT_RE = re.compile(r"\bnotrespondingreport\s*=\s*(?!null\b)\S+", re.I)
_ACTIVE_ANR_TEXT_RE = re.compile(
    r"(?:\banr\s+in\s+(?:system|android|com\.android\.systemui)\b"
    r"|process\s+system\s+isn'?t\s+responding"
    r"|system\s*ui\s+isn'?t\s+responding"
    r"|\bsystem\s+isn'?t\s+responding"
    r"|\bandroid\s+isn'?t\s+responding"
    r"|application\s+not\s+responding\s*:\s*(?:system|android|com\.android\.systemui)\b)",
    re.I,
)
_UPTIME_TEXT_RE = re.compile(
    r"up\s+(?:(\d+)\s+days?,?\s*)?(?:(\d+):(\d+)|(\d+)\s+min)",
    re.I,
)
_PKG_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+)+$")

# Non-social background bloat in a robot secondary space that wakes on user switch (Gmail, Google
# Search, Play Store, Chrome, Android Auto, Messenger) and wastes ~1.5 GB of RAM/zRAM swap.
# SFA VPN (`io.nekohasekai.sfa`) and User 0 / User 999 are NEVER in this list.
ROBOT_SPACE_IDLE_BLOAT_PACKAGES: tuple[str, ...] = (
    "com.android.chrome",
    "com.android.vending",
    "com.google.android.gm",
    "com.google.android.googlequicksearchbox",
    "com.google.android.projection.gearhead",
    "com.facebook.orca",
    "com.transsion.plat.appupdate",
    "com.transsion.tabe",
)
# Packages in a robot secondary space that are safe to force-stop during preflight RAM reclaim.
# SFA VPN (`io.nekohasekai.sfa`) is NEVER in this list.
ROBOT_SPACE_RECLAIM_PACKAGES: tuple[str, ...] = (
    *ROBOT_SPACE_IDLE_BLOAT_PACKAGES,
    "com.zhiliaoapp.musically",
    "com.instagram.android",
    "com.google.android.youtube",
)
_SOCIAL_UPLOAD_PACKAGES: tuple[str, ...] = (
    "com.zhiliaoapp.musically",
    "com.ss.android.ugc.trill",
    "com.instagram.android",
    "com.google.android.youtube",
)
NEVER_FORCE_STOP_PACKAGES: frozenset[str] = frozenset(
    {
        "io.nekohasekai.sfa",
        "android",
        "system_server",
        "com.android.systemui",
        "com.android.providers.media",
        "com.android.providers.media.module",
        "com.google.android.providers.media.module",
    }
)


def _env_float(getter: Callable[[str, str | None], str | None], name: str, default: float) -> float:
    raw = getter(name, None)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
        return val if (math.isfinite(val) and val >= 0.0) else default
    except ValueError:
        return default


def _env_int(getter: Callable[[str, str | None], str | None], name: str, default: int) -> int:
    raw = getter(name, None)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
        return val if val >= 0 else default
    except ValueError:
        return default


def _env_int_tuple(
    getter: Callable[[str, str | None], str | None],
    name: str,
    default: tuple[int, ...],
) -> tuple[int, ...]:
    raw = getter(name, None)
    if raw is None or not str(raw).strip():
        return default
    parsed: list[int] = []
    for part in str(raw).split(","):
        tok = part.strip()
        if tok.isdigit():
            uid = int(tok)
            if uid > 0 and uid != 999 and uid not in parsed:
                parsed.append(uid)
    return tuple(parsed) if parsed else default


@dataclass(frozen=True)
class HealthConfig:
    """Single source of truth for all phone health guard thresholds and policies."""

    # Preflight memory and swap thresholds (calibrated on real 8 GB Infinix X6815D Android 13:
    # healthy resting baseline is MemAvailable ~3238 MB / 42.8%, SwapUsed ~1617 MB / 4145 MB = 39%).
    min_mem_available_mb: float = 1536.0
    min_mem_available_pct: float = 20.0
    max_swap_used_mb: float = 2560.0
    max_swap_used_pct: float = 70.0
    # Preflight CPU / loadavg thresholds (MediaTek vendor D-state threads keep resting loadavg at
    # ~20-26 while 97% idle; yt_fx_26 hit load 34.1 and system_server 112% CPU).
    max_loadavg_1m: float = 32.0
    max_loadavg_5m: float = 30.0
    max_cpu_busy_pct: float = 85.0
    max_system_server_cpu_pct: float = 75.0
    # Thermal and battery thresholds (matches adb.MAX_TEMP_C = 45.0; advisory warning at 43.0).
    max_temp_c: float = MAX_TEMP_C
    warn_temp_c: float = 43.0
    min_battery_pct: int = 25
    # Reboot suggestion threshold (only reported when uptime > 48h AND health is bad; never auto-reboots).
    reboot_suggest_uptime_hours: float = 48.0
    # Preflight cool-down retry policy.
    cooldown_attempts: int = 2
    cooldown_wait_s: float = 15.0
    # In-run light periodic check and system ANR abort thresholds.
    in_run_check_interval_s: float = 30.0
    in_run_unhealthy_limit: int = 3
    in_run_min_mem_available_mb: float = 1024.0
    in_run_max_swap_used_mb: float = 3072.0
    in_run_max_loadavg_1m: float = 36.0
    max_system_anrs_per_run: int = 3
    # Reporting and robot-space scope (User 0 and User 999 are NEVER allowed here).
    top_cpu_limit: int = 5
    robot_space_users: tuple[int, ...] = (10, 11, 12)

    @classmethod
    def from_env(cls, getter: Callable[[str, str | None], str | None] | None = None) -> "HealthConfig":
        get = getter or (lambda k, d=None: os.environ.get(k, d))
        defaults = cls()
        return cls(
            min_mem_available_mb=_env_float(get, "ROBOTAPP_HEALTH_MIN_MEM_AVAILABLE_MB", defaults.min_mem_available_mb),
            min_mem_available_pct=_env_float(get, "ROBOTAPP_HEALTH_MIN_MEM_AVAILABLE_PCT", defaults.min_mem_available_pct),
            max_swap_used_mb=_env_float(get, "ROBOTAPP_HEALTH_MAX_SWAP_USED_MB", defaults.max_swap_used_mb),
            max_swap_used_pct=_env_float(get, "ROBOTAPP_HEALTH_MAX_SWAP_USED_PCT", defaults.max_swap_used_pct),
            max_loadavg_1m=_env_float(get, "ROBOTAPP_HEALTH_MAX_LOADAVG_1M", defaults.max_loadavg_1m),
            max_loadavg_5m=_env_float(get, "ROBOTAPP_HEALTH_MAX_LOADAVG_5M", defaults.max_loadavg_5m),
            max_cpu_busy_pct=_env_float(get, "ROBOTAPP_HEALTH_MAX_CPU_BUSY_PCT", defaults.max_cpu_busy_pct),
            max_system_server_cpu_pct=_env_float(
                get, "ROBOTAPP_HEALTH_MAX_SYSTEM_SERVER_CPU_PCT", defaults.max_system_server_cpu_pct
            ),
            max_temp_c=_env_float(get, "ROBOTAPP_HEALTH_MAX_TEMP_C", defaults.max_temp_c),
            warn_temp_c=_env_float(get, "ROBOTAPP_HEALTH_WARN_TEMP_C", defaults.warn_temp_c),
            min_battery_pct=_env_int(get, "ROBOTAPP_HEALTH_MIN_BATTERY_PCT", defaults.min_battery_pct),
            reboot_suggest_uptime_hours=_env_float(
                get, "ROBOTAPP_HEALTH_REBOOT_UPTIME_HOURS", defaults.reboot_suggest_uptime_hours
            ),
            cooldown_attempts=_env_int(get, "ROBOTAPP_HEALTH_COOLDOWN_ATTEMPTS", defaults.cooldown_attempts),
            cooldown_wait_s=_env_float(get, "ROBOTAPP_HEALTH_COOLDOWN_WAIT_S", defaults.cooldown_wait_s),
            in_run_check_interval_s=_env_float(
                get, "ROBOTAPP_HEALTH_IN_RUN_INTERVAL_S", defaults.in_run_check_interval_s
            ),
            in_run_unhealthy_limit=max(
                1, _env_int(get, "ROBOTAPP_HEALTH_IN_RUN_UNHEALTHY_LIMIT", defaults.in_run_unhealthy_limit)
            ),
            in_run_min_mem_available_mb=_env_float(
                get, "ROBOTAPP_HEALTH_IN_RUN_MIN_MEM_AVAILABLE_MB", defaults.in_run_min_mem_available_mb
            ),
            in_run_max_swap_used_mb=_env_float(
                get, "ROBOTAPP_HEALTH_IN_RUN_MAX_SWAP_USED_MB", defaults.in_run_max_swap_used_mb
            ),
            in_run_max_loadavg_1m=_env_float(
                get, "ROBOTAPP_HEALTH_IN_RUN_MAX_LOADAVG_1M", defaults.in_run_max_loadavg_1m
            ),
            max_system_anrs_per_run=max(
                1, _env_int(get, "ROBOTAPP_HEALTH_MAX_SYSTEM_ANRS", defaults.max_system_anrs_per_run)
            ),
            top_cpu_limit=max(1, _env_int(get, "ROBOTAPP_HEALTH_TOP_CPU_LIMIT", defaults.top_cpu_limit)),
            robot_space_users=_env_int_tuple(get, "ROBOTAPP_HEALTH_ROBOT_USERS", defaults.robot_space_users),
        )

    def allowed_robot_users(self) -> tuple[int, ...]:
        """Strictly secondary robot spaces only (never User 0, never User 999)."""
        return tuple(uid for uid in self.robot_space_users if uid > 0 and uid != 999)

    def as_dict(self) -> dict[str, object]:
        return {
            "min_mem_available_mb": self.min_mem_available_mb,
            "min_mem_available_pct": self.min_mem_available_pct,
            "max_swap_used_mb": self.max_swap_used_mb,
            "max_swap_used_pct": self.max_swap_used_pct,
            "max_loadavg_1m": self.max_loadavg_1m,
            "max_loadavg_5m": self.max_loadavg_5m,
            "max_cpu_busy_pct": self.max_cpu_busy_pct,
            "max_system_server_cpu_pct": self.max_system_server_cpu_pct,
            "max_temp_c": self.max_temp_c,
            "warn_temp_c": self.warn_temp_c,
            "min_battery_pct": self.min_battery_pct,
            "reboot_suggest_uptime_hours": self.reboot_suggest_uptime_hours,
            "cooldown_attempts": self.cooldown_attempts,
            "cooldown_wait_s": self.cooldown_wait_s,
            "in_run_check_interval_s": self.in_run_check_interval_s,
            "in_run_unhealthy_limit": self.in_run_unhealthy_limit,
            "in_run_min_mem_available_mb": self.in_run_min_mem_available_mb,
            "in_run_max_swap_used_mb": self.in_run_max_swap_used_mb,
            "in_run_max_loadavg_1m": self.in_run_max_loadavg_1m,
            "max_system_anrs_per_run": self.max_system_anrs_per_run,
            "top_cpu_limit": self.top_cpu_limit,
            "robot_space_users": list(self.allowed_robot_users()),
        }


DEFAULT_HEALTH_CONFIG = HealthConfig()


@dataclass(frozen=True)
class ProcessStat:
    """One top-CPU process entry with its Android user id."""

    pid: int
    user: str
    android_user_id: int | None
    cpu_pct: float
    name: str
    res_mb: float | None = None

    def label(self) -> str:
        uid_part = f"u{self.android_user_id}" if self.android_user_id is not None else self.user
        res_part = f", {self.res_mb:.0f} MB" if self.res_mb is not None else ""
        return f"{uid_part} {self.name} ({self.cpu_pct:.1f}% CPU{res_part})"

    def as_dict(self) -> dict[str, object]:
        return {
            "pid": self.pid,
            "user": self.user,
            "android_user_id": self.android_user_id,
            "cpu_pct": round(self.cpu_pct, 1),
            "res_mb": round(self.res_mb, 1) if self.res_mb is not None else None,
            "name": self.name,
        }


@dataclass
class HealthSnapshot:
    """Read-only phone health snapshot evaluated against one HealthConfig."""

    mem_total_mb: float | None = None
    mem_free_mb: float | None = None
    mem_available_mb: float | None = None
    mem_available_pct: float | None = None
    swap_total_mb: float | None = None
    swap_used_mb: float | None = None
    swap_used_pct: float | None = None
    loadavg_1m: float | None = None
    loadavg_5m: float | None = None
    loadavg_15m: float | None = None
    uptime_s: float | None = None
    uptime_hours: float | None = None
    uptime_days: float | None = None
    temperature_c: float | None = None
    battery_level: int | None = None
    focused_window: str = ""
    system_anr_focus: bool = False
    system_anr_dumpsys: bool = False
    anr_details: list[str] = field(default_factory=list)
    top_cpu: list[ProcessStat] = field(default_factory=list)
    cpu_busy_pct: float | None = None
    system_server_cpu_pct: float | None = None
    running_users: list[int] = field(default_factory=list)
    probe_errors: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    healthy: bool = True
    reboot_suggested: bool = False
    reboot_note: str = ""
    needs_owner: str = ""
    thresholds: dict[str, object] = field(default_factory=dict)
    light: bool = False

    def has_telemetry(self) -> bool:
        """True when at least one OS health metric (RAM, swap, load, uptime, top CPU, or ANR) was read."""
        return bool(
            self.mem_available_mb is not None
            or self.mem_total_mb is not None
            or self.swap_used_mb is not None
            or self.loadavg_1m is not None
            or self.uptime_s is not None
            or self.top_cpu
            or self.system_anr_focus
            or self.system_anr_dumpsys
            or self.probe_errors
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "healthy": self.healthy,
            "light": self.light,
            "mem_total_mb": self.mem_total_mb,
            "mem_free_mb": self.mem_free_mb,
            "mem_available_mb": self.mem_available_mb,
            "mem_available_pct": self.mem_available_pct,
            "swap_total_mb": self.swap_total_mb,
            "swap_used_mb": self.swap_used_mb,
            "swap_used_pct": self.swap_used_pct,
            "loadavg_1m": self.loadavg_1m,
            "loadavg_5m": self.loadavg_5m,
            "loadavg_15m": self.loadavg_15m,
            "uptime_s": round(self.uptime_s, 1) if self.uptime_s is not None else None,
            "uptime_hours": round(self.uptime_hours, 2) if self.uptime_hours is not None else None,
            "uptime_days": round(self.uptime_days, 2) if self.uptime_days is not None else None,
            "temperature_c": self.temperature_c,
            "battery_level": self.battery_level,
            "focused_window": self.focused_window,
            "system_anr_focus": self.system_anr_focus,
            "system_anr_dumpsys": self.system_anr_dumpsys,
            "anr_details": list(self.anr_details),
            "top_cpu": [p.as_dict() for p in self.top_cpu],
            "cpu_busy_pct": self.cpu_busy_pct,
            "system_server_cpu_pct": self.system_server_cpu_pct,
            "running_users": list(self.running_users),
            "probe_errors": list(self.probe_errors),
            "issues": list(self.issues),
            "warnings": list(self.warnings),
            "reboot_suggested": self.reboot_suggested,
            "reboot_note": self.reboot_note,
            "needs_owner": self.needs_owner,
            "thresholds": dict(self.thresholds),
        }

    def format_lines(self) -> list[str]:
        lines: list[str] = [f"health     {'OK' if self.healthy else 'UNHEALTHY'}"]
        if self.mem_available_mb is not None:
            tot = f" / {self.mem_total_mb:.0f} MB" if self.mem_total_mb is not None else ""
            pct = f" ({self.mem_available_pct:.1f}%)" if self.mem_available_pct is not None else ""
            free = f", MemFree {self.mem_free_mb:.0f} MB" if self.mem_free_mb is not None else ""
            lines.append(f"memory     MemAvailable {self.mem_available_mb:.0f} MB{tot}{pct}{free}")
        if self.swap_used_mb is not None:
            tot = f" / {self.swap_total_mb:.0f} MB" if self.swap_total_mb is not None else ""
            pct = f" ({self.swap_used_pct:.1f}%)" if self.swap_used_pct is not None else ""
            lines.append(f"swap       used {self.swap_used_mb:.0f} MB{tot}{pct}")
        if self.loadavg_1m is not None:
            l5 = f" {self.loadavg_5m:.2f}" if self.loadavg_5m is not None else ""
            l15 = f" {self.loadavg_15m:.2f}" if self.loadavg_15m is not None else ""
            busy = f" (cpu_busy {self.cpu_busy_pct:.1f}%)" if self.cpu_busy_pct is not None else ""
            lines.append(f"loadavg    {self.loadavg_1m:.2f}{l5}{l15}{busy}")
        if self.uptime_hours is not None:
            lines.append(f"uptime     {self.uptime_days:.2f} d ({self.uptime_hours:.1f} h)")
        if self.temperature_c is not None or self.battery_level is not None:
            bat = f"{self.battery_level}%" if self.battery_level is not None else "?"
            tmp = f"{self.temperature_c:.1f} C" if self.temperature_c is not None else "?"
            lines.append(f"battery    {bat}, {tmp}")
        if self.focused_window:
            anr_tag = " [SYSTEM ANR]" if self.system_anr_focus else ""
            lines.append(f"focus      {self.focused_window[:120]}{anr_tag}")
        if self.system_anr_dumpsys or self.anr_details:
            lines.append(f"system_anr active ({'; '.join(self.anr_details[:3])})")
        if self.running_users:
            lines.append("users_up   " + ", ".join(f"u{u}" for u in self.running_users))
        if self.top_cpu:
            lines.append("top_cpu    " + ", ".join(p.label() for p in self.top_cpu))
        if self.warnings:
            lines.append("warnings   " + "; ".join(self.warnings))
        if self.issues:
            lines.append("issues     " + "; ".join(self.issues))
        if self.needs_owner:
            lines.append(self.needs_owner)
        if self.reboot_note:
            lines.append(f"reboot     {self.reboot_note}")
        if self.thresholds:
            t = self.thresholds
            lines.append(
                "thresholds "
                f"MemAvail>={t.get('min_mem_available_mb')}MB({t.get('min_mem_available_pct')}%), "
                f"Swap<{t.get('max_swap_used_mb')}MB({t.get('max_swap_used_pct')}%), "
                f"Load1m<{t.get('max_loadavg_1m')}, Load5m<{t.get('max_loadavg_5m')}, "
                f"CpuBusy<{t.get('max_cpu_busy_pct')}%, SysSrv<{t.get('max_system_server_cpu_pct')}%, "
                f"Temp<{t.get('max_temp_c')}C, "
                f"WarnTemp>={t.get('warn_temp_c')}C, Bat>={t.get('min_battery_pct')}%, "
                f"ANRLimit={t.get('max_system_anrs_per_run')}, RebootHint>{t.get('reboot_suggest_uptime_hours')}h"
            )
        return lines


@dataclass
class PreflightResult:
    """Outcome of the preflight phone health guard (including any safe robot-space self-heal)."""

    ok: bool
    attempts: int
    snapshot: HealthSnapshot
    initial_snapshot: HealthSnapshot
    healed_actions: list[str] = field(default_factory=list)
    reason: str = ""
    needs_owner: str = ""
    reboot_suggested: bool = False
    reboot_note: str = ""
    thresholds: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "attempts": self.attempts,
            "reason": self.reason,
            "needs_owner": self.needs_owner,
            "reboot_suggested": self.reboot_suggested,
            "reboot_note": self.reboot_note,
            "healed_actions": list(self.healed_actions),
            "thresholds": dict(self.thresholds),
            "snapshot": self.snapshot.as_dict(),
        }

    def format_report(self) -> str:
        lines = self.snapshot.format_lines()
        if self.healed_actions:
            lines.append("healed     " + ", ".join(self.healed_actions))
        if self.reason and not self.ok:
            lines.append(f"decision   SKIP ({self.reason})")
        else:
            lines.append(f"decision   OK (attempts={self.attempts})")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pure parsers for Android 13 / Toybox ADB outputs
# ---------------------------------------------------------------------------
def parse_meminfo(raw: str) -> dict[str, float | None]:
    """Parse `/proc/meminfo` kB lines into MB values and percentages."""
    kb: dict[str, int] = {}
    for match in _MEMINFO_LINE_RE.finditer(raw or ""):
        kb[match.group(1)] = int(match.group(2))

    def _mb(key: str) -> float | None:
        return round(kb[key] / 1024.0, 1) if key in kb else None

    mem_total = _mb("MemTotal")
    mem_free = _mb("MemFree")
    mem_avail = _mb("MemAvailable")
    mem_avail_pct = (
        round(100.0 * mem_avail / mem_total, 1)
        if (mem_avail is not None and mem_total is not None and mem_total > 0)
        else None
    )
    swap_total = _mb("SwapTotal")
    swap_free = _mb("SwapFree")
    swap_used = (
        round(max(0.0, swap_total - swap_free), 1)
        if (swap_total is not None and swap_free is not None)
        else None
    )
    swap_used_pct = (
        round(100.0 * swap_used / swap_total, 1)
        if (swap_used is not None and swap_total is not None and swap_total > 0)
        else None
    )
    return {
        "mem_total_mb": mem_total,
        "mem_free_mb": mem_free,
        "mem_available_mb": mem_avail,
        "mem_available_pct": mem_avail_pct,
        "swap_total_mb": swap_total,
        "swap_used_mb": swap_used,
        "swap_used_pct": swap_used_pct,
    }


def parse_loadavg(raw: str) -> tuple[float | None, float | None, float | None]:
    """Parse `/proc/loadavg` -> `(1m, 5m, 15m)`."""
    tokens = (raw or "").strip().split()
    if len(tokens) < 3:
        return None, None, None
    try:
        v1, v5, v15 = float(tokens[0]), float(tokens[1]), float(tokens[2])
    except ValueError:
        return None, None, None
    if not all(math.isfinite(v) and v >= 0.0 for v in (v1, v5, v15)):
        return None, None, None
    return v1, v5, v15


def parse_uptime(raw: str) -> tuple[float | None, float | None, float | None]:
    """Parse `/proc/uptime` (or `uptime` text) -> `(uptime_s, uptime_hours, uptime_days)`."""
    text = (raw or "").strip()
    if not text:
        return None, None, None
    first = text.split()[0]
    try:
        secs = float(first)
        if math.isfinite(secs) and secs >= 0.0:
            hours = secs / 3600.0
            return secs, hours, hours / 24.0
    except ValueError:
        pass
    m = _UPTIME_TEXT_RE.search(text)
    if m:
        days = int(m.group(1) or 0)
        hours_part = int(m.group(2) or 0)
        mins_part = int(m.group(3) or m.group(4) or 0)
        secs = float(days * 86400 + hours_part * 3600 + mins_part * 60)
        hours = secs / 3600.0
        return secs, hours, hours / 24.0
    return None, None, None


def parse_android_user_id(user_str: str) -> int | None:
    """Map an Android `USER` column (`u0_a123`, `u11_a201`, `system`, `1010215`) to Android user id."""
    cleaned = (user_str or "").strip()
    if not cleaned:
        return None
    m = _UID_PREFIX_RE.match(cleaned)
    if m:
        return int(m.group(1))
    low = cleaned.lower()
    if low in _SYSTEM_USER_NAMES:
        return 0
    if cleaned.isdigit():
        return int(cleaned) // 100000
    return None


def _parse_size_mb(token: str) -> float | None:
    raw = (token or "").strip().upper()
    if not raw:
        return None
    try:
        if raw.endswith("G"):
            val = float(raw[:-1]) * 1024.0
        elif raw.endswith("M"):
            val = float(raw[:-1])
        elif raw.endswith("K"):
            val = float(raw[:-1]) / 1024.0
        elif raw.endswith("B"):
            val = float(raw[:-1]) / (1024.0 * 1024.0)
        else:
            # Raw numeric RSS from `ps` is in KiB.
            val = float(raw) / 1024.0
        return round(val, 1) if (math.isfinite(val) and val >= 0.0) else None
    except ValueError:
        return None


def _clean_proc_name(raw_name: str) -> str:
    txt = (raw_name or "").strip()
    if not txt:
        return ""
    first = txt.split()[0]
    if first.startswith("[") and first.endswith("]"):
        first = first[1:-1]
    if "/" in first:
        first = first.rsplit("/", 1)[-1]
    return first.strip()


_TOP_CPU_SUMMARY_RE = re.compile(r"(\d+(?:\.\d+)?)%cpu\b[^\n]*?\b(\d+(?:\.\d+)?)%idle\b", re.I)


def parse_top_cpu_busy_pct(raw: str) -> float | None:
    """Parse Toybox `top` CPU summary line (`800%cpu ... 781%idle`) into 0-100% busy CPU."""
    cleaned = _ANSI_RE.sub("", (raw or "").replace("\r", ""))
    m = _TOP_CPU_SUMMARY_RE.search(cleaned)
    if not m:
        return None
    total = float(m.group(1))
    idle = float(m.group(2))
    if not (math.isfinite(total) and math.isfinite(idle)) or total <= 0.0 or idle < 0.0:
        return None
    return round(max(0.0, min(100.0, 100.0 * (total - idle) / total)), 1)


def parse_top_cpu(raw: str, *, limit: int = 5) -> tuple[list[ProcessStat], float | None]:
    """Parse Android Toybox `top -b -n 1` or `ps -A -o USER,PID,PCPU,RSS,ARGS` output.

    Returns `(top_processes, system_server_cpu_pct)`.
    """
    cleaned = _ANSI_RE.sub("", (raw or "").replace("\r", ""))
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if not lines:
        return [], None

    header_idx: int | None = None
    col_map: dict[str, int] = {}
    for idx, line in enumerate(lines):
        # Toybox `top` glues the active sort column bracket to the previous column (e.g. `S[%CPU]`).
        norm_hdr = re.sub(r"([^\s\[])\[", r"\1 [", line)
        cols = [c.strip("[]").upper() for c in norm_hdr.split()]
        if "PID" in cols and "USER" in cols and any(c in cols for c in ("%CPU", "CPU%", "CPU", "PCPU")):
            header_idx = idx
            for c_idx, name in enumerate(cols):
                if name == "PID":
                    col_map["pid"] = c_idx
                elif name == "USER":
                    col_map["user"] = c_idx
                elif name in ("%CPU", "CPU%", "CPU", "PCPU"):
                    col_map["cpu"] = c_idx
                elif name in ("RES", "RSS"):
                    col_map["res"] = c_idx
                elif name in ("ARGS", "NAME", "CMD", "COMMAND", "COMM"):
                    col_map["name"] = c_idx
            break

    if header_idx is None or "pid" not in col_map or "user" not in col_map or "cpu" not in col_map:
        return [], None

    name_col = col_map.get("name", max(col_map.values()) + 1)
    min_cols = max(col_map.values()) + 1
    procs: list[ProcessStat] = []
    system_server_cpu: float | None = None

    for line in lines[header_idx + 1 :]:
        parts = line.split(None, name_col)
        if len(parts) < min_cols:
            continue
        pid_tok = parts[col_map["pid"]]
        if not pid_tok.isdigit():
            continue
        cpu_tok = parts[col_map["cpu"]].rstrip("%")
        try:
            cpu_val = float(cpu_tok)
        except ValueError:
            continue
        if not math.isfinite(cpu_val) or cpu_val < 0.0:
            continue
        user_tok = parts[col_map["user"]]
        res_mb = _parse_size_mb(parts[col_map["res"]]) if "res" in col_map and col_map["res"] < len(parts) else None
        raw_cmd = parts[name_col] if name_col < len(parts) else parts[-1]
        proc_name = _clean_proc_name(raw_cmd)
        if not proc_name or proc_name.lower() in _IGNORED_PROBE_CMDS:
            continue
        uid = parse_android_user_id(user_tok)
        stat = ProcessStat(
            pid=int(pid_tok),
            user=user_tok,
            android_user_id=uid,
            cpu_pct=cpu_val,
            name=proc_name,
            res_mb=res_mb,
        )
        if proc_name.lower() == "system_server":
            system_server_cpu = cpu_val if system_server_cpu is None else max(system_server_cpu, cpu_val)
        procs.append(stat)

    procs.sort(key=lambda p: (p.cpu_pct, p.res_mb or 0.0), reverse=True)
    return procs[: max(1, int(limit))], system_server_cpu


def is_system_anr_focus(focus_output: str) -> bool:
    """True when `dumpsys window` focus shows a system ANR dialog or bare `u0 android` dialog."""
    text = (focus_output or "").strip()
    if not text:
        return False
    for line in text.splitlines():
        if _SYSTEM_ANR_FOCUS_U0_ANDROID_RE.search(line) or _SYSTEM_ANR_FOCUS_DIALOG_RE.search(line):
            return True
    return False


def parse_dumpsys_activity_anr(raw: str) -> list[str]:
    """Extract active system ANR evidence from `dumpsys activity` / `dumpsys activity processes`."""
    hits: list[str] = []
    seen: set[str] = set()
    for raw_line in (raw or "").splitlines():
        line = " ".join(raw_line.strip().split())
        if not line:
            continue
        low = line.lower()
        # Explicitly ignore healthy flags (`notResponding=false`, `notRespondingReport=null`).
        if "notresponding=false" in low and not _ACTIVE_ANR_TEXT_RE.search(line):
            continue
        if (
            _ACTIVE_ANR_TRUE_RE.search(line)
            or _ACTIVE_ANR_REPORT_RE.search(line)
            or _ACTIVE_ANR_TEXT_RE.search(line)
        ):
            snippet = line[:160]
            if snippet not in seen:
                seen.add(snippet)
                hits.append(snippet)
                if len(hits) >= 5:
                    break
    return hits


def parse_battery_dump(raw: str) -> Battery | None:
    """Parse `dumpsys battery` output into a `Battery` object, or None if unreadable."""
    if not raw:
        return None
    m_lvl = re.search(r"level:\s*(\d+)", raw)
    m_tmp = re.search(r"temperature:\s*(\d+)", raw)
    m_st = re.search(r"status:\s*(\d+)", raw)
    if not m_lvl or not m_tmp:
        return None
    return Battery(int(m_lvl.group(1)), int(m_tmp.group(1)) / 10.0, m_st.group(1) if m_st else "?")


def build_needs_owner_line(
    issues: list[str],
    top_cpu: list[ProcessStat],
    *,
    robot_users: Iterable[int] = (10, 11, 12),
) -> str:
    """Format a clear single-line `needs owner` directive naming top CPU apps (User 0 first)."""
    if not issues:
        return ""
    robot_set = {int(u) for u in robot_users if int(u) > 0}
    owner_first = [p for p in top_cpu if p.android_user_id not in robot_set]
    others = [p for p in top_cpu if p.android_user_id in robot_set]
    ordered = (owner_first + others)[:5]
    apps_text = ", ".join(p.label() for p in ordered) if ordered else "no top CPU process data"
    issue_summary = "; ".join(issues[:4])
    return (
        f"needs owner: phone unhealthy ({issue_summary}); "
        f"top CPU apps: {apps_text}; check or stop heavy User 0 apps manually (robot never touches User 0)"
    )


def evaluate_health(
    *,
    meminfo_raw: str = "",
    loadavg_raw: str = "",
    uptime_raw: str = "",
    battery: Battery | None = None,
    focused_window: str = "",
    dumpsys_activity_raw: str = "",
    top_cpu_raw: str = "",
    running_users: list[int] | None = None,
    probe_errors: list[str] | None = None,
    config: HealthConfig | None = None,
    in_run: bool = False,
    require_core_telemetry: bool = True,
) -> HealthSnapshot:
    """Evaluate raw read-only ADB outputs against `HealthConfig` thresholds."""
    cfg = config or DEFAULT_HEALTH_CONFIG
    mem = parse_meminfo(meminfo_raw)
    l1, l5, l15 = parse_loadavg(loadavg_raw)
    up_s, up_h, up_d = parse_uptime(uptime_raw)
    top_cpu, sys_srv_cpu = parse_top_cpu(top_cpu_raw, limit=cfg.top_cpu_limit) if top_cpu_raw else ([], None)
    cpu_busy_pct = parse_top_cpu_busy_pct(top_cpu_raw) if top_cpu_raw else None
    anr_focus = is_system_anr_focus(focused_window)
    anr_hits = parse_dumpsys_activity_anr(dumpsys_activity_raw) if dumpsys_activity_raw else []
    anr_dumpsys = bool(anr_hits)
    errs = list(probe_errors or [])

    issues: list[str] = []
    warnings: list[str] = []

    mem_avail = mem["mem_available_mb"]
    mem_avail_pct = mem["mem_available_pct"]
    swap_total = mem["swap_total_mb"]
    swap_used = mem["swap_used_mb"]
    swap_used_pct = mem["swap_used_pct"]

    min_mem_mb = cfg.in_run_min_mem_available_mb if in_run else cfg.min_mem_available_mb
    max_swap_mb = cfg.in_run_max_swap_used_mb if in_run else cfg.max_swap_used_mb
    max_load_1m = cfg.in_run_max_loadavg_1m if in_run else cfg.max_loadavg_1m

    if mem_avail is not None and mem_avail < min_mem_mb:
        issues.append(f"MemAvailable low ({mem_avail:.0f} MB < {min_mem_mb:.0f} MB)")
    elif not in_run and mem_avail_pct is not None and mem_avail_pct < cfg.min_mem_available_pct:
        issues.append(f"MemAvailable low ({mem_avail_pct:.1f}% < {cfg.min_mem_available_pct:.1f}%)")

    if swap_used is not None and swap_used >= max_swap_mb:
        # On 8 GB Android 13 with 4+ GB zRAM, switching into a secondary robot space intentionally
        # compresses frozen User 0 pages into zRAM (+900-1050 MB) while keeping MemAvailable high
        # (~2.4 GB) and load calm. Treat mid-run swap in [max_swap_mb, max_swap_mb + 512 MB) and
        # < 88% of zRAM as a warning ONLY when MemAvailable >= preflight floor, load is calm, and
        # no system ANR is active; still abort on near-full zRAM or any memory/load pressure.
        benign_in_run_zram = (
            in_run
            and swap_used < (max_swap_mb + 512.0)
            and swap_total is not None
            and swap_total >= 512.0
            and swap_used_pct is not None
            and swap_used_pct < 88.0
            and mem_avail is not None
            and mem_avail >= cfg.min_mem_available_mb
            and l1 is not None
            and l1 < max_load_1m
            and not anr_focus
            and not anr_dumpsys
        )
        if benign_in_run_zram:
            warnings.append(
                f"swap elevated in-run ({swap_used:.0f} MB / {swap_total:.0f} MB = {swap_used_pct:.1f}%; "
                f"MemAvailable healthy {mem_avail:.0f} MB, load1m {l1:.2f})"
            )
        else:
            issues.append(f"swap high ({swap_used:.0f} MB >= {max_swap_mb:.0f} MB)")
    elif (
        not in_run
        and swap_used_pct is not None
        and swap_total is not None
        and swap_total >= 512.0
        and swap_used_pct >= cfg.max_swap_used_pct
    ):
        issues.append(f"swap high ({swap_used_pct:.1f}% >= {cfg.max_swap_used_pct:.1f}%)")

    if l1 is not None and l1 >= max_load_1m:
        issues.append(f"loadavg 1m high ({l1:.2f} >= {max_load_1m:g})")
    if not in_run and l5 is not None and l5 >= cfg.max_loadavg_5m:
        issues.append(f"loadavg 5m high ({l5:.2f} >= {cfg.max_loadavg_5m:g})")

    if not in_run and cpu_busy_pct is not None and cpu_busy_pct >= cfg.max_cpu_busy_pct:
        issues.append(f"CPU busy high ({cpu_busy_pct:.1f}% >= {cfg.max_cpu_busy_pct:g}%)")

    if not in_run and sys_srv_cpu is not None and sys_srv_cpu >= cfg.max_system_server_cpu_pct:
        issues.append(f"system_server CPU high ({sys_srv_cpu:.1f}% >= {cfg.max_system_server_cpu_pct:g}%)")

    if anr_focus:
        issues.append(f"system ANR dialog focused ({focused_window[:80]})")
    if anr_dumpsys:
        issues.append(f"system ANR in dumpsys activity ({anr_hits[0][:80]})")

    temp_c = float(battery.temperature_c) if battery is not None else None
    bat_lvl = int(battery.level) if battery is not None else None
    if temp_c is not None:
        if not math.isfinite(temp_c):
            issues.append(f"temperature invalid ({temp_c})")
            temp_c = None
        elif temp_c >= cfg.max_temp_c:
            issues.append(f"temperature high ({temp_c:.1f} C >= {cfg.max_temp_c:g} C)")
        elif not in_run and temp_c >= cfg.warn_temp_c:
            warnings.append(f"phone warm ({temp_c:.1f} C >= {cfg.warn_temp_c:g} C)")
    if bat_lvl is not None and bat_lvl < cfg.min_battery_pct:
        issues.append(f"battery low ({bat_lvl}% < {cfg.min_battery_pct}%)")

    if require_core_telemetry:
        missing_core: list[str] = []
        if mem_avail is None:
            missing_core.append("mem_available_mb")
        if l1 is None:
            missing_core.append("loadavg_1m")
        if temp_c is None:
            missing_core.append("temperature_c")
        if bat_lvl is None:
            missing_core.append("battery_level")
        if missing_core:
            issues.append(f"missing core telemetry ({', '.join(missing_core)})")

    if errs:
        issues.append(f"health probe timed out/failed ({'; '.join(errs[:2])})")

    healthy = not issues
    if up_h is not None and up_h > cfg.reboot_suggest_uptime_hours:
        warnings.append(f"uptime {up_d:.1f}d > {cfg.reboot_suggest_uptime_hours / 24.0:.1f}d")

    reboot_suggested = (not healthy) and (up_h is not None and up_h > cfg.reboot_suggest_uptime_hours)
    reboot_note = (
        f"suggest owner reboot phone (uptime {up_d:.1f}d > {cfg.reboot_suggest_uptime_hours / 24.0:.1f}d "
        "and phone health is bad; robot never reboots automatically)"
        if reboot_suggested
        else ""
    )
    needs_owner = build_needs_owner_line(issues, top_cpu, robot_users=cfg.allowed_robot_users()) if not healthy else ""

    return HealthSnapshot(
        mem_total_mb=mem["mem_total_mb"],
        mem_free_mb=mem["mem_free_mb"],
        mem_available_mb=mem_avail,
        mem_available_pct=mem_avail_pct,
        swap_total_mb=swap_total,
        swap_used_mb=swap_used,
        swap_used_pct=swap_used_pct,
        loadavg_1m=l1,
        loadavg_5m=l5,
        loadavg_15m=l15,
        uptime_s=up_s,
        uptime_hours=up_h,
        uptime_days=up_d,
        temperature_c=temp_c,
        battery_level=bat_lvl,
        focused_window=focused_window.strip(),
        system_anr_focus=anr_focus,
        system_anr_dumpsys=anr_dumpsys,
        anr_details=anr_hits,
        top_cpu=top_cpu,
        cpu_busy_pct=cpu_busy_pct,
        system_server_cpu_pct=sys_srv_cpu,
        running_users=sorted(set(running_users or [])),
        probe_errors=errs,
        issues=issues,
        warnings=warnings,
        healthy=healthy,
        reboot_suggested=reboot_suggested,
        reboot_note=reboot_note,
        needs_owner=needs_owner,
        thresholds=cfg.as_dict(),
        light=in_run,
    )


# ---------------------------------------------------------------------------
# Read-only ADB snapshot collector
# ---------------------------------------------------------------------------
_CMD_MEMINFO = "grep -E '^(MemTotal|MemFree|MemAvailable|SwapTotal|SwapFree):' /proc/meminfo"
_CMD_LOADAVG = "cat /proc/loadavg"
_CMD_UPTIME = "cat /proc/uptime"
_CMD_BATTERY = "dumpsys battery"
_CMD_FOCUS = "dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'"
_CMD_DUMPSYS_ANR = (
    "dumpsys activity processes 2>/dev/null "
    "| grep -i -E 'notResponding|ANR in|showingAnr|isn.t responding' | head -n 30"
)
_CMD_TOP_CPU = (
    "(top -b -n 1 -d 1 2>/dev/null || top -b -n 1 2>/dev/null "
    "|| ps -A -o USER,PID,PCPU,RSS,ARGS 2>/dev/null) | head -n 35"
)
_CMD_USERS = "cmd user list"


def _is_fatal_health_exc(exc: BaseException) -> bool:
    from .adb import _is_fatal_adb_guard

    return _is_fatal_adb_guard(exc)


def _safe_shell_read(
    phone: Any,
    cmd: str,
    *,
    timeout: int,
    probe_errors: list[str],
    label: str,
    allow_empty_grep: bool = False,
) -> str:
    try:
        return phone.shell(cmd, timeout=timeout) or ""
    except (subprocess.TimeoutExpired, TimeoutError) as exc:
        probe_errors.append(f"{label} timeout: {exc}")
        return ""
    except AdbLinkLostError:
        raise
    except AdbError as exc:
        # Optional `grep` probes (focus/ANR) legitimately exit 1 when 0 lines match.
        if allow_empty_grep and exc.code == 1 and not (exc.output or "").strip():
            return ""
        probe_errors.append(f"{label} adb error: {exc.code}")
        return ""
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_health_exc(exc):
            raise
        probe_errors.append(f"{label} error: {type(exc).__name__}")
        return ""


def _is_unconfigured_fake_phone(phone: Any) -> bool:
    """True only for a `FakePhone` (including test subclasses like `ReplayPhone`) with no health mocks."""
    from .fake import FakePhone

    if not isinstance(phone, FakePhone):
        return False
    if phone.default:
        return False
    for pat, _ in phone.responses:
        if pat.search(_CMD_MEMINFO) or pat.search(_CMD_LOADAVG) or pat.search(_CMD_BATTERY):
            return False
    return True


def _read_battery_fallback(phone: Any, probe_errors: list[str]) -> Battery | None:
    if not hasattr(phone, "battery"):
        return None
    try:
        return phone.battery()
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_health_exc(exc):
            raise
        probe_errors.append(f"battery error: {type(exc).__name__}")
        return None


def _first_focus_line(raw: str) -> str:
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    for ln in lines:
        if not ln.lower().endswith("=null"):
            return ln
    return lines[0] if lines else ""


def read_health_snapshot(
    phone: Any,
    *,
    config: HealthConfig | None = None,
    light: bool = False,
    battery: Battery | None = None,
) -> HealthSnapshot:
    """Gather read-only phone health metrics over ADB (batched on `AdbPhone`)."""
    from .adb import parse_users

    cfg = config or DEFAULT_HEALTH_CONFIG
    probe_errors: list[str] = []
    meminfo_raw = ""
    loadavg_raw = ""
    uptime_raw = ""
    bat = battery
    focus_raw = ""
    anr_raw = ""
    top_raw = ""
    running_users: list[int] = []
    unconfigured_fake = _is_unconfigured_fake_phone(phone)

    if light:
        cmds = [_CMD_MEMINFO, _CMD_LOADAVG, _CMD_FOCUS]
        if bat is None:
            cmds.append(_CMD_BATTERY)
        batched = batch_shell(phone, cmds, timeout=15)
        if batched is not None:
            meminfo_raw = batched[0]
            loadavg_raw = batched[1]
            focus_raw = _first_focus_line(batched[2])
            if bat is None and len(batched) > 3:
                bat = parse_battery_dump(batched[3])
            if bat is None:
                bat = _read_battery_fallback(phone, probe_errors)
        else:
            meminfo_raw = _safe_shell_read(phone, _CMD_MEMINFO, timeout=10, probe_errors=probe_errors, label="meminfo")
            loadavg_raw = _safe_shell_read(phone, _CMD_LOADAVG, timeout=10, probe_errors=probe_errors, label="loadavg")
            if hasattr(phone, "focused_window"):
                try:
                    focus_raw = phone.focused_window() or ""
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_health_exc(exc):
                        raise
                    focus_raw = ""
            if not focus_raw:
                focus_raw = _first_focus_line(
                    _safe_shell_read(
                        phone, _CMD_FOCUS, timeout=10, probe_errors=probe_errors, label="focus", allow_empty_grep=True
                    )
                )
            if bat is None:
                bat = _read_battery_fallback(phone, probe_errors)
    else:
        # Keep fast status reads in one batch and run `top` separately so `top`'s display of
        # shell command lines can never collide with batch output or delay battery/user reads.
        cmds = [_CMD_MEMINFO, _CMD_LOADAVG, _CMD_UPTIME, _CMD_FOCUS, _CMD_DUMPSYS_ANR, _CMD_USERS]
        if bat is None:
            cmds.append(_CMD_BATTERY)
        batched = batch_shell(phone, cmds, timeout=20)
        if batched is not None:
            meminfo_raw = batched[0]
            loadavg_raw = batched[1]
            uptime_raw = batched[2]
            focus_raw = _first_focus_line(batched[3])
            anr_raw = batched[4]
            running_users = [u.id for u in parse_users(batched[5]) if u.running]
            if bat is None and len(batched) > 6:
                bat = parse_battery_dump(batched[6])
            top_raw = _safe_shell_read(phone, _CMD_TOP_CPU, timeout=15, probe_errors=probe_errors, label="top_cpu")
            if bat is None:
                bat = _read_battery_fallback(phone, probe_errors)
        else:
            meminfo_raw = _safe_shell_read(phone, _CMD_MEMINFO, timeout=10, probe_errors=probe_errors, label="meminfo")
            loadavg_raw = _safe_shell_read(phone, _CMD_LOADAVG, timeout=10, probe_errors=probe_errors, label="loadavg")
            uptime_raw = _safe_shell_read(phone, _CMD_UPTIME, timeout=10, probe_errors=probe_errors, label="uptime")
            if hasattr(phone, "focused_window"):
                try:
                    focus_raw = phone.focused_window() or ""
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_health_exc(exc):
                        raise
                    focus_raw = ""
            if not focus_raw:
                focus_raw = _first_focus_line(
                    _safe_shell_read(
                        phone, _CMD_FOCUS, timeout=10, probe_errors=probe_errors, label="focus", allow_empty_grep=True
                    )
                )
            anr_raw = _safe_shell_read(
                phone,
                _CMD_DUMPSYS_ANR,
                timeout=15,
                probe_errors=probe_errors,
                label="dumpsys_activity",
                allow_empty_grep=True,
            )
            top_raw = _safe_shell_read(phone, _CMD_TOP_CPU, timeout=15, probe_errors=probe_errors, label="top_cpu")
            if hasattr(phone, "users"):
                try:
                    running_users = [u.id for u in phone.users() if u.running]
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_health_exc(exc):
                        raise
                    running_users = []
            if bat is None:
                bat = _read_battery_fallback(phone, probe_errors)

    if not unconfigured_fake:
        if parse_meminfo(meminfo_raw)["mem_available_mb"] is None and not any(
            e.startswith("meminfo") for e in probe_errors
        ):
            probe_errors.append("meminfo unreadable")
        if parse_loadavg(loadavg_raw)[0] is None and not any(e.startswith("loadavg") for e in probe_errors):
            probe_errors.append("loadavg unreadable")
    if bat is None and not any(e.startswith("battery") for e in probe_errors):
        probe_errors.append("battery unreadable")

    return evaluate_health(
        meminfo_raw=meminfo_raw,
        loadavg_raw=loadavg_raw,
        uptime_raw=uptime_raw,
        battery=bat,
        focused_window=focus_raw,
        dumpsys_activity_raw=anr_raw,
        top_cpu_raw=top_raw,
        running_users=running_users,
        probe_errors=probe_errors,
        config=cfg,
        in_run=light,
        require_core_telemetry=not unconfigured_fake,
    )


# ---------------------------------------------------------------------------
# Safe system ANR dismissal & robot-space-only self-healing
# ---------------------------------------------------------------------------
_ANR_WAIT_NODE_RE = re.compile(
    r'<node[^>]*resource-id="android:id/aerr_wait"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"'
)
_CMD_ANR_DUMP = (
    "uiautomator dump /data/local/tmp/robot_anr.xml >/dev/null 2>&1; "
    "cat /data/local/tmp/robot_anr.xml; rm -f /data/local/tmp/robot_anr.xml"
)


def tap_anr_wait(phone: Any) -> bool:
    """Tap the 'Wait' button of a "... isn't responding" window with plain adb. True when it was tapped.

    2026-12-28: BACK does not close this window on Android 13 (tested on the Infinix with a frozen Gmail), so
    one frozen app stopped every session. Only the button id ``aerr_wait`` is tapped, never "Close app".
    """
    if phone is None or not hasattr(phone, "shell"):
        return False
    try:
        found = _ANR_WAIT_NODE_RE.search(str(phone.shell(_CMD_ANR_DUMP, timeout=30) or ""))
        if found is None:
            return False
        x1, y1, x2, y2 = map(int, found.groups())
        phone.shell(f"input tap {(x1 + x2) // 2} {(y1 + y2) // 2}", timeout=10)
        return True
    except Exception as exc:  # noqa: BLE001 - best effort; BACK is the fallback
        if _is_fatal_health_exc(exc):
            raise
        return False


_ANR_FOCUS_PKG_RE = re.compile(r"\bu(\d+) Application Not Responding: ([\w.]+)")


def leave_frozen_app(phone: Any, *, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Get past a frozen app before a session: Wait, Home, then a gentle ``am kill``. True when it is gone.

    2026-12-28: after Wait alone the Gmail window came back in seconds. ``am kill`` closes the app only when
    Android says it is safe in the background; there is no force-stop and no "Close app".
    """
    for _ in range(2):
        focus = str(phone.shell("dumpsys window | grep mCurrentFocus", timeout=20) or "")
        if not is_system_anr_focus(focus):
            return True
        tap_anr_wait(phone)
        phone.shell("input keyevent KEYCODE_HOME", timeout=10)
        found = _ANR_FOCUS_PKG_RE.search(focus)
        if found and found[2] not in NEVER_FORCE_STOP_PACKAGES:
            phone.shell(f"am kill --user {found[1]} {found[2]}", timeout=20)
        sleep(4)
    return not is_system_anr_focus(str(phone.shell("dumpsys window | grep mCurrentFocus", timeout=20) or ""))


def dismiss_system_anr_safely(phone: Any, screen: Any = None, *, sleep: Callable[[float], None] = time.sleep) -> str:
    """Dismiss a system ANR dialog by tapping 'Wait' (NEVER 'Close app'), falling back to safe Back."""
    if screen is not None and (hasattr(screen, "_read_elements_once") or hasattr(screen, "elements")):
        prev_disable = getattr(screen, "_disable_system_auto_dismiss", False)
        try:
            try:
                setattr(screen, "_disable_system_auto_dismiss", True)
            except Exception:  # noqa: BLE001
                pass
            if callable(getattr(screen, "_read_elements_once", None)):
                seen = list(screen._read_elements_once())
            else:
                seen = list(screen.elements())
            wait_btn = next(
                (
                    e
                    for e in seen
                    if e.enabled
                    and (
                        e.says("Wait")
                        or (e.resource_id or "").strip().lower() == "android:id/aerr_wait"
                    )
                ),
                None,
            )
            if wait_btn is not None:
                if phone is not None and wait_btn.bounds != (0, 0, 0, 0) and hasattr(phone, "shell"):
                    cx, cy = wait_btn.center
                    phone.shell(f"input tap {cx} {cy}", timeout=10)
                else:
                    screen.tap(wait_btn)
                sleep(1.5)
                return "wait"
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_health_exc(exc):
                raise
        finally:
            try:
                setattr(screen, "_disable_system_auto_dismiss", prev_disable)
            except Exception:  # noqa: BLE001
                pass
    if tap_anr_wait(phone):
        sleep(1.5)
        return "wait"
    # Never tap Close app on system_server. Back is only the last try: Android 13 ignores it here.
    if phone is not None and hasattr(phone, "shell"):
        try:
            phone.shell("input keyevent KEYCODE_BACK", timeout=10)
            sleep(1.0)
            return "back"
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_health_exc(exc):
                raise
    return ""


def _upload_active(phone: Any, package: str, user: int) -> bool:
    """Fail-safe check: True when `package` has an active upload notification in `user`."""
    if phone is None or not package or not hasattr(phone, "shell"):
        return False
    try:
        from .upload_watch import parse_upload_notifications

        dump = phone.shell("dumpsys notification --noredact", timeout=15)
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_health_exc(exc):
            raise
        # Fail closed if notification service cannot answer.
        return True
    if not (dump or "").strip():
        return isinstance(phone, AdbPhone)
    return bool(parse_upload_notifications(dump, package, user=user).active)


def heal_robot_spaces(
    phone: Any,
    snapshot: HealthSnapshot,
    *,
    target_user: int | None = None,
    config: HealthConfig | None = None,
    screen: Any = None,
    protected_packages: Iterable[str] = (),
    protected_users: Iterable[int] = (),
    in_run: bool = False,
    dismiss_anr: bool = True,
    sleep: Callable[[float], None] = time.sleep,
) -> list[str]:
    """Allowed self-heal inside robot spaces ONLY (never stops or touches User 0 or User 999).

    1. Stop idle running robot users (10-12) that are neither `target_user`, nor the foreground user,
       nor protected/actively uploading.
    2. At preflight only (not mid-run), force-stop non-protected apps inside `target_user` when
       `target_user` is a robot space (never User 0, never SFA VPN, never active uploads).
    3. If a system ANR dialog is currently focused and `dismiss_anr=True`, dismiss it with Wait/Back
       (never Close app).
    """
    cfg = config or DEFAULT_HEALTH_CONFIG
    allowed_users = set(cfg.allowed_robot_users())
    caller_protected = {p for p in protected_packages if p}
    protected = set(NEVER_FORCE_STOP_PACKAGES) | caller_protected
    protected_user_set = {int(u) for u in protected_users if isinstance(u, int) and not isinstance(u, bool)}
    actions: list[str] = []

    if dismiss_anr and snapshot.system_anr_focus:
        way = dismiss_system_anr_safely(phone, screen=screen, sleep=sleep)
        if way:
            actions.append(f"dismiss_system_anr:{way}")

    active_user: int | None = None
    try:
        active_user = _read_active_user(phone)
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_health_exc(exc):
            raise
        active_user = None

    running = list(snapshot.running_users)
    if not running and hasattr(phone, "users"):
        try:
            running = [u.id for u in phone.users() if u.running]
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_health_exc(exc):
                raise
            running = []

    # 1. Stop idle robot users 10-12 (never User 0, never User 999, never target_user, never foreground
    #    user, never when active_user is unreadable, never when protected/uploading).
    if active_user is None:
        log.warning("health self-heal: active foreground user unreadable; refusing to stop any robot space")
    else:
        upload_check_pkgs = tuple(dict.fromkeys((*_SOCIAL_UPLOAD_PACKAGES, *sorted(caller_protected))))
        for uid in sorted(set(running)):
            if uid <= 0 or uid == 999 or uid not in allowed_users:
                continue
            if target_user is not None and uid == target_user:
                continue
            if uid == active_user:
                continue
            if uid in protected_user_set:
                log.info("health self-heal: keeping protected robot space user %d running", uid)
                continue
            if caller_protected and not protected_user_set:
                log.info("health self-heal: unscoped protected_packages active; refusing stop_user:%d", uid)
                continue
            if any(_upload_active(phone, pkg, uid) for pkg in upload_check_pkgs):
                log.info("health self-heal: keeping robot space user %d running (active upload)", uid)
                continue
            if hasattr(phone, "stop_user"):
                try:
                    phone.stop_user(uid)
                    actions.append(f"stop_user:{uid}")
                    log.info("health self-heal: stopped idle robot space user %d", uid)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_health_exc(exc):
                        raise
                    log.warning("health self-heal: could not stop idle robot space user %d: %s", uid, exc)

    # 2. Force-stop non-essential apps inside the robot's OWN target space ONLY (never User 0).
    if (
        not in_run
        and target_user is not None
        and target_user > 0
        and target_user != 999
        and target_user in allowed_users
        and hasattr(phone, "force_stop")
    ):
        candidates: list[str] = list(ROBOT_SPACE_RECLAIM_PACKAGES)
        for proc in snapshot.top_cpu:
            if proc.android_user_id != target_user:
                continue
            base_pkg = proc.name.split(":", 1)[0].strip()
            if _PKG_NAME_RE.match(base_pkg) and base_pkg not in candidates:
                candidates.append(base_pkg)
        for pkg in candidates:
            if pkg in protected:
                continue
            if _upload_active(phone, pkg, target_user):
                log.info("health self-heal: keeping %s open in user %d (active upload)", pkg, target_user)
                continue
            try:
                phone.force_stop(pkg, target_user)
                actions.append(f"force_stop:u{target_user}:{pkg}")
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_health_exc(exc):
                    raise

    return actions


def reclaim_space_idle_bloat(
    phone: Any,
    user: int | None,
    *,
    config: HealthConfig | None = None,
    protected_packages: Iterable[str] = (),
) -> list[str]:
    """Best-effort force-stop of non-social background bloat inside a robot secondary space only.

    Strictly refuses User 0, User 999, any user outside ``allowed_robot_users()``, SFA VPN,
    system/media packages, and ``protected_packages``. Never touches social apps or uploads.
    """
    cfg = config or DEFAULT_HEALTH_CONFIG
    if (
        user is None
        or isinstance(user, bool)
        or user <= 0
        or user == 999
        or user not in set(cfg.allowed_robot_users())
        or not hasattr(phone, "force_stop")
    ):
        return []
    protected = set(NEVER_FORCE_STOP_PACKAGES) | {p for p in protected_packages if p}
    actions: list[str] = []
    for pkg in ROBOT_SPACE_IDLE_BLOAT_PACKAGES:
        if pkg in protected:
            continue
        try:
            phone.force_stop(pkg, user)
            actions.append(f"force_stop:u{user}:{pkg}")
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_health_exc(exc):
                raise
    return actions


def close_idle_owner_apps(phone: Any) -> int:
    """Close the idle background apps of the owner space (User 0) before a session. Returns the number asked.

    The owner allowed this on 2026-12-28: the owner's apps filled the memory, and a second space on top of them
    stopped the sessions (swap over 3 GB, load over 40). Uses only ``am kill``: Android closes an app only when it
    is idle in the background. The app on screen, music, calls, VPN and uploads stay open, and logins, data,
    alarms and push messages stay. Never use force-stop on the owner's apps.
    """
    if phone is None or not hasattr(phone, "shell"):
        return 0
    try:
        listed = phone.shell("pm list packages -3 --user 0", timeout=20) or ""
        pkgs = [line.strip().removeprefix("package:") for line in listed.splitlines() if line.startswith("package:")]
        pkgs = [p for p in pkgs if _PKG_NAME_RE.match(p) and p not in NEVER_FORCE_STOP_PACKAGES]
        pkgs = [p for p in pkgs if p not in _SOCIAL_UPLOAD_PACKAGES or not _upload_active(phone, p, 0)]
        for i in range(0, len(pkgs), 40):
            phone.shell("; ".join(f"am kill --user 0 {p}" for p in pkgs[i:i + 40]), timeout=60)
        return len(pkgs)
    except Exception as exc:  # noqa: BLE001 - only a help for the memory; the health check decides
        if _is_fatal_health_exc(exc):
            raise
        log.warning("could not close the idle owner apps: %s", exc)
        return 0


# ---------------------------------------------------------------------------
# Preflight policy runner
# ---------------------------------------------------------------------------
def preflight_health_check(
    phone: Any,
    *,
    target_user: int | None = None,
    config: HealthConfig | None = None,
    screen: Any = None,
    emit: Callable[[dict[str, object]], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    protected_packages: Iterable[str] = (),
    protected_users: Iterable[int] = (),
    allow_heal: bool = True,
    readonly: bool = False,
    always_emit: bool = False,
) -> PreflightResult:
    """Run read-only preflight check; if unhealthy, heal robot spaces + cool down up to limit."""
    cfg = config or DEFAULT_HEALTH_CONFIG
    initial = read_health_snapshot(phone, config=cfg, light=False)
    current = initial
    attempts = 1
    healed_actions: list[str] = []

    if not current.healthy and not readonly:
        for retry in range(1, max(0, int(cfg.cooldown_attempts)) + 1):
            step_healed: list[str] = []
            if allow_heal:
                step_healed = heal_robot_spaces(
                    phone,
                    current,
                    target_user=target_user,
                    config=cfg,
                    screen=screen,
                    protected_packages=protected_packages,
                    protected_users=protected_users,
                    in_run=False,
                    sleep=sleep,
                )
                healed_actions.extend(step_healed)
            if emit is not None:
                emit(
                    {
                        "t": "warning",
                        "name": "health_cooldown",
                        "attempt": retry,
                        "of": cfg.cooldown_attempts,
                        "wait_s": cfg.cooldown_wait_s,
                        "issues": list(current.issues),
                        "healed": step_healed,
                    }
                )
            log.warning(
                "phone health unhealthy (try %d/%d): %s; waiting %.0fs (healed=%s)",
                retry,
                cfg.cooldown_attempts,
                "; ".join(current.issues),
                cfg.cooldown_wait_s,
                step_healed,
            )
            if cfg.cooldown_wait_s > 0:
                sleep(cfg.cooldown_wait_s)
            attempts += 1
            current = read_health_snapshot(phone, config=cfg, light=False)
            if current.healthy:
                break

    reason = ""
    if not current.healthy:
        parts = [f"phone health check failed: {'; '.join(current.issues)}"]
        if current.needs_owner:
            parts.append(current.needs_owner)
        if current.reboot_note:
            parts.append(current.reboot_note)
        reason = " | ".join(parts)

    result = PreflightResult(
        ok=current.healthy,
        attempts=attempts,
        snapshot=current,
        initial_snapshot=initial,
        healed_actions=healed_actions,
        reason=reason,
        needs_owner=current.needs_owner,
        reboot_suggested=current.reboot_suggested,
        reboot_note=current.reboot_note,
        thresholds=cfg.as_dict(),
    )
    if emit is not None and (always_emit or not result.ok or current.has_telemetry() or isinstance(phone, AdbPhone)):
        emit({"t": "health_preflight", **result.as_dict()})
    if not result.ok:
        log.error("phone health preflight SKIP: %s", result.reason)
    else:
        log.info(
            "phone health preflight OK (attempts=%d, MemAvail=%s MB, Swap=%s MB, Load1m=%s, Temp=%s C)",
            result.attempts,
            current.mem_available_mb,
            current.swap_used_mb,
            current.loadavg_1m,
            current.temperature_c,
        )
    return result


# ---------------------------------------------------------------------------
# In-run light periodic guard and system ANR counter
# ---------------------------------------------------------------------------
class InRunHealthGuard:
    """Tracks system ANRs and runs light periodic checks during active robot runs."""

    def __init__(
        self,
        phone: Any,
        *,
        target_user: int | None = None,
        config: HealthConfig | None = None,
        screen: Any = None,
        emit: Callable[[dict[str, object]], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        protected_packages: Iterable[str] = (),
        protected_users: Iterable[int] = (),
    ) -> None:
        self.phone = phone
        self.target_user = target_user
        self.config = config or DEFAULT_HEALTH_CONFIG
        self.screen = screen
        self.emit = emit
        self.clock = clock
        self.sleep = sleep
        self.protected_packages: set[str] = {p for p in protected_packages if p}
        self.protected_users: set[int] = {int(u) for u in protected_users if isinstance(u, int) and not isinstance(u, bool)}
        self.system_anr_count: int = 0
        self.system_anr_events: list[dict[str, object]] = []
        self.periodic_checks: int = 0
        self.consecutive_unhealthy: int = 0
        self.healed_actions: list[str] = []
        self.last_check_ts: float = self.clock()
        self.last_snapshot: HealthSnapshot | None = None
        self._in_check: bool = False

    def attach_screen(self, screen: Any) -> None:
        self.screen = screen
        if screen is not None:
            try:
                setattr(screen, "health_guard", self)
            except Exception:  # noqa: BLE001
                pass

    def _diagnostic_full(self) -> HealthSnapshot | None:
        """Best-effort full snapshot (includes real CPU busy & system_server CPU & dumpsys ANR)."""
        try:
            full = read_health_snapshot(self.phone, config=self.config, light=False)
            self.last_snapshot = full
            return full
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_health_exc(exc):
                raise
            return None

    def _diagnostic_tail(self) -> tuple[str, str]:
        """Best-effort full snapshot when aborting, so Queen Hora gets top CPU apps & reboot note."""
        full = self._diagnostic_full()
        if full is None:
            return "", ""
        return full.needs_owner, full.reboot_note

    def _full_snapshot_confirms_mediatek_calm(
        self,
        snap: HealthSnapshot,
        non_anr_issues: list[str],
        full: HealthSnapshot | None,
    ) -> bool:
        """True only when a light load1m/swap streak is a MediaTek D-state artifact and real CPU/RAM/ANR are calm.

        Fails closed whenever full telemetry is unavailable, any non-load/swap issue is present
        (thermal, battery, MemAvailable low, probe error, ANR), CPU busy >= max_cpu_busy_pct,
        system_server CPU >= max_system_server_cpu_pct, or zRAM is near-full (>= +512 MB or >= 88%).
        """
        if full is None or snap.system_anr_focus or snap.system_anr_dumpsys:
            return False
        if not non_anr_issues or not all(
            i.startswith(("loadavg 1m high", "swap high")) for i in non_anr_issues
        ):
            return False
        cfg = self.config
        if full.system_anr_focus or full.system_anr_dumpsys or full.probe_errors:
            return False
        if full.cpu_busy_pct is None or full.cpu_busy_pct >= cfg.max_cpu_busy_pct:
            return False
        if full.system_server_cpu_pct is not None and full.system_server_cpu_pct >= cfg.max_system_server_cpu_pct:
            return False
        if full.mem_available_mb is None or full.mem_available_mb < cfg.min_mem_available_mb:
            return False
        if full.temperature_c is not None and full.temperature_c >= cfg.max_temp_c:
            return False
        if full.battery_level is not None and full.battery_level < cfg.min_battery_pct:
            return False
        if full.swap_used_mb is not None and full.swap_used_mb >= cfg.in_run_max_swap_used_mb:
            if (
                full.swap_used_mb >= (cfg.in_run_max_swap_used_mb + 512.0)
                or full.swap_total_mb is None
                or full.swap_total_mb < 512.0
                or full.swap_used_pct is None
                or full.swap_used_pct >= 88.0
            ):
                return False
        return True

    def record_system_anr(self, source: str, detail: str = "") -> int:
        """Count one system ANR dialog; abort cleanly with `NonRecoverableStop` once limit is reached."""
        self.system_anr_count += 1
        rec: dict[str, object] = {
            "count": self.system_anr_count,
            "limit": self.config.max_system_anrs_per_run,
            "source": source,
            "detail": (detail or "")[:160],
        }
        self.system_anr_events.append(rec)
        log.warning(
            "phone health: system ANR #%d/%d (%s: %s)",
            self.system_anr_count,
            self.config.max_system_anrs_per_run,
            source,
            rec["detail"],
        )
        if self.emit is not None:
            self.emit({"t": "warning", "name": "system_anr", **rec})
        if self.system_anr_count >= self.config.max_system_anrs_per_run:
            needs_owner, reboot_note = self._diagnostic_tail()
            parts = [
                f"system ANR limit reached ({self.system_anr_count}/{self.config.max_system_anrs_per_run}: {rec['detail'] or source})"
            ]
            if needs_owner:
                parts.append(needs_owner)
            if reboot_note:
                parts.append(reboot_note)
            raise NonRecoverableStop(" | ".join(parts), scope="phone", kind="system_anr_limit")
        return self.system_anr_count

    def check_periodic(
        self,
        *,
        force: bool = False,
        battery: Battery | None = None,
        allow_heal: bool = True,
    ) -> HealthSnapshot | None:
        """Run one lightweight read-only check at most every `in_run_check_interval_s` seconds."""
        if self._in_check:
            return None
        now = self.clock()
        if not force and (now - self.last_check_ts) < self.config.in_run_check_interval_s:
            return None
        self._in_check = True
        try:
            self.last_check_ts = now
            self.periodic_checks += 1
            snap = read_health_snapshot(self.phone, config=self.config, light=True, battery=battery)
            self.last_snapshot = snap

            if snap.system_anr_focus:
                before_anrs = self.system_anr_count
                way = dismiss_system_anr_safely(self.phone, screen=self.screen, sleep=self.sleep)
                if way:
                    self.healed_actions.append(f"dismiss_system_anr:{way}")
                if self.system_anr_count == before_anrs:
                    self.record_system_anr("periodic_focus", snap.focused_window)

            # Check non-ANR resource/thermal degradation across consecutive periodic samples.
            non_anr_issues = [i for i in snap.issues if not i.startswith("system ANR")]
            if non_anr_issues:
                self.consecutive_unhealthy += 1
                step_healed: list[str] = []
                if allow_heal:
                    step_healed = heal_robot_spaces(
                        self.phone,
                        snap,
                        target_user=self.target_user,
                        config=self.config,
                        screen=self.screen,
                        protected_packages=self.protected_packages,
                        protected_users=self.protected_users,
                        in_run=True,
                        dismiss_anr=False,
                        sleep=self.sleep,
                    )
                    self.healed_actions.extend(step_healed)
                if self.emit is not None:
                    self.emit(
                        {
                            "t": "warning",
                            "name": "in_run_health",
                            "streak": self.consecutive_unhealthy,
                            "limit": self.config.in_run_unhealthy_limit,
                            "issues": non_anr_issues,
                            "healed": step_healed,
                            "mem_available_mb": snap.mem_available_mb,
                            "swap_used_mb": snap.swap_used_mb,
                            "loadavg_1m": snap.loadavg_1m,
                            "temperature_c": snap.temperature_c,
                        }
                    )
                if self.consecutive_unhealthy >= self.config.in_run_unhealthy_limit:
                    full = self._diagnostic_full()
                    if self._full_snapshot_confirms_mediatek_calm(snap, non_anr_issues, full):
                        assert full is not None
                        self.consecutive_unhealthy = 0
                        log.info(
                            "phone health: in-run load/swap streak confirmed calm by full CPU check "
                            "(cpu_busy=%.1f%%, sys_srv=%s%%, MemAvail=%.0f MB, Swap=%.0f MB, load1m=%s)",
                            full.cpu_busy_pct,
                            full.system_server_cpu_pct,
                            full.mem_available_mb,
                            full.swap_used_mb or 0.0,
                            full.loadavg_1m,
                        )
                        if self.emit is not None:
                            self.emit(
                                {
                                    "t": "info",
                                    "name": "in_run_health_confirmed_calm",
                                    "cpu_busy_pct": full.cpu_busy_pct,
                                    "system_server_cpu_pct": full.system_server_cpu_pct,
                                    "mem_available_mb": full.mem_available_mb,
                                    "swap_used_mb": full.swap_used_mb,
                                    "loadavg_1m": full.loadavg_1m,
                                }
                            )
                        return full
                    needs_owner = full.needs_owner if full is not None else ""
                    reboot_note = full.reboot_note if full is not None else ""
                    parts = [
                        f"in-run phone health failed {self.consecutive_unhealthy} checks in a row: "
                        f"{'; '.join(non_anr_issues)}"
                    ]
                    if needs_owner:
                        parts.append(needs_owner)
                    if reboot_note:
                        parts.append(reboot_note)
                    raise NonRecoverableStop(" | ".join(parts), scope="phone", kind="phone_unhealthy")
            else:
                self.consecutive_unhealthy = 0
            return snap
        finally:
            self._in_check = False

    def summary(self) -> dict[str, object]:
        snap = self.last_snapshot
        return {
            "system_anr_count": self.system_anr_count,
            "max_system_anrs_per_run": self.config.max_system_anrs_per_run,
            "system_anr_events": list(self.system_anr_events),
            "periodic_checks": self.periodic_checks,
            "consecutive_unhealthy": self.consecutive_unhealthy,
            "healed_actions": list(self.healed_actions),
            "needs_owner": snap.needs_owner if snap is not None else "",
            "reboot_suggested": snap.reboot_suggested if snap is not None else False,
            "reboot_note": snap.reboot_note if snap is not None else "",
            "thresholds": self.config.as_dict(),
            "last_snapshot": snap.as_dict() if snap is not None else None,
        }


@contextmanager
def attach_in_run_health_guard(
    phone: Any,
    screen: Any = None,
    *,
    target_user: int | None = None,
    config: HealthConfig | None = None,
    emit: Callable[[dict[str, object]], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    protected_packages: Iterable[str] = (),
    protected_users: Iterable[int] = (),
) -> Iterator[InRunHealthGuard]:
    """Attach an `InRunHealthGuard` to `phone` and `screen` for one run and restore on exit."""
    prev_phone_guard = getattr(phone, "health_guard", None) if phone is not None else None
    prev_screen_guard = getattr(screen, "health_guard", None) if screen is not None else None
    guard = InRunHealthGuard(
        phone,
        target_user=target_user,
        config=config,
        screen=screen,
        emit=emit,
        clock=clock,
        sleep=sleep,
        protected_packages=protected_packages,
        protected_users=protected_users,
    )
    if phone is not None:
        try:
            setattr(phone, "health_guard", guard)
        except Exception:  # noqa: BLE001
            pass
    guard.attach_screen(screen)
    try:
        yield guard
    finally:
        if phone is not None:
            try:
                setattr(phone, "health_guard", prev_phone_guard)
            except Exception:  # noqa: BLE001
                pass
        if guard.screen is not None:
            try:
                setattr(guard.screen, "health_guard", prev_screen_guard)
            except Exception:  # noqa: BLE001
                pass

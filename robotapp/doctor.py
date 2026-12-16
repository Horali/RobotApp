"""`robot doctor`: is the phone ready for a sitting? (PLAN §8.2)

Read-only facts, gathered in one place: online, battery, heat, time zone, users and free spaces, app versions,
and the 06:00-10:00 window. The CLI prints them; a job calls `check()` first and refuses to start when a
blocking problem is found.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from .adb import AdbError, AndroidUser, Battery, MAX_TEMP_C, Phone
from .health import HealthConfig, read_health_snapshot
from .spaces import restore_stock_ime
from .vpn import active_tun_interfaces, global_ipv6_addresses, read_http_proxy
from .window import describe, describe_warmup, in_warmup_window, in_window

U2_FORBIDDEN_PORTS: tuple[int, ...] = (9008, 7912)
AUTOMATION_PACKAGES: tuple[str, ...] = (
    "com.github.uiautomator",
    "com.github.uiautomator.test",
    "com.android.adbkeyboard",
)
_AUTOMATION_PROC_MARKERS: tuple[str, ...] = ("atx-agent", "u2.jar", "uiautomator")

# The apps a US space needs (§4.2). G2G's owner user has its own list (§3.3).
SPACE_APPS = {
    "com.zhiliaoapp.musically": "TikTok (US build)",
    "com.instagram.android": "Instagram",
    "com.google.android.youtube": "YouTube",
    "io.nekohasekai.sfa": "sing-box (SFA)",
}
OWNER_APPS = {
    "com.ss.android.ugc.trill": "TikTok (trill, G2G)",
    "com.google.android.youtube": "YouTube (G2G)",
}


@dataclass
class Report:
    online: bool = False
    model: str = ""
    android: str = ""
    sdk: str = ""
    battery: Battery | None = None
    timezone: str = ""
    users: list[AndroidUser] = field(default_factory=list)
    max_users: int = 0
    current_user: int = 0
    window: str = ""
    apps: dict[str, str | None] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stealth: dict[str, object] = field(default_factory=dict)
    health: dict[str, object] = field(default_factory=dict)

    @property
    def free_spaces(self) -> int:
        """Users the phone can still create: the limit includes the owner (§3.1)."""
        return max(0, self.max_users - len(self.users))

    @property
    def ok(self) -> bool:
        return self.online and not self.problems

    def as_dict(self) -> dict[str, object]:
        return {
            "online": self.online,
            "model": self.model,
            "android": self.android,
            "sdk": self.sdk,
            "battery": None if self.battery is None else {
                "level": self.battery.level,
                "temperature_c": self.battery.temperature_c,
                "ok": self.battery.ok,
            },
            "timezone": self.timezone,
            "users": [{"id": u.id, "name": u.name, "running": u.running} for u in self.users],
            "max_users": self.max_users,
            "current_user": self.current_user,
            "free_spaces": self.free_spaces,
            "window": self.window,
            "apps": self.apps,
            "problems": self.problems,
            "warnings": self.warnings,
            "stealth": self.stealth,
            "health": self.health,
            "ok": self.ok,
        }


def _read_global_setting(phone: Phone, key: str) -> str:
    try:
        val = (phone.shell(f"settings get global {key}", timeout=10) or "").strip()
        return "" if val.lower() == "null" else val
    except Exception:  # noqa: BLE001
        return ""


def disable_usb_adb_safely(phone: Phone) -> dict[str, object]:
    """Flip USB `adb_enabled=0` ONLY when connected over active wireless TLS ADB (`adb_wifi_enabled=1`).

    Refuses to run over USB or when `adb_wifi_enabled != 1` so we never cut off our own link.
    """
    serial = str(getattr(phone, "serial", "") or "")
    if ":" not in serial and "_adb-tls-connect" not in serial:
        raise RuntimeError(
            f"refusing to set adb_enabled=0 on non-wireless serial {serial!r}: connect over TLS Wi-Fi ADB first"
        )
    wifi_adb = _read_global_setting(phone, "adb_wifi_enabled")
    if wifi_adb != "1":
        raise RuntimeError(
            f"refusing to set adb_enabled=0 while adb_wifi_enabled={wifi_adb!r} (must be '1')"
        )
    phone.shell("settings put global adb_enabled 0", timeout=10)
    still_online = phone.online()
    usb_adb = _read_global_setting(phone, "adb_enabled")
    if not still_online:
        raise RuntimeError("phone went offline after flipping adb_enabled=0")
    return {
        "ok": usb_adb in ("0", ""),
        "adb_enabled": usb_adb or "0",
        "adb_wifi_enabled": wifi_adb,
        "online": still_online,
    }


def _read_secure_setting(phone: Phone, key: str, user_id: int | None = None) -> str:
    try:
        flag = f"--user {user_id} " if user_id is not None else ""
        val = (phone.shell(f"settings get {flag}secure {key}", timeout=10) or "").strip()
        return "" if val.lower() == "null" else val
    except Exception:  # noqa: BLE001
        return ""


def _parse_listening_u2_ports(output: str) -> list[int]:
    """Return any listening forbidden u2 ports (`9008`, `7912`) found in `ss`/`netstat`/`/proc/net/tcp` output."""
    found: set[int] = set()
    for port in U2_FORBIDDEN_PORTS:
        if re.search(rf"(?:[:.]|\b){port}\b", output):
            found.add(port)
        hex_port = f":{port:04X}"
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 4 and hex_port in parts[1].upper() and parts[3].upper() == "0A":
                found.add(port)
    return sorted(found)


def inspect_automation_traces(phone: Phone, user_id: int | None = None) -> dict[str, object]:
    """Inspect device for active uiautomator2 / atx-agent / AdbKeyboard / Accessibility traces."""
    uid = 0 if user_id is None else int(user_id)
    try:
        sock_out = phone.shell(
            "ss -tlnp 2>/dev/null || netstat -tln 2>/dev/null || cat /proc/net/tcp /proc/net/tcp6 2>/dev/null",
            timeout=15,
        ) or ""
    except Exception:  # noqa: BLE001
        sock_out = ""
    listening_ports = _parse_listening_u2_ports(sock_out)

    try:
        ps_out = phone.shell("ps -A -o PID,ARGS 2>/dev/null || ps -ef 2>/dev/null || ps", timeout=15) or ""
    except Exception:  # noqa: BLE001
        ps_out = ""
    procs: list[str] = []
    for line in ps_out.splitlines():
        low = line.lower()
        if any(marker in low for marker in _AUTOMATION_PROC_MARKERS) and "grep" not in low:
            procs.append(line.strip())

    accessibility = _read_secure_setting(phone, "accessibility_enabled", uid) or "0"
    enabled_services = _read_secure_setting(phone, "enabled_accessibility_services", uid)

    installed_pkgs: list[str] = []
    try:
        pkgs = set(phone.packages(uid))
        installed_pkgs = [p for p in AUTOMATION_PACKAGES if p in pkgs]
    except Exception:  # noqa: BLE001
        installed_pkgs = []

    clean_runtime = (not listening_ports) and (not procs) and (accessibility == "0")
    return {
        "user_id": uid,
        "clean_runtime": clean_runtime,
        "listening_ports": listening_ports,
        "processes": procs,
        "accessibility_enabled": accessibility,
        "enabled_accessibility_services": enabled_services,
        "installed_packages": installed_pkgs,
    }


def clean_automation_traces(
    phone: Phone,
    user_id: int | None = None,
    *,
    uninstall_packages: bool = False,
) -> dict[str, object]:
    """Kill `atx-agent`/`u2.jar`/`uiautomator`, clear accessibility, restore stock IME, and optionally uninstall traces."""
    uid = 0 if user_id is None else int(user_id)
    kill_cmds = [
        "pkill -9 -f atx-agent >/dev/null 2>&1 || true",
        "pkill -9 -f u2.jar >/dev/null 2>&1 || true",
        "pkill -9 -f uiautomator >/dev/null 2>&1 || true",
        "am force-stop com.github.uiautomator >/dev/null 2>&1 || true",
        "am force-stop com.github.uiautomator.test >/dev/null 2>&1 || true",
        f"settings put --user {uid} secure accessibility_enabled 0 >/dev/null 2>&1 || settings put secure accessibility_enabled 0",
    ]
    try:
        phone.shell(" ; ".join(kill_cmds), timeout=20)
    except Exception:  # noqa: BLE001
        pass

    ime_chosen = restore_stock_ime(phone, uid)

    uninstalled: list[str] = []
    if uninstall_packages:
        for pkg in AUTOMATION_PACKAGES:
            try:
                out = phone.shell(f"pm uninstall --user {uid} {pkg} 2>&1 || true", timeout=20) or ""
                if "success" in out.lower():
                    uninstalled.append(pkg)
                elif uid == 0:
                    out2 = phone.shell(f"pm uninstall {pkg} 2>&1 || true", timeout=20) or ""
                    if "success" in out2.lower():
                        uninstalled.append(pkg)
            except Exception:  # noqa: BLE001
                pass

    after = inspect_automation_traces(phone, uid)
    after["ime"] = ime_chosen
    after["uninstalled_packages"] = uninstalled
    after["ok"] = bool(after["clean_runtime"]) and (
        not uninstall_packages or not after["installed_packages"]
    )
    return after


def _inspect_stealth(phone: Phone, report: Report) -> None:
    """Gather non-destructive OS/network/ADB stealth facts into `report.stealth` / `warnings` / `problems`."""
    http_proxy = read_http_proxy(phone)
    tuns = active_tun_interfaces(phone)
    ipv6_global = global_ipv6_addresses(phone)
    adb_enabled = _read_global_setting(phone, "adb_enabled")
    adb_wifi_enabled = _read_global_setting(phone, "adb_wifi_enabled")
    stay_on = _read_global_setting(phone, "stay_on_while_plugged_in")
    airplane = _read_global_setting(phone, "airplane_mode_on")
    wifi_scan = _read_global_setting(phone, "wifi_scan_always_enabled")
    ble_scan = _read_global_setting(phone, "ble_scan_always_enabled")
    traces = inspect_automation_traces(phone, report.current_user)

    report.stealth = {
        "http_proxy": http_proxy,
        "tun_interfaces": tuns,
        "ipv6_global": ipv6_global,
        "adb_enabled": adb_enabled,
        "adb_wifi_enabled": adb_wifi_enabled,
        "stay_on_while_plugged_in": stay_on,
        "airplane_mode_on": airplane,
        "wifi_scan_always_enabled": wifi_scan,
        "ble_scan_always_enabled": ble_scan,
        "automation_ports": traces["listening_ports"],
        "accessibility_enabled": traces["accessibility_enabled"],
        "automation_packages": traces["installed_packages"],
    }

    if http_proxy:
        report.problems.append(
            f"global http_proxy is set ({http_proxy}): forbidden (triggers TikTok Is-Mockip: 1 and UDP/DNS leaks)"
        )
    if tuns:
        report.warnings.append(
            f"on-device VPN active ({', '.join(tuns)}): router_ssid is optional pending Test T1"
        )
    if ipv6_global:
        report.warnings.append(
            f"global IPv6 address(es) active ({', '.join(ipv6_global[:3])}): risk of IPv6 leak outside IPv4 proxy"
        )
    if adb_enabled == "1" and adb_wifi_enabled == "1":
        report.warnings.append(
            "USB adb_enabled=1 while wireless TLS adb_wifi_enabled=1 is active: flip adb_enabled=0 via disable_usb_adb_safely()"
        )
    if stay_on and stay_on != "0":
        report.warnings.append(
            f"stay_on_while_plugged_in={stay_on} (should be 0 to avoid Overt/freeRASP stay-awake flag)"
        )
    if airplane == "0":
        report.warnings.append(
            "airplane_mode_on=0: cellular baseband may scan local MCC towers (use Airplane Mode ON + Wi-Fi ON)"
        )
    if wifi_scan == "1":
        report.warnings.append("wifi_scan_always_enabled=1: disable background Wi-Fi location scanning")
    if ble_scan == "1":
        report.warnings.append("ble_scan_always_enabled=1: disable background BLE scanning")
    if traces["listening_ports"]:
        report.warnings.append(
            f"uiautomator2/atx-agent port(s) listening ({traces['listening_ports']}): stop u2 via clean_automation_traces()"
        )
    if traces["accessibility_enabled"] == "1":
        report.warnings.append(
            "accessibility_enabled=1: disable Accessibility services for zero-u2 pure-vision stealth"
        )


def check(
    phone: Phone,
    apps: dict[str, str] | None = None,
    moment=None,
    *,
    mode: str = "post",
    health_config: HealthConfig | None = None,
) -> Report:
    """Gather the facts. Never raises for a missing phone: the report says what is wrong."""
    warmup = mode == "warmup"
    report = Report(window=describe_warmup(moment) if warmup else describe(moment))
    report.online = phone.online()
    if not report.online:
        report.problems.append("the phone is not reachable over adb")
        return report

    try:
        report.model = phone.prop("ro.product.model")
        report.android = phone.prop("ro.build.version.release")
        report.sdk = phone.prop("ro.build.version.sdk")
        report.timezone = phone.timezone()
        report.battery = phone.battery()
        report.users = phone.users()
        report.max_users = phone.max_users()
        report.current_user = phone.current_user()
        for package in apps or SPACE_APPS:
            report.apps[package] = phone.package_version(package)
    except AdbError as exc:
        report.problems.append(f"adb error: {exc}")
        return report

    _inspect_stealth(phone, report)
    health_cfg = health_config if health_config is not None else HealthConfig.from_env()
    health_snap = read_health_snapshot(phone, config=health_cfg, light=False, battery=report.battery)
    report.health = health_snap.as_dict()
    for issue in health_snap.issues:
        # Battery and temperature are already checked explicitly below; avoid duplicate problem lines.
        if issue.startswith(("temperature high", "battery low")):
            continue
        if issue not in report.problems:
            report.problems.append(issue)
    for warn in health_snap.warnings:
        if warn not in report.warnings:
            report.warnings.append(warn)
    if health_snap.needs_owner and health_snap.needs_owner not in report.warnings:
        report.warnings.append(health_snap.needs_owner)
    if health_snap.reboot_note and health_snap.reboot_note not in report.warnings:
        report.warnings.append(health_snap.reboot_note)

    if report.battery and not report.battery.ok:
        report.problems.append(
            f"battery {report.battery.level} % / {report.battery.temperature_c:.1f} °C "
            f"(needs 30 %+ and under {MAX_TEMP_C:g} °C)"
        )
    # A full phone (no free user slot) only blocks making a new space, not a sitting: the users line
    # shows "(0 free)" and provisioning fails on its own (2026-11-30: this blocked every brand's posts).
    if not any(u.owner for u in report.users):
        report.problems.append("the owner user (0) is missing")
    if warmup:
        if not in_warmup_window(moment):
            report.problems.append(f"outside the warmup window ({describe_warmup(moment)})")
    elif not in_window(moment):
        report.problems.append(f"outside the work window ({describe(moment)})")
    return report


def format_report(report: Report) -> str:
    lines = [
        f"phone      {'online' if report.online else 'OFFLINE'}"
        + (f"  {report.model}, Android {report.android} (SDK {report.sdk})" if report.online else ""),
        f"window     {report.window}",
    ]
    if report.battery:
        lines.append(
            f"battery    {report.battery.level} %, {report.battery.temperature_c:.1f} °C "
            f"({'ok' if report.battery.ok else 'not ok'})"
        )
    if report.online:
        lines.append(f"time zone  {report.timezone}")
        lines.append(
            f"users      {len(report.users)} of {report.max_users} "
            f"({report.free_spaces} free): "
            + ", ".join(f"{u.id} {u.name}{'*' if u.running else ''}" for u in report.users)
        )
        lines.append(f"in front   user {report.current_user}")
        for package, version in report.apps.items():
            lines.append(f"app        {package} {version or 'NOT INSTALLED'}")
        if report.stealth:
            tuns = report.stealth.get("tun_interfaces") or []
            proxy = report.stealth.get("http_proxy") or "none"
            lines.append(
                f"stealth    http_proxy={proxy}  tuns={','.join(tuns) if tuns else 'none'}  "
                f"adb={report.stealth.get('adb_enabled') or '?'}  adb_wifi={report.stealth.get('adb_wifi_enabled') or '?'}  "
                f"stay_on={report.stealth.get('stay_on_while_plugged_in') or '?'}"
            )
        if report.health and (
            report.health.get("mem_available_mb") is not None
            or report.health.get("loadavg_1m") is not None
            or report.health.get("system_anr_focus")
            or report.health.get("system_anr_dumpsys")
        ):
            h = report.health
            lines.append(
                f"health     {'ok' if h.get('healthy') else 'UNHEALTHY'}  "
                f"MemAvail={h.get('mem_available_mb')}MB  SwapUsed={h.get('swap_used_mb')}MB  "
                f"Load1m={h.get('loadavg_1m')}  Uptime={h.get('uptime_days')}d  "
                f"SysANR={bool(h.get('system_anr_focus') or h.get('system_anr_dumpsys'))}"
            )
    if report.warnings:
        lines.append("warnings:")
        lines.extend(f"  ! {w}" for w in report.warnings)
    if report.problems:
        lines.append("problems:")
        lines.extend(f"  - {p}" for p in report.problems)
    else:
        lines.append("all checks passed")
    return "\n".join(lines)

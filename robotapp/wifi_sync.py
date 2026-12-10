"""Keep the phone on the same Wi-Fi network as this laptop — with zero passwords in code.

2026-12-10: the laptop auto-selects between saved home networks (e.g. "Pribadi" and "Kos gk atas")
and the phone can drift to a different one, breaking Wi-Fi ADB (`ip:5555`). Both networks are
already saved on the phone. Because Infinix Android 13's `cmd wifi` shell has no passwordless
`connect-network` subcommand, switching between saved networks uses Android's Wi-Fi Settings screen
so Android uses its own stored credentials and zero Wi-Fi passwords ever exist in code or config.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from typing import Callable

from .reconnect import Reconnector, is_wifi_serial
from .spaces import wake_screen_stealth
from .ui import Element, parse_hierarchy_xml
from .vpn import current_wifi_ssid

log = logging.getLogger("robotapp")

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_SAVED_NET_RE = re.compile(
    r"^\s*(\d+)\s+(.+?)\s+(?:wpa[23]?[- ](?:psk|sae|enterprise)|open|owe|wep|eap|sae|none)\^?\s*$",
    re.IGNORECASE,
)


def parse_netsh_ssid(output: str) -> str:
    """Extract the connected Wi-Fi SSID from Windows `netsh wlan show interfaces` output."""
    if not output:
        return ""
    state = ""
    ssid = ""
    for raw in output.splitlines():
        line = raw.strip()
        if not line or ":" not in line:
            continue
        key, _, val = line.partition(":")
        k = key.strip().lower()
        v = val.strip()
        if k == "state":
            state = v.lower()
        elif k == "ssid":
            ssid = v
            if state == "connected" and ssid:
                return ssid
    if ssid and state in ("", "connected"):
        return ssid
    return ""


def laptop_wifi_ssid(runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> str:
    """Return this laptop's active Wi-Fi SSID (Windows `netsh wlan show interfaces`), or ''."""
    if os.name != "nt" and runner is subprocess.run:
        return ""
    try:
        done = runner(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
        )
    except Exception:  # noqa: BLE001
        return ""
    if done.returncode != 0:
        return ""
    return parse_netsh_ssid(done.stdout or "")


def parse_saved_wifi_networks(output: str) -> list[tuple[int, str]]:
    """Parse Android `cmd wifi list-networks` rows into deduplicated `(net_id, ssid)` pairs."""
    found: list[tuple[int, str]] = []
    seen_ssids: set[str] = set()
    for raw in (output or "").splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().lower().startswith("network id"):
            continue
        m = _SAVED_NET_RE.match(line)
        if not m:
            continue
        net_id = int(m.group(1))
        ssid = m.group(2).strip()
        if not ssid:
            continue
        key = ssid.lower()
        if key not in seen_ssids:
            seen_ssids.add(key)
            found.append((net_id, ssid))
    return found


def phone_saved_wifi_networks(phone) -> list[tuple[int, str]]:
    """List Wi-Fi networks already saved on the phone (no passwords read or used)."""
    try:
        out = phone.shell("cmd wifi list-networks", timeout=10) or ""
    except Exception:  # noqa: BLE001
        return []
    return parse_saved_wifi_networks(out)


def find_saved_ssid(target: str, saved: list[tuple[int, str]]) -> str | None:
    """Return the phone's saved SSID matching `target` (exact first, then case-insensitive)."""
    needle = (target or "").strip()
    if not needle:
        return None
    for _, ssid in saved:
        if ssid == needle:
            return ssid
    low = needle.lower()
    for _, ssid in saved:
        if ssid.lower() == low:
            return ssid
    return None


def phone_wifi_ssid(phone) -> str:
    """Return the phone's current Wi-Fi SSID (via `cmd wifi status` / `dumpsys wifi`)."""
    return current_wifi_ssid(phone)


def _is_lan_ipv4(ip: str) -> bool:
    if not ip or ip.startswith("127.") or ip.startswith("172.19.") or ip == "0.0.0.0":
        return False
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return False
    return all(0 <= n <= 255 for n in nums)


def parse_wifi_ip(output: str) -> str:
    """Extract a valid non-loopback non-TUN IPv4 address from `ip -o -4 addr show wlan0` or `cmd wifi status`."""
    if not output:
        return ""
    m = re.search(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})/\d+", output)
    if m and _is_lan_ipv4(m.group(1)):
        return m.group(1)
    m = re.search(r"\bIP:\s*/?(\d{1,3}(?:\.\d{1,3}){3})\b", output)
    if m and _is_lan_ipv4(m.group(1)):
        return m.group(1)
    for match in _IPV4_RE.finditer(output):
        cand = match.group(1)
        if _is_lan_ipv4(cand):
            return cand
    return ""


def phone_wifi_ip(phone) -> str:
    """Read the phone's current Wi-Fi IPv4 address on `wlan0`."""
    for cmd in ("ip -o -4 addr show wlan0", "cmd wifi status"):
        try:
            out = phone.shell(cmd, timeout=10) or ""
        except Exception:  # noqa: BLE001
            continue
        ip = parse_wifi_ip(out)
        if ip:
            return ip
    return ""


def _read_ui_elements_adb(phone) -> list[Element]:
    """Read UI hierarchy with plain `uiautomator dump` (no u2 daemon left running)."""
    remote = "/data/local/tmp/robot_wifi_ui.xml"
    try:
        xml = phone.shell(
            f"uiautomator dump {remote} >/dev/null 2>&1 && cat {remote} && rm -f {remote}",
            timeout=15,
        ) or ""
    except Exception:  # noqa: BLE001
        return []
    start = xml.find("<hierarchy")
    if start < 0:
        return []
    try:
        return parse_hierarchy_xml(xml[start:])
    except Exception:  # noqa: BLE001
        return []


def _find_ssid_element(elements: list[Element], target_ssid: str) -> Element | None:
    """Locate the clickable/visible row for `target_ssid` in Android's Wi-Fi Settings list."""
    needle = target_ssid.strip().lower()
    if not needle:
        return None
    for el in elements:
        txt = (el.text or "").strip().lower()
        desc = (el.desc or "").strip().lower()
        if txt != needle and desc != needle:
            continue
        x1, y1, x2, y2 = el.bounds
        if x2 <= x1 or y2 <= y1:
            continue
        if y2 < 180:  # skip top app-bar header
            continue
        return el
    return None


def switch_phone_wifi_via_settings(
    phone,
    target_ssid: str,
    *,
    read_elements: Callable[[], list[Element]] | None = None,
    tap_xy: Callable[[int, int], None] | None = None,
    max_scrolls: int = 4,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Move the phone to an already-saved Wi-Fi SSID through Android's Wi-Fi Settings UI.

    Uses zero passwords: Android authenticates with its own saved network credentials.
    """
    try:
        wake_screen_stealth(phone, user_id=0)
    except Exception:  # noqa: BLE001
        pass
    try:
        phone.shell("cmd wifi start-scan", timeout=10)
    except Exception:  # noqa: BLE001
        pass
    phone.shell("am start -a android.settings.WIFI_SETTINGS", timeout=15)
    sleep(1.5)

    reader = read_elements or (lambda: _read_ui_elements_adb(phone))
    tapper = tap_xy or (lambda x, y: phone.tap(x, y))

    for attempt in range(max(1, int(max_scrolls)) + 1):
        elements = reader()
        hit = _find_ssid_element(elements, target_ssid)
        if hit is not None:
            cx, cy = hit.center
            tapper(cx, cy)
            return True
        if attempt < max_scrolls:
            try:
                phone.swipe(540, 1700, 540, 750, 300)
            except Exception:  # noqa: BLE001
                break
            sleep(1.0)
    return False


def ensure_wifi_adb_transport(
    phone,
    reconnector: Reconnector,
    ip: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Ensure `<ip>:5555` is reachable and registered in `phone.transports` (using `tcpip 5555` if USB is up)."""
    if not _is_lan_ipv4(ip):
        return ""
    wifi_serial = f"{ip}:5555"
    reg = getattr(phone, "register_transport", None)
    if reconnector.state_of(wifi_serial) == "device" or reconnector.connect(wifi_serial, timeout=3.0):
        if callable(reg):
            reg(wifi_serial)
        reconnector.remember([wifi_serial])
        return wifi_serial

    usb_serial = str(getattr(phone, "usb_serial", "") or "")
    if usb_serial and reconnector.state_of(usb_serial) == "device":
        if reconnector.tcpip_from_cable(wifi_serial, usb_serial=usb_serial):
            sleep(1.0)
            if reconnector.connect(wifi_serial, timeout=4.0):
                if callable(reg):
                    reg(wifi_serial)
                reconnector.remember([wifi_serial])
                return wifi_serial
    return ""


def sync_phone_wifi_to_laptop(
    phone,
    *,
    reconnector: Reconnector | None = None,
    laptop_ssid_fn: Callable[[], str] = laptop_wifi_ssid,
    read_elements: Callable[[], list[Element]] | None = None,
    tap_xy: Callable[[int, int], None] | None = None,
    wait_s: float = 18.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    allow_ui_switch: bool = True,
) -> dict[str, object]:
    """Compare laptop Wi-Fi vs phone Wi-Fi while any ADB link works; move the phone if they differ.

    - Never reads or stores any Wi-Fi password.
    - If they already match, still primes `<wlan0_ip>:5555` in `phone.transports` so USB drops recover fast.
    - If they differ and the laptop's SSID is already saved on the phone, switches the phone via
      Android's Wi-Fi Settings UI, waits for the new IP, re-enables `tcpip 5555` when USB is present,
      and reconnects Wi-Fi ADB on the new address.
    """
    target = (laptop_ssid_fn() or "").strip()
    if not target:
        return {"ok": True, "action": "skip_no_laptop_wifi", "laptop_ssid": "", "phone_ssid": ""}

    rec = reconnector or (Reconnector(phone.adb) if hasattr(phone, "adb") else None)
    cur_ssid = phone_wifi_ssid(phone)
    if cur_ssid and cur_ssid.lower() == target.lower():
        ip = phone_wifi_ip(phone)
        wifi_serial = ensure_wifi_adb_transport(phone, rec, ip, sleep=sleep) if (rec and ip) else ""
        return {
            "ok": True,
            "action": "already_matched",
            "laptop_ssid": target,
            "phone_ssid": cur_ssid,
            "ip": ip,
            "wifi_serial": wifi_serial,
        }

    saved = phone_saved_wifi_networks(phone)
    matched_saved = find_saved_ssid(target, saved)
    if matched_saved is None:
        log.warning(
            "wifi sync: laptop is on %r, phone is on %r, and %r is not in phone's saved networks",
            target,
            cur_ssid,
            target,
        )
        return {
            "ok": False,
            "action": "not_saved_on_phone",
            "laptop_ssid": target,
            "phone_ssid": cur_ssid,
        }

    if not allow_ui_switch:
        return {
            "ok": False,
            "action": "mismatch_ui_disabled",
            "laptop_ssid": target,
            "phone_ssid": cur_ssid,
        }

    log.warning(
        "wifi sync: laptop is on %r while phone is on %r — moving phone to saved network %r",
        target,
        cur_ssid,
        matched_saved,
    )
    tapped = switch_phone_wifi_via_settings(
        phone,
        matched_saved,
        read_elements=read_elements,
        tap_xy=tap_xy,
        sleep=sleep,
    )
    if not tapped:
        try:
            phone.shell("input keyevent KEYCODE_HOME", timeout=10)
        except Exception:  # noqa: BLE001
            pass
        log.warning("wifi sync: could not find %r in Android Wi-Fi Settings", matched_saved)
        return {
            "ok": False,
            "action": "ssid_not_visible_in_settings",
            "laptop_ssid": target,
            "phone_ssid": cur_ssid,
        }

    # Wait for the phone to associate with the laptop's Wi-Fi and obtain an IP.
    # If the phone was connected over Wi-Fi only, switching SSIDs drops the old IP immediately;
    # use Reconnector (USB or mDNS / :5555) to pick up the phone on its new IP cleanly.
    deadline = clock() + max(3.0, float(wait_s))
    final_ssid = ""
    new_ip = ""
    wifi_serial = ""
    usb_serial = str(getattr(phone, "usb_serial", "") or "")
    configured = str(getattr(phone, "configured_serial", "") or "")
    reg = getattr(phone, "register_transport", None)

    while clock() < deadline:
        sleep(1.5)
        try:
            final_ssid = phone_wifi_ssid(phone)
            new_ip = phone_wifi_ip(phone)
        except Exception:  # noqa: BLE001 - old Wi-Fi IP dropped while switching networks
            final_ssid = ""
            new_ip = ""
            if rec is not None:
                found, new_pool = rec.switch_transport(
                    str(getattr(phone, "serial", "") or ""),
                    configured_serial=configured,
                    usb_serial=usb_serial,
                    pool=getattr(phone, "transports", ()),
                    budget_s=min(6.0, max(2.0, deadline - clock())),
                    cable_fallback=bool(usb_serial),
                )
                if found:
                    old = str(getattr(phone, "serial", "") or "")
                    if found != old:
                        log.warning("adb link switched from %s to %s during wifi sync", old, found)
                    phone.serial = found
                    if callable(reg):
                        for item in new_pool:
                            reg(item)
                    try:
                        final_ssid = phone_wifi_ssid(phone)
                        new_ip = phone_wifi_ip(phone)
                    except Exception:  # noqa: BLE001
                        final_ssid = ""
                        new_ip = ""
        if final_ssid.lower() == matched_saved.lower() and _is_lan_ipv4(new_ip):
            break

    if rec is not None and _is_lan_ipv4(new_ip):
        wifi_serial = ensure_wifi_adb_transport(phone, rec, new_ip, sleep=sleep)
        if wifi_serial and is_wifi_serial(str(getattr(phone, "serial", "") or "")) and phone.serial != wifi_serial:
            log.warning("adb link switched from %s to %s after wifi sync", phone.serial, wifi_serial)
            phone.serial = wifi_serial

    try:
        phone.shell("input keyevent KEYCODE_HOME", timeout=10)
    except Exception:  # noqa: BLE001
        pass

    ok = final_ssid.lower() == matched_saved.lower()
    if ok:
        log.info(
            "wifi sync: phone moved from %r to %r (ip=%s, wifi_serial=%s)",
            cur_ssid,
            final_ssid,
            new_ip or "?",
            wifi_serial or "none",
        )
    else:
        log.warning(
            "wifi sync: phone ended on %r instead of %r (ip=%s)",
            final_ssid or cur_ssid,
            matched_saved,
            new_ip or "?",
        )
    return {
        "ok": ok,
        "action": "switched" if ok else "switch_incomplete",
        "from_ssid": cur_ssid,
        "to_ssid": final_ssid or cur_ssid,
        "laptop_ssid": target,
        "ip": new_ip,
        "wifi_serial": wifi_serial,
    }

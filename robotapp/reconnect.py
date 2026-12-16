"""Finding the phone again after a reboot (PLAN section 9, step 2).

Old-style TCP adb (`adb tcpip 5555`) dies on every reboot: the port setting is not persistent.
Wireless debugging (the Android 11+ kind) is what survives, because Keeper turns it back on at
boot — but its port is random, so the laptop finds it by mDNS:

    adb mdns services
    adb-0953925324001286-5g4Eab   _adb-tls-connect._tcp   192.168.1.8:46841

This module is transport only: it runs `adb connect` and `adb mdns services`, never a shell
command, so it is safe to run while the phone belongs to other scripts.

Order: the configured serial first (works unless the phone rebooted), then mDNS, then the cable
fallback (`adb tcpip 5555` from a USB-connected phone).
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import re
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

log = logging.getLogger("robotapp")

CONNECT_SERVICE = "_adb-tls-connect._tcp"
TCP_SERVICE = "_adb._tcp"
_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


def is_wifi_serial(serial: str) -> bool:
    """True when `serial` is a network/wireless ADB transport (`ip:port` or mDNS TLS)."""
    return bool(serial) and (":" in serial or "_adb-tls-connect" in serial)


def _tcp_5555_candidate(serial: str) -> str:
    """When `serial` is `<host>:<ephemeral_port>`, return `<host>:5555` (standard adb tcpip port)."""
    if not serial or ":" not in serial:
        return ""
    host, _, port = serial.rpartition(":")
    if not host or port == "5555":
        return ""
    return f"{host}:5555"


def parse_devices(output: str) -> dict[str, str]:
    """Parse `adb devices` output into `{serial: state}`."""
    found: dict[str, str] = {}
    for line in (output or "").splitlines()[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("List of") or stripped.startswith("*"):
            continue
        parts = stripped.split()
        if len(parts) >= 2:
            found[parts[0]] = parts[1]
    return found


def parse_devices_long(output: str) -> dict[str, dict[str, str]]:
    """Parse `adb devices -l` into `{serial: {'state': ..., 'model': ..., 'device': ..., 'product': ...}}`."""
    found: dict[str, dict[str, str]] = {}
    for line in (output or "").splitlines()[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("List of") or stripped.startswith("*"):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        meta: dict[str, str] = {"state": parts[1]}
        for tok in parts[2:]:
            if ":" in tok:
                k, _, v = tok.partition(":")
                meta[k.strip()] = v.strip()
        found[parts[0]] = meta
    return found


_FORBIDDEN_SERIAL_TOKENS: tuple[str, ...] = (
    "rrcy1032y6f",
    "sm_s936b",
    "sm-s936b",
    "sm_",
    "sm-",
    "samsung",
    "galaxy",
)
_FORBIDDEN_IPS: frozenset[str] = frozenset({"192.168.1.67"})


def _normalize_model(model: str) -> str:
    return (model or "").strip().lower().replace(" ", "_")


def _is_forbidden_target(target: str) -> bool:
    """True when a serial, mDNS name, or host:port matches the owner's personal Samsung."""
    raw = (target or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if any(tok in low for tok in _FORBIDDEN_SERIAL_TOKENS):
        return True
    host = raw.split(":", 1)[0].strip()
    return host in _FORBIDDEN_IPS


def _is_forbidden_model(model: str) -> bool:
    """True when `model` identifies the owner's personal Samsung or another disallowed device."""
    low = (model or "").strip().lower()
    return any(tok in low for tok in ("sm_", "sm-", "samsung", "galaxy"))


def _is_infinix_model(model: str) -> bool:
    """True when `model` identifies the robot phone (Infinix X6815D)."""
    low = (model or "").strip().lower()
    return "infinix" in low or "x6815" in low


def load_transport_cache(path: Path | None) -> tuple[list[str], str]:
    """Read `(cached_transports, cached_device_model)` from `data/transports.json`."""
    if path is None or not path.is_file():
        return [], ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return [], ""
    if not isinstance(raw, dict):
        return [], ""
    transports = [
        str(x).strip()
        for x in (raw.get("transports") or [])
        if str(x).strip() and not _is_forbidden_target(str(x).strip())
    ]
    model = str(raw.get("device_model") or "").strip()
    if _is_forbidden_model(model):
        # A forbidden model means the cache was written from the owner's Samsung: discard
        # both the model and its transports so a poisoned cache cannot be re-saved or retried.
        return [], ""
    return _dedupe(transports), model


def save_transport_cache(
    path: Path | None,
    transports: Iterable[str],
    *,
    device_model: str = "",
    max_entries: int = 8,
) -> None:
    """Persist verified working transports (most recent first) and device model to `data/transports.json`."""
    if path is None:
        return
    try:
        existing, old_model = load_transport_cache(path)
        clean_inputs = [str(x).strip() for x in transports if str(x).strip() and not _is_forbidden_target(str(x).strip())]
        merged = _dedupe([*clean_inputs, *existing])[:max_entries]
        clean_new = "" if _is_forbidden_model(device_model) else (device_model or "").strip()
        clean_old = "" if _is_forbidden_model(old_model) else old_model
        model = clean_new or clean_old
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"transports": merged, "device_model": model}, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001 - cache write failure must never block ADB
        pass


def _is_private_ipv4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b, c, d = (int(p) for p in parts)
    except ValueError:
        return False
    if not all(0 <= x <= 255 for x in (a, b, c, d)) or d in (0, 255):
        return False
    return a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31 and b != 19)


def _subnet_prefix(serial_or_ip: str) -> str:
    host = (serial_or_ip or "").split(":")[0].strip()
    if _is_private_ipv4(host):
        return ".".join(host.split(".")[:3]) + "."
    return ""


def _arp_lan_hosts(prefix: str = "") -> list[str]:
    """Read local LAN neighbor IPs from `arp -a` (fast, <50 ms)."""
    try:
        done = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=3.0)
    except Exception:  # noqa: BLE001
        return []
    if done.returncode != 0:
        return []
    hosts: list[str] = []
    for line in (done.stdout or "").splitlines():
        if "dynamic" not in line.lower() and "static" not in line.lower():
            continue
        m = _IPV4_RE.search(line)
        if not m:
            continue
        ip = m.group(1)
        if not _is_private_ipv4(ip):
            continue
        if prefix and not ip.startswith(prefix):
            continue
        if ip not in hosts:
            hosts.append(ip)
    return hosts


def _probe_tcp_5555(ips: Iterable[str], *, timeout: float = 0.35, max_workers: int = 48) -> list[str]:
    """Fast parallel TCP connect probe on port 5555 for local LAN IPs."""
    unique_ips = _dedupe(ips)
    if not unique_ips:
        return []

    def _check(ip: str) -> str:
        try:
            with socket.create_connection((ip, 5555), timeout=timeout):
                return f"{ip}:5555"
        except OSError:
            return ""

    open_addrs: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(unique_ips))) as pool:
        for res in pool.map(_check, unique_ips):
            if res:
                open_addrs.append(res)
    return open_addrs


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        s = (item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


@dataclass
class Service:
    name: str
    kind: str
    address: str


def parse_mdns(output: str) -> list[Service]:
    """`adb mdns services` prints a header line, then `name\\tkind\\taddress` rows."""
    services: list[Service] = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split("\t") if part.strip()]
        if len(parts) == 3 and "." in parts[2] and ":" in parts[2]:
            services.append(Service(parts[0], parts[1], parts[2]))
    return services


class Reconnector:
    def __init__(
        self,
        adb_path,
        timeout: float = 10.0,
        *,
        clock=time.monotonic,
        cache_path: Path | None = None,
        lan_scan: bool = False,
        expected_model: str = "",
        allow_shell_verify: bool = False,
    ) -> None:
        self.adb_path = str(adb_path)
        self.timeout = timeout
        self._clock = clock
        self.cache_path = cache_path
        self.lan_scan = bool(lan_scan)
        self.expected_model = (expected_model or "").strip()
        self.allow_shell_verify = bool(allow_shell_verify)

    def _adb(self, *args: str, timeout: float | None = None) -> tuple[int, str]:
        try:
            done = subprocess.run(
                [self.adb_path, *args], capture_output=True, text=True,
                timeout=timeout or self.timeout,
            )
        except subprocess.TimeoutExpired:
            return 124, "timed out"
        except OSError as exc:
            return 1, str(exc)
        return done.returncode, (done.stdout + done.stderr).strip()

    # -- the pieces --------------------------------------------------------------------------------
    def devices(self) -> dict[str, str]:
        """Current `{serial: state}` map from `adb devices` (short timeout so dead hosts never stall)."""
        code, out = self._adb("devices", timeout=min(self.timeout, 4.0))
        return parse_devices(out) if code == 0 else {}

    def devices_long(self) -> dict[str, dict[str, str]]:
        """Transport-only metadata (`state`, `model`, `device`, `product`) from `adb devices -l`."""
        code, out = self._adb("devices", "-l", timeout=min(self.timeout, 4.0))
        return parse_devices_long(out) if code == 0 else {}

    def _matches_this_phone(
        self,
        serial: str,
        usb_serial: str = "",
        expected_model: str = "",
        *,
        long_map: dict[str, dict[str, str]] | None = None,
    ) -> tuple[bool, str]:
        """Verify an ADB transport belongs to THIS robot phone, never Samsung or another model.

        Fails closed unless `adb devices -l` metadata identifies the expected model or an
        identified Infinix X6815D, or `allow_shell_verify` proves the pinned USB serial.
        Missing model metadata never counts as a match.
        """
        if not serial:
            return False, ""
        long_devs = self.devices_long() if long_map is None else long_map
        meta = long_devs.get(serial) or {}
        if meta:
            if meta.get("state") != "device":
                return False, ""
        else:
            # Missing `devices -l` row or metadata: fail closed.
            if _is_forbidden_target(serial):
                return False, ""
            if long_devs:
                return False, ""
            if not (self.allow_shell_verify and usb_serial) or self.devices().get(serial) != "device":
                return False, ""
        model = str(meta.get("model") or "").strip()
        if _is_forbidden_target(serial) or _is_forbidden_model(model):
            return False, model
        _, cached_model = load_transport_cache(self.cache_path)
        exp = (expected_model or self.expected_model or cached_model).strip()
        if exp and model:
            return (_normalize_model(model) == _normalize_model(exp)), model
        if self.allow_shell_verify and usb_serial and (not model or not exp):
            code, out = self._adb("-s", serial, "shell", "getprop", "ro.serialno", timeout=4.0)
            if code == 0 and out.strip():
                return out.strip() == usb_serial, model
        if model:
            if _is_infinix_model(model):
                return True, model
            return False, model
        return False, ""

    def remember(self, serials: Iterable[str], *, device_model: str = "") -> None:
        """Persist verified working transport(s) and model to `cache_path`."""
        if self.cache_path is None or _is_forbidden_model(device_model):
            return
        long_map = self.devices_long()
        valid_wifi: list[str] = []
        model = ""
        for serial in serials:
            if not is_wifi_serial(serial):
                continue
            ok, matched_model = self._matches_this_phone(serial, long_map=long_map)
            if not ok:
                continue
            if serial not in valid_wifi:
                valid_wifi.append(serial)
            clean = matched_model.strip()
            if clean and not _is_forbidden_model(clean) and not model:
                model = clean
        if not valid_wifi:
            return
        clean_device = (device_model or "").strip()
        if not model and clean_device and not _is_forbidden_model(clean_device):
            model = clean_device
        if not model:
            return
        save_transport_cache(self.cache_path, valid_wifi, device_model=model)

    def find_on_lan_5555(
        self,
        configured_serial: str,
        usb_serial: str = "",
        *,
        exclude: Iterable[str] = (),
        budget_s: float = 4.0,
        arp_hosts_fn=_arp_lan_hosts,
        probe_fn=_probe_tcp_5555,
    ) -> list[str]:
        """Fallback when mDNS is asleep: probe local LAN `:5555` hosts and verify identity before keeping."""
        deadline = self._clock() + max(1.5, float(budget_s))
        prefix = _subnet_prefix(configured_serial)
        if not prefix:
            try:
                from .vpn import lan_ip

                prefix = _subnet_prefix(lan_ip())
            except Exception:  # noqa: BLE001
                prefix = ""
        if not prefix:
            return []

        cached_serials, cached_model = load_transport_cache(self.cache_path)
        exp_model = self.expected_model or cached_model

        # Skip IPs known from mDNS or `devices -l` to belong to OTHER/forbidden phones (even when usb_serial == "").
        other_phone_ips: set[str] = set(_FORBIDDEN_IPS)
        inferred_usb = (usb_serial or "").strip()
        if not inferred_usb:
            for cand in (configured_serial, *cached_serials):
                m = re.match(r"^adb-([A-Za-z0-9]+)-", (cand or "").strip())
                if m and not _is_forbidden_target(m.group(1)):
                    inferred_usb = m.group(1)
                    break
        for dev_serial, meta in self.devices_long().items():
            if _is_forbidden_target(dev_serial) or _is_forbidden_model(str(meta.get("model") or "")):
                host = dev_serial.split(":", 1)[0].strip()
                if host:
                    other_phone_ips.add(host)
        for svc in self.mdns_services():
            svc_ip = svc.address.split(":", 1)[0].strip()
            if not svc_ip:
                continue
            if (
                _is_forbidden_target(svc.name)
                or _is_forbidden_target(svc.address)
                or (inferred_usb and inferred_usb not in svc.name)
            ):
                other_phone_ips.add(svc_ip)

        excluded_addrs = set(exclude)
        arp_ips = [ip for ip in arp_hosts_fn(prefix) if ip not in other_phone_ips]
        open_addrs = [a for a in probe_fn(arp_ips, timeout=0.35) if a not in excluded_addrs]
        if not open_addrs and self._clock() < deadline:
            # ARP table may not hold the phone's new DHCP IP yet: fast parallel /24 probe (~1 s).
            tried = set(arp_ips) | other_phone_ips
            rest = [f"{prefix}{i}" for i in range(1, 255) if f"{prefix}{i}" not in tried]
            open_addrs = [a for a in probe_fn(rest, timeout=0.35) if a not in excluded_addrs]

        matched: list[str] = []
        for addr in open_addrs:
            if self._clock() >= deadline:
                break
            if not self.connect(addr, timeout=min(2.5, max(1.0, deadline - self._clock()))):
                continue
            ok, model = self._matches_this_phone(addr, usb_serial=usb_serial, expected_model=exp_model)
            if ok:
                log.info("adb lan scan: verified %s (model=%s)", addr, model or "?")
                matched.append(addr)
                self.remember([addr, *cached_serials], device_model=model)
                break
            log.debug("adb lan scan: disconnecting non-matching device %s (model=%s)", addr, model or "?")
            self.disconnect(addr)
        return matched

    def state_of(self, serial: str) -> str:
        """'device', 'offline', 'unauthorized' or '' (not listed)."""
        if not serial:
            return ""
        return self.devices().get(serial, "")

    def reconnect_offline(self) -> bool:
        """Ask adb to kick `offline` transports (flaky USB or stale Wi-Fi socket)."""
        code, _ = self._adb("reconnect", "offline", timeout=min(self.timeout, 3.0))
        return code == 0

    def disconnect(self, serial: str) -> None:
        if serial and is_wifi_serial(serial):
            self._adb("disconnect", serial, timeout=min(self.timeout, 3.0))

    def connect(self, serial: str, *, timeout: float = 3.0) -> bool:
        """`adb connect`, with a short timeout: a stale Wi-Fi address must not hang the whole job."""
        if not serial or _is_forbidden_target(serial):
            return False
        code, out = self._adb("connect", serial, timeout=min(timeout, self.timeout))
        low = out.lower()
        if code != 0 or "cannot connect" in low or "failed" in low or "timed out" in low or "unable to connect" in low:
            return False
        return self.state_of(serial) == "device"

    def mdns_services(self) -> list[Service]:
        code, out = self._adb("mdns", "services", timeout=min(self.timeout, 4.0))
        return parse_mdns(out) if code == 0 else []

    def ensure_server(self) -> None:
        """`adb mdns` answers nothing until the local mdns daemon is up; a plain command wakes it."""
        self._adb("start-server", timeout=min(self.timeout, 5.0))

    def mdns_candidates(self, usb_serial: str = "") -> list[str]:
        """Ordered mDNS addresses for this phone, including derived `<ip>:5555` fallbacks.

        2026-12-10: after DHCP moved the phone to a new IP, mDNS still advertised the phone's
        new IP on an ephemeral TLS port that refused connections while `<new_ip>:5555` worked.
        """
        services = self.mdns_services()
        ordered = [s for s in services if s.kind == CONNECT_SERVICE] + [
            s for s in services if s.kind == TCP_SERVICE
        ]
        candidates: list[str] = []
        for service in ordered:
            if _is_forbidden_target(service.name) or _is_forbidden_target(service.address):
                continue
            if usb_serial and usb_serial not in service.name:
                continue
            if service.address not in candidates:
                candidates.append(service.address)
            tcp5555 = _tcp_5555_candidate(service.address)
            if tcp5555 and tcp5555 not in candidates:
                candidates.append(tcp5555)
        return candidates

    def tcpip_from_cable(self, configured_serial: str, usb_serial: str = "") -> bool:
        """The cable fallback (PLAN section 9): a USB-connected phone can be told `tcpip 5555`.

        `usb_serial` pins it to the robot phone: without it, a *different* phone on the cable
        (the user's S25+) would be switched to TCP mode by mistake. When `adb devices -l` reports
        models, also refuse Samsung and any model that fails the identity check.
        """
        devs = self.devices()
        long_devs = self.devices_long()
        _, cached_model = load_transport_cache(self.cache_path)
        exp_model = (self.expected_model or cached_model or "").strip()
        usb: list[str] = []
        for serial, state in devs.items():
            if state != "device" or is_wifi_serial(serial):
                continue
            if usb_serial and serial != usb_serial:
                continue
            if not self._matches_this_phone(
                serial, usb_serial=usb_serial, expected_model=exp_model, long_map=long_devs
            )[0]:
                log.warning("adb tcpip_from_cable refused non-matching USB device %s", serial)
                continue
            usb.append(serial)
        if not usb:
            return False
        code, _ = self._adb("-s", usb[0], "tcpip", "5555", timeout=min(self.timeout, 8.0))
        return code == 0

    def discover_transports(
        self,
        configured_serial: str,
        usb_serial: str = "",
        known: Iterable[str] = (),
    ) -> list[str]:
        """Build the pool of known working/candidate transports for THIS phone.

        Already-online transports matching this device come first (zero wait), followed by persisted
        transports from `data/transports.json`, any mDNS entries matching `usb_serial`, and configured
        `:5555` fallbacks. Transport-only: safe before 06:00.
        """
        devs = self.devices()
        long_devs = self.devices_long()
        cached, cached_model = load_transport_cache(self.cache_path)
        exp = (self.expected_model or cached_model or "").strip()
        online: list[str] = []
        known_wifi = _dedupe(
            [
                configured_serial,
                _tcp_5555_candidate(configured_serial),
                *cached,
                *(s for s in known if is_wifi_serial(s)),
            ]
        )

        def _is_this_online(cand: str) -> bool:
            if devs.get(cand) != "device" and (long_devs.get(cand) or {}).get("state") != "device":
                return False
            return self._matches_this_phone(cand, usb_serial=usb_serial, expected_model=exp, long_map=long_devs)[0]

        if usb_serial and _is_this_online(usb_serial):
            online.append(usb_serial)
        for cand in known_wifi:
            if cand not in online and _is_this_online(cand):
                online.append(cand)
        mdns_addrs = self.mdns_candidates(usb_serial=usb_serial)
        for addr in mdns_addrs:
            if addr not in online and _is_this_online(addr):
                online.append(addr)
        for serial, meta in long_devs.items():
            if serial in online or meta.get("state") != "device":
                continue
            if self._matches_this_phone(
                serial, usb_serial=usb_serial, expected_model=exp, long_map=long_devs
            )[0]:
                online.append(serial)
        blocked_online = {
            cand
            for cand in _dedupe([usb_serial, *known_wifi, *mdns_addrs])
            if (devs.get(cand) == "device" or (long_devs.get(cand) or {}).get("state") == "device")
            and not _is_this_online(cand)
        }
        candidates = [
            cand for cand in _dedupe([*online, usb_serial, *known_wifi, *mdns_addrs])
            if cand not in blocked_online
        ]
        return candidates

    # -- the whole thing ---------------------------------------------------------------------------
    def find_phone(
        self,
        configured_serial: str,
        usb_serial: str = "",
        *,
        known: Iterable[str] = (),
        exclude: Iterable[str] = (),
    ) -> list[str]:
        """All the ways the phone can be reached, tried in order. Returns the connected serials.

        Never raises for an unreachable phone: an empty list is the answer "the phone is not
        reachable, plug the cable in".
        """
        excluded = set(exclude)
        connected: list[str] = []
        devs = self.devices()
        cached, _ = load_transport_cache(self.cache_path)

        direct_candidates = _dedupe(
            [
                configured_serial,
                _tcp_5555_candidate(configured_serial),
                *cached,
                *(s for s in known if is_wifi_serial(s)),
            ]
        )
        def _allowed_connected(cand: str, *, newly_connected: bool = False) -> bool:
            long_devs = self.devices_long()
            if self._matches_this_phone(cand, usb_serial=usb_serial, long_map=long_devs)[0]:
                return True
            if newly_connected and is_wifi_serial(cand):
                self.disconnect(cand)
            return False

        for cand in direct_candidates:
            if cand in excluded:
                continue
            if devs.get(cand) == "device" and _allowed_connected(cand):
                connected.append(cand)
                self.remember(connected)
                return connected
        for cand in direct_candidates:
            if cand in excluded:
                continue
            if self.connect(cand) and _allowed_connected(cand, newly_connected=True):
                connected.append(cand)
                self.remember(connected)
                return connected

        self.ensure_server()
        for addr in self.mdns_candidates(usb_serial=usb_serial):
            if addr in excluded or addr in connected:
                continue
            already = devs.get(addr) == "device"
            if already or self.connect(addr):
                if _allowed_connected(addr, newly_connected=not already):
                    connected.append(addr)
        if connected:
            self.remember(connected)
            return connected
        if self.lan_scan:
            lan_found = self.find_on_lan_5555(configured_serial, usb_serial=usb_serial, exclude=excluded)
            if lan_found:
                return lan_found
        return connected

    def switch_transport(
        self,
        failed_serial: str,
        *,
        configured_serial: str = "",
        usb_serial: str = "",
        pool: Iterable[str] = (),
        budget_s: float = 9.0,
        cable_fallback: bool = True,
        expected_model: str = "",
    ) -> tuple[str, list[str]]:
        """Switch away from a failed transport to any live transport of THIS phone within ~`budget_s`.

        Checks already-online transports in `adb devices` FIRST (<1 s), both directions:
        - Wi-Fi failed while USB is online -> immediate switch to USB.
        - USB failed while Wi-Fi (`:5555` or mDNS) is online -> immediate switch to Wi-Fi.
        Never burns 20 s hanging on a dead Wi-Fi IP before trying live alternatives.
        Returns `(chosen_serial_or_empty, updated_pool)`.
        """
        deadline = self._clock() + max(2.0, float(budget_s))
        cached, cached_model = load_transport_cache(self.cache_path)
        exp_model = (expected_model or self.expected_model or cached_model or "").strip()
        ordered_pool = _dedupe(
            [
                usb_serial,
                *pool,
                *cached,
                configured_serial,
                _tcp_5555_candidate(configured_serial),
                failed_serial,
            ]
        )
        other_candidates = [s for s in ordered_pool if s != failed_serial]

        def _allowed(
            cand: str,
            *,
            newly_connected: bool = False,
            long_map: dict[str, dict[str, str]] | None = None,
        ) -> bool:
            long_devs = self.devices_long() if long_map is None else long_map
            ok, model = self._matches_this_phone(
                cand,
                usb_serial=usb_serial,
                expected_model=exp_model,
                long_map=long_devs,
            )
            if ok:
                return True
            log.warning(
                "adb switch_transport refused non-matching transport %s (model=%s, expected=%s)",
                cand,
                model or "?",
                exp_model or usb_serial or "?",
            )
            if newly_connected and is_wifi_serial(cand):
                self.disconnect(cand)
            return False

        def _is_mdns_alias(cand: str) -> bool:
            low = (cand or "").strip().lower()
            return low.endswith(("._adb-tls-connect._tcp", "._adb._tcp")) or "._adb-tls-connect." in low

        def _is_confirmed_foreign(cand: str, long_map: dict[str, dict[str, str]]) -> bool:
            if _is_forbidden_target(cand):
                return True
            meta = long_map.get(cand)
            if not meta:
                return False
            model = (meta.get("model") or "").strip()
            if _is_forbidden_model(model):
                return True
            if exp_model and model and _normalize_model(model) != _normalize_model(exp_model):
                return True
            if meta.get("state") == "device":
                ok, _ = self._matches_this_phone(
                    cand,
                    usb_serial=usb_serial,
                    expected_model=exp_model,
                    long_map=long_map,
                )
                return not ok
            return False

        # 1. Instant fast-path: any alternative transport already listed as "device".
        devs = self.devices()
        if not devs and self._clock() < deadline:
            self.ensure_server()
            devs = self.devices()
        long_devs = self.devices_long()
        for cand in other_candidates:
            if devs.get(cand) == "device" and _allowed(cand, long_map=long_devs):
                self.remember([cand])
                return cand, _dedupe([cand, *ordered_pool])

        # 1b. [NFP] 2026-12-14: Wireless debugging came back on a NEW ip:port that no pool, cache or mDNS list held,
        # while `adb devices -l` already showed it as "device". Take an online Wi-Fi transport that is THIS model.
        for serial, meta in long_devs.items():
            if (
                serial != failed_serial
                and is_wifi_serial(serial)
                and meta.get("state") == "device"
                and self._matches_this_phone(
                    serial, usb_serial=usb_serial, expected_model=exp_model, long_map=long_devs
                )[0]
            ):
                self.remember([serial])
                return serial, _dedupe([serial, *ordered_pool])

        # 2. If any known transport (or failed_serial) is "offline", poke adb once and re-check.
        if (any(devs.get(c) == "offline" for c in ordered_pool) or _is_mdns_alias(failed_serial)) and self._clock() < deadline:
            self.reconnect_offline()
            devs = self.devices()
            long_devs = self.devices_long()
            for cand in (*other_candidates, failed_serial):
                if cand and devs.get(cand) == "device" and _allowed(cand, long_map=long_devs):
                    self.remember([cand])
                    return cand, _dedupe([cand, *ordered_pool])
            for serial, meta in long_devs.items():
                if (
                    is_wifi_serial(serial)
                    and meta.get("state") == "device"
                    and self._matches_this_phone(
                        serial, usb_serial=usb_serial, expected_model=exp_model, long_map=long_devs
                    )[0]
                ):
                    self.remember([serial])
                    return serial, _dedupe([serial, *ordered_pool])

        # 3. Fast connect on known Wi-Fi alternatives (excluding the one that just died).
        for cand in other_candidates:
            if self._clock() >= deadline:
                break
            if not is_wifi_serial(cand) or _is_mdns_alias(cand):
                continue
            if _is_confirmed_foreign(cand, long_devs):
                continue
            rem = max(1.0, min(2.5, deadline - self._clock()))
            if self.connect(cand, timeout=rem) and _allowed(cand, newly_connected=True):
                self.remember([cand])
                return cand, _dedupe([cand, *ordered_pool])

        # 4. mDNS discovery for this phone (catches DHCP IP shifts + TLS port changes + `:5555`).
        forbidden_ips: set[str] = set(_FORBIDDEN_IPS)
        if self._clock() < deadline:
            devs = self.devices()
            long_devs = self.devices_long()
            forbidden_ips |= {
                s.split(":")[0]
                for s in long_devs
                if is_wifi_serial(s) and ":" in s and _is_confirmed_foreign(s, long_devs)
            }
            mdns_addrs = self.mdns_candidates(usb_serial=usb_serial)
            for addr in mdns_addrs:
                if addr == failed_serial or addr.split(":")[0] in forbidden_ips:
                    continue
                if devs.get(addr) == "device":
                    if _allowed(addr, long_map=long_devs):
                        self.remember([addr])
                        return addr, _dedupe([addr, *ordered_pool])
                    forbidden_ips.add(addr.split(":")[0])
            for addr in mdns_addrs:
                if self._clock() >= deadline:
                    break
                if addr == failed_serial or addr in other_candidates or addr.split(":")[0] in forbidden_ips:
                    continue
                rem = max(1.0, min(2.5, deadline - self._clock()))
                already = devs.get(addr) == "device"
                if not already and not self.connect(addr, timeout=rem):
                    continue
                if _allowed(addr, newly_connected=not already):
                    self.remember([addr])
                    return addr, _dedupe([addr, *ordered_pool])
                forbidden_ips.add(addr.split(":")[0])

        # 4b. Fast LAN `:5555` fallback if mDNS slept and DHCP moved the phone's IP.
        if self.lan_scan and self._clock() < deadline:
            lan_found = self.find_on_lan_5555(
                configured_serial or failed_serial,
                usb_serial=usb_serial,
                exclude={failed_serial, *(f"{ip}:5555" for ip in forbidden_ips)},
                budget_s=max(1.5, deadline - self._clock()),
            )
            if lan_found and _allowed(lan_found[0], newly_connected=True):
                return lan_found[0], _dedupe([lan_found[0], *ordered_pool])

        # 5. Last resort within budget: quick bounce of failed Wi-Fi serial, or re-check USB/cable.
        if self._clock() < deadline and is_wifi_serial(failed_serial):
            if _is_mdns_alias(failed_serial):
                self.reconnect_offline()
                devs = self.devices()
                long_devs = self.devices_long()
                if devs.get(failed_serial) == "device" and _allowed(failed_serial, long_map=long_devs):
                    self.remember([failed_serial])
                    return failed_serial, _dedupe([failed_serial, *ordered_pool])
            else:
                self.disconnect(failed_serial)
                rem = max(1.0, min(2.5, deadline - self._clock()))
                if self.connect(failed_serial, timeout=rem) and _allowed(failed_serial, newly_connected=True):
                    self.remember([failed_serial])
                    return failed_serial, _dedupe([failed_serial, *ordered_pool])

        if self._clock() < deadline and cable_fallback:
            devs = self.devices()
            long_devs = self.devices_long()
            if usb_serial and devs.get(usb_serial) == "device" and _allowed(usb_serial, long_map=long_devs):
                return usb_serial, _dedupe([usb_serial, *ordered_pool])
            if self.tcpip_from_cable(configured_serial, usb_serial=usb_serial):
                for cand in _dedupe([configured_serial, _tcp_5555_candidate(configured_serial), *other_candidates]):
                    if self._clock() >= deadline:
                        break
                    if (
                        is_wifi_serial(cand)
                        and self.connect(cand, timeout=max(1.0, min(2.5, deadline - self._clock())))
                        and _allowed(cand, newly_connected=True)
                    ):
                        self.remember([cand])
                        return cand, _dedupe([cand, *ordered_pool])

        return "", ordered_pool

    def reconnect(
        self,
        configured_serial: str,
        cable_fallback: bool = True,
        usb_serial: str = "",
        *,
        known: Iterable[str] = (),
    ) -> str:
        """One serial, or an empty string. Tries everything, including the cable.

        The robot phone on USB comes first when it is there: the cable works whatever network this
        laptop is on, and a Wi-Fi address from the *home* network would otherwise hang for seconds.
        """
        if usb_serial and self.state_of(usb_serial) == "device":
            long_devs = self.devices_long()
            if self._matches_this_phone(
                usb_serial, usb_serial=usb_serial, long_map=long_devs
            )[0]:
                return usb_serial
            log.warning("adb reconnect refused non-matching USB transport %s", usb_serial)
        connected = self.find_phone(configured_serial, usb_serial=usb_serial, known=known)
        if connected:
            return connected[0]
        if cable_fallback and self.tcpip_from_cable(configured_serial, usb_serial=usb_serial):
            for candidate in _dedupe(
                [
                    configured_serial,
                    _tcp_5555_candidate(configured_serial),
                    *(s for s in known if is_wifi_serial(s)),
                    *self.mdns_candidates(usb_serial=usb_serial),
                ]
            ):
                if candidate and self.connect(candidate):
                    long_devs = self.devices_long()
                    if self._matches_this_phone(candidate, usb_serial=usb_serial, long_map=long_devs)[0]:
                        return candidate
                    self.disconnect(candidate)
        return ""


_DEFAULT_RECONNECT = Reconnector.reconnect

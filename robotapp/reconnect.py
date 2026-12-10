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

import logging
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Iterable

log = logging.getLogger("robotapp")

CONNECT_SERVICE = "_adb-tls-connect._tcp"
TCP_SERVICE = "_adb._tcp"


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
    def __init__(self, adb_path, timeout: float = 10.0, *, clock=time.monotonic) -> None:
        self.adb_path = str(adb_path)
        self.timeout = timeout
        self._clock = clock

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
        if not serial:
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
        (the user's S25+) would be switched to TCP mode by mistake.
        """
        devs = self.devices()
        usb = [
            serial
            for serial, state in devs.items()
            if state == "device"
            and not is_wifi_serial(serial)
            and (not usb_serial or serial == usb_serial)
        ]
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

        Already-online transports come first (zero wait), followed by any mDNS entries matching
        `usb_serial` and configured `:5555` fallbacks. Transport-only: safe before 06:00.
        """
        devs = self.devices()
        online: list[str] = []
        known_wifi = _dedupe(
            [
                configured_serial,
                _tcp_5555_candidate(configured_serial),
                *(s for s in known if is_wifi_serial(s)),
            ]
        )
        if usb_serial and devs.get(usb_serial) == "device":
            online.append(usb_serial)
        for cand in known_wifi:
            if devs.get(cand) == "device" and cand not in online:
                online.append(cand)
        mdns_addrs = self.mdns_candidates(usb_serial=usb_serial)
        for addr in mdns_addrs:
            if devs.get(addr) == "device" and addr not in online:
                online.append(addr)
        candidates = _dedupe([*online, usb_serial, *known_wifi, *mdns_addrs])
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

        direct_candidates = _dedupe(
            [
                configured_serial,
                _tcp_5555_candidate(configured_serial),
                *(s for s in known if is_wifi_serial(s)),
            ]
        )
        for cand in direct_candidates:
            if cand in excluded:
                continue
            if devs.get(cand) == "device":
                connected.append(cand)
                return connected
        for cand in direct_candidates:
            if cand in excluded:
                continue
            if self.connect(cand):
                connected.append(cand)
                return connected

        self.ensure_server()
        for addr in self.mdns_candidates(usb_serial=usb_serial):
            if addr in excluded or addr in connected:
                continue
            if devs.get(addr) == "device" or self.connect(addr):
                connected.append(addr)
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
    ) -> tuple[str, list[str]]:
        """Switch away from a failed transport to any live transport of THIS phone within ~`budget_s`.

        Checks already-online transports in `adb devices` FIRST (<1 s), both directions:
        - Wi-Fi failed while USB is online -> immediate switch to USB.
        - USB failed while Wi-Fi (`:5555` or mDNS) is online -> immediate switch to Wi-Fi.
        Never burns 20 s hanging on a dead Wi-Fi IP before trying live alternatives.
        Returns `(chosen_serial_or_empty, updated_pool)`.
        """
        deadline = self._clock() + max(2.0, float(budget_s))
        ordered_pool = _dedupe(
            [
                usb_serial,
                *pool,
                configured_serial,
                _tcp_5555_candidate(configured_serial),
                failed_serial,
            ]
        )
        other_candidates = [s for s in ordered_pool if s != failed_serial]

        # 1. Instant fast-path: any alternative transport already listed as "device".
        devs = self.devices()
        for cand in other_candidates:
            if devs.get(cand) == "device":
                return cand, _dedupe([cand, *ordered_pool])

        # 2. If any known transport (or failed_serial) is "offline", poke adb once and re-check.
        if any(devs.get(c) == "offline" for c in ordered_pool) and self._clock() < deadline:
            self.reconnect_offline()
            devs = self.devices()
            for cand in other_candidates:
                if devs.get(cand) == "device":
                    return cand, _dedupe([cand, *ordered_pool])

        # 3. Fast connect on known Wi-Fi alternatives (excluding the one that just died).
        for cand in other_candidates:
            if self._clock() >= deadline:
                break
            if not is_wifi_serial(cand):
                continue
            rem = max(1.0, min(2.5, deadline - self._clock()))
            if self.connect(cand, timeout=rem):
                return cand, _dedupe([cand, *ordered_pool])

        # 4. mDNS discovery for this phone (catches DHCP IP shifts + TLS port changes + `:5555`).
        if self._clock() < deadline:
            mdns_addrs = self.mdns_candidates(usb_serial=usb_serial)
            for addr in mdns_addrs:
                if addr not in ordered_pool:
                    ordered_pool.append(addr)
                if addr == failed_serial:
                    continue
                if devs.get(addr) == "device":
                    return addr, _dedupe([addr, *ordered_pool])
            for addr in mdns_addrs:
                if self._clock() >= deadline:
                    break
                if addr == failed_serial or addr in other_candidates:
                    continue
                rem = max(1.0, min(2.5, deadline - self._clock()))
                if self.connect(addr, timeout=rem):
                    return addr, _dedupe([addr, *ordered_pool])

        # 5. Last resort within budget: quick bounce of failed Wi-Fi serial, or re-check USB/cable.
        if self._clock() < deadline and is_wifi_serial(failed_serial):
            self.disconnect(failed_serial)
            rem = max(1.0, min(2.5, deadline - self._clock()))
            if self.connect(failed_serial, timeout=rem):
                return failed_serial, _dedupe([failed_serial, *ordered_pool])

        if self._clock() < deadline and cable_fallback:
            devs = self.devices()
            if usb_serial and devs.get(usb_serial) == "device":
                return usb_serial, _dedupe([usb_serial, *ordered_pool])
            if self.tcpip_from_cable(configured_serial, usb_serial=usb_serial):
                for cand in _dedupe([configured_serial, _tcp_5555_candidate(configured_serial), *other_candidates]):
                    if self._clock() >= deadline:
                        break
                    if is_wifi_serial(cand) and self.connect(cand, timeout=max(1.0, min(2.5, deadline - self._clock()))):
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
            return usb_serial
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
                    return candidate
        return ""


_DEFAULT_RECONNECT = Reconnector.reconnect

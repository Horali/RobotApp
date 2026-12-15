"""Tests for 2026-12-10 Section 1: resilient multi-transport ADB switching, passwordless Wi-Fi sync,
and 2-minute all-transports-lost clean sitting stop without force-stopping uploads in flight."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod, cli, sitting as sm, wifi_sync
from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.config import Settings
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.g2g import G2GSitting
from robotapp.journal import Journal
from robotapp.post.base import POSTED, UNSURE, PostResult
from robotapp.reconnect import Reconnector
from robotapp.sitting import Sitting
from robotapp.ui import Element


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def test_wifi_lost_with_usb_up_switches_within_10s_and_logs(monkeypatch, caplog) -> None:
    clock = _FakeClock(100.0)
    calls: list[list[str]] = []

    def fake_run(cmd, capture_output=True, text=False, timeout=None, **kw):
        calls.append(list(cmd))
        args = cmd[1:]
        if args == ["devices"]:
            clock.advance(0.1)
            out = "List of devices attached\n0953925324001286\tdevice\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        if args == ["devices", "-l"]:
            clock.advance(0.1)
            out = (
                "List of devices attached\n"
                "0953925324001286 device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D\n"
            )
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        if args[:2] == ["-s", "192.168.1.52:5555"]:
            clock.advance(0.2)
            err = "adb.exe: device '192.168.1.52:5555' not found"
            return SimpleNamespace(returncode=1, stdout="" if text else b"", stderr=err if text else err.encode())
        if args[:2] == ["-s", "0953925324001286"]:
            clock.advance(0.1)
            out = "0\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        return SimpleNamespace(returncode=1, stdout="" if text else b"", stderr="failed" if text else b"failed")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    monkeypatch.setattr("robotapp.reconnect.subprocess.run", fake_run)

    phone = AdbPhone(
        Path("adb"),
        "192.168.1.52:5555",
        guard=SimpleNamespace(check=lambda _: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:5555",
        clock=clock,
        sleep=clock.sleep,
    )
    caplog.set_level(logging.INFO, logger="robotapp")
    t0 = clock()
    assert phone.shell("am get-current-user").strip() == "0"
    elapsed = clock() - t0

    assert phone.serial == "0953925324001286"
    assert elapsed < 10.0
    assert not any("connect" in c for c in calls)  # never hung on dead Wi-Fi before switching to live USB
    assert any("adb link switched from 192.168.1.52:5555 to 0953925324001286" in rec.message for rec in caplog.records)


def test_usb_lost_with_wifi_up_switches_within_10s_and_logs(monkeypatch, caplog) -> None:
    clock = _FakeClock(200.0)

    def fake_run(cmd, capture_output=True, text=False, timeout=None, **kw):
        args = cmd[1:]
        if args == ["devices"]:
            clock.advance(0.1)
            out = "List of devices attached\n192.168.1.8:5555\tdevice\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        if args == ["devices", "-l"]:
            clock.advance(0.1)
            out = (
                "List of devices attached\n"
                "192.168.1.8:5555 device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D\n"
            )
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        if args[:2] == ["-s", "0953925324001286"]:
            clock.advance(0.2)
            err = "error: closed"
            return SimpleNamespace(returncode=1, stdout="" if text else b"", stderr=err if text else err.encode())
        if args[:2] == ["-s", "192.168.1.8:5555"]:
            clock.advance(0.1)
            out = "12\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        return SimpleNamespace(returncode=1, stdout="" if text else b"", stderr="failed" if text else b"failed")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    monkeypatch.setattr("robotapp.reconnect.subprocess.run", fake_run)

    phone = AdbPhone(
        Path("adb"),
        "0953925324001286",
        guard=SimpleNamespace(check=lambda _: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:5555",
        transports=("192.168.1.8:5555",),
        clock=clock,
        sleep=clock.sleep,
    )
    caplog.set_level(logging.INFO, logger="robotapp")
    t0 = clock()
    assert phone.shell("am get-current-user").strip() == "12"
    elapsed = clock() - t0

    assert phone.serial == "192.168.1.8:5555"
    assert elapsed < 10.0
    assert any("adb link switched from 0953925324001286 to 192.168.1.8:5555" in rec.message for rec in caplog.records)


def test_mdns_dead_tls_port_derives_new_dhcp_ip_5555(monkeypatch) -> None:
    """2026-12-10 live failure: mDNS advertised 192.168.1.8:38763 (refused) while 192.168.1.8:5555 worked."""
    connected: set[str] = set()

    def fake_run(cmd, capture_output=True, text=True, timeout=None, **kw):
        args = cmd[1:]
        if args == ["devices"]:
            lines = ["List of devices attached"] + [f"{s}\tdevice" for s in sorted(connected)]
            return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
        if args == ["devices", "-l"]:
            lines = ["List of devices attached"] + [
                f"{s} device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D"
                for s in sorted(connected)
            ]
            return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
        if args == ["start-server"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args == ["mdns", "services"]:
            out = (
                "List of discovered mdns services\n"
                "adb-0953925324001286-5g4Eab\t_adb-tls-connect._tcp\t192.168.1.8:38763\n"
            )
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        if args[:1] == ["connect"]:
            target = args[1]
            if target == "192.168.1.8:5555":
                connected.add(target)
                return SimpleNamespace(returncode=0, stdout=f"connected to {target}", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr=f"cannot connect to {target}")
        return SimpleNamespace(returncode=1, stdout="", stderr="unknown")

    monkeypatch.setattr("robotapp.reconnect.subprocess.run", fake_run)
    rec = Reconnector(Path("adb"))
    found = rec.reconnect("192.168.1.52:5555", usb_serial="0953925324001286")
    assert found == "192.168.1.8:5555"


def test_wifi_sync_moves_phone_to_laptop_saved_network_without_password() -> None:
    clock = _FakeClock(0.0)
    state = {"ssid": "Kos gk atas", "ip": "192.168.1.8", "tapped": [], "tcpip": False, "connected": set()}

    class _SyncPhone(FakePhone):
        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.serial = "0953925324001286"
            self.usb_serial = "0953925324001286"
            self.configured_serial = "192.168.1.52:5555"
            self.transports = ["0953925324001286", "192.168.1.52:5555"]

        def register_transport(self, s: str) -> None:
            if s and s not in self.transports:
                self.transports.append(s)

        def shell(self, command: str, timeout: int = 60) -> str:
            self.commands.append(command)
            if command == "cmd wifi status":
                return f'Wifi is connected to "{state["ssid"]}"\nWifiInfo: SSID: "{state["ssid"]}", IP: /{state["ip"]}\n'
            if command == "cmd wifi list-networks":
                return (
                    "Network Id      SSID                         Security type\n"
                    "81              Kos gk atas                  wpa2-psk\n"
                    "102             Pribadi                      wpa2-psk\n"
                )
            if command == "ip -o -4 addr show wlan0":
                return f"33: wlan0    inet {state['ip']}/24 brd 192.168.1.255 scope global dynamic wlan0\n"
            return ""

    phone = _SyncPhone()

    class _FakeRec(Reconnector):
        def __init__(self) -> None:
            super().__init__(Path("adb"), clock=clock)

        def state_of(self, serial: str) -> str:
            if serial == "0953925324001286" or serial in state["connected"]:
                return "device"
            return ""

        def tcpip_from_cable(self, configured_serial: str, usb_serial: str = "") -> bool:
            state["tcpip"] = True
            return True

        def connect(self, serial: str, *, timeout: float = 3.0) -> bool:
            if serial == "192.168.1.52:5555" and state["tcpip"]:
                state["connected"].add(serial)
                return True
            return False

    netsh_out = (
        "There is 1 interface on the system:\n"
        "    Name                   : Wi-Fi\n"
        "    State                  : connected\n"
        "    SSID                   : Pribadi\n"
        "    BSSID                  : aa:bb:cc:dd:ee:ff\n"
    )
    assert wifi_sync.parse_netsh_ssid(netsh_out) == "Pribadi"

    def fake_elements() -> list[Element]:
        return [
            Element(text="Wi-Fi", bounds=(40, 60, 240, 120)),
            Element(text="Kos gk atas", bounds=(60, 320, 800, 400)),
            Element(text="Pribadi", bounds=(60, 520, 800, 600), clickable=True),
        ]

    def fake_tap(x: int, y: int) -> None:
        state["tapped"].append((x, y))
        state["ssid"] = "Pribadi"
        state["ip"] = "192.168.1.52"

    res = wifi_sync.sync_phone_wifi_to_laptop(
        phone,
        reconnector=_FakeRec(),
        laptop_ssid_fn=lambda: wifi_sync.parse_netsh_ssid(netsh_out),
        read_elements=fake_elements,
        tap_xy=fake_tap,
        sleep=clock.sleep,
        clock=clock,
    )

    assert res["ok"] is True
    assert res["action"] == "switched"
    assert res["from_ssid"] == "Kos gk atas"
    assert res["to_ssid"] == "Pribadi"
    assert res["wifi_serial"] == "192.168.1.52:5555"
    assert state["tcpip"] is True
    assert "192.168.1.52:5555" in phone.transports
    assert "am start -a android.settings.WIFI_SETTINGS" in phone.commands
    assert "input keyevent KEYCODE_HOME" in phone.commands
    assert not any("add-suggestion" in c or "passphrase" in c for c in phone.commands)


def test_both_transports_lost_for_2_minutes_stops_sitting_cleanly_without_force_stop(tmp_path, monkeypatch) -> None:
    clock = _FakeClock(1000.0)
    force_stopped: list[tuple[str, int]] = []

    def always_dead(cmd, capture_output=True, text=False, timeout=None, **kw):
        args = cmd[1:]
        if args == ["devices"]:
            out = "List of devices attached\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        if args == ["devices", "-l"]:
            out = "List of devices attached\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        if args == ["mdns", "services"]:
            out = "List of discovered mdns services\n"
            return SimpleNamespace(returncode=0, stdout=out if text else out.encode(), stderr="" if text else b"")
        err = "adb.exe: device '192.168.1.52:5555' not found"
        return SimpleNamespace(returncode=1, stdout="" if text else b"", stderr=err if text else err.encode())

    monkeypatch.setattr(adb_mod.subprocess, "run", always_dead)
    monkeypatch.setattr("robotapp.reconnect.subprocess.run", always_dead)

    phone = AdbPhone(
        Path("adb"),
        "192.168.1.52:5555",
        guard=SimpleNamespace(check=lambda _: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:5555",
        link_dead_limit_s=120.0,
        clock=clock,
        sleep=clock.sleep,
    )
    monkeypatch.setattr(phone, "force_stop", lambda pkg, user=0: force_stopped.append((pkg, user)) or "")

    # First drop starts the 2-minute dead timer (not exceeded yet).
    with pytest.raises(adb_mod.AdbError) as first_exc:
        phone.shell("am get-current-user")
    assert not isinstance(first_exc.value, AdbLinkLostError)
    assert phone.link_dead_exceeded() is False

    # After 125 seconds with no working transport, AdbPhone raises AdbLinkLostError.
    clock.advance(125.0)
    assert phone.link_dead_exceeded() is True
    with pytest.raises(AdbLinkLostError):
        phone.shell("am get-current-user")

    # Sitting with a post already pressed (upload in flight): stops cleanly with phone-scope alert
    # and MUST NOT force-stop the app!
    journal = Journal(tmp_path / "robot.db")
    sitting = Sitting.from_json(
        {
            "proto": 1,
            "job_id": "j-dead-link",
            "brand": "timmy",
            "user": 12,
            "posts": [
                {"upload_id": "u1", "platform": "tiktok", "video": str(tmp_path / "missing.mp4")},
                {"upload_id": "u2", "platform": "youtube", "video": str(tmp_path / "missing.mp4")},
            ],
        }
    )

    class _PressedThenDeadPoster:
        def __init__(self, phone, screen, journal, job_id, **kw):
            self.journal = journal
            self.job_id = job_id

        def post(self, spec, dry_run=False):
            # Simulate Post already pressed in journal before all transports die.
            self.journal.claim_press(self.job_id, spec.upload_id, spec.platform)
            raise AdbLinkLostError(["adb", "-s", "x", "shell"], 1, "device not found", dead_s=125.0)

    monkeypatch.setattr(sm, "TikTokPoster", _PressedThenDeadPoster)
    monkeypatch.setattr(sm, "post_allowed", lambda: True)
    monkeypatch.setattr(sm, "check_network_mode_for_platforms", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(sm, "wake_screen_stealth", lambda *a, **k: None)
    monkeypatch.setattr(sm, "restore_screen_timeout", lambda *a, **k: None)

    # First make Guard 0 pass before post 1 starts, then let post 1 hit AdbLinkLostError.
    phone._link_lost_since = None
    events: list[dict] = []
    with pytest.raises(NonRecoverableStop) as stop_info:
        sm.run(sitting, phone, FakeScreen(), journal, chameleon=None, emit=events.append)

    assert stop_info.value.scope == "phone"
    assert stop_info.value.kind == "adb_lost"
    assert force_stopped == []  # NEVER force-stop an app with an upload in flight
    assert any(e.get("t") == "done" and e.get("post") == "u1" and e.get("outcome") == UNSURE for e in events)
    assert any(e.get("t") == "needs" and e.get("scope") == "phone" and e.get("stop_kind") == "adb_lost" for e in events)


def test_hold_stops_cleanly_after_2_minutes_offline_without_force_stop(tmp_path) -> None:
    clock = _FakeClock(0.0)
    events: list[dict] = []

    class _OfflinePhone:
        def online(self) -> bool:
            return False

        def link_dead_seconds(self) -> float:
            return 0.0

        def link_dead_exceeded(self) -> bool:
            return False

    sitting = Sitting.from_json(
        {
            "proto": 1,
            "job_id": "j-hold-dead",
            "brand": "timmy",
            "user": 12,
            "posts": [],
            "hold": {"release_file": str(tmp_path / "never.release"), "max_minutes": 10},
        }
    )
    with pytest.raises(NonRecoverableStop) as stop_info:
        sm.hold(
            sitting,
            events.append,
            clock=clock,
            sleep=clock.sleep,
            beat_s=30.0,
            phone=_OfflinePhone(),
            link_dead_limit_s=120.0,
        )
    assert stop_info.value.scope == "phone"
    assert stop_info.value.kind == "adb_lost"
    assert clock() == 120.0
    assert any(e.get("t") == "needs" and e.get("scope") == "phone" and e.get("stop_kind") == "adb_lost" for e in events)


def test_g2g_finally_never_force_stops_pressed_app_on_needs_human(tmp_path, monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    stopped: list[tuple[str, int]] = []
    monkeypatch.setattr(phone, "force_stop", lambda pkg, user=0: stopped.append((pkg, user)) or "")

    journal = Journal(tmp_path / "robot.db")
    sitting = Sitting.from_json(
        {
            "proto": 1,
            "job_id": "g2g-press-dead",
            "brand": "G2G",
            "user": 0,
            "posts": [{"upload_id": "yt1", "platform": "youtube", "video": str(tmp_path / "missing.mp4")}],
        }
    )

    from robotapp import leakcheck

    monkeypatch.setattr(leakcheck, "check_g2g", lambda *a, **k: leakcheck.LeakResult(ok=True, ip="1.2.3.4", loc="ID"))

    def fake_run(sit, *a, **k):
        journal.claim_press(sit.job_id, "yt1", "youtube")
        raise NonRecoverableStop("adb lost", scope="phone", kind="adb_lost")

    monkeypatch.setattr(sm, "run", fake_run)

    with pytest.raises(NonRecoverableStop):
        G2GSitting(phone, FakeScreen(), journal, chameleon=None).run(sitting)

    # YouTube was already pressed in the journal, so G2GSitting.finally MUST NOT force-stop it!
    assert ("com.google.android.youtube", 0) not in stopped


def test_cli_build_applies_transport_pool_and_wifi_sync(monkeypatch, tmp_path) -> None:
    synced: list[bool] = []
    monkeypatch.setattr(
        cli,
        "resolve_transports",
        lambda settings, emit_event=True: ("192.168.1.8:5555", ["0953925324001286", "192.168.1.8:5555"]),
    )
    monkeypatch.setattr(AdbPhone, "sync_wifi_if_needed", lambda self, **kw: synced.append(True) or {"ok": True})

    args = SimpleNamespace(fake=False, json=True)
    settings = Settings(
        adb=Path("adb"),
        serial="192.168.1.52:5555",
        usb_serial="0953925324001286",
        data_dir=tmp_path,
    )
    phone, serial = cli.build(args, settings)
    assert serial == "192.168.1.8:5555"
    assert "0953925324001286" in phone.transports
    assert "192.168.1.8:5555" in phone.transports
    assert synced == [True]


def test_lan_scan_finds_dhcp_shifted_infinix_skips_samsung_and_persists_cache(tmp_path, monkeypatch) -> None:
    """When mDNS sleeps (only Samsung S25+ advertises), LAN :5555 scan finds Infinix & caches it."""
    connected: set[str] = set()
    disconnected: list[str] = []

    def fake_run(cmd, capture_output=True, text=True, timeout=None, **kw):
        args = cmd[1:]
        if args == ["devices"]:
            lines = ["List of devices attached"] + [f"{s}\tdevice" for s in sorted(connected)]
            return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
        if args == ["devices", "-l"]:
            lines = ["List of devices attached"]
            for s in sorted(connected):
                if s.startswith("192.168.1.8:"):
                    lines.append(f"{s} device product:X6815D-GL model:Infinix_X6815D device:Infinix-X6815D")
                elif s.startswith("192.168.1.99:"):
                    lines.append(f"{s} device product:e3q model:SM_S936B device:e3q")
            return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
        if args == ["mdns", "services"]:
            out = (
                "List of discovered mdns services\n"
                "adb-RRCY1032Y6F-Wj1Car\t_adb-tls-connect._tcp\t192.168.1.17:41739\n"
            )
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        if args[:1] == ["connect"]:
            target = args[1]
            if target in ("192.168.1.8:5555", "192.168.1.99:5555"):
                connected.add(target)
                return SimpleNamespace(returncode=0, stdout=f"connected to {target}", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr=f"cannot connect to {target}")
        if args[:1] == ["disconnect"]:
            target = args[1]
            connected.discard(target)
            disconnected.append(target)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("robotapp.reconnect.subprocess.run", fake_run)
    cache = tmp_path / "transports.json"
    rec = Reconnector(Path("adb"), cache_path=cache, lan_scan=True)
    found = rec.find_on_lan_5555(
        "192.168.1.52:5555",
        usb_serial="0953925324001286",
        arp_hosts_fn=lambda prefix: ["192.168.1.17", "192.168.1.99", "192.168.1.8"],
        probe_fn=lambda ips, timeout=0.35: [f"{ip}:5555" for ip in ips if ip in ("192.168.1.99", "192.168.1.8")],
    )
    assert found == ["192.168.1.8:5555"]
    assert "192.168.1.99:5555" in disconnected  # Samsung rejected & disconnected
    assert "192.168.1.17:5555" not in connected  # S25+ IP from mDNS never even probed
    from robotapp.reconnect import load_transport_cache

    cached_serials, cached_model = load_transport_cache(cache)
    assert "192.168.1.8:5555" in cached_serials
    assert cached_model == "Infinix_X6815D"


def test_sync_wifi_if_needed_returns_phone_offline_without_spurious_wifi_checks(monkeypatch) -> None:
    phone = AdbPhone(
        Path("adb"),
        "192.168.1.52:5555",
        guard=SimpleNamespace(check=lambda _: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:5555",
    )
    monkeypatch.setattr(phone, "online", lambda: False)
    shell_called: list[str] = []
    monkeypatch.setattr(phone, "shell", lambda cmd, timeout=60: shell_called.append(cmd) or "")
    res = phone.sync_wifi_if_needed()
    assert res["ok"] is False
    assert res["action"] == "phone_offline"
    assert shell_called == []


"""2026-12-01: the Wi-Fi adb link dropped mid-sitting. One reconnect and one retry, never more."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

from robotapp import adb as adb_mod
from robotapp.adb import AdbPhone, AdbError, _link_lost


def test_link_lost_words():
    assert _link_lost("adb.exe: device offline")
    assert _link_lost("adb: device '192.168.1.52:5555' not found")
    assert _link_lost("error: closed")
    assert _link_lost("adb.exe: no devices/emulators found")
    assert not _link_lost("Exception occurred while executing")


def _phone(monkeypatch, outcomes, relink=True):
    calls = []

    def run(cmd, capture_output=True, timeout=None):
        calls.append(cmd)
        code, err = outcomes.pop(0)
        return SimpleNamespace(returncode=code, stdout=b"ok" if code == 0 else b"", stderr=err.encode())
    monkeypatch.setattr(adb_mod.subprocess, "run", run)
    phone = AdbPhone(Path("adb"), "192.168.1.52:5555", guard=SimpleNamespace(check=lambda a: None))
    monkeypatch.setattr(phone, "_relink", lambda: relink)
    return phone, calls


def test_offline_is_retried_once_after_a_relink(monkeypatch):
    phone, calls = _phone(monkeypatch, [(1, "device offline"), (0, "")])
    assert phone.shell("am get-current-user") == "ok"
    assert len(calls) == 2


def test_other_errors_are_not_retried(monkeypatch):
    phone, calls = _phone(monkeypatch, [(1, "Exception occurred")])
    try:
        phone.shell("x")
        raise AssertionError("should raise")
    except AdbError:
        pass
    assert len(calls) == 1


def test_no_relink_no_retry(monkeypatch):
    phone, calls = _phone(monkeypatch, [(1, "device offline")], relink=False)
    try:
        phone.shell("x")
        raise AssertionError("should raise")
    except AdbError:
        pass
    assert len(calls) == 1


def test_a_usb_serial_is_never_relinked():
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=SimpleNamespace(check=lambda a: None))
    assert phone._relink() is False


def test_relink_switches_from_dead_ephemeral_port_to_live_5555(monkeypatch):
    calls = []

    def fake_run(cmd, capture_output=True, timeout=None):
        calls.append(cmd)
        if "-s" in cmd and cmd[cmd.index("-s") + 1] == "192.168.1.52:38763":
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device '192.168.1.52:38763' not found")
        if "-s" in cmd and cmd[cmd.index("-s") + 1] == "192.168.1.52:5555":
            return SimpleNamespace(returncode=0, stdout=b"0\n", stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"failed")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    from robotapp import reconnect as rec_mod

    monkeypatch.setattr(
        rec_mod.Reconnector,
        "reconnect",
        lambda self, cfg, cable_fallback=True, usb_serial="": "192.168.1.52:5555",
    )
    phone = AdbPhone(
        Path("adb"),
        "192.168.1.52:38763",
        guard=SimpleNamespace(check=lambda a: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:38763",
    )
    assert phone.shell("am get-current-user").strip() == "0"
    assert phone.serial == "192.168.1.52:5555"


def test_relink_switches_from_dropped_usb_to_live_wifi(monkeypatch):
    def fake_run(cmd, capture_output=True, timeout=None):
        if "-s" in cmd and cmd[cmd.index("-s") + 1] == "0953925324001286":
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"error: closed")
        if "-s" in cmd and cmd[cmd.index("-s") + 1] == "192.168.1.52:5555":
            return SimpleNamespace(returncode=0, stdout=b"11\n", stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"failed")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    from robotapp import reconnect as rec_mod

    monkeypatch.setattr(
        rec_mod.Reconnector,
        "reconnect",
        lambda self, cfg, cable_fallback=True, usb_serial="": "192.168.1.52:5555",
    )
    phone = AdbPhone(
        Path("adb"),
        "0953925324001286",
        guard=SimpleNamespace(check=lambda a: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:38763",
    )
    assert phone.shell("am get-current-user").strip() == "11"
    assert phone.serial == "192.168.1.52:5555"


def test_screencap_relinks_on_closed_transport(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, stdout=None, stderr=None, capture_output=False, timeout=None):
        calls.append(cmd)
        if cmd[2] == "192.168.1.52:38763":
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"error: closed")
        if stdout is not None:
            stdout.write(b"\x89PNG\r\n\x1a\nok")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = AdbPhone(
        Path("adb"),
        "192.168.1.52:38763",
        guard=SimpleNamespace(check=lambda a: None),
        usb_serial="0953925324001286",
        configured_serial="192.168.1.52:38763",
    )

    def _switch():
        phone.serial = "192.168.1.52:5555"
        return True

    monkeypatch.setattr(phone, "_relink", _switch)
    out = tmp_path / "shot.png"
    phone.screencap(out)
    assert out.read_bytes().startswith(b"\x89PNG")
    assert phone.serial == "192.168.1.52:5555"

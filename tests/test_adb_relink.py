"""2026-12-01: the Wi-Fi adb link dropped mid-sitting. One reconnect and one retry, never more."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

from robotapp import adb as adb_mod
from robotapp.adb import AdbPhone, AdbError, _link_lost


def test_link_lost_words():
    assert _link_lost("adb.exe: device offline")
    assert _link_lost("adb: device '192.168.1.52:5555' not found")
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

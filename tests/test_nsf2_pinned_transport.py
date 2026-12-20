"""Offline red-then-green tests for [NSF2] --verified-mdns paired Infinix transport verification."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import adb as adb_mod
from robotapp import reconnect as rec_mod
from robotapp.adb import AdbError, AdbLinkLostError
from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import SessionCutoff
from robotapp.warmup.probe_device import (
    PINNED_MODEL,
    PINNED_USB_SERIAL,
    PinnedUsbAdbPhone,
    PinnedVerifiedMdnsAdbPhone,
    discover_pinned_transport_serial,
    is_verified_mdns_serial,
    open_pinned_probe_phone,
    select_pinned_transport_serial,
)

MDNS_SERIAL = f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp"
MDNS_SERIAL_ALT = f"adb-{PINNED_USB_SERIAL}-9z8Ycd._adb-tls-connect._tcp"
SAMSUNG_ROW = "R5CY123456 device product:pa2qxxx model:SM_S936B device:pa2q transport_id:1"
USB_ROW = f"{PINNED_USB_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:4"
MDNS_ROW = f"{MDNS_SERIAL} device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:3"
IP_ROW = f"192.168.1.52:5555 device product:X6815D-GL model:{PINNED_MODEL} device:Infinix-X6815D transport_id:2"

MDNS_WITH_SAMSUNG = f"List of devices attached\n{SAMSUNG_ROW}\n{MDNS_ROW}\n"
USB_AND_MDNS_WITH_SAMSUNG = f"List of devices attached\n{SAMSUNG_ROW}\n{MDNS_ROW}\n{USB_ROW}\n"


def _ok_guard():
    return SimpleNamespace(check=lambda _action="": None)


def _write_status(data_dir: Path, state: str = "idle", job: str = "sitting") -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "status.json"
    path.write_text(
        json.dumps({"updated_at": "2026-12-15T15:00:00+07:00", "job": job, "state": state}),
        encoding="utf-8",
    )
    return path


# -- 1. Strict mDNS TLS format & selection (positive + negative, zero device contact) -------------


def test_select_pinned_transport_accepts_verified_mdns_and_prefers_usb():
    assert is_verified_mdns_serial(MDNS_SERIAL) is True
    assert is_verified_mdns_serial(f"adb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-pairing._tcp") is False
    assert is_verified_mdns_serial("192.168.1.52:5555") is False
    assert is_verified_mdns_serial(PINNED_USB_SERIAL) is False

    # USB-only default still rejects mDNS-only inventory.
    with pytest.raises(SessionCutoff) as exc_default:
        select_pinned_transport_serial(MDNS_WITH_SAMSUNG, allow_verified_mdns=False)
    assert exc_default.value.reason_code == "device_guard"

    # Explicit opt-in accepts exact paired active mDNS TLS row alongside unrelated Samsung / IP.
    assert select_pinned_transport_serial(MDNS_WITH_SAMSUNG, allow_verified_mdns=True) == (
        MDNS_SERIAL,
        "verified_mdns",
    )
    assert select_pinned_transport_serial(
        f"List of devices attached\n{SAMSUNG_ROW}\n{IP_ROW}\n{MDNS_ROW}\n",
        allow_verified_mdns=True,
    ) == (MDNS_SERIAL, "verified_mdns")

    # Prefer exact USB when both exact USB and verified mDNS are present.
    assert select_pinned_transport_serial(USB_AND_MDNS_WITH_SAMSUNG, allow_verified_mdns=True) == (
        PINNED_USB_SERIAL,
        "usb",
    )


@pytest.mark.parametrize(
    "inventory,expected_fragment",
    [
        ("List of devices attached\n\n", "no connected"),
        (f"List of devices attached\n{IP_ROW}\n", "wireless"),
        (f"List of devices attached\n192.168.1.52:46841 device model:{PINNED_MODEL}\n", "wireless"),
        (f"List of devices attached\n{SAMSUNG_ROW}\n", "forbidden"),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-pairing._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}-5g4Eab._adb._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}-._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}-5g4Eab-extra._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}-5g4Eab._adb-tls-connect._tcp.local device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-{PINNED_USB_SERIAL}0-5g4Eab._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\nadb-095392532400128-5g4Eab._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "wireless",
        ),
        (
            f"List of devices attached\nadb-0953925324001287-5g4Eab._adb-tls-connect._tcp device model:{PINNED_MODEL}\n",
            "wireless",
        ),
        (
            f"List of devices attached\n{MDNS_SERIAL} offline model:{PINNED_MODEL}\n",
            "state 'offline'",
        ),
        (
            f"List of devices attached\n{MDNS_SERIAL} unauthorized model:{PINNED_MODEL}\n",
            "state 'unauthorized'",
        ),
        (
            f"List of devices attached\n{MDNS_SERIAL} device product:X6815D-GL\n",
            "does not match",
        ),
        (
            f"List of devices attached\n{MDNS_SERIAL} device model:Infinix_X6815C\n",
            "contradictory",
        ),
        (
            f"List of devices attached\n{MDNS_SERIAL} device model:{PINNED_MODEL} model:OtherModel\n",
            "contradictory",
        ),
        (
            f"List of devices attached\n{MDNS_SERIAL} device model:SM_S936B\n",
            "contradictory",
        ),
        (
            f"List of devices attached\n{MDNS_ROW}\n{MDNS_SERIAL_ALT} device model:{PINNED_MODEL}\n",
            "conflicting",
        ),
        (
            f"List of devices attached\n{MDNS_ROW}\n{MDNS_SERIAL} offline model:{PINNED_MODEL}\n",
            "conflicting",
        ),
        (
            f"List of devices attached\n{MDNS_ROW}\nadb-{PINNED_USB_SERIAL}-bad._adb._tcp device model:{PINNED_MODEL}\n",
            "malformed",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} offline model:{PINNED_MODEL}\n{MDNS_ROW}\n",
            "state 'offline'",
        ),
        (
            f"List of devices attached\n{PINNED_USB_SERIAL} device model:SM_S936B\n{MDNS_ROW}\n",
            "forbidden",
        ),
    ],
)
def test_select_pinned_transport_rejects_malformed_similar_and_conflicting_before_contact(
    monkeypatch, inventory, expected_fragment
):
    cmds: list[list[str]] = []

    def fake_run(cmd, **_kw):
        cmds.append([str(c) for c in cmd])
        if cmd[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=inventory, stderr="")
        raise AssertionError(f"must not contact any device before inventory passes: {cmd}")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    with pytest.raises(SessionCutoff) as exc_info:
        open_pinned_probe_phone(Path("adb"), _ok_guard(), allow_verified_mdns=True)
    assert exc_info.value.reason_code == "device_guard"
    assert expected_fragment in str(exc_info.value)
    assert cmds == [["adb", "devices", "-l"]]


# -- 2. Independent getprop ro.serialno + ro.product.model handshake & spoof rejection ------------


@pytest.mark.parametrize("reported_model", ["Infinix X6815D", "Infinix_X6815D"])
def test_open_pinned_probe_phone_verified_mdns_handshake_and_invariants(monkeypatch, tmp_path, reported_model):
    monkeypatch.setattr(
        rec_mod,
        "load_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache read forbidden")),
    )
    monkeypatch.setattr(
        rec_mod,
        "save_transport_cache",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache write forbidden")),
    )
    cmds: list[list[str]] = []

    def fake_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        cmds.append(cmd_list)
        if cmd_list[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=MDNS_WITH_SAMSUNG, stderr="")
        assert cmd_list[1:3] == ["-s", MDNS_SERIAL], f"contacted wrong device: {cmd_list}"
        shell_cmd = " ".join(cmd_list[4:])
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_USB_SERIAL}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout=f"{reported_model}\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd_list}")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = open_pinned_probe_phone(Path("adb"), _ok_guard(), allow_verified_mdns=True)
    assert isinstance(phone, PinnedVerifiedMdnsAdbPhone)
    assert phone.serial == MDNS_SERIAL
    assert phone.pinned_serial == PINNED_USB_SERIAL
    assert phone.usb_serial == PINNED_USB_SERIAL
    assert phone.expected_model == PINNED_MODEL
    assert phone.transport_kind == "verified_mdns"
    assert phone.transport_cache is None
    assert phone.transports == [MDNS_SERIAL]
    assert phone.sync_wifi_if_needed(force=True)["ok"] is False
    assert cmds == [
        ["adb", "devices", "-l"],
        ["adb", "-s", MDNS_SERIAL, "shell", "getprop ro.serialno"],
        ["adb", "-s", MDNS_SERIAL, "shell", "getprop ro.product.model"],
    ]

    # Forbidden transport management commands are blocked on the pinned phone.
    for bad_args in (["connect", "192.168.1.52:5555"], ["pair", "192.168.1.52:37000"], ["mdns", "services"], ["tcpip", "5555"]):
        with pytest.raises(SessionCutoff) as exc:
            phone._run(bad_args)
        assert exc.value.reason_code == "device_guard"


@pytest.mark.parametrize(
    "serial_out,model_out,rc_serial,rc_model",
    [
        ("R5CY123456", "SM-S936B", 0, 0),
        ("9999999999999999", "Infinix X6815D", 0, 0),
        ("", "Infinix X6815D", 0, 0),
        (PINNED_USB_SERIAL, "SM-S936B", 0, 0),
        (PINNED_USB_SERIAL, "Infinix X6815C", 0, 0),
        (PINNED_USB_SERIAL, "Infinix X6815D Pro", 0, 0),
        (PINNED_USB_SERIAL, "", 0, 0),
        (PINNED_USB_SERIAL, "Infinix X6815D", 1, 0),
        (PINNED_USB_SERIAL, "Infinix X6815D", 0, 1),
    ],
)
def test_open_pinned_probe_phone_rejects_spoofed_or_failed_getprop(
    monkeypatch, serial_out, model_out, rc_serial, rc_model
):
    def fake_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        if cmd_list[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=MDNS_WITH_SAMSUNG, stderr="")
        assert cmd_list[1:3] == ["-s", MDNS_SERIAL]
        shell_cmd = " ".join(cmd_list[4:])
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=rc_serial, stdout=f"{serial_out}\n", stderr="err" if rc_serial else "")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=rc_model, stdout=f"{model_out}\n", stderr="err" if rc_model else "")
        raise AssertionError(f"unexpected command: {cmd_list}")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    with pytest.raises(SessionCutoff) as exc_info:
        open_pinned_probe_phone(Path("adb"), _ok_guard(), allow_verified_mdns=True)
    assert exc_info.value.reason_code == "device_guard"


def test_open_pinned_probe_phone_prefers_usb_and_verifies_getprop(monkeypatch):
    cmds: list[list[str]] = []

    def fake_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        cmds.append(cmd_list)
        if cmd_list[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=USB_AND_MDNS_WITH_SAMSUNG, stderr="")
        assert cmd_list[1:3] == ["-s", PINNED_USB_SERIAL]
        shell_cmd = " ".join(cmd_list[4:])
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_USB_SERIAL}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="Infinix X6815D\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd_list}")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = open_pinned_probe_phone(Path("adb"), _ok_guard(), allow_verified_mdns=True)
    assert isinstance(phone, PinnedUsbAdbPhone)
    assert phone.serial == PINNED_USB_SERIAL
    assert phone.transport_kind == "usb"
    assert cmds[1] == ["adb", "-s", PINNED_USB_SERIAL, "shell", "getprop ro.serialno"]
    assert cmds[2] == ["adb", "-s", PINNED_USB_SERIAL, "shell", "getprop ro.product.model"]


# -- 3. Recovery / _relink(): same exact transport + live getprop, never Samsung or other target --


def test_verified_mdns_relink_requires_same_serial_and_fresh_getprop_identity(monkeypatch):
    monkeypatch.setattr(
        rec_mod,
        "Reconnector",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Reconnector forbidden")),
    )
    now_t = [100.0]
    polls = [0]
    shell_calls = [0]
    getprop_calls = [0]

    def fake_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        if cmd_list[1:] == ["devices", "-l"]:
            polls[0] += 1
            if polls[0] == 1:
                return SimpleNamespace(returncode=0, stdout=f"List of devices attached\n{SAMSUNG_ROW}\n{MDNS_SERIAL} offline model:{PINNED_MODEL}\n", stderr="")
            return SimpleNamespace(returncode=0, stdout=MDNS_WITH_SAMSUNG, stderr="")
        assert cmd_list[1:3] == ["-s", MDNS_SERIAL], f"contacted wrong device: {cmd_list}"
        shell_cmd = " ".join(cmd_list[4:])
        if shell_cmd == "getprop ro.serialno":
            getprop_calls[0] += 1
            return SimpleNamespace(returncode=0, stdout=f"{PINNED_USB_SERIAL}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="Infinix X6815D\n", stderr="")
        shell_calls[0] += 1
        if shell_calls[0] == 1:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")
        return SimpleNamespace(returncode=0, stdout=b"11\n", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = PinnedVerifiedMdnsAdbPhone(
        Path("adb"),
        MDNS_SERIAL,
        _ok_guard(),
        clock=lambda: now_t[0],
        sleep=lambda dt: now_t.__setitem__(0, now_t[0] + float(dt)),
        relink_poll_s=0.1,
        relink_max_attempts=3,
    )
    # Pre-populate ro prop cache to prove relink ignores cached ro.* values and queries live getprop.
    phone._ro_prop_cache["ro.serialno"] = PINNED_USB_SERIAL
    phone._ro_prop_cache["ro.product.model"] = "Infinix X6815D"
    assert phone.current_user() == 11
    assert polls[0] == 2
    assert getprop_calls[0] == 1
    assert phone.serial == MDNS_SERIAL
    assert phone.transports == [MDNS_SERIAL]


@pytest.mark.parametrize(
    "recovery_inventory,spoof_serial",
    [
        (f"List of devices attached\n{SAMSUNG_ROW}\n{MDNS_SERIAL_ALT} device model:{PINNED_MODEL}\n", PINNED_USB_SERIAL),
        (f"List of devices attached\n{SAMSUNG_ROW}\n{IP_ROW}\n", PINNED_USB_SERIAL),
        (f"List of devices attached\n{SAMSUNG_ROW}\n", PINNED_USB_SERIAL),
        (MDNS_WITH_SAMSUNG, "R5CY123456"),
    ],
)
def test_verified_mdns_relink_fails_closed_on_different_nonce_ip_samsung_or_spoof(
    monkeypatch, recovery_inventory, spoof_serial
):
    monkeypatch.setattr(
        rec_mod,
        "Reconnector",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Reconnector forbidden")),
    )
    now_t = [0.0]
    cmds: list[list[str]] = []

    def fake_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        cmds.append(cmd_list)
        if cmd_list[1:] == ["devices", "-l"]:
            return SimpleNamespace(returncode=0, stdout=recovery_inventory, stderr="")
        assert cmd_list[1:3] == ["-s", MDNS_SERIAL], f"contacted wrong device: {cmd_list}"
        shell_cmd = " ".join(cmd_list[4:])
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{spoof_serial}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout="Infinix X6815D\n", stderr="")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    phone = PinnedVerifiedMdnsAdbPhone(
        Path("adb"),
        MDNS_SERIAL,
        _ok_guard(),
        link_dead_limit_s=5.0,
        clock=lambda: now_t[0],
        sleep=lambda dt: now_t.__setitem__(0, now_t[0] + float(dt)),
        relink_poll_s=0.1,
        relink_max_attempts=2,
    )
    with pytest.raises((AdbError, AdbLinkLostError)):
        phone.shell("dumpsys battery")
    assert phone.serial == MDNS_SERIAL
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in cmds if "-s" in c)


# -- 4. CLI & run_live integration: opt-in gating, U2 binding, spoof before switch, safe cleanup --


def test_cli_and_run_live_verified_mdns_gating(tmp_path):
    with pytest.raises(SystemExit):
        bench.main(["--verified-mdns", "--app", "ig"])
    with pytest.raises(SystemExit):
        bench.main(["--live", "ig", "--verified-mdns", "--out-dir", str(tmp_path)])
    with pytest.raises(ValueError, match="strict boolean"):
        bench.run_live(
            "instagram", minutes=4.0, sample_feed=0, label="badbool", out_dir=tmp_path,
            allow_writes=False, vtubers_build_probe=True, verified_mdns=1,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="vtubers-build-probe"):
        bench.run_live(
            "instagram", minutes=4.0, sample_feed=0, label="nobuild", out_dir=tmp_path,
            allow_writes=False, vtubers_build_probe=False, verified_mdns=True,
        )


def _setup_mdns_live_env(
    monkeypatch,
    tmp_path: Path,
    *,
    inventory: str = MDNS_WITH_SAMSUNG,
    getprop_serial: str = PINNED_USB_SERIAL,
    getprop_model: str = "Infinix X6815D",
    status_state: str = "idle",
    u2_serial_override: str | None = None,
    u2_size_fn=None,
    drop_after_open: bool = False,
    worker_cls=None,
):
    shared = tmp_path / "main_data"
    wt = tmp_path / "wt_data"
    shared.mkdir(parents=True, exist_ok=True)
    wt.mkdir(parents=True, exist_ok=True)
    _write_status(shared, status_state)
    trace: list = []
    adb_cmds: list[list[str]] = []
    active_user = [0]
    dropped = [False]

    def fake_run(cmd, **_kw):
        cmd_list = [str(c) for c in cmd]
        adb_cmds.append(cmd_list)
        if cmd_list[1:] == ["devices", "-l"]:
            if dropped[0]:
                return SimpleNamespace(returncode=0, stdout=f"List of devices attached\n{SAMSUNG_ROW}\n", stderr="")
            return SimpleNamespace(returncode=0, stdout=inventory, stderr="")
        target_serial = cmd_list[2]
        assert target_serial != "R5CY123456", f"NEVER contact Samsung: {cmd_list}"
        if dropped[0]:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=b"adb.exe: device offline")
        shell_cmd = " ".join(cmd_list[4:]) if len(cmd_list) >= 5 and cmd_list[3] == "shell" else ""
        if shell_cmd == "getprop ro.serialno":
            return SimpleNamespace(returncode=0, stdout=f"{getprop_serial}\n", stderr="")
        if shell_cmd == "getprop ro.product.model":
            return SimpleNamespace(returncode=0, stdout=f"{getprop_model}\n", stderr="")
        if shell_cmd == "am get-current-user":
            return SimpleNamespace(returncode=0, stdout=f"{active_user[0]}\n".encode(), stderr=b"")
        if shell_cmd == "cmd user list":
            u11_run = "" if ("stop", 11) in trace else " running"
            txt = f"Users:\n\tUserInfo{{0:Owner:4c13}} running\n\tUserInfo{{11:US 1:410}}{u11_run}\n"
            return SimpleNamespace(returncode=0, stdout=txt if _kw.get("text") else txt.encode(), stderr="" if _kw.get("text") else b"")
        if shell_cmd.startswith("am switch-user "):
            u = int(shell_cmd.split()[-1])
            trace.append(("switch", u))
            active_user[0] = u
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if shell_cmd.startswith("am stop-user "):
            u = int(shell_cmd.split()[-1])
            trace.append(("stop", u))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if "get system screen_off_timeout" in shell_cmd:
            return SimpleNamespace(returncode=0, stdout=b"30000\n", stderr=b"")
        if shell_cmd == "dumpsys battery":
            return SimpleNamespace(returncode=0, stdout=b"  level: 88\n  temperature: 360\n  status: 2\n", stderr=b"")
        if "__RB_BSEP_" not in shell_cmd and "/proc/meminfo" in shell_cmd:
            return SimpleNamespace(
                returncode=0,
                stdout=(
                    b"MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\n"
                    b"SwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
                ),
                stderr=b"",
            )
        if "__RB_BSEP_" not in shell_cmd and "/proc/loadavg" in shell_cmd:
            return SimpleNamespace(returncode=0, stdout=b"1.85 1.42 1.18 2/1120 14820\n", stderr=b"")
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(adb_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(rec_mod, "load_transport_cache", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache forbidden")))
    monkeypatch.setattr(rec_mod, "save_transport_cache", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("cache forbidden")))
    monkeypatch.setattr(bench, "SHARED_DATA", shared)
    monkeypatch.setattr(bench, "WORKTREE_DATA", wt)
    monkeypatch.setattr(
        bench, "PhoneLock",
        lambda **_kw: SimpleNamespace(
            acquire=lambda **_kw: trace.append("lock"),
            release=lambda: (trace.append("release") or True),
        ),
    )
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda _p, u, **_kw: trace.append(("wake", u)))
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda _p, u, v: trace.append(("timeout", u, v)))
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda _p, z: trace.append(("zone", z)))

    def fake_u2_connect(serial, **_kw):
        trace.append(("u2_connect", serial))
        return SimpleNamespace(
            serial=u2_serial_override if u2_serial_override is not None else serial,
            elements=lambda *, force_ocr=False: [Element(text="App", bounds=(0, 0, 1080, 2400), clickable=True)],
            detach=lambda: trace.append("detach"),
            size=u2_size_fn or (lambda: (1080, 2400)),
            human=SimpleNamespace(tap_point=lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)),
        )

    monkeypatch.setattr(bench.U2Screen, "connect", fake_u2_connect)

    class ProbeWorker:
        package = "com.instagram.android"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(
                _open=lambda: trace.append("poster_open"),
                _back_to_feed=lambda: None,
                _handle=lambda: bench.HANDLES["instagram"],
            )

        def _run_seed_phase(self):
            trace.append(("seed_phase", self.phone.serial))
            if drop_after_open:
                dropped[0] = True
                self.phone.shell("am get-current-user")
            return False

    monkeypatch.setitem(bench.RUNNERS, "instagram", worker_cls or ProbeWorker)
    return shared, wt, trace, adb_cmds


def test_run_live_verified_mdns_positive_and_safe_cleanup(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 15, 10, tzinfo=bench.WIB)
    shared, wt, trace, adb_cmds = _setup_mdns_live_env(monkeypatch, tmp_path)
    rep = bench.run_live(
        "instagram", minutes=8.0, sample_feed=0, label="mdnsok", out_dir=wt / "nichebench",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert ("u2_connect", MDNS_SERIAL) in trace
    assert ("seed_phase", MDNS_SERIAL) in trace
    assert ("switch", 11) in trace
    assert ("switch", 0) in trace
    assert ("stop", 11) in trace
    assert ("zone", bench.timezone.JAKARTA) in trace
    assert trace[-1] == "release"
    assert rep["cases"][0]["checkpoints"]["transport_kind"] == "verified_mdns"
    assert not (shared / "transports.json").exists()
    assert not (wt / "transports.json").exists()
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in adb_cmds if "-s" in c)


def test_run_live_verified_mdns_spoof_rejected_before_switch(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 15, 12, tzinfo=bench.WIB)
    _, wt, trace, _ = _setup_mdns_live_env(
        monkeypatch, tmp_path, getprop_serial="R5CY123456", getprop_model="SM-S936B",
    )
    rep = bench.run_live(
        "instagram", minutes=8.0, sample_feed=0, label="spoof", out_dir=wt / "nichebench",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep["cases"][0]["reason"] == "device_guard"
    assert rep["cases"][0]["checkpoints"].get("stop_detail")
    assert trace == ["lock", "release"]


def test_run_live_verified_mdns_u2_binding_mismatch_fails_closed_with_cleanup(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 15, 14, tzinfo=bench.WIB)
    _, wt, trace, _ = _setup_mdns_live_env(
        monkeypatch, tmp_path, u2_serial_override="R5CY123456",
    )
    rep = bench.run_live(
        "instagram", minutes=8.0, sample_feed=0, label="u2bad", out_dir=wt / "nichebench",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep["cases"][0]["reason"] == "device_guard"
    assert "poster_open" not in trace
    assert "detach" in trace
    assert ("switch", 0) in trace
    assert ("zone", bench.timezone.JAKARTA) in trace
    assert trace[-1] == "release"


def test_run_live_verified_mdns_drop_mid_run_never_touches_samsung_and_releases_lock(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 15, 16, tzinfo=bench.WIB)
    _, wt, trace, adb_cmds = _setup_mdns_live_env(
        monkeypatch, tmp_path, drop_after_open=True,
    )
    rep = bench.run_live(
        "instagram", minutes=8.0, sample_feed=0, label="drop", out_dir=wt / "nichebench",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep["cases"][0]["passed"] is False
    assert trace[-1] == "release"
    assert all(c[c.index("-s") + 1] == MDNS_SERIAL for c in adb_cmds if "-s" in c)


def test_run_live_verified_mdns_busy_status_rejected_before_adb(tmp_path, monkeypatch):
    now_t = datetime(2026, 12, 15, 15, 18, tzinfo=bench.WIB)
    _, wt, trace, adb_cmds = _setup_mdns_live_env(
        monkeypatch, tmp_path, status_state="running",
    )
    rep = bench.run_live(
        "instagram", minutes=8.0, sample_feed=0, label="busy", out_dir=wt / "nichebench",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True,
        now=lambda: now_t, sleep=lambda _s: None,
    )
    assert rep["cases"][0]["reason"] == "main_busy"
    assert adb_cmds == []
    assert trace == ["lock", "release"]

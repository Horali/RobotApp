"""Tests for A3: sitting-start VPN upload speed probe, single rebuild, and brand skip + alert."""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli, vpn
from robotapp.config import Settings
from robotapp.fake import FakePhone, FakeScreen, fake_guard


def test_ensure_vpn_speed_passes_above_floor_without_rebuild() -> None:
    events: list[dict] = []
    rebuilds: list[int] = []
    ok, kbps = vpn.ensure_vpn_speed(
        FakePhone(guard=fake_guard()),
        None,
        12,
        "proxy-ny",
        events.append,
        floor_kbps=60.0,
        measure=lambda: 245.5,
        rebuild=lambda: rebuilds.append(1) or {"up": True},
    )
    assert ok is True
    assert kbps == 245.5
    assert rebuilds == []
    assert any(e.get("name") == "vpn speed" and e.get("attempt") == 1 for e in events)


def test_ensure_vpn_speed_rebuilds_once_and_recovers() -> None:
    events: list[dict] = []
    rebuilds: list[int] = []
    samples = iter([18.2, 310.0])
    ok, kbps = vpn.ensure_vpn_speed(
        FakePhone(guard=fake_guard()),
        None,
        12,
        "proxy-ny",
        events.append,
        floor_kbps=60.0,
        measure=lambda: next(samples),
        rebuild=lambda: rebuilds.append(1) or {"up": True},
    )
    assert ok is True
    assert kbps == 310.0
    assert len(rebuilds) == 1
    assert any(e.get("name") == "vpn speed low" for e in events)
    assert any(e.get("name") == "vpn speed" and e.get("attempt") == 2 for e in events)


def test_ensure_vpn_speed_fails_after_one_rebuild_when_still_slow() -> None:
    events: list[dict] = []
    rebuilds: list[int] = []
    samples = iter([14.0, 22.5, 20.0, 25.0])   # [NFP] two spaced re-probes after the rebuild also miss the floor
    ok, kbps = vpn.ensure_vpn_speed(
        FakePhone(guard=fake_guard()),
        None,
        12,
        "proxy-ny",
        events.append,
        floor_kbps=60.0,
        measure=lambda: next(samples),
        rebuild=lambda: rebuilds.append(1) or {"up": True},
        sleep=lambda s: None,
    )
    assert ok is False
    assert kbps == 25.0
    assert len(rebuilds) == 1


def test_a_noisy_probe_after_the_rebuild_does_not_skip_the_brand_if_a_later_probe_meets_the_floor() -> None:
    """[NFP] 2026-12-13 17:10: 54 KB/s, rebuild, a probe with no answer (0.0): the brand was skipped on noise."""
    events: list[dict] = []
    rebuilds: list[int] = []
    samples = iter([54.3, 0.0, 180.0])
    waits: list[float] = []
    ok, kbps = vpn.ensure_vpn_speed(
        FakePhone(guard=fake_guard()),
        None,
        11,
        "proxy-us",
        events.append,
        floor_kbps=60.0,
        measure=lambda: next(samples),
        rebuild=lambda: rebuilds.append(1) or {"up": True},
        sleep=waits.append,
    )
    assert ok is True and kbps == 180.0
    assert len(rebuilds) == 1 and waits == [20.0]
    assert any(e.get("name") == "vpn speed" and e.get("attempt") == 3 for e in events)


def test_measure_vpn_upload_kbps_roundtrip_over_local_probe_server() -> None:
    stopped: list[tuple[str, int]] = []

    class _BrowserPhone(FakePhone):
        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.reversed: list[tuple[int, int]] = []

        def reverse_port(self, device_port: int, host_port: int) -> str:
            self.reversed.append((device_port, host_port))
            return ""

        def shell(self, command: str, timeout: int = 60) -> str:
            m = re.search(r'-d\s+"(http://127\.0\.0\.1:\d+/[^/]+/probe)"', command)
            if m:
                probe_url = m.group(1)
                result_url = probe_url.replace("/probe", "/result")

                def _simulate_browser() -> None:
                    with urllib.request.urlopen(probe_url, timeout=5) as resp:
                        assert resp.status == 200
                    body = json.dumps({"ok": True, "bytes": 262144, "ms": 800, "kbps": 320.4}).encode("utf-8")
                    req = urllib.request.Request(result_url, data=body, method="POST",
                                                 headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=5).read()

                threading.Thread(target=_simulate_browser, daemon=True).start()
                return ""
            return super().shell(command, timeout=timeout)

        def force_stop(self, package: str, user: int = 0) -> str:
            stopped.append((package, user))
            return ""

    phone = _BrowserPhone()
    kbps = vpn.measure_vpn_upload_kbps(phone, None, 12, timeout_s=5.0)
    assert kbps == 320.4
    assert len(phone.reversed) == 1
    assert ("com.android.chrome", 12) in stopped


def test_cmd_sitting_skips_brand_and_emits_needs_when_vpn_stays_slow(tmp_path: Path, monkeypatch, capsys) -> None:
    sitting_path = tmp_path / "sitting.json"
    sitting_path.write_text(
        json.dumps({
            "proto": 1,
            "job_id": "j-slow",
            "brand": "timmy",
            "user": 12,
            "proxy_id": "p-ny",
            "posts": [{"upload_id": "u1", "platform": "tiktok", "video": str(tmp_path / "v.mp4")}],
        }),
        encoding="utf-8",
    )

    class _RealLikePhone:
        serial = "127.0.0.1:5555"

        def shell(self, cmd="", *a, **k):
            if "/proc/meminfo" in str(cmd):
                return "MemTotal: 7938048 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
            if "/proc/loadavg" in str(cmd):
                return "1.20 1.10 1.00 1/500 1234\n"
            if "dumpsys battery" in str(cmd):
                return "level: 85\ntemperature: 350\nstatus: 2\n"
            return ""

        def battery(self):
            from robotapp.adb import Battery
            return Battery(85, 35.0, "2")

        def force_stop(self, *a, **k):
            return ""

        def timezone(self):
            return "Asia/Jakarta"

        def current_user(self):
            return 0

        def users(self):
            return []

    ran_sitting = []
    left = []
    monkeypatch.setattr(cli, "build", lambda args, settings, **k: (_RealLikePhone(), "127.0.0.1:5555"))
    monkeypatch.setattr(cli, "screen_for", lambda p, s: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda p, u: None)
    monkeypatch.setattr(cli, "leave_space", lambda p: left.append(1))
    monkeypatch.setattr(cli, "ensure_vpn", lambda *a, **k: True)
    monkeypatch.setattr(vpn, "ensure_vpn_speed", lambda *a, **k: (False, 19.3))
    monkeypatch.setattr("robotapp.sitting.run", lambda *a, **k: ran_sitting.append(1) or [])
    monkeypatch.setattr(cli.timezone, "to_us", lambda *a, **k: "America/New_York")
    monkeypatch.setattr(cli.timezone, "to_jakarta", lambda *a, **k: "Asia/Jakarta")

    args = SimpleNamespace(fake=False, json=True, file=str(sitting_path), dry_run=False)
    code = cli.cmd_sitting(args, Settings(data_dir=tmp_path))
    assert code == cli.EXIT_NEEDS
    assert ran_sitting == []
    assert left == [1]
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    needs = [e for e in events if e.get("t") == "needs"]
    assert len(needs) == 1
    assert needs[0]["scope"] == "brand"
    assert needs[0]["reason_code"] == "vpn_slow"
    assert "19.3 KB/s" in needs[0]["why"]


def test_ensure_vpn_speed_retries_unreadable_probe_before_rebuilding() -> None:
    """2026-12-10: lockscreen/NotificationShade blocked Chrome (kbps=None); retry probe before wiping SFA."""
    events: list[dict] = []
    rebuilds: list[int] = []
    samples = iter([None, 285.0])
    phone = FakePhone(guard=fake_guard())
    ok, kbps = vpn.ensure_vpn_speed(
        phone,
        None,
        12,
        "proxy-ny",
        events.append,
        floor_kbps=60.0,
        measure=lambda: next(samples),
        rebuild=lambda: rebuilds.append(1) or {"up": True},
    )
    assert ok is True
    assert kbps == 285.0
    assert rebuilds == []
    assert any(e.get("name") == "vpn speed unreadable" for e in events)
    assert any(e.get("name") == "vpn speed" and e.get("attempt") == "1b" for e in events)
    assert "input keyevent KEYCODE_WAKEUP" in phone.commands


def test_measure_vpn_upload_kbps_unlocks_keyguard_and_reopens_probe_if_first_open_ignored() -> None:
    opens: list[str] = []

    class _LockscreenPhone(FakePhone):
        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.locked = True

        def focused_window(self) -> str:
            return "mCurrentFocus=Window{48a97da u0 NotificationShade}" if self.locked else "com.android.chrome"

        def reverse_port(self, device_port: int, host_port: int) -> str:
            return ""

        def shell(self, command: str, timeout: int = 60) -> str:
            self.commands.append(command)
            if "KEYCODE_MENU" in command or "input swipe 540 1900" in command:
                self.locked = False
            m = re.search(r'-d\s+"(http://127\.0\.0\.1:\d+/[^/]+/probe)"', command)
            if m:
                opens.append(m.group(1))
                # First open ignored (simulating Chrome stall), second open succeeds after unlock/retry.
                if len(opens) == 2:
                    probe_url = m.group(1)
                    result_url = probe_url.replace("/probe", "/result")

                    def _sim() -> None:
                        with urllib.request.urlopen(probe_url, timeout=5) as resp:
                            assert resp.status == 200
                        body = json.dumps({"ok": True, "bytes": 262144, "ms": 600, "kbps": 426.7}).encode("utf-8")
                        req = urllib.request.Request(
                            result_url, data=body, method="POST", headers={"Content-Type": "application/json"}
                        )
                        urllib.request.urlopen(req, timeout=5).read()

                    threading.Thread(target=_sim, daemon=True).start()
            return ""

        def force_stop(self, package: str, user: int = 0) -> str:
            return ""

    phone = _LockscreenPhone()
    kbps = vpn.measure_vpn_upload_kbps(phone, None, 12, timeout_s=5.0)
    assert kbps == 426.7
    assert phone.locked is False
    assert len(opens) == 2
    assert "cmd statusbar collapse" in phone.commands


def test_setup_vpn_restores_fail_closed_lockdown_when_rebuild_crashes(monkeypatch, tmp_path) -> None:
    """2026-12-10 Space 12 incident: crashing after clear_lockdown left lockdown=false."""
    phone = FakePhone(guard=fake_guard())
    always_on_calls: list[int] = []
    monkeypatch.setattr(vpn, "always_on", lambda p, u, *a, **k: always_on_calls.append(u) or {})
    monkeypatch.setattr(vpn, "clear_lockdown", lambda p, u: None)
    monkeypatch.setattr(vpn, "reset_sfa", lambda p, u: None)

    def boom(*a, **k):
        raise ValueError("simulated crash during import")

    monkeypatch.setattr(vpn, "sfa_import", boom)
    monkeypatch.setattr(vpn, "lan_ip", lambda phone_host="": "127.0.0.1")
    chameleon = SimpleNamespace(
        proxy=lambda pid: {"host": "65.195.107.138", "port": 1080, "username": "u", "password": None, "protocol": "socks5"}
    )
    settings = Settings(data_dir=tmp_path)
    with pytest.raises(ValueError, match="simulated crash during import"):
        cli.setup_vpn(phone, FakeScreen(), chameleon, settings, 12, "proxy-12", lambda e: None)
    assert always_on_calls == [12]


def test_active_tun_interfaces_falls_back_to_proc_net_dev_on_android13_permission_denied() -> None:
    phone = FakePhone(guard=fake_guard())
    phone.expect(r"ip -o link show", "Cannot bind netlink socket: Permission denied")
    phone.expect(r"ip addr show", "Cannot bind netlink socket: Permission denied")
    phone.expect(
        r"cat /proc/net/dev",
        "Inter-| Receive | Transmit\n"
        "  lo: 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n"
        "  tun0: 100 1 0 0 0 0 0 0 200 2 0 0 0 0 0 0\n",
    )
    assert vpn.active_tun_interfaces(phone) == ["tun0"]

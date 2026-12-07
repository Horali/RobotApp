"""Tests for A3: sitting-start VPN upload speed probe, single rebuild, and brand skip + alert."""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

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
    samples = iter([14.0, 22.5])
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
    assert ok is False
    assert kbps == 22.5
    assert len(rebuilds) == 1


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

        def shell(self, *a, **k):
            return ""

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

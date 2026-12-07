"""Tests for A2: `robot flush-space` keeps a space in front to finish paused uploads without pressing Post."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from robotapp import cli
from robotapp.config import Settings
from robotapp.fake import FakePhone, FakeScreen, fake_guard


def test_cmd_flush_space_holds_and_always_leaves_space(tmp_path: Path, monkeypatch, capsys) -> None:
    phone = FakePhone(guard=fake_guard())
    screen = FakeScreen()
    release = tmp_path / "flush.release"
    left: list[int] = []
    entered: list[int] = []
    started: list[tuple[str, int]] = []

    orig_start_app = phone.start_app

    def track_start_app(pkg: str, user: int = 0) -> str:
        started.append((pkg, user))
        return orig_start_app(pkg, user)

    phone.start_app = track_start_app  # type: ignore[method-assign]

    monkeypatch.setattr(cli, "build", lambda args, settings, **k: (phone, "fake"))
    monkeypatch.setattr(cli, "screen_for", lambda p, s: screen)
    monkeypatch.setattr(cli, "enter_space", lambda p, u: entered.append(u))
    monkeypatch.setattr(cli, "leave_space", lambda p: left.append(1))
    monkeypatch.setattr(cli, "ensure_vpn", lambda *a, **k: True)

    def fake_hold(sitting, emit, **kw):
        if kw.get("restore_app"):
            kw["restore_app"]()
        release.write_text("done", encoding="utf-8")
        return "released"

    monkeypatch.setattr("robotapp.sitting.hold", fake_hold)

    args = SimpleNamespace(
        fake=True,
        json=True,
        user=12,
        packages=["com.instagram.android"],
        proxy_id="p-ny",
        release_file=str(release),
        max_minutes=10.0,
        job="flush-test",
    )
    settings = Settings(data_dir=tmp_path)
    code = cli.cmd_flush_space(args, settings)
    assert code == cli.EXIT_OK
    assert entered == [12]
    assert left == [1]
    assert ("com.instagram.android", 12) in started

    out_lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    assert any(ev.get("t") == "flush_space" and ev.get("outcome") == "released" for ev in out_lines)


def test_cmd_flush_space_leaves_space_even_when_vpn_down(tmp_path: Path, monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    left: list[int] = []

    monkeypatch.setattr(cli, "build", lambda args, settings, **k: (phone, "fake"))
    monkeypatch.setattr(cli, "screen_for", lambda p, s: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda p, u: None)
    monkeypatch.setattr(cli, "leave_space", lambda p: left.append(1))
    monkeypatch.setattr(cli, "ensure_vpn", lambda *a, **k: False)

    args = SimpleNamespace(
        fake=True,
        json=True,
        user=12,
        packages=["com.zhiliaoapp.musically"],
        proxy_id="p-ny",
        release_file="",
        max_minutes=5.0,
        job="flush-vpn-down",
    )
    code = cli.cmd_flush_space(args, Settings(data_dir=tmp_path))
    assert code == cli.EXIT_ERROR
    assert left == [1]

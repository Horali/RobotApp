"""Unit tests for `robotapp.input_driver` (`/dev/uhid` daemon + `TouchInject` fallback)."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from robotapp.fake import fake_guard
from robotapp.input_driver import InputDriver, format_stroke_commands
from robotapp.touch_model import TouchSample, TouchStroke, TouchSynthesizer


class _FakeProc:
    def __init__(self, replies: list[str], *, fail_ping: bool = False) -> None:
        self.writes: list[str] = []
        self._replies = list(replies)
        self._fail_ping = fail_ping
        self._rc: int | None = None
        self.terminated = False
        self.stdin = _FakeStdin(self)
        self.stdout = _FakeStdout(self)
        self.stderr = io.StringIO("")

    def poll(self):
        return self._rc

    def wait(self, timeout=None):
        self._rc = 0
        return 0

    def terminate(self) -> None:
        self.terminated = True
        self._rc = 0

    def kill(self) -> None:
        self.terminated = True
        self._rc = -9


class _FakeStdin:
    def __init__(self, proc: _FakeProc) -> None:
        self._proc = proc
        self.closed = False

    def write(self, data: str) -> int:
        self._proc.writes.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class _FakeStdout:
    def __init__(self, proc: _FakeProc) -> None:
        self._proc = proc

    def readline(self) -> str:
        if self._proc._fail_ping:
            return ""
        return (self._proc._replies.pop(0) + "\n") if self._proc._replies else ""


def test_format_stroke_commands_emits_relative_dt_and_terminal_release() -> None:
    stroke = TouchStroke(
        samples=[
            TouchSample(0.0, 500.25, 1800.5, 0.32, 0.12, 12.0, 10.2),
            TouchSample(16.0, 504.75, 1620.0, 0.58, 0.18, 18.0, 15.3),
            TouchSample(33.0, 510.10, 1410.0, 0.44, 0.14, 14.0, 11.9),
            TouchSample(41.0, 510.10, 1410.0, 0.44, 0.14, 14.0, 11.9),
        ],
        kind="swipe",
        direction="up",
    )
    lines = format_stroke_commands(stroke, include_geometry=False)
    assert lines[0] == "STROKE 4"
    assert len(lines) == 5
    assert lines[1].startswith("0.00 500.25 1800.50 0.320000 0.120000")
    assert lines[2].startswith("16.00 504.75 1620.00 0.580000 0.180000")
    assert lines[4].startswith("8.00 510.10 1410.00 0.000000 0.000000")

    geom_lines = format_stroke_commands(stroke, include_geometry=True)
    assert len(geom_lines[1].split()) == 7
    assert geom_lines[4].endswith("0.00 0.00")


def test_input_driver_uhid_lifecycle_and_stroke_execution() -> None:
    pushed: list[list[str]] = []
    procs: list[_FakeProc] = []

    def fake_run(cmd, **kw):
        pushed.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def fake_popen(cmd, **kw):
        p = _FakeProc(["PONG mtk-tpd", "OK", "OK", "OK"])
        procs.append(p)
        return p

    drv = InputDriver(
        Path("adb.exe"),
        "192.168.1.8:5555",
        guard=fake_guard(),
        synthesizer=TouchSynthesizer(seed=7),
        popen_factory=fake_popen,
        runner=fake_run,
    )
    backend = drv.start()
    assert backend == "uhid"
    assert "--mode uinput" in " ".join(drv._build_remote_cmd("uhid"))
    assert "--name mtk-tpd" in " ".join(drv._build_remote_cmd("uhid"))
    assert any("uhid_touch_arm64" in " ".join(c) for c in pushed)

    tap_stroke = drv.tap(540, 1200)
    assert len(tap_stroke.samples) >= 4
    swipe_stroke = drv.feed_swipe()
    assert len(swipe_stroke.samples) >= 6
    lp_stroke = drv.long_press(540, 1200, duration_ms=500.0)
    assert lp_stroke.samples[-1].t_ms >= 450.0

    drv.close()
    assert procs[0].writes[0] == "PING\n"
    assert sum(1 for w in procs[0].writes if w.startswith("STROKE ")) == 3
    assert procs[0].writes[-1] == "QUIT\n"


def test_input_driver_falls_back_to_touch_inject_when_uhid_fails() -> None:
    spawned: list[list[str]] = []

    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def fake_popen(cmd, **kw):
        spawned.append(cmd)
        if "uhid_touch_arm64" in " ".join(cmd):
            return _FakeProc([], fail_ping=True)
        return _FakeProc(["PONG TouchInject", "OK"])

    drv = InputDriver(
        Path("adb.exe"),
        "192.168.1.8:5555",
        guard=fake_guard(),
        synthesizer=TouchSynthesizer(seed=11),
        popen_factory=fake_popen,
        runner=fake_run,
    )
    assert drv.start() == "inject"
    drv.tap(300, 900)
    drv.close()
    assert len(spawned) == 2
    assert "TouchInject" in " ".join(spawned[1])


def test_for_serial_skips_fake_serials() -> None:
    assert InputDriver.for_serial("fake:5555") is None
    assert InputDriver.for_serial("") is None


def test_input_driver_supports_explicit_uhid_modes() -> None:
    drv_tw = InputDriver(
        Path("adb.exe"),
        "192.168.1.52:38763",
        guard=fake_guard(),
        uhid_mode="toolwidth",
        uhid_name="qwerty2",
    )
    cmd_tw = " ".join(drv_tw._build_remote_cmd("uhid"))
    assert "--mode toolwidth" in cmd_tw
    assert "--name qwerty2" in cmd_tw

    drv_ui = InputDriver(
        Path("adb.exe"),
        "192.168.1.52:38763",
        guard=fake_guard(),
    )
    cmd_ui = " ".join(drv_ui._build_remote_cmd("uhid"))
    assert "--mode uinput" in cmd_ui
    assert "--name mtk-tpd" in cmd_ui
    assert "--scale 1" in cmd_ui
    assert drv_ui.synth.hardware_profile == "infinix_mtk"


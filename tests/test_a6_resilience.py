"""Tests for A6 (P5 heat guard, P7 space cleanup, P9 fore_app/screen --no-lock, overlay popup)."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest

from robotapp import cli, sitting as sitting_mod
from robotapp.adb import AdbError, AdbPhone, Battery
from robotapp.config import Settings
from robotapp.fake import FakePhone, FakeScreen
from robotapp.journal import Journal
from robotapp.popups import match_known
from robotapp.post.base import PostResult, PostSpec
from robotapp.sitting import Sitting
from robotapp.ui import Element
from robotapp.window import WIB, WindowGuard


def _in_window_guard() -> WindowGuard:
    return WindowGuard(clock=lambda: datetime(2026, 12, 7, 7, 30, tzinfo=WIB))


# -- P5: heat guard before every live app + screen-off cool-down ----------------------------------
def test_live_sitting_checks_battery_before_every_app_and_cools_at_42c(tmp_path: Path):
    phone = FakePhone(guard=_in_window_guard())
    temps = iter([42.3, 40.2])
    phone.battery = lambda: Battery(level=80, temperature_c=next(temps, 40.0), status="charging")  # type: ignore[method-assign]
    screen = FakeScreen()
    journal = Journal(tmp_path / "journal.db")
    events: list[dict] = []
    cool_calls = 0

    def fake_cool():
        nonlocal cool_calls
        cool_calls += 1
        return None

    class StubPoster:
        def __init__(self, *args, **kwargs):
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, "posted", url=f"https://www.tiktok.com/@a/video/{spec.upload_id}")

    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"\x00" * 1024)
    sit = Sitting(
        job_id="sit-heat",
        brand="timmy",
        user=12,
        posts=[
            PostSpec(upload_id="u1", platform="tiktok", video=vid, length_s=10.0),
            PostSpec(upload_id="u2", platform="instagram", video=vid, length_s=10.0),
        ],
    )

    with (
        mock.patch.object(sitting_mod, "post_allowed", return_value=True),
        mock.patch.object(sitting_mod, "TikTokPoster", StubPoster),
        mock.patch.object(sitting_mod, "InstagramPoster", StubPoster),
        mock.patch.object(sitting_mod, "push_video", return_value="/sdcard/DCIM/Camera/VID_1.mp4"),
        mock.patch.object(sitting_mod, "find_media_uri", return_value="content://media/external/video/media/1"),
        mock.patch.object(sitting_mod, "hold", return_value="done"),
    ):
        results = sitting_mod.run(
            sit, phone, screen, journal, chameleon=None, emit=events.append,
            dry_run=False, vpn_ok=lambda: True, cool_space=fake_cool,
        )

    assert len(results) == 2
    assert cool_calls == 1  # cooled on u1 (42.3 >= 42.0), skipped on u2 (40.2 < 42.0)
    bat_events = [e for e in events if e.get("name") == "battery check"]
    assert [e["post"] for e in bat_events] == ["u1", "u2"]


def test_cool_screen_off_sleeps_until_target_and_wakes():
    phone = FakePhone(guard=_in_window_guard())
    temps = iter([42.5, 41.2, 40.3])
    phone.battery = lambda: Battery(level=85, temperature_c=next(temps, 40.0), status="charging")  # type: ignore[method-assign]
    shell_calls: list[str] = []
    orig_shell = phone.shell

    def rec_shell(cmd: str, timeout: int = 30) -> str:
        shell_calls.append(cmd)
        return orig_shell(cmd, timeout=timeout)

    phone.shell = rec_shell  # type: ignore[method-assign]
    events: list[dict] = []
    sleeps: list[float] = []

    cli._cool_screen_off(phone, events.append, target_c=40.5, max_polls=5, poll_s=15.0, sleep=sleeps.append)

    assert "svc power stayon false" in shell_calls
    assert "input keyevent KEYCODE_SLEEP" in shell_calls
    assert "input keyevent KEYCODE_WAKEUP" in shell_calls
    assert sleeps == [15.0, 15.0]
    assert len([e for e in events if e.get("name") == "cooling screen off"]) == 3


# -- P7: leave_space always runs in finally --------------------------------------------------------
def test_cmd_screen_leaves_space_on_error_and_respects_keep_space(tmp_path: Path, monkeypatch):
    phone = FakePhone(guard=_in_window_guard())
    settings = Settings.load()
    settings.data_dir = tmp_path
    left: list[int] = []
    entered: list[int] = []

    monkeypatch.setattr(cli, "build", lambda args, s, mode="post": (phone, None))
    monkeypatch.setattr(cli, "enter_space", lambda p, u: entered.append(u))
    monkeypatch.setattr(cli, "leave_space", lambda p: left.append(1))

    class BoomScreen:
        def elements(self):
            raise RuntimeError("u2 crash")

    monkeypatch.setattr(cli, "screen_for", lambda p, s: BoomScreen())

    args = argparse.Namespace(user=12, shot=False, save_as="", limit=10, json=False, keep_space=False)
    with pytest.raises(RuntimeError, match="u2 crash"):
        cli.cmd_screen(args, settings)
    assert entered == [12]
    assert left == [1]

    # When --keep-space is set, do not leave the space on exit.
    monkeypatch.setattr(cli, "screen_for", lambda p, s: FakeScreen())
    args_keep = argparse.Namespace(user=12, shot=False, save_as="", limit=10, json=True, keep_space=True)
    assert cli.cmd_screen(args_keep, settings) == cli.EXIT_OK
    assert left == [1]


def test_cmd_post_leaves_space_on_error(tmp_path: Path, monkeypatch):
    phone = FakePhone(guard=_in_window_guard())
    settings = Settings.load()
    settings.data_dir = tmp_path
    left: list[int] = []

    monkeypatch.setattr(cli, "build", lambda args, s, mode="post": (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda p, s: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda p, u: None)
    monkeypatch.setattr(cli, "leave_space", lambda p: left.append(1))
    monkeypatch.setattr(cli, "push_video", mock.Mock(side_effect=RuntimeError("push broke")))

    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"\x00")
    args = argparse.Namespace(
        platform="tiktok", user=12, video=vid, caption="", caption_file="", hashtags="",
        length=10.0, sound=None, sound_required=False, package="", upload_id="u1",
        expected_ip="", leakcheck=False, dry_run=True, job="j1",
    )
    with pytest.raises(RuntimeError, match="push broke"):
        cli.cmd_post(args, settings)
    assert left == [1]


def test_cmd_login_does_not_enter_space_when_chameleon_lookup_fails(tmp_path: Path, monkeypatch):
    phone = FakePhone(guard=_in_window_guard())
    settings = Settings.load()
    settings.data_dir = tmp_path
    entered: list[int] = []

    class BrokenChameleon:
        def __init__(self, *args, **kwargs):
            pass

        def login_identity(self, profile_id, platform):
            raise RuntimeError("chameleon offline")

    monkeypatch.setattr(cli, "build", lambda args, s, mode="post": (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda p, s: FakeScreen())
    monkeypatch.setattr(cli, "Chameleon", BrokenChameleon)
    monkeypatch.setattr(cli, "enter_space", lambda p, u: entered.append(u))

    args = argparse.Namespace(
        platform="tiktok", user=12, profile_id="p1", email="", package="",
        code="", code_file="", job="login-1", keep_space=False,
    )
    with pytest.raises(RuntimeError, match="chameleon offline"):
        cli.cmd_login(args, settings)
    assert entered == []


# -- P9: AdbPhone.fore_app grep-exit-1 fallback & screen --no-lock / ROBOTAPP_LOCK_HELD -----------
def test_fore_app_falls_back_when_grep_exits_one():
    phone = AdbPhone("adb", "127.0.0.1:5555", guard=_in_window_guard())
    calls: list[str] = []

    def fake_shell(cmd: str, timeout: int = 30) -> str:
        calls.append(cmd)
        if "topResumedActivity" in cmd:
            raise AdbError(["adb", "shell", cmd], 1, "")
        if "mResumedActivity" in cmd:
            return "  mResumedActivity: ActivityRecord{abc u12 com.zhiliaoapp.musically/.MainActivity}"
        return ""

    phone.shell = fake_shell  # type: ignore[method-assign]
    assert phone.fore_app() == ("com.zhiliaoapp.musically", 12)
    assert len(calls) == 2


def test_fore_app_falls_back_to_focused_window_then_current_user():
    phone = AdbPhone("adb", "127.0.0.1:5555", guard=_in_window_guard())

    def fake_shell_window(cmd: str, timeout: int = 30) -> str:
        if "dumpsys activity" in cmd:
            raise AdbError(["adb", "shell", cmd], 1, "")
        if "dumpsys window" in cmd:
            return "  mCurrentFocus=Window{99 u10 com.instagram.android/com.instagram.mainactivity.MainActivity}"
        return ""

    phone.shell = fake_shell_window  # type: ignore[method-assign]
    assert phone.fore_app() == ("com.instagram.android", 10)

    def fake_shell_all_empty(cmd: str, timeout: int = 30) -> str:
        if "dumpsys" in cmd:
            raise AdbError(["adb", "shell", cmd], 1, "")
        if "get-current-user" in cmd:
            return "12"
        return ""

    phone.shell = fake_shell_all_empty  # type: ignore[method-assign]
    assert phone.fore_app() == ("", 12)
    assert phone.focused_window() == ""


def test_screen_no_lock_and_env_bypass_phone_lock(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(cli, "require_window", lambda mode="post": None)
    acquired: list[int] = []

    class SpyLock:
        def __init__(self, *args, **kwargs):
            pass

        def acquire(self, wait_s=60):
            acquired.append(1)

        def release(self):
            pass

    monkeypatch.setattr(cli, "PhoneLock", SpyLock)
    monkeypatch.setattr(cli, "cmd_screen", lambda args, s: cli.EXIT_OK)
    monkeypatch.delenv("ROBOTAPP_LOCK_HELD", raising=False)

    assert cli.main(["--fake", "screen", "--no-lock"]) == cli.EXIT_OK
    assert acquired == []

    monkeypatch.setenv("ROBOTAPP_LOCK_HELD", "1")
    assert cli.main(["--fake", "screen"]) == cli.EXIT_OK
    assert acquired == []

    monkeypatch.delenv("ROBOTAPP_LOCK_HELD", raising=False)
    assert cli.main(["--fake", "screen"]) == cli.EXIT_OK
    assert acquired == [1]


# -- Popup rule: TikTok lock-screen overlay permission --------------------------------------------
def test_tiktok_lockscreen_overlay_popup_dismisses_denied_or_backs():
    el_prompt = Element(
        text="TikTok requests permission to display an overlay on the lock screen.",
        desc="", resource_id="", bounds=(100, 700, 980, 820), clickable=False, enabled=True,
    )
    el_denied = Element(
        text="DENIED", desc="", resource_id="", bounds=(150, 900, 480, 990), clickable=True, enabled=True,
    )
    el_allow = Element(
        text="ALLOWED", desc="", resource_id="", bounds=(560, 900, 900, 990), clickable=True, enabled=True,
    )
    matched = match_known([el_prompt, el_denied, el_allow], platform="tiktok")
    assert matched is not None
    assert matched.rule.id == "tiktok_lockscreen_overlay"
    assert matched.action == "tap"
    assert matched.matched_label == "denied"

    fallback = match_known([el_prompt, el_allow], platform="tiktok")
    assert fallback is not None
    assert fallback.rule.id == "tiktok_lockscreen_overlay"
    assert fallback.action == "back"

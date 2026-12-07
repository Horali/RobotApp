"""Tests for D14: login policy (one login per account, max 2/day, stop on CAPTCHA, never move devices/spaces)."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import pytest

from robotapp import cli, login_policy
from robotapp.config import Settings
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen
from robotapp.journal import Journal
from robotapp.window import WIB, WindowGuard


def _guard() -> WindowGuard:
    return WindowGuard(clock=lambda: datetime(2026, 12, 7, 7, 30, tzinfo=WIB))


def test_login_policy_enforces_one_login_device_lock_captcha_stop_and_two_per_day(tmp_path: Path):
    journal = Journal(tmp_path / "robot.db")
    try:
        # Fresh account: allowed.
        login_policy.check_login_allowed(
            journal, platform="tiktok", user=12, profile_id="p1", email="a@example.com", device_id="infinix-1"
        )

        # Bind after successful login: second login without allow_relogin is refused!
        login_policy.record_device_binding(
            journal, platform="tiktok", device_id="infinix-1", user=12, profile_id="p1", email="a@example.com"
        )
        with pytest.raises(NeedsHuman, match="already logged in") as exc_already:
            login_policy.check_login_allowed(
                journal, platform="tiktok", user=12, profile_id="p1", email="a@example.com", device_id="infinix-1"
            )
        assert exc_already.value.kind == "already_logged_in"

        # Moving to a different device is ALWAYS refused (even with allow_relogin=True)!
        with pytest.raises(NeedsHuman, match="different device") as exc_dev:
            login_policy.check_login_allowed(
                journal, platform="tiktok", user=12, profile_id="p1", email="a@example.com",
                device_id="samsung-2", allow_relogin=True,
            )
        assert exc_dev.value.kind == "device_change"

        # Moving to a different Android user space is ALSO refused!
        with pytest.raises(NeedsHuman, match="between Android spaces") as exc_space:
            login_policy.check_login_allowed(
                journal, platform="tiktok", user=10, profile_id="p1", email="a@example.com",
                device_id="infinix-1", allow_relogin=True,
            )
        assert exc_space.value.kind == "device_change"

        # CAPTCHA stop halts retries until a later human/done login!
        journal.start_job("j-cap", "login", payload={"platform": "tiktok", "user": 10, "profile": "p2"})
        login_policy.record_captcha_stop(journal, "j-cap", platform="tiktok", user=10, profile_id="p2", why="puzzle")
        with pytest.raises(NeedsHuman, match="CAPTCHA") as exc_cap:
            login_policy.check_login_allowed(
                journal, platform="tiktok", user=10, profile_id="p2", device_id="infinix-1"
            )
        assert exc_cap.value.kind == "captcha"

        # Max 2 tries a day per (platform, user / profile_id)!
        today = datetime.now(WIB).date()
        journal.start_job("j-1", "login", payload={"platform": "instagram", "user": 12, "profile": "p3"})
        journal.set_state("j-1", "failed")
        login_policy.check_login_allowed(
            journal, platform="instagram", user=12, profile_id="p3", device_id="infinix-1", day=today
        )
        journal.start_job("j-2", "login", payload={"platform": "instagram", "user": 12, "profile": "p3"})
        journal.set_state("j-2", "failed")
        with pytest.raises(NeedsHuman, match="2/2 login tries today") as exc_cap2:
            login_policy.check_login_allowed(
                journal, platform="instagram", user=12, profile_id="p3", device_id="infinix-1", day=today
            )
        assert exc_cap2.value.kind == "login_cap"
    finally:
        journal.close()


def test_cmd_login_blocks_third_try_and_records_captcha_stop(tmp_path: Path, monkeypatch):
    phone = FakePhone(guard=_guard())
    phone.expect(r"getprop ro\.serialno", "INFX123")
    settings = Settings.load()
    settings.data_dir = tmp_path

    class StubChameleon:
        def __init__(self, *a, **k):
            pass

        def login_identity(self, profile_id, platform):
            return ("user@example.com", "acct-1")

    class CaptchaLogin:
        def __init__(self, *a, **k):
            pass

        def login(self, *a, **k):
            raise NonRecoverableStop("TikTok showed a puzzle CAPTCHA", kind="captcha", scope="brand")

    monkeypatch.setattr(cli, "build", lambda args, s, mode="post": (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda p, s: FakeScreen())
    monkeypatch.setattr(cli, "Chameleon", StubChameleon)
    monkeypatch.setattr(cli, "enter_space", lambda p, u: None)
    monkeypatch.setattr(cli, "leave_space", lambda p: None)
    monkeypatch.setattr(cli, "_ensure_vpn_up", lambda *a, **k: None)

    import robotapp.login.tiktok as tt_login_mod
    monkeypatch.setattr(tt_login_mod, "TikTokLogin", CaptchaLogin)

    events: list[dict] = []
    monkeypatch.setattr(cli, "emit", events.append)

    args1 = argparse.Namespace(
        platform="tiktok", user=12, profile_id="p-cap", email="", package="",
        code="", code_file="", job="login-cap-1", keep_space=False, force=False,
    )
    assert cli.cmd_login(args1, settings) == cli.EXIT_NEEDS

    # Second attempt is blocked BEFORE touching the space because CAPTCHA stop is active!
    entered = []
    monkeypatch.setattr(cli, "enter_space", lambda p, u: entered.append(u))
    args2 = argparse.Namespace(
        platform="tiktok", user=12, profile_id="p-cap", email="", package="",
        code="", code_file="", job="login-cap-2", keep_space=False, force=True,
    )
    assert cli.cmd_login(args2, settings) == cli.EXIT_NEEDS
    assert entered == []
    assert any(e.get("t") == "needs" and "CAPTCHA" in str(e.get("why", "")) for e in events)

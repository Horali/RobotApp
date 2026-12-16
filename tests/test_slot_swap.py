"""Offline tests for the phone slot-swap runner, safety boundaries, and standalone guard-check."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from robotapp import cli, login_policy
from robotapp.bridge_events import BridgeClient
from robotapp.config import Settings
from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, FakeScreen, fake_swap_guard
from robotapp.journal import Journal
from robotapp.log import Secret
from robotapp.login.common import AccountResult
from robotapp.secrets import NotSaved
from robotapp.slot_swap import (
    SWAP_APP_ORDER,
    classify_swap_exception,
    run_guard_check,
    run_queued_swap_jobs,
    run_swap_job,
)
from robotapp.warmup import brand_files
from robotapp.window import BUILD_MODE_ENV, WIB, LockHeld, OutsideWindow, PhoneLock, WindowGuard, swap_window_allowed

from tests.test_bridge_events import _FakeBridgeServer


def _make_brand(
    brand_id: str,
    *,
    name: str,
    user: int,
    route: str = "gmail",
    proxy_id: str | None = "dbe4201d-8721-48e2-8488-e1c09ab59f3a",
    tt_handle: str = "brandtt",
    ig_handle: str = "brandig",
    yt_handle: str = "brandyt",
    ig_enabled: bool = True,
) -> dict[str, Any]:
    signin: dict[str, Any]
    if route == "gmail":
        signin = {"route": "gmail", "gmail": "brandmain@gmail.com", "tiktok_email": None, "instagram_email": None}
        tt_et, ig_et, yt_et = "google_signin", "gmail", "gmail"
    else:
        signin = {
            "route": "devloop",
            "gmail": "brandyt@gmail.com",
            "tiktok_email": "brandtt@devloop.store",
            "instagram_email": "brandig@devloop.store",
        }
        tt_et, ig_et, yt_et = "devloop_alias", "devloop_alias", "gmail"
    return {
        "schema_version": 1,
        "brand_id": brand_id,
        "brand_key": brand_id[:8],
        "name": name,
        "aliases": [name.lower()],
        "kind": "niche",
        "owner": "Queen Hora",
        "notes": "",
        "niche": {
            "topic": "gaming",
            "gaming": True,
            "keywords": ["gaming"],
            "search_queries": ["gaming clips"],
        },
        "platforms": {
            "tiktok": {"enabled": True, "handle": tt_handle, "package": "com.ss.android.ugc.trill" if user == 0 else "com.zhiliaoapp.musically", "email_type": tt_et},
            "instagram": {"enabled": ig_enabled, "handle": ig_handle if ig_enabled else "", "email_type": ig_et},
            "youtube": {"enabled": True, "handle": yt_handle, "email_type": yt_et},
        },
        "signin": signin,
        "device": {
            "mode": "phone",
            "phone_model": "Infinix_X6815D",
            "phone_space_user": user,
            "chameleon_profile_ids": {
                "tiktok": f"pid-tt-{brand_id[:6]}",
                "instagram": f"pid-ig-{brand_id[:6]}",
                "youtube": f"pid-yt-{brand_id[:6]}",
            },
        },
        "proxy_id": proxy_id,
        "locale": {"region": "ID" if user == 0 else "US", "timezone": "Asia/Jakarta" if user == 0 else "America/New_York", "language": "id-ID" if user == 0 else "en-US", "target_locale": "id-ID" if user == 0 else "en-US"},
        "caps": {"test_brand": False, "uncapped": False},
    }


class _FakeChameleon:
    def __init__(self, *, email_passwords: dict[str, str] | None = None, platform_passwords: dict[tuple[str, str], str] | None = None) -> None:
        self.email_passwords = dict(email_passwords or {})
        self.platform_passwords = dict(platform_passwords or {})
        self.password_calls: list[tuple[str, str]] = []

    def resolve_account_from_chameleon(self, *, email: str = "", profile_id: str = "", platform: str = "") -> tuple[str, str, str]:
        if email:
            return email, f"acct:{email.lower()}", profile_id
        return "", "", profile_id

    def email_account_by_address(self, email: str) -> dict[str, Any] | None:
        return {"id": f"acct:{email.lower()}", "address": email.lower()}

    def email_password(self, account_id: str) -> Secret:
        self.password_calls.append(("email", account_id))
        if account_id in self.email_passwords:
            return Secret(self.email_passwords[account_id])
        raise NotSaved(f"no password saved for {account_id}")

    def platform_password(self, profile_id: str, platform: str) -> Secret:
        self.password_calls.append(("platform", f"{profile_id}:{platform}"))
        key = (profile_id, platform)
        if key in self.platform_passwords:
            return Secret(self.platform_passwords[key])
        raise NotSaved(f"no {platform} password saved for {profile_id}")


def test_swap_window_blocks_0530_to_1000_even_with_build_mode(monkeypatch) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    blocked_times = [
        datetime(2026, 12, 16, 5, 30, tzinfo=WIB),
        datetime(2026, 12, 16, 7, 15, tzinfo=WIB),
        datetime(2026, 12, 16, 9, 59, tzinfo=WIB),
    ]
    allowed_times = [
        datetime(2026, 12, 16, 5, 29, tzinfo=WIB),
        datetime(2026, 12, 16, 10, 0, tzinfo=WIB),
        datetime(2026, 12, 16, 22, 30, tzinfo=WIB),
    ]
    for dt in blocked_times:
        assert swap_window_allowed(dt) is False
        guard = WindowGuard(mode="swap", clock=lambda d=dt: d)
        with pytest.raises(OutsideWindow):
            guard.check("swap test")
        with pytest.raises(OutsideWindow):
            guard.check_post("swap never posts")
    for dt in allowed_times:
        assert swap_window_allowed(dt) is True
        guard = WindowGuard(mode="swap", clock=lambda d=dt: d)
        guard.check("swap allowed")
        with pytest.raises(OutsideWindow):
            guard.check_post("swap never posts")


def test_gmail_route_swap_adds_gmail_first_switches_all_three_and_never_clears_data(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "11111111111111111111111111111111"
    doc = _make_brand(brand_id, name="GmailBrand", user=11, route="gmail", tt_handle="gtt", ig_handle="gig", yt_handle="gyt")
    brand_files.save_brand_file(doc, bdir)

    srv = _FakeBridgeServer(token="tok")
    phone = FakePhone(guard=fake_swap_guard())
    phone.battery_temp = 385  # 38.5 C (< 43 C)
    screen = FakeScreen()
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    chameleon = _FakeChameleon(
        email_passwords={"acct:brandmain@gmail.com": "GmailSecret!1"},
        platform_passwords={("pid-ig-111111", "instagram"): "IgSecret!1"},
    )

    order: list[str] = []
    gmails_in_space: set[str] = set()
    on_screen: dict[str, str | None] = {"youtube": "@oldbrand", "tiktok": "@oldbrand", "instagram": "@oldbrand"}
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda _p, _u, em: em.lower() in gmails_in_space)

    class _FakeGoogle:
        def __init__(self, *a, **kw) -> None:
            pass

        def add_account(self, email, secret, user, **_kw):
            assert isinstance(secret, Secret) and secret.reveal() == "GmailSecret!1"
            order.append(f"google_add:{email}:u{user}")
            gmails_in_space.add(email.lower())
            return AccountResult(True, "google-add", "google", user, email, True, False, "done")

    class _FakeYT:
        def __init__(self, *a, **kw) -> None:
            pass

        def login_account(self, email, secret, user, *, switch=False, **_kw):
            assert switch is True and email == "brandmain@gmail.com"
            assert email.lower() in gmails_in_space
            order.append(f"youtube:{email}")
            on_screen["youtube"] = "@gyt"
            return AccountResult(True, "switch", "youtube", user, email, True, False, "done", handle="@gyt")

    class _FakeTT:
        def __init__(self, *a, **kw) -> None:
            pass

        def login_account(self, email, secret, pkg, *, switch=False, method="", expected_handle="", **_kw):
            assert switch is True and method == "google" and secret is None
            assert email == "brandmain@gmail.com" and expected_handle == "gtt"
            order.append(f"tiktok:{method}:{email}")
            on_screen["tiktok"] = "@gtt"
            return AccountResult(True, "switch", "tiktok", 11, email, True, False, "done", handle="@gtt")

    class _FakeIG:
        def __init__(self, *a, **kw) -> None:
            pass

        def login_account(self, email, secret, pkg, *, switch=False, expected_handle="", **_kw):
            assert switch is True and email == "brandmain@gmail.com" and expected_handle == "gig"
            assert isinstance(secret, Secret) and secret.reveal() == "IgSecret!1"
            order.append(f"instagram:{email}")
            on_screen["instagram"] = "@gig"
            return AccountResult(True, "switch", "instagram", 11, email, True, False, "done", handle="@gig")

    try:
        outcome = run_swap_job(
            {"job_id": "swap_gmail_1", "brand_id": brand_id, "user": 11},
            phone=phone,
            screen=screen,
            settings=settings,
            journal=journal,
            chameleon=chameleon,
            bridge=bridge,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (on_screen[platform], None),
            google_cls=_FakeGoogle,  # type: ignore[arg-type]
            youtube_cls=_FakeYT,  # type: ignore[arg-type]
            tiktok_cls=_FakeTT,  # type: ignore[arg-type]
            instagram_cls=_FakeIG,  # type: ignore[arg-type]
        )
        assert outcome.state == "ready"
        assert order == [
            "google_add:brandmain@gmail.com:u11",
            "youtube:brandmain@gmail.com",
            "tiktok:google:brandmain@gmail.com",
            "instagram:brandmain@gmail.com",
        ]
        # Never called pm clear or pm uninstall
        assert not any("pm clear" in c or "pm uninstall" in c for c in phone.commands)
        # Returned to User 0 + Jakarta timezone on teardown
        assert phone.current == 0
        assert phone.zone == "Asia/Jakarta"
        # Bridge saw running updates and ONLY one terminal ready at the end
        states = [u[1]["state"] for u in srv.job_updates]
        assert states[0] == "running" and states[-1] == "ready"
        assert states.count("ready") == 1
        # No password leaked into bridge events
        assert "GmailSecret" not in json.dumps(srv.events)
        assert "IgSecret" not in json.dumps(srv.events)
    finally:
        srv.close()


def test_devloop_route_uses_devloop_emails_for_tt_ig_and_gmail_for_yt(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "22222222222222222222222222222222"
    doc = _make_brand(brand_id, name="DevloopBrand", user=12, route="devloop", tt_handle="dtt", ig_handle="dig", yt_handle="dyt")
    brand_files.save_brand_file(doc, bdir)

    phone = FakePhone(guard=fake_swap_guard())
    screen = FakeScreen()
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    chameleon = _FakeChameleon(
        email_passwords={"acct:brandyt@gmail.com": "YtSecret!1"},
        platform_passwords={
            ("pid-tt-222222", "tiktok"): "TtDevSecret!1",
            ("pid-ig-222222", "instagram"): "IgDevSecret!1",
        },
    )
    calls: list[tuple[str, str, str]] = []
    on_screen: dict[str, str | None] = {"youtube": None, "tiktok": None, "instagram": None}
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda _p, _u, _em: True)

    class _YT:
        def __init__(self, *a, **kw) -> None: ...
        def login_account(self, email, secret, user, **_kw):
            calls.append(("youtube", "google", email))
            on_screen["youtube"] = "@dyt"
            return AccountResult(True, "switch", "youtube", user, email, True, False, "done", handle="@dyt")

    class _TT:
        def __init__(self, *a, **kw) -> None: ...
        def login_account(self, email, secret, pkg, *, method="", **_kw):
            assert secret is not None and secret.reveal() == "TtDevSecret!1"
            calls.append(("tiktok", method, email))
            on_screen["tiktok"] = "@dtt"
            return AccountResult(True, "switch", "tiktok", 12, email, True, False, "done", handle="@dtt")

    class _IG:
        def __init__(self, *a, **kw) -> None: ...
        def login_account(self, email, secret, pkg, **_kw):
            assert secret is not None and secret.reveal() == "IgDevSecret!1"
            calls.append(("instagram", "email", email))
            on_screen["instagram"] = "@dig"
            return AccountResult(True, "switch", "instagram", 12, email, True, False, "done", handle="@dig")

    outcome = run_swap_job(
        {"job_id": "swap_dev_1", "brand_id": brand_id, "user": 12},
        phone=phone,
        screen=screen,
        settings=settings,
        journal=journal,
        chameleon=chameleon,
        brands_dir=bdir,
        sleep=lambda _s: None,
        read_handle_fn=lambda _p, _s, *, platform, **_k: (on_screen[platform], None),
        youtube_cls=_YT,  # type: ignore[arg-type]
        tiktok_cls=_TT,  # type: ignore[arg-type]
        instagram_cls=_IG,  # type: ignore[arg-type]
    )
    assert outcome.state == "ready"
    assert calls == [
        ("youtube", "google", "brandyt@gmail.com"),
        ("tiktok", "email", "brandtt@devloop.store"),
        ("instagram", "email", "brandig@devloop.store"),
    ]


def test_already_matching_handles_skip_login_and_consume_zero_daily_tries(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "33333333333333333333333333333333"
    doc = _make_brand(brand_id, name="ReadyBrand", user=10, route="gmail", tt_handle="rtt", ig_handle="rig", yt_handle="ryt")
    brand_files.save_brand_file(doc, bdir)

    phone = FakePhone(guard=fake_swap_guard())
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)

    class _Boom:
        def __init__(self, *a, **kw) -> None:
            raise AssertionError("login flow must not be invoked when handle already matches")

    handles = {"youtube": "@ryt", "tiktok": "@rtt", "instagram": "@rig"}
    outcome = run_swap_job(
        {"job_id": "swap_ready_1", "brand_id": brand_id, "user": 10},
        phone=phone,
        screen=FakeScreen(),
        settings=settings,
        journal=journal,
        brands_dir=bdir,
        sleep=lambda _s: None,
        read_handle_fn=lambda _p, _s, *, platform, **_k: (handles[platform], None),
        google_cls=_Boom,  # type: ignore[arg-type]
        youtube_cls=_Boom,  # type: ignore[arg-type]
        tiktok_cls=_Boom,  # type: ignore[arg-type]
        instagram_cls=_Boom,  # type: ignore[arg-type]
    )
    assert outcome.state == "ready"
    assert all(outcome.apps[a].already_ready for a in SWAP_APP_ORDER)
    assert all(journal.account_tries_today(a, 10) == 0 for a in SWAP_APP_ORDER)


def test_needs_you_cases_signup_wrong_account_captcha_phone_password_daily_limit(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "44444444444444444444444444444444"
    # Empty IG handle -> needs_signup; TT & YT have handles
    doc = _make_brand(brand_id, name="NeedsYouBrand", user=11, route="gmail", tt_handle="nytt", ig_handle="", yt_handle="nyyt")
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    srv = _FakeBridgeServer(token="tok")
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda _p, _u, _em: True)

    try:
        # 1. Empty IG handle -> needs_signup (YT and TT already ready, job still ends in needs_you!)
        outcome = run_swap_job(
            {"job_id": "swap_ny_1", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: ({"youtube": "@nyyt", "tiktok": "@nytt"}.get(platform), None),
        )
        assert outcome.state == "needs_you"
        assert outcome.app == "instagram"
        assert outcome.detail.startswith("needs_signup")
        assert srv.job_updates[-1][1]["state"] == "needs_you"

        # 2. Post-login wrong account -> needs_you / wrong_account
        class _WrongTT:
            def __init__(self, *a, **kw) -> None: ...
            def login_account(self, email, secret, pkg, **_kw):
                return AccountResult(True, "switch", "tiktok", 11, email, True, False, "done", handle="@someoneelse")

        wrong_out = run_swap_job(
            {"job_id": "swap_ny_2", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            requested_apps=("tiktok",),
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
            tiktok_cls=_WrongTT,  # type: ignore[arg-type]
        )
        assert wrong_out.state == "needs_you" and wrong_out.detail.startswith("wrong_account")

        # 3. CAPTCHA -> records captcha stop and refuses second automatic retry!
        tt_attempts = [0]

        class _CaptchaTT:
            def __init__(self, *a, **kw) -> None: ...
            def login_account(self, *_a, **_kw):
                tt_attempts[0] += 1
                raise NeedsHuman("TikTok slider CAPTCHA appeared")

        cap1 = run_swap_job(
            {"job_id": "swap_ny_3", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            requested_apps=("tiktok",),
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
            tiktok_cls=_CaptchaTT,  # type: ignore[arg-type]
        )
        assert cap1.state == "needs_you" and cap1.detail.startswith("captcha")
        assert tt_attempts[0] == 1
        assert login_policy.has_open_captcha_stop(journal, platform="tiktok", user=11, profile_id="pid-tt-444444")

        cap2 = run_swap_job(
            {"job_id": "swap_ny_4", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            requested_apps=("tiktok",),
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
            tiktok_cls=_CaptchaTT,  # type: ignore[arg-type]
        )
        assert cap2.state == "needs_you" and cap2.detail.startswith("captcha")
        assert tt_attempts[0] == 1  # NEVER retried after CAPTCHA!

        # 4. Phone number wall, missing password, and daily 3/day cap
        assert classify_swap_exception(NeedsHuman("Add your phone number to verify"), app="tiktok")[1].startswith("phone_number")
        assert classify_swap_exception(NotSaved("no instagram password"), app="instagram")[1].startswith("password_missing")

        for i in range(3):
            journal.start_job(f"prev-ig-{i}", "account_login", payload={"platform": "instagram", "user": 11, "dry_run": False})
        doc["platforms"]["instagram"]["handle"] = "nyig"
        brand_files.save_brand_file(doc, bdir)
        lim = run_swap_job(
            {"job_id": "swap_ny_5", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            requested_apps=("instagram",),
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
        )
        assert lim.state == "needs_you" and lim.detail.startswith("daily_login_limit")
    finally:
        srv.close()


def test_thermal_start_deferral_and_user0_indo_no_vpn(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    indo_id = "55555555555555555555555555555555"
    doc = _make_brand(indo_id, name="IndoU0", user=0, route="gmail", proxy_id=None, tt_handle="u0tt", ig_handle="", yt_handle="u0yt", ig_enabled=False)
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)

    # Hot phone (>= 43.0 C) defers cleanly without marking failed
    hot_phone = FakePhone(guard=fake_swap_guard())
    hot_phone.battery_temp = 435  # 43.5 C
    deferred = run_swap_job(
        {"job_id": "swap_hot", "brand_id": indo_id, "user": 0},
        phone=hot_phone,
        screen=FakeScreen(),
        settings=settings,
        journal=journal,
        brands_dir=bdir,
        sleep=lambda _s: None,
    )
    assert deferred.deferred is True and deferred.state == "queued"

    # Cool phone on User 0 keeps Asia/Jakarta timezone and runs without VPN
    cool_phone = FakePhone(guard=fake_swap_guard())
    cool_phone.battery_temp = 380  # 38.0 C
    ok_u0 = run_swap_job(
        {"job_id": "swap_u0", "brand_id": indo_id, "user": 0},
        phone=cool_phone,
        screen=FakeScreen(),
        settings=settings,
        journal=journal,
        brands_dir=bdir,
        sleep=lambda _s: None,
        read_handle_fn=lambda _p, _s, *, platform, **_k: ({"youtube": "@u0yt", "tiktok": "@u0tt"}[platform], None),
    )
    assert ok_u0.state == "ready"
    assert cool_phone.zone == "Asia/Jakarta"
    assert not any("America/New_York" in c for c in cool_phone.commands)


def test_run_queued_swap_jobs_skips_lock_when_empty_and_honors_phone_lock(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    srv = _FakeBridgeServer(token="tok")
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)

    # Hold the fallback lock file; when 0 jobs are queued, run_queued_swap_jobs returns [] without touching PhoneLock!
    lock = PhoneLock(fallback=settings.data_dir / "phone.lock")
    lock.acquire(wait_s=0)
    try:
        empty = run_queued_swap_jobs(
            settings=settings,
            bridge=bridge,
            phone_factory=lambda: (_ for _ in ()).throw(AssertionError("should not build phone when empty")),
            lock_wait_s=0.1,
        )
        assert empty == []

        # Once a job IS queued, it respects PhoneLock and raises LockHeld (never breaks lock!)
        srv.queued_jobs = [{"job_id": "swap_lock_1", "user": 11, "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95", "state": "queued"}]
        with pytest.raises(LockHeld):
            run_queued_swap_jobs(
                settings=settings,
                bridge=bridge,
                phone_factory=lambda: (FakePhone(guard=fake_swap_guard()), FakeScreen()),
                lock_wait_s=0.05,
            )
    finally:
        lock.release()
        srv.close()


def test_run_guard_check_and_cli_guard_check(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    srv = _FakeBridgeServer(token="tok")
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)

    try:
        good_handles = {"youtube": "@vtubersclips90", "tiktok": "@vtubersclips70", "instagram": "@horalixscripts8"}
        res_ok = run_guard_check(
            brand_ref="a3fbbea9b9fb493bb1473577aa94ad95",
            user=11,
            apps=SWAP_APP_ORDER,
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            bridge=bridge,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (good_handles[platform], None),
        )
        assert len(res_ok) == 3 and all(r.ok for r in res_ok)
        assert [e["kind"] for e in srv.events] == ["guard_ok", "guard_ok", "guard_ok"]

        bad_handles = {"youtube": "@vtubersclips90", "tiktok": "@wrongbrand", "instagram": "@horalixscripts8"}
        res_bad = run_guard_check(
            brand_ref="a3fbbea9b9fb493bb1473577aa94ad95",
            user=11,
            apps=SWAP_APP_ORDER,
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            bridge=bridge,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (bad_handles[platform], None),
        )
        assert any(r.platform == "tiktok" and not r.ok and r.reason == "wrong_account" for r in res_bad)
        assert any(e["kind"] == "guard_fail" and e["app"] == "tiktok" for e in srv.events)
    finally:
        srv.close()


def test_cli_swap_jobs_and_guard_check_fake_end_to_end(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    monkeypatch.setattr(cli, "require_window", lambda _m="post": None)
    data_dir = tmp_path / "data"
    srv = _FakeBridgeServer(token="tok-cli")
    srv.queued_jobs = [{
        "job_id": "swap_cli_1",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "state": "queued",
    }]
    monkeypatch.setattr(
        "robotapp.config.Settings.load",
        classmethod(lambda cls: cls(data_dir=data_dir, bridge_url=srv.url, bridge_token="tok-cli")),
    )
    good_handles = {"youtube": "@vtubersclips90", "tiktok": "@vtubersclips70", "instagram": "@horalixscripts8"}
    monkeypatch.setattr(
        "robotapp.slot_swap.read_app_handle_readonly",
        lambda _p, _s, *, platform, **_k: (good_handles[platform], None),
    )
    # Also patch the default parameter binding on run_swap_job / run_guard_check via wrapper
    orig_run_swap = cli.cmd_swap_jobs
    try:
        rc_guard = cli.main(["--fake", "guard-check", "--brand", "vtubers", "--user", "11", "--app", "all"])
        out_lines = [json.loads(ln) for ln in capsys.readouterr().out.strip().splitlines() if ln.strip()]
        assert rc_guard == cli.EXIT_OK
        assert any(ev.get("t") == "guard_check_done" and ev.get("ok") is True for ev in out_lines)

        # CLI swap-jobs against fake bridge server with 1 queued job -> completes ready!
        rc_swap = cli.main(["--fake", "swap-jobs"])
        assert rc_swap == cli.EXIT_OK
        swap_lines = [json.loads(ln) for ln in capsys.readouterr().out.strip().splitlines() if ln.strip()]
        assert any(ev.get("t") == "swap_job" and ev.get("state") == "ready" for ev in swap_lines)
        assert srv.job_updates[-1][1]["state"] == "ready"

        # CLI swap-jobs against fake bridge server with 0 jobs exits OK without locking phone
        srv.queued_jobs = []
        rc_empty = cli.main(["--fake", "swap-jobs"])
        assert rc_empty == cli.EXIT_OK
        empty_lines = [json.loads(ln) for ln in capsys.readouterr().out.strip().splitlines() if ln.strip()]
        assert any(ev.get("name") == "swap_jobs_empty" for ev in empty_lines)
    finally:
        assert orig_run_swap is cli.cmd_swap_jobs
        srv.close()

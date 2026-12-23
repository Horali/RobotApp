"""Offline tests for sign-up slot jobs and for moving a space to another brand's proxy."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import cli, vpn
from robotapp.bridge_events import BridgeClient, BridgeError
from robotapp.config import Settings
from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, FakeScreen, fake_swap_guard
from robotapp.journal import Journal
from robotapp.login.common import AccountResult
from robotapp.slot_swap import run_swap_job
from robotapp.warmup import brand_files

from tests.test_bridge_events import _FakeBridgeServer
from tests.test_slot_swap import _FakeChameleon, _make_brand

BRAND = "55555555555555555555555555555555"


@pytest.fixture
def env(monkeypatch, tmp_path: Path):
    """A proxied Gmail brand with no handles in User 11, plus app fakes that sign up."""
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda _p, _u, _em: True)
    bdir = tmp_path / "brands"
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    srv = _FakeBridgeServer(token="tok")
    e = SimpleNamespace(
        bdir=bdir, settings=settings, srv=srv, journal=Journal(settings.db_path), calls=[], screen={},
        made={"youtube": "@moneyyt", "tiktok": "@moneytt", "instagram": "@moneyig"}, error=None,
    )

    def flow(app: str):
        class _Flow:
            def __init__(self, *a, **kw) -> None: ...

            def logout_account(self, pkg, *, dry_run=False, **_kw):
                e.calls.append((app, "logout"))
                return AccountResult(True, "logout", app, 11, "", False, dry_run, "logged_out")

            def signup_account(self, email, secret, _where, *, display_name="", birth_year=1999, **_kw):
                e.calls.append((app, "signup"))
                assert email == "brandmain@gmail.com" and display_name == "Money Clips"
                assert 1995 <= birth_year <= 2004
                if e.error:
                    raise e.error
                e.screen[app] = e.made[app]
                ok = e.made[app] is not None
                return AccountResult(ok, "signup", app, 11, email, ok, False, f"{app}_{'profile' if ok else 'feed'}", handle=e.made[app])

            def login_account(self, email, *_a, **_kw):
                e.calls.append((app, "login"))
                e.screen[app] = e.made[app]
                return AccountResult(True, "switch", app, 11, email, True, False, "done", handle=e.made[app])

        return _Flow

    def save(**kw):
        opts = {"name": "Money Clips", "user": 11, "tt_handle": "", "ig_handle": "", "yt_handle": "", **kw}
        brand_files.save_brand_file(_make_brand(BRAND, **opts), bdir)

    def run(mode="signup", user=11, chameleon=True, **kw):
        return run_swap_job(
            {"job_id": f"swap_{len(srv.job_updates)}", "brand_id": BRAND, "user": user, "mode": mode},
            phone=FakePhone(guard=fake_swap_guard()), screen=FakeScreen(), settings=settings, journal=e.journal,
            chameleon=_FakeChameleon(platform_passwords={("pid-ig-555555", "instagram"): "IgSecret!1"}) if chameleon else None,
            bridge=BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path), brands_dir=bdir, sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (e.screen.get(platform), None),
            youtube_cls=flow("youtube"), tiktok_cls=flow("tiktok"), instagram_cls=flow("instagram"), **kw,
        )

    e.save, e.run = save, run
    save()
    yield e
    srv.close()


def test_signup_signs_out_the_old_account_makes_each_new_one_and_reports_the_handles(env) -> None:
    out = env.run()
    assert out.state == "ready", out.detail
    assert env.calls == [
        ("youtube", "signup"), ("tiktok", "logout"), ("tiktok", "signup"), ("instagram", "logout"), ("instagram", "signup"),
    ]
    saved = {u["app"]: u["handle"] for _j, u in env.srv.job_updates if u["detail"] == "signed_up"}
    assert saved == {"youtube": "moneyyt", "tiktok": "moneytt", "instagram": "moneyig"}


def test_plain_swap_never_signs_up(env) -> None:
    out = env.run(mode="swap")
    assert out.state == "needs_you" and out.detail.startswith("needs_signup") and env.calls == []


def test_app_that_already_has_a_handle_is_switched_not_signed_up(env) -> None:
    env.save(tt_handle="moneytt")
    out = env.run()
    assert out.state == "ready", out.detail
    assert ("tiktok", "login") in env.calls and ("tiktok", "signup") not in env.calls


def test_an_account_is_never_made_twice(env) -> None:
    assert env.run().state == "ready"
    env.calls.clear()
    env.screen.clear()  # signed out again, and ClipMaker never saved the handles
    out = env.run()
    assert out.state == "ready", out.detail
    assert [c[1] for c in env.calls] == ["login", "login", "login"]


def test_made_account_with_an_unreadable_handle_asks_once_and_never_signs_up_again(env) -> None:
    env.made["tiktok"] = None
    out = env.run(requested_apps=("tiktok",))
    assert out.state == "needs_you" and "handle is unknown" in out.detail
    env.calls.clear()
    out = env.run(requested_apps=("tiktok",))
    assert out.state == "needs_you" and "handle is unknown" in out.detail and env.calls == []


def test_captcha_stops_and_is_not_retried(env) -> None:
    env.error = NeedsHuman("TikTok slider CAPTCHA appeared")
    assert env.run(requested_apps=("tiktok",)).detail.startswith("captcha")
    env.calls.clear()
    assert env.run(requested_apps=("tiktok",)).detail.startswith("captcha")
    assert env.calls == []


def test_a_handle_of_another_brand_is_refused(env) -> None:
    other = _make_brand("66666666666666666666666666666666", name="Old Brand", user=12, tt_handle="moneytt")
    brand_files.save_brand_file(other, env.bdir)
    out = env.run(requested_apps=("tiktok",))
    assert out.state == "needs_you" and out.detail.startswith("wrong_account") and "Old Brand" in out.detail
    assert not [u for _j, u in env.srv.job_updates if u["detail"] == "signed_up"]


def test_unsaved_handle_is_reported_and_recovered_by_the_next_job(env, monkeypatch) -> None:
    real = BridgeClient.update_swap_job

    def refuse(self, job_id, **kw):
        if kw.get("detail") == "signed_up":
            raise BridgeError("brand file is locked")
        return real(self, job_id, **kw)

    monkeypatch.setattr(BridgeClient, "update_swap_job", refuse)
    out = env.run(requested_apps=("tiktok",))
    assert out.state == "needs_you" and "did not save" in out.detail
    monkeypatch.setattr(BridgeClient, "update_swap_job", real)
    env.calls.clear()
    env.run(requested_apps=("tiktok",))
    assert env.calls == []
    assert [u["handle"] for _j, u in env.srv.job_updates if u["detail"] == "signed_up"] == ["moneytt"]


def test_signup_refuses_without_its_own_network(env) -> None:
    assert "Chameleon" in env.run(chameleon=False).detail
    env.save(proxy_id=None)
    assert "no proxy" in env.run().detail
    env.save(user=0, proxy_id=None)
    assert "User 0" in env.run(user=0).detail
    assert env.calls == []


# -- a space must run on the proxy of the brand that is in it -----------------------------------------
UP = {"up": True, "always_on_app": vpn.SFA_PACKAGE, "lockdown": True, "sfa_alive": True}


@pytest.mark.parametrize(
    "bound, strict, rebuilt",
    [("old", False, True), ("old", True, True), ("new", True, False), ("", True, True), ("", False, False)],
)
def test_healthy_vpn_on_another_proxy_is_rebuilt(monkeypatch, tmp_path: Path, bound, strict, rebuilt) -> None:
    monkeypatch.setattr(vpn, "vpn_state", lambda *_a, **_k: dict(UP))
    settings = SimpleNamespace(data_dir=tmp_path)
    vpn.bind_proxy(settings, 11, bound)
    vpn.bind_proxy(settings, 12, "untouched")
    calls: list[int] = []
    ok = cli.ensure_vpn(
        None, None, None, settings, 11, "new", lambda _e: None, rebuild=lambda: calls.append(1) or dict(UP),
        sleep=lambda _s: None, require_lockdown=True, strict_proxy=strict,
    )
    assert ok and bool(calls) is rebuilt
    assert vpn.bound_proxy(settings, 11) == ("new" if rebuilt or bound == "new" else "")
    assert vpn.bound_proxy(settings, 12) == "untouched"


def test_failed_rebuild_keeps_the_space_blocked(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(vpn, "vpn_state", lambda *_a, **_k: dict(UP))
    settings = SimpleNamespace(data_dir=tmp_path)
    vpn.bind_proxy(settings, 11, "old")
    ok = cli.ensure_vpn(
        None, None, None, settings, 11, "new", lambda _e: None, rebuild=lambda: {"up": False}, sleep=lambda _s: None,
    )
    assert not ok and vpn.bound_proxy(settings, 11) == "old"

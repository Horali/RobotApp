"""Adversarial red-team tests for RobotApp @devloop.store fixes (RT-017 .. RT-021)."""

from __future__ import annotations

import email.utils
import json
import random
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import robotapp.cli as cli_mod
import robotapp.devloop_alias as alias_mod
import robotapp.log as log_mod
from robotapp.devloop_alias import create_and_link_alias, generate_devloop_alias
from robotapp.errors import RobotError
from robotapp.log import Secret
from robotapp.login.common import BLOCKED_PROFILE_IDS, GmailCodeReader
from robotapp.login.devloop import DevloopCodeReader, is_devloop_email
from robotapp.login.google import GoogleLogin, ensure_gmail_ready
from robotapp.login.instagram import INSTAGRAM as INSTAGRAM_PKG
from robotapp.login.instagram import InstagramLogin
from robotapp.login.youtube import YouTubeAccount
from robotapp.registry import Registry
from tests.test_devloop_codes import (
    CHAMELEON_TOKEN,
    DEVLOOP_TOKEN,
    FakeChameleon,
    FlowPhone,
    LocalServer,
    ReplayScreen,
    devloop_account,
    el,
    instagram_signup_ui,
    install_cli_env,
    install_no_gmail_spies,
    run_fake_cli,
)


class RawHttpServer:
    """Local HTTP server returning arbitrary raw bytes, status, and custom headers."""

    def __init__(self, handler):
        self._handler = handler
        self._lock = threading.Lock()
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # noqa: A003
                return

            def do_GET(self):  # noqa: N802
                req = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                }
                with outer._lock:
                    outer.requests.append(req)
                    status, headers, raw_body = outer._handler(req)
                data = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
                try:
                    if any(k.lower() == "date" for k in headers):
                        self.send_response_only(status)
                    else:
                        self.send_response(status)
                    has_ct = any(k.lower() == "content-type" for k in headers)
                    if not has_ct:
                        self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


@pytest.fixture(autouse=True)
def _clean_reader_state():
    DevloopCodeReader._CONSUMED_CODES.clear()
    DevloopCodeReader._SNAPSHOT_SINCE.clear()
    GmailCodeReader._CONSUMED_CODES.clear()
    yield
    DevloopCodeReader._CONSUMED_CODES.clear()
    DevloopCodeReader._SNAPSHOT_SINCE.clear()
    GmailCodeReader._CONSUMED_CODES.clear()


# -- RT-017: dry-run mutation & _CONSUMED_CODES poisoning ------------------------------------------

def test_rt017_instagram_signup_dry_run_stops_at_code_form_even_when_code_available(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "dry.ig.stop@devloop.store"
    code = "418075"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=INSTAGRAM_PKG)
        screen = instagram_signup_ui(phone)
        ig = InstagramLogin(phone, screen, None, user=11)
        res = ig.signup_account(alias, Secret("TestPass!123"), INSTAGRAM_PKG, dry_run=True)

        assert res.ok is True
        assert res.dry_run is True
        assert res.logged_in is False
        assert res.stopped_on == "instagram_signup_code_form"
        assert screen.state == "su_code"
        assert code not in screen.typed
        assert screen.secrets_typed == []
        assert (alias, code) not in DevloopCodeReader._CONSUMED_CODES
    assert calls == {"google_add": 0, "sync_gmail": 0}


def test_rt017_instagram_signup_dry_run_with_code_provider_stops_at_code_form(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    phone = FlowPhone(fore=INSTAGRAM_PKG)
    screen = instagram_signup_ui(phone)
    ig = InstagramLogin(phone, screen, None, user=11, code_provider=lambda: "552211")
    res = ig.signup_account("dry.provider@gmail.com", Secret("TestPass!123"), INSTAGRAM_PKG, dry_run=True)

    assert res.ok is True
    assert res.dry_run is True
    assert res.logged_in is False
    assert res.stopped_on == "instagram_signup_code_form"
    assert screen.state == "su_code"
    assert "552211" not in screen.typed
    assert screen.secrets_typed == []
    assert "552211" not in GmailCodeReader._CONSUMED_CODES


def test_rt017_devloop_poll_dry_run_code_provider_does_not_poison_consumed_codes() -> None:
    alias = "dry.cp@devloop.store"
    dry_code = DevloopCodeReader.poll_fresh_code(
        None,
        email=alias,
        app="tiktok",
        dry_run=True,
        code_provider=lambda: "778899",
    )
    assert dry_code == "778899"
    assert (alias, "778899") not in DevloopCodeReader._CONSUMED_CODES

    with LocalServer(lambda req: (200, {"code": "778899"})) as server:
        live_code = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            dry_run=False,
            wait_s=2.0,
            sleep=lambda s: None,
        )
    assert live_code == "778899"
    assert (alias, "778899") in DevloopCodeReader._CONSUMED_CODES


def test_rt017_gmail_poll_dry_run_code_provider_does_not_poison_consumed_codes() -> None:
    phone = FlowPhone(fore=INSTAGRAM_PKG, accounts_user11=["person@gmail.com"])
    dry_code = GmailCodeReader.poll_fresh_code(
        phone,
        user=11,
        email="person@gmail.com",
        app="instagram",
        existing=set(),
        dry_run=True,
        code_provider=lambda: "778899",
    )
    assert dry_code == "778899"
    assert "778899" not in GmailCodeReader._CONSUMED_CODES


# -- RT-018: strict OTP, payload checks, snapshot isolation, skew, cmd_login baseline --------------

def test_rt018_rejects_digit_concatenation_in_payload_and_code_provider() -> None:
    alias = "concat.guard@devloop.store"
    # code_provider must never concatenate scattered digits
    with LocalServer(lambda req: (404, {"error": "none"})) as server:
        cp_res = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=0.0,
            code_provider=lambda: "Err 50 in 2026",
            sleep=lambda s: None,
        )
    assert cp_res == ""

    responses = [
        (200, {"code": "Err 50 in 2026"}),
        (200, {"code": "12-34-56"}),
        (200, {"code": "code 123 and 456"}),
        (200, {"code": "654321"}),
    ]
    with LocalServer(lambda req: responses.pop(0)) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got == "654321"
    assert len(server.requests) == 4


def test_rt018_rejects_wrong_recipient_to_and_alias() -> None:
    alias = "target.alias@devloop.store"
    responses = [
        (200, {"code": "111222", "to": "other@devloop.store"}),
        (200, {"code": "222333", "alias": "victim@devloop.store"}),
        (200, {"code": "333444", "to": ""}),
        (200, {"code": "444555", "alias": alias.upper()}),
    ]
    with LocalServer(lambda req: responses.pop(0)) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got == "444555"
    assert len(server.requests) == 4


def test_rt018_rejects_wrong_sender_and_app() -> None:
    alias = "sender.guard@devloop.store"
    responses = [
        (200, {"code": "111222", "sender": "security@mail.instagram.com"}),
        (200, {"code": "222333", "sender": "tiktok@evil.com"}),
        (200, {"code": "333444", "app": "instagram"}),
        (200, {"code": "444555", "sender": "noreply@tiktok.com", "app": "tiktok"}),
    ]
    with LocalServer(lambda req: responses.pop(0)) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got == "444555"
    assert len(server.requests) == 4


def test_rt018_rejects_stale_time_before_effective_since() -> None:
    alias = "stale.guard@devloop.store"
    responses = [
        (200, {"code": "111222", "time": 1700000050}),
        (200, {"code": "333444", "time": 1700000105}),
    ]
    with LocalServer(lambda req: responses.pop(0)) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="instagram",
            since=1700000100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got == "333444"
    assert len(server.requests) == 2


def test_rt018_snapshot_no_cross_alias_global_clobber() -> None:
    alias_a = "alpha.one@devloop.store"
    alias_b = "beta.two@devloop.store"
    DevloopCodeReader.snapshot_existing(None, app="tiktok", email=alias_a, now=1700000500)
    assert ("", "tiktok") not in DevloopCodeReader._SNAPSHOT_SINCE

    now_ts = int(time.time())
    with LocalServer(lambda req: (200, {"code": "515253", "time": now_ts})) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias_b,
            app="tiktok",
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=2.0,
            sleep=lambda s: None,
        )
    assert got == "515253"
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(server.requests[0]["path"]).query)
    sent_since = int(qs["since"][0])
    assert sent_since != 1700000498
    assert abs(sent_since - (now_ts - 2)) <= 5


def test_rt018_default_since_is_tight_not_600s_stale_window() -> None:
    alias = "tight.window@devloop.store"
    now_ts = int(time.time())
    stale_ts = now_ts - 300
    with LocalServer(lambda req: (200, {"code": "889900", "time": stale_ts})) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=0.0,
            sleep=lambda s: None,
        )
    assert got == ""
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(server.requests[0]["path"]).query)
    sent_since = int(qs["since"][0])
    assert sent_since >= now_ts - 10


def test_rt018_server_date_header_clock_skew_both_directions() -> None:
    # Direction A: server clock is 120s ahead of local clock -> stale code at server_now - 60 rejected
    alias_a = "skew.ahead@devloop.store"
    local_now = int(time.time())
    server_now_ahead = local_now + 120
    date_ahead = email.utils.formatdate(server_now_ahead, usegmt=True)
    DevloopCodeReader.snapshot_existing(None, app="tiktok", email=alias_a, now=local_now)
    seq_a = [
        (200, {"Date": date_ahead}, json.dumps({"code": "111111", "time": server_now_ahead - 60})),
        (200, {"Date": date_ahead}, json.dumps({"code": "222222", "time": server_now_ahead + 2})),
    ]
    with RawHttpServer(lambda req: seq_a.pop(0)) as server:
        got_a = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias_a,
            app="tiktok",
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got_a == "222222"
    assert len(server.requests) == 2

    # Direction B: server clock is 120s behind local clock -> 404 with Date adjusts since downward
    alias_b = "skew.behind@devloop.store"
    local_now_b = int(time.time())
    server_now_behind = local_now_b - 120
    date_behind = email.utils.formatdate(server_now_behind, usegmt=True)
    DevloopCodeReader.snapshot_existing(None, app="instagram", email=alias_b, now=local_now_b)

    def handle_behind(req: dict):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(req["path"]).query)
        req_since = int(qs["since"][0])
        code_ts = server_now_behind + 1
        if code_ts < req_since:
            return 404, {"Date": date_behind}, json.dumps({"error": "not_found"})
        return 200, {"Date": date_behind}, json.dumps({"code": "333444", "time": code_ts})

    with RawHttpServer(handle_behind) as server:
        got_b = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias_b,
            app="instagram",
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got_b == "333444"
    assert len(server.requests) == 2


def test_rt018_cmd_login_records_devloop_snapshot_before_polling(monkeypatch, tmp_path) -> None:
    import sys as _sys

    alias = "login.snap@devloop.store"
    chameleon = FakeChameleon([devloop_account(alias)])
    install_cli_env(monkeypatch, chameleon.url, tmp_path=tmp_path)
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    monkeypatch.setattr(_sys.stdin, "isatty", lambda: False)

    seen: dict[str, object] = {}

    class _SpyTikTokLogin:
        def __init__(self, phone, screen, cham, *, emit=None, shots_dir=None, code_provider=None, user=0):
            self.code_provider = code_provider

        def login(self, profile_id, email, package):
            seen["snapshot_before_login"] = (alias, "tiktok") in DevloopCodeReader._SNAPSHOT_SINCE
            seen["code"] = self.code_provider()
            return type("Res", (), {"logged_in": False, "handle": None, "channel": None})()

    monkeypatch.setattr("robotapp.login.tiktok.TikTokLogin", _SpyTikTokLogin)
    with LocalServer(lambda req: (200, {"code": "654321", "time": int(time.time())})) as dev_server:
        monkeypatch.setenv("DEVLOOP_API_URL", dev_server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        try:
            phone = FlowPhone(fore="com.zhiliaoapp.musically")
            screen = ReplayScreen("empty", {"empty": []}, phone)
            run_fake_cli(
                monkeypatch,
                phone,
                screen,
                ["--fake", "login", "tiktok", "--user", "11", "--profile-id", "tt-cli-prof", "--email", alias],
            )
            assert seen.get("snapshot_before_login") is True
            assert seen.get("code") == "654321"
        finally:
            chameleon.close()


# -- RT-019: redirects, URL SSRF, token redaction, strict is_devloop_email -------------------------

@pytest.mark.parametrize("status_code", [301, 302, 303, 307, 308])
def test_rt019_refuses_http_redirects_and_never_leaks_bearer_token(status_code: int) -> None:
    events: list[dict] = []
    with RawHttpServer(lambda req: (200, {}, json.dumps({"code": "999999"}))) as sink:
        with RawHttpServer(
            lambda req: (status_code, {"Location": f"{sink.url}/stolen"}, "")
        ) as redirector:
            got = DevloopCodeReader.poll_fresh_code(
                None,
                email="redir.test@devloop.store",
                app="tiktok",
                since=1,
                base_url=redirector.url,
                token="super-secret-bearer-token-rt019",
                wait_s=5.0,
                poll_interval_s=0.0,
                sleep=lambda s: None,
                emit=events.append,
            )
            assert got == ""
            assert len(redirector.requests) == 1
            assert sink.requests == [], f"redirect leaked Bearer token to sink: {sink.requests}"
    assert "super-secret-bearer-token-rt019" not in json.dumps(events)


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "file://localhost/C:/Windows/win.ini",
        "http://codes.devloop.store",
        "http://127.0.0.1.evil.com",
        "http://localhost.evil.com:8080",
        "https://codes.devloop.store?extra=1",
        "https://codes.devloop.store#frag",
        "https://codes.devloop.store;param=1",
        "https://user:pass@codes.devloop.store",
        "https://",
        "ftp://127.0.0.1:21",
        "not-a-url",
    ],
)
def test_rt019_rejects_file_scheme_and_cleartext_external_http_and_query_urls(bad_url: str, monkeypatch) -> None:
    def _fail_open(*args, **kwargs):
        raise AssertionError(f"network/file open must not be called for invalid URL: {bad_url}")

    monkeypatch.setattr("urllib.request.urlopen", _fail_open)
    events: list[dict] = []
    got = DevloopCodeReader.poll_fresh_code(
        None,
        email="ssrf.guard@devloop.store",
        app="tiktok",
        since=1,
        base_url=bad_url,
        token=DEVLOOP_TOKEN,
        wait_s=2.0,
        sleep=lambda s: None,
        emit=events.append,
    )
    assert got == ""
    assert DEVLOOP_TOKEN not in json.dumps(events)


def test_rt019_registers_devloop_api_token_with_log_redactor() -> None:
    secret_tok = "devloop-rt019-unique-secret-9f2a1b"
    url, tok = DevloopCodeReader._resolve_config(
        base_url="https://codes.devloop.store",
        token=secret_tok,
    )
    assert url == "https://codes.devloop.store"
    assert tok == secret_tok
    assert log_mod.redact(f"Authorization: Bearer {secret_tok}") == "Authorization: Bearer ***"


def test_rt019_is_devloop_email_strict_validation() -> None:
    valid = [
        "a@devloop.store",
        "clover.bay42@devloop.store",
        "CLOVER.BAY_42+tag-1@DEVLOOP.STORE",
        "  " + ("a" * 64) + "@devloop.store  ",
    ]
    invalid = [
        "",
        "@devloop.store",
        "   @devloop.store",
        "foo@bar@devloop.store",
        "bad user@devloop.store",
        "evil\r\n@devloop.store",
        ".leading@devloop.store",
        "-leading@devloop.store",
        "_leading@devloop.store",
        ("a" * 65) + "@devloop.store",
        "user@evildevloop.store",
        "user@gmail.com",
    ]
    for addr in valid:
        assert is_devloop_email(addr) is True, f"expected valid: {addr!r}"
    for addr in invalid:
        assert is_devloop_email(addr) is False, f"expected invalid: {addr!r}"


# -- RT-020: malformed non-dict JSON & non-integer/bool time ---------------------------------------

def test_rt020_malformed_non_dict_json_does_not_crash() -> None:
    alias = "json.guard@devloop.store"
    bodies = ["null", "[]", "123", '"hello"', "true", json.dumps({"code": "741852"})]
    with RawHttpServer(lambda req: (200, {}, bodies.pop(0))) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got == "741852"
    assert len(server.requests) == 6


def test_rt020_malformed_or_bool_time_does_not_crash_and_is_rejected() -> None:
    alias = "time.guard@devloop.store"
    bodies = [
        json.dumps({"code": "111111", "time": "not-an-int"}),
        json.dumps({"code": "222222", "time": True}),
        json.dumps({"code": "333333", "time": False}),
        json.dumps({"code": "444444", "time": None}),
        json.dumps({"code": "555555", "time": [1700000100]}),
        json.dumps({"code": "666666", "time": 1700000100.5}),
        json.dumps({"code": "777888", "time": 1700000100}),
    ]
    with RawHttpServer(lambda req: (200, {}, bodies.pop(0))) as server:
        got = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="instagram",
            since=1700000100,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=5.0,
            poll_interval_s=0.0,
            sleep=lambda s: None,
        )
    assert got == "777888"
    assert len(server.requests) == 7


# -- RT-021: make-alias GTA 6 bypass, registry collision skip, Google/YouTube devloop guard --------

def test_rt021_make_alias_cli_rejects_gta6_profile_ids_and_brand_id(monkeypatch, tmp_path) -> None:
    chameleon = FakeChameleon([])
    install_cli_env(monkeypatch, chameleon.url, tmp_path=tmp_path)
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    try:
        for pid in sorted(BLOCKED_PROFILE_IDS):
            for argv in (
                ["account", "make-alias", "--platform", "tiktok", "--profile-id", pid],
                ["account", "make-alias", "--platform", "both", "--tiktok-profile-id", pid],
                ["account", "make-alias", "--platform", "both", "--instagram-profile-id", pid.upper()],
            ):
                events.clear()
                rc = cli_mod.main(argv)
                assert rc == cli_mod.EXIT_ERROR, (argv, events)
                assert any(e.get("t") == "error" for e in events), (argv, events)

        # Also block GTA 6 off-limits brand_id
        events.clear()
        rc_brand = cli_mod.main([
            "account", "make-alias", "--platform", "tiktok",
            "--brand-id", "a71775cde9e44208b00c71b2be00fdce",
        ])
        assert rc_brand == cli_mod.EXIT_ERROR
        assert chameleon.created == []
    finally:
        chameleon.close()


def test_rt021_create_and_link_alias_direct_rejects_gta6_profile_and_brand(tmp_path) -> None:
    for pid in sorted(BLOCKED_PROFILE_IDS):
        with pytest.raises(RobotError):
            create_and_link_alias(platforms=("tiktok",), profile_ids={"tiktok": pid})

    with pytest.raises(RobotError):
        create_and_link_alias(
            brand_id="a71775cde9e44208b00c71b2be00fdce",
            platforms=("tiktok",),
        )

    reg = Registry(tmp_path / "robot.db")
    try:
        reg.add_brand(
            "alias-gta-brand",
            "Test",
            {"home": "ID"},
            accounts=[{"platform": "youtube", "email": "kokoronapi@gmail.com", "profile_id": "p1"}],
        )
        with pytest.raises(RobotError):
            create_and_link_alias(registry=reg, brand_id="alias-gta-brand", platforms=("tiktok",))
    finally:
        reg.close()


def test_rt021_make_alias_without_brand_id_still_checks_registry_for_collisions(monkeypatch, tmp_path) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("ROBOTAPP_DATA", str(data_dir))
    db_path = data_dir / "robot.db"

    first_alias = generate_devloop_alias(brand_name="", existing=set(), rng=random.Random(12345))
    reg = Registry(db_path)
    reg.add_brand(
        "existing-brand",
        "Existing Brand",
        {"home": "ID"},
        accounts=[{"platform": "tiktok", "email": first_alias, "profile_id": "p-exist"}],
    )
    reg.close()

    orig_gen = alias_mod.generate_devloop_alias
    monkeypatch.setattr(
        alias_mod,
        "generate_devloop_alias",
        lambda *, brand_name="", existing=(), rng=None: orig_gen(
            brand_name=brand_name,
            existing=existing,
            rng=random.Random(12345),
        ),
    )

    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    rc = cli_mod.main(["account", "make-alias", "--platform", "tiktok", "--no-chameleon"])
    assert rc == cli_mod.EXIT_OK
    alias_ev = next(e for e in events if e.get("t") == "alias")
    assert alias_ev["registry_linked"] is False
    assert alias_ev["address"] != first_alias


class _NoTouchPhone(FlowPhone):
    """Fail immediately if GoogleLogin/YouTubeAccount touches ADB/UI for @devloop.store."""

    def shell(self, command: str, timeout: float = 30.0) -> str:
        raise AssertionError(f"phone.shell must not run for @devloop.store: {command}")

    def force_stop(self, package: str, user: int = 0) -> None:
        raise AssertionError(f"phone.force_stop must not run for @devloop.store: {package}")

    def start_app(self, package: str, user: int = 0) -> None:
        raise AssertionError(f"phone.start_app must not run for @devloop.store: {package}")


def test_rt021_google_login_direct_rejects_devloop_email() -> None:
    phone = _NoTouchPhone(fore="com.android.settings")
    screen = ReplayScreen("empty", {"empty": [el("Nothing")]}, phone)
    g = GoogleLogin(phone, screen, None)  # type: ignore[arg-type]

    with pytest.raises(RobotError):
        g.login("clover.bay42@devloop.store", "acct-1", 11)
    with pytest.raises(RobotError):
        g.add_account("clover.bay42@devloop.store", Secret("TestPass!123"), 11)
    with pytest.raises(RobotError):
        ensure_gmail_ready(phone, screen, 11, "clover.bay42@devloop.store")

    assert phone.shell_log == []
    assert phone.started == []
    assert phone.stopped == []


def test_rt021_youtube_account_direct_rejects_devloop_email() -> None:
    phone = _NoTouchPhone(fore="com.google.android.youtube")
    screen = ReplayScreen("empty", {"empty": [el("Nothing")]}, phone)
    yt = YouTubeAccount(phone, screen, None)

    with pytest.raises(RobotError):
        yt.login_account("clover.bay42@devloop.store", Secret("TestPass!123"), 11, switch=False)
    with pytest.raises(RobotError):
        yt.login_account("clover.bay42@devloop.store", Secret("TestPass!123"), 11, switch=True)
    with pytest.raises(RobotError):
        yt.signup_account("clover.bay42@devloop.store", Secret("TestPass!123"), 11)

    assert phone.shell_log == []
    assert phone.started == []
    assert phone.stopped == []

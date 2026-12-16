"""Offline tests for @devloop.store aliases, alias maker, code reader, and --fake account flows."""

from __future__ import annotations

import json
import random
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import robotapp.cli as cli_mod
from robotapp.devloop_alias import create_and_link_alias, generate_devloop_alias
from robotapp.errors import RobotError
from robotapp.fake import FakePhone, fake_account_guard
from robotapp.log import Secret
from robotapp.login.common import GmailCodeReader, sync_gmail_inbox
from robotapp.login.devloop import DevloopCodeReader, code_reader_for_email, is_devloop_email
from robotapp.login.instagram import INSTAGRAM as INSTAGRAM_PKG
from robotapp.login.instagram import InstagramLogin
from robotapp.login.tiktok import TIKTOK as TIKTOK_PKG
from robotapp.login.tiktok import TikTokLogin
from robotapp.registry import Registry
from robotapp.ui import Element

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "accounts"
DEVLOOP_TOKEN = "devloop-secret-token"
CHAMELEON_TOKEN = "chameleon-secret-token"


class LocalServer:
    """Threaded HTTP server bound to 127.0.0.1:0. Handler returns (status, json_payload)."""

    def __init__(self, handler):
        self._handler = handler
        self._lock = threading.Lock()
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # noqa: A003
                return

            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                req = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
                with outer._lock:
                    outer.requests.append(req)
                    status, payload = outer._handler(req)
                data = json.dumps(payload).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):  # noqa: N802
                self._serve()

            def do_POST(self):  # noqa: N802
                self._serve()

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


class FakeChameleon:
    """Offline Chameleon API: email accounts, assignments, and platform passwords."""

    def __init__(self, accounts: list[dict] | None = None) -> None:
        self.accounts = [json.loads(json.dumps(a)) for a in (accounts or [])]
        self.assignment_records: list[dict] = []
        self.created: list[dict] = []
        self._next_id = 1
        self.server = LocalServer(self._handle)
        self.url = self.server.url

    def _handle(self, req: dict) -> tuple[int, dict]:
        parsed = urllib.parse.urlparse(req["path"])
        path = parsed.path
        method = req["method"]
        if method == "GET" and path == "/v1/email-accounts":
            return 200, {"items": self.accounts}
        if method == "POST" and path == "/v1/email-accounts":
            body = json.loads(req["body"] or b"{}")
            rec = {
                "id": f"ea_created_{self._next_id}",
                "address": body.get("address"),
                "provider": body.get("provider"),
                "health": body.get("health"),
                "notes": body.get("notes"),
                "assignments": [],
            }
            self._next_id += 1
            self.accounts.append(rec)
            self.created.append(rec)
            return 200, rec
        if method == "POST" and path == "/v1/email-assignments":
            body = json.loads(req["body"] or b"{}")
            assignment = {"id": f"asg_new_{len(self.assignment_records) + 1}", **body}
            self.assignment_records.append(assignment)
            for acct in self.accounts:
                if acct.get("id") == body.get("email_account_id"):
                    acct.setdefault("assignments", []).append(assignment)
            return 200, assignment
        if method == "GET" and path.startswith("/v1/profiles/") and path.endswith("/platform-password"):
            parts = path.split("/")
            profile_id = parts[3] if len(parts) > 3 else ""
            return 200, {"password": f"pw-{profile_id}"}
        return 404, {"error": "not found"}

    def close(self) -> None:
        self.server.close()


def devloop_account(alias: str, tt_profile: str = "tt-cli-prof", ig_profile: str = "ig-cli-prof") -> dict:
    return {
        "id": "ea_devloop_cli",
        "address": alias,
        "provider": "devloop",
        "health": "ok",
        "notes": "",
        "assignments": [
            {"id": "asg_tt", "email_account_id": "ea_devloop_cli", "brand_profile_id": tt_profile, "platform": "tiktok"},
            {"id": "asg_ig", "email_account_id": "ea_devloop_cli", "brand_profile_id": ig_profile, "platform": "instagram"},
        ],
    }


def el(
    text: str = "",
    *,
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (48, 400, 980, 520),
    enabled: bool = True,
    clickable: bool = False,
) -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=bounds, enabled=enabled, clickable=clickable)


class FlowPhone(FakePhone):
    """FakePhone with configurable foreground, AccountManager output, notifications, and shell log."""

    def __init__(self, *, fore: str = "", accounts_user11: list[str] | None = None) -> None:
        super().__init__(guard=fake_account_guard())
        self.current = 11
        self._fore = fore
        self.accounts_user11 = list(accounts_user11 or [])
        self.notification_dump = ""
        self.shell_log: list[str] = []
        self.stopped: list[tuple[str, int]] = []
        self.started: list[tuple[str, int]] = []
        self.on_start = None

    def fore_app(self) -> tuple[str, str]:
        return (self._fore, "MainActivity")

    def start_app(self, package: str, user: int = 0) -> None:
        super().start_app(package, user)
        self.started.append((package, user))
        self._fore = package
        if self.on_start is not None:
            self.on_start(package, user)

    def force_stop(self, package: str, user: int = 0) -> None:
        super().force_stop(package, user)
        self.stopped.append((package, user))

    def shell(self, command: str, timeout: float = 30.0) -> str:
        self.shell_log.append(command)
        if command.startswith("dumpsys account"):
            lines = ["User UserInfo{0:Owner:13} serialNo=0:", "User UserInfo{11:US 1:410} serialNo=11:"]
            for acct in self.accounts_user11:
                lines.append(f"  Account {{name={acct}, type=com.google}}")
            return "\n".join(lines)
        if command.startswith("dumpsys notification"):
            return self.notification_dump
        return super().shell(command, timeout=timeout)


class ReplayScreen:
    """Fixture-driven Screen simulator supporting XML fixtures, dynamic states, and callbacks."""

    def __init__(self, initial_state: str, states: dict[str, object], phone: FlowPhone) -> None:
        self.state = initial_state
        self.states = states
        self.phone = phone
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.secrets_typed: list[tuple[int, int]] = []
        self._focused_text = ""
        self.last_xml = ""
        self.cleared = 0
        self.hid = 0
        self.enable_buttons_after_typing = True
        self._on_tap = None
        self._on_swipe = None
        self._on_back = None
        self.on_code_screen = None

    def set_transitions(self, *, on_tap=None, on_swipe=None, on_back=None) -> None:
        self._on_tap = on_tap
        self._on_swipe = on_swipe
        self._on_back = on_back

    def elements(self) -> list[Element]:
        from robotapp.ui import load_xml_fixture

        spec = self.states[self.state]
        if callable(spec):
            els = list(spec(self))
            self.last_xml = "<hierarchy>" + "".join(
                f'<node text="{e.text}" content-desc="{e.desc}" resource-id="{e.resource_id}" bounds="[0,0][100,100]" />'
                for e in els
            ) + "</hierarchy>"
            return els
        if isinstance(spec, str):
            path = FIXTURES / spec
            self.last_xml = path.read_text(encoding="utf-8-sig")
            els = load_xml_fixture(path)
            if self._focused_text and self.enable_buttons_after_typing:
                updated: list[Element] = []
                for e in els:
                    if not e.enabled and e.text in ("Continue", "Next", "Log in"):
                        updated.append(
                            Element(
                                text=e.text,
                                desc=e.desc,
                                resource_id=e.resource_id,
                                bounds=e.bounds,
                                enabled=True,
                                clickable=e.clickable,
                            )
                        )
                    else:
                        updated.append(e)
                return updated
            return els
        els = list(spec)
        self.last_xml = "<hierarchy>" + "".join(
            f'<node text="{e.text}" content-desc="{e.desc}" resource-id="{e.resource_id}" bounds="[0,0][100,100]" />'
            for e in els
        ) + "</hierarchy>"
        return els

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or element.resource_id or "unnamed").strip()
        self.taps.append(label)
        if self._on_tap is not None:
            self._on_tap(label, element, self)

    def long_press(self, element: Element) -> None:
        self.taps.append(f"long:{element.text or element.desc}")

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.typed.append(text)
        self._focused_text = text
        hook = getattr(self, "on_type", None)
        if hook is not None:
            hook(text, self)

    def type_secret(self, secret: Secret, index: int = 1) -> None:
        val = secret.reveal()
        self.secrets_typed.append((index, len(val)))
        del val

    def set_text(self, text: str) -> None:
        self.type_text(text)

    def clear_field(self) -> None:
        self._focused_text = ""
        self.cleared += 1

    def press_back(self) -> None:
        self.taps.append("back")
        if self._on_back is not None:
            self._on_back(self)

    def hide_keyboard(self) -> None:
        self.hid += 1

    def swipe_up(self) -> None:
        self.taps.append("swipe_up")
        if self._on_swipe is not None:
            self._on_swipe(self)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.taps.append(f"drag:{x1},{y1}->{x2},{y2}")

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"PNG")

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def clipboard(self) -> str | None:
        return None

    def focused_text(self) -> str | None:
        return self._focused_text or None

    def dump_xml(self) -> str:
        return self.last_xml


@pytest.fixture(autouse=True)
def _reset_reader_state():
    DevloopCodeReader._CONSUMED_CODES.clear()
    DevloopCodeReader._SNAPSHOT_SINCE.clear()
    GmailCodeReader._CONSUMED_CODES.clear()
    yield
    DevloopCodeReader._CONSUMED_CODES.clear()
    DevloopCodeReader._SNAPSHOT_SINCE.clear()
    GmailCodeReader._CONSUMED_CODES.clear()


def install_no_gmail_spies(monkeypatch) -> dict[str, int]:
    calls = {"google_add": 0, "sync_gmail": 0}

    def _no_google_add(*args, **kwargs):
        calls["google_add"] += 1
        raise AssertionError("GoogleLogin.add_account must not be called for @devloop.store")

    def _no_sync(*args, **kwargs):
        calls["sync_gmail"] += 1
        raise AssertionError("sync_gmail_inbox must not be called for @devloop.store")

    monkeypatch.setattr("robotapp.login.google.GoogleLogin.add_account", _no_google_add)
    monkeypatch.setattr("robotapp.login.common.sync_gmail_inbox", _no_sync)
    return calls


def assert_no_dumpsys_notification_or_account(phone: FlowPhone) -> None:
    bad = [
        c for c in phone.shell_log
        if c.startswith("dumpsys notification") or c.startswith("dumpsys account")
    ]
    assert bad == [], f"unexpected dumpsys calls: {bad}"


def assert_devloop_flow_clean(
    phone: FlowPhone,
    server: LocalServer,
    alias: str,
    app: str,
    *,
    token: str = DEVLOOP_TOKEN,
) -> None:
    assert_no_dumpsys_notification_or_account(phone)
    assert not any(pkg == "com.google.android.gm" for pkg, _ in phone.started)
    assert server.requests, "expected the local Devloop /code endpoint to be called"
    for req in server.requests:
        parsed = urllib.parse.urlparse(req["path"])
        assert parsed.path == "/code"
        qs = urllib.parse.parse_qs(parsed.query)
        assert qs.get("to") == [alias]
        assert qs.get("sender") == [app]
        assert req["headers"].get("authorization") == f"Bearer {token}"


# -- 1. DevloopCodeReader unit tests ---------------------------------------------------------------

class _ShellSpyPhone:
    def __init__(self) -> None:
        self.shell_calls: list[str] = []

    def shell(self, command: str, timeout: float = 30.0) -> str:
        self.shell_calls.append(command)
        return "should not be read"


def test_devloop_snapshot_existing_no_shell_and_timestamp() -> None:
    alias = "clover.bay42@devloop.store"
    phone = _ShellSpyPhone()
    result = DevloopCodeReader.snapshot_existing(phone, app="tiktok", email=alias, now=1700000123)
    assert result == set()
    assert phone.shell_calls == []
    assert DevloopCodeReader._SNAPSHOT_SINCE[(alias, "tiktok")] == 1700000123
    assert ("", "tiktok") not in DevloopCodeReader._SNAPSHOT_SINCE
    with LocalServer(lambda req: (200, {"code": "408126"})) as server:
        code = DevloopCodeReader.poll_fresh_code(
            phone,
            email=alias,
            app="tiktok",
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=2.0,
            sleep=lambda s: None,
        )
    assert code == "408126"
    assert phone.shell_calls == []
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(server.requests[0]["path"]).query)
    assert qs.get("since") == ["1700000121"]  # snapshot timestamp minus 2s grace


def test_devloop_poll_request_shape_returns_code_and_emits_no_secrets() -> None:
    alias = "amber.river57@devloop.store"
    events: list[dict] = []
    with LocalServer(lambda req: (200, {"code": "482913"})) as server:
        code = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=1700000000,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=2.0,
            sleep=lambda s: None,
            emit=events.append,
        )
        assert code == "482913"
        assert len(server.requests) == 1
        req = server.requests[0]
        parsed = urllib.parse.urlparse(req["path"])
        assert parsed.path == "/code"
        qs = urllib.parse.parse_qs(parsed.query)
        assert qs == {"to": [alias], "since": ["1700000000"], "sender": ["tiktok"]}
        assert req["headers"].get("authorization") == f"Bearer {DEVLOOP_TOKEN}"

        # dry-run poll also emits no code or token
        dry_events: list[dict] = []
        dry_code = DevloopCodeReader.poll_fresh_code(
            None,
            email="clover.bay43@devloop.store",
            app="tiktok",
            since=1700000000,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            dry_run=True,
            wait_s=2.0,
            sleep=lambda s: None,
            emit=dry_events.append,
        )
        assert dry_code == "482913"

    dumped = json.dumps(events + dry_events)
    assert DEVLOOP_TOKEN not in dumped
    assert "482913" not in dumped
    assert any(e.get("source") == "devloop" for e in events)
    assert any(e.get("dry_run") is True for e in dry_events)


def test_devloop_poll_retries_404_and_500_then_returns_200(monkeypatch) -> None:
    for first_status in (404, 500):
        DevloopCodeReader._CONSUMED_CODES.clear()
        responses = [(first_status, {"error": "transient"}), (200, {"code": "615204"})]
        sleeps: list[float] = []
        with LocalServer(lambda req: responses.pop(0)) as server:
            code = DevloopCodeReader.poll_fresh_code(
                None,
                email=f"retry.{first_status}@devloop.store",
                app="instagram",
                since=123,
                base_url=server.url,
                token=DEVLOOP_TOKEN,
                wait_s=5.0,
                sleep=sleeps.append,
                poll_interval_s=2.0,
            )
        assert code == "615204"
        assert len(server.requests) == 2
        assert sleeps == [2.0]


def test_devloop_poll_fail_fast_on_401() -> None:
    events: list[dict] = []
    sleeps: list[float] = []
    with LocalServer(lambda req: (401, {"error": "unauthorized"})) as server:
        code = DevloopCodeReader.poll_fresh_code(
            None,
            email="unauth.one@devloop.store",
            app="tiktok",
            since=123,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=10.0,
            sleep=sleeps.append,
            emit=events.append,
        )
        assert code == ""
        assert len(server.requests) == 1
        assert sleeps == []
    assert any(e.get("t") == "error" and "401" in str(e.get("reason", "")) for e in events)
    assert DEVLOOP_TOKEN not in json.dumps(events)


def test_devloop_poll_ignores_consumed_and_existing_codes() -> None:
    alias = "fresh.code@devloop.store"
    responses: list[tuple[int, dict]] = [(200, {"code": "111111"})]
    with LocalServer(lambda req: responses.pop(0)) as server:
        first = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=1,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=2.0,
            sleep=lambda s: None,
        )
        assert first == "111111"

        # Same code again is consumed; a following fresh code is returned.
        responses[:] = [(200, {"code": "111111"}), (200, {"code": "222222"})]
        second = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=1,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=2.0,
            sleep=lambda s: None,
        )
        assert second == "222222"

        # An existing (pre-snapshot) code is ignored too.
        responses[:] = [(200, {"code": "333333"}), (200, {"code": "444444"})]
        third = DevloopCodeReader.poll_fresh_code(
            None,
            email="fresh.other@devloop.store",
            app="instagram",
            since=1,
            existing={"333333"},
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            wait_s=2.0,
            sleep=lambda s: None,
        )
        assert third == "444444"


def test_code_reader_for_email_routes_devloop_and_gmail() -> None:
    assert is_devloop_email("clover.bay42@devloop.store") is True
    assert is_devloop_email("Some.One@Gmail.com") is False
    assert code_reader_for_email("clover.bay42@devloop.store") is DevloopCodeReader
    assert code_reader_for_email("CLOVER@DEVLOOP.STORE") is DevloopCodeReader
    assert code_reader_for_email("person@gmail.com") is GmailCodeReader


def test_sync_gmail_inbox_refuses_devloop_and_blocked_addresses() -> None:
    phone = FlowPhone(fore="com.google.android.gm")

    class _Screen:
        def elements(self):
            return []

        def tap(self, element):
            raise AssertionError("must not tap Gmail")

        def drag(self, *args, **kwargs):
            raise AssertionError("must not drag Gmail")

    for bad in ("clover.bay42@devloop.store", "kokoronapi@gmail.com"):
        with pytest.raises(RobotError):
            sync_gmail_inbox(phone, _Screen(), 11, bad)
    assert phone.started == []


# -- 2. Alias maker tests --------------------------------------------------------------------------

def test_devloop_alias_generates_100_unique_unrelated_aliases() -> None:
    rng = random.Random(20261215)
    existing: set[str] = set()
    aliases: list[str] = []
    for _ in range(100):
        alias = generate_devloop_alias(brand_name="Speed Clips 99", existing=existing, rng=rng)
        assert alias.endswith("@devloop.store")
        assert re.fullmatch(r"[a-z0-9._]+@devloop\.store", alias)
        local = alias.split("@", 1)[0]
        for token in ("speed", "clips", "brand", "tiktok", "renbot"):
            assert token not in alias.lower(), f"{token} leaked in {alias}"
        assert not re.search(r"(?:012|123|234|345|456|567|678|789)", alias), f"sequential digits in {alias}"
        assert local
        aliases.append(alias)
        existing.add(alias)
    assert len(set(aliases)) == 100


def test_devloop_alias_collision_avoidance_and_platform_rejections() -> None:
    first = generate_devloop_alias(brand_name="Speed Clips 99", existing=set(), rng=random.Random(99))
    second = generate_devloop_alias(
        brand_name="Speed Clips 99",
        existing={first.upper()},
        rng=random.Random(99),
    )
    assert second != first
    assert second.endswith("@devloop.store")

    for bad in ("youtube", "google"):
        with pytest.raises(RobotError):
            create_and_link_alias(brand_name="Speed Clips 99", platforms=[bad])
    with pytest.raises(RobotError):
        create_and_link_alias(brand_name="Speed Clips 99", platforms=["tiktok", "youtube"])


# -- 3. robot account make-alias CLI ---------------------------------------------------------------

def test_cli_make_alias_creates_chameleon_account_links_registry_preserves_youtube(monkeypatch, tmp_path) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("ROBOTAPP_DATA", str(data_dir))
    db_path = data_dir / "robot.db"

    youtube_account = {
        "platform": "youtube",
        "profile_id": "yt-prof",
        "email_account_id": "ea_gmail",
        "email": "speedclips99@gmail.com",
        "handle": "@speedclips99",
    }
    reg = Registry(db_path)
    reg.add_brand(
        "brand-speed-99",
        "Speed Clips 99",
        {"home": "ID"},
        accounts=[dict(youtube_account)],
    )
    reg.close()

    gmail_existing = {
        "id": "ea_gmail",
        "address": "speedclips99@gmail.com",
        "provider": "gmail",
        "health": "ok",
        "notes": "",
        "assignments": [
            {"id": "asg_yt", "email_account_id": "ea_gmail", "brand_profile_id": "yt-prof", "platform": "gmail"},
        ],
    }
    chameleon = FakeChameleon([gmail_existing])
    monkeypatch.setenv("CHAMELEON_API_URL", chameleon.url)
    monkeypatch.setenv("CHAMELEON_TOKEN", CHAMELEON_TOKEN)
    monkeypatch.delenv("DEVLOOP_API_URL", raising=False)
    monkeypatch.delenv("DEVLOOP_API_TOKEN", raising=False)
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)

    def _fail_window(mode: str = "post"):
        raise AssertionError("require_window must not run for make-alias")

    monkeypatch.setattr(cli_mod, "require_window", _fail_window)
    lock_calls: list[str] = []

    class _SpyLock:
        def __init__(self, *args, **kwargs):
            pass

        def acquire(self, *args, **kwargs):
            lock_calls.append("acquire")
            raise AssertionError("PhoneLock must not be taken for make-alias")

        def release(self):
            lock_calls.append("release")

    monkeypatch.setattr(cli_mod, "PhoneLock", _SpyLock)
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    try:
        rc = cli_mod.main([
            "account", "make-alias",
            "--platform", "both",
            "--brand-id", "brand-speed-99",
            "--tiktok-profile-id", "tt-prof",
            "--instagram-profile-id", "ig-prof",
        ])
        assert rc == cli_mod.EXIT_OK
        assert lock_calls == []

        alias_events = [e for e in events if e.get("t") == "alias"]
        assert alias_events and alias_events[0]["ok"] is True

        assert len(chameleon.created) == 1
        created = chameleon.created[0]
        addr = created["address"]
        assert addr.endswith("@devloop.store")
        assert created["provider"] == "devloop"
        for token in ("speed", "clips", "brand", "tiktok", "renbot"):
            assert token not in addr.lower(), f"{token} leaked in {addr}"

        acct = next(a for a in chameleon.accounts if a.get("address") == addr)
        assert acct["provider"] == "devloop"
        assignments = {
            (a["brand_profile_id"], a["platform"]) for a in acct.get("assignments") or []
        }
        assert assignments == {("tt-prof", "tiktok"), ("ig-prof", "instagram")}
        assert all(a["email_account_id"] == created["id"] for a in acct["assignments"])

        gmail_after = next(a for a in chameleon.accounts if a["id"] == "ea_gmail")
        assert gmail_after == gmail_existing

        post_accounts = [
            r for r in chameleon.server.requests
            if r["method"] == "POST" and urllib.parse.urlparse(r["path"]).path == "/v1/email-accounts"
        ]
        assert post_accounts
        assert all(r["headers"].get("authorization") == f"Bearer {CHAMELEON_TOKEN}" for r in post_accounts)

        reg2 = Registry(db_path)
        try:
            brand = reg2.brand("brand-speed-99")
            assert brand is not None
            accounts = brand.accounts
            assert any(a.get("platform") == "youtube" and a == youtube_account for a in accounts)
            tt_links = [a for a in accounts if a.get("platform") == "tiktok"]
            ig_links = [a for a in accounts if a.get("platform") == "instagram"]
            assert len(tt_links) == 1
            assert tt_links[0]["email"] == addr
            assert tt_links[0]["email_account_id"] == created["id"]
            assert tt_links[0]["profile_id"] == "tt-prof"
            assert len(ig_links) == 1
            assert ig_links[0]["email"] == addr
            assert ig_links[0]["email_account_id"] == created["id"]
            assert ig_links[0]["profile_id"] == "ig-prof"
        finally:
            reg2.close()
    finally:
        chameleon.close()


# -- 4. Shared flow UI builders --------------------------------------------------------------------

def tiktok_login_ui(phone: FlowPhone, handle: str = "@clover_bay42") -> ReplayScreen:
    signed_in = [
        el("For You"),
        el("Edit profile"),
        el(handle),
        el("Profile", bounds=(900, 2200, 1060, 2360), clickable=True),
    ]
    states = {
        "welcome_back": "tiktok_welcome_back.xml",
        "login_choice": "tiktok_login_choice.xml",
        "login_phone": "tiktok_login_phone_tab.xml",
        "login_email": "tiktok_login_email.xml",
        "code_form": [el("Verify email"), el("Resend code"), el("Enter 6-digit code")],
        "after_code": signed_in,
    }
    screen = ReplayScreen("welcome_back", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "welcome_back" and label == "Add another account":
            scr.state = "login_choice"
        elif scr.state == "login_choice" and label == "Use phone / email / username":
            scr._focused_text = ""
            scr.state = "login_phone"
        elif scr.state == "login_phone" and label == "Email / Username":
            scr._focused_text = ""
            scr.state = "login_email"
        elif scr.state == "login_email" and label == "Continue":
            scr.state = "code_form"
            if scr.on_code_screen is not None:
                scr.on_code_screen()

    def on_type(text: str, scr: ReplayScreen) -> None:
        if scr.state == "code_form" and len(re.sub(r"\D", "", text)) == 6:
            scr.state = "after_code"

    screen.set_transitions(on_tap=on_tap)
    screen.on_type = on_type
    return screen


def tiktok_signup_ui(phone: FlowPhone, handle: str = "@clover_bay42") -> ReplayScreen:
    signed_in = [
        el("For You"),
        el("Edit profile"),
        el(handle),
        el("Profile", bounds=(900, 2200, 1060, 2360), clickable=True),
    ]
    states = {
        "welcome_back": "tiktok_welcome_back.xml",
        "signup_choice": "tiktok_signup_choice.xml",
        "gms_signin": "tiktok_gms_signin_sheet.xml",
        "signup_phone": "tiktok_signup_phone_tab.xml",
        "signup_email": "tiktok_signup_email_tab.xml",
        "code_form": [el("Verify email"), el("Resend code"), el("Enter 6-digit code")],
        "su_pw": [el("Create password"), el("8 to 20 characters"), el("Password"), el("Next", clickable=True)],
        "su_name": [el("Create nickname"), el("Nickname"), el("Sign up", clickable=True)],
        "profile_out": signed_in,
    }
    screen = ReplayScreen("welcome_back", states, phone)
    gms_seen = {"shown": False}

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "welcome_back" and "Sign up" in label:
            scr.state = "signup_choice"
        elif scr.state == "signup_choice" and label == "Use phone or email":
            if not gms_seen["shown"]:
                gms_seen["shown"] = True
                phone._fore = "com.google.android.gms"
                scr.state = "gms_signin"
            else:
                scr.state = "signup_phone"
        elif scr.state == "gms_signin" and label == "Cancel":
            phone._fore = TIKTOK_PKG
            scr.state = "signup_choice"
        elif scr.state == "signup_phone" and label == "Email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif scr.state == "signup_email" and label == "Continue":
            scr.state = "code_form"
        elif scr.state == "su_pw" and label == "Next":
            scr.state = "su_name"
        elif scr.state == "su_name" and label == "Sign up":
            scr.state = "profile_out"

    def on_type(text: str, scr: ReplayScreen) -> None:
        if scr.state == "code_form" and len(re.sub(r"\D", "", text)) == 6:
            scr.state = "su_pw"

    screen.set_transitions(on_tap=on_tap)
    screen.on_type = on_type
    screen.gms_seen = gms_seen  # type: ignore[attr-defined]
    return screen


def instagram_login_ui(phone: FlowPhone) -> ReplayScreen:
    states = {
        "logged_out": "instagram_logged_out.xml",
        "gms_overlay": [el("Choose an account")],
        "login_form": "instagram_login_form.xml",
        "ig_code_form": [
            el("Enter code"),
            el("Verification code"),
            el("code", clickable=True),
            el("Confirm", clickable=True),
        ],
        "profile_in": "instagram_profile_logged_in.xml",
    }
    screen = ReplayScreen("logged_out", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        if scr.state == "logged_out" and label == "Use another profile":
            phone._fore = "com.google.android.gms"
            scr.state = "gms_overlay"
        elif scr.state == "login_form" and label == "Log in":
            scr.state = "ig_code_form"

    def on_back(scr: ReplayScreen) -> None:
        if scr.state == "gms_overlay":
            phone._fore = INSTAGRAM_PKG
            scr.state = "login_form"

    def on_type(text: str, scr: ReplayScreen) -> None:
        if scr.state == "ig_code_form" and len(re.sub(r"\D", "", text)) == 6:
            scr.state = "profile_in"

    screen.set_transitions(on_tap=on_tap, on_back=on_back)
    screen.on_type = on_type
    return screen


def instagram_signup_ui(phone: FlowPhone) -> ReplayScreen:
    states = {
        "logged_out": "instagram_logged_out.xml",
        "signup_phone": "instagram_signup_phone.xml",
        "signup_email": "instagram_signup_email.xml",
        "su_code": [
            el("Enter the confirmation code"),
            el("Confirmation code", clickable=True),
            el("Next", clickable=True),
        ],
        "su_pw": [el("Create a password"), el("Password", clickable=True), el("Next", clickable=True)],
        "su_bday": [
            el("What's your birthday?"),
            el("1999 years old"),
            el("25 years old"),
            el("2001"),
            el("Next", clickable=True),
        ],
        "su_name": [el("What's your name?"), el("Full name", clickable=True), el("Next", clickable=True)],
        "su_user": [el("Create a username"), el("Next", clickable=True)],
        "su_terms": [el("Agree to Instagram's terms and policies"), el("I agree", clickable=True)],
        "profile_in": "instagram_profile_logged_in.xml",
    }
    screen = ReplayScreen("logged_out", states, phone)

    def on_tap(label: str, elem: Element, scr: ReplayScreen) -> None:
        st = scr.state
        if st == "logged_out" and label == "Create new account":
            scr.state = "signup_phone"
        elif st == "signup_phone" and label == "Sign up with email":
            scr._focused_text = ""
            scr.state = "signup_email"
        elif st == "signup_email" and label in ("Next", "Continue"):
            scr.state = "su_code"
        elif st == "su_code" and label == "Next":
            scr.state = "su_pw"
        elif st == "su_pw" and label == "Next":
            scr.state = "su_bday"
        elif st == "su_bday" and label == "Next":
            scr.state = "su_name"
        elif st == "su_name" and label == "Next":
            scr.state = "su_user"
        elif st == "su_user" and label == "Next":
            scr.state = "su_terms"
        elif st == "su_terms" and label == "I agree":
            scr.state = "profile_in"

    screen.set_transitions(on_tap=on_tap)
    return screen


# -- 4a. Direct TikTok flows -----------------------------------------------------------------------

def test_tiktok_login_live_devloop_reads_code_without_gmail_or_dumpsys(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "clover.bay42@devloop.store"
    code = "615204"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=TIKTOK_PKG)
        screen = tiktok_login_ui(phone, handle="@clover_bay42")
        tt = TikTokLogin(phone, screen, None, user=11)
        res = tt.login_account(alias, Secret("TestPass!123"), TIKTOK_PKG)
        assert res.ok is True and res.logged_in is True and res.action == "login"
        assert res.handle == "@clover_bay42"
        assert alias in screen.typed
        assert code in screen.typed
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_devloop_flow_clean(phone, server, alias, "tiktok")


def test_tiktok_login_dry_run_otp_devloop_never_submits(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "clover.bay43@devloop.store"
    code = "731942"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=TIKTOK_PKG)
        screen = tiktok_login_ui(phone)
        tt = TikTokLogin(phone, screen, None, user=11)
        res = tt.login_account(alias, Secret("TestPass!123"), TIKTOK_PKG, dry_run=True)
        assert res.ok is True and res.dry_run is True and res.logged_in is False
        assert res.stopped_on == "tiktok_code_form:6digit_auto_submit"
        assert code not in screen.typed
        assert "Log in" not in screen.taps
        assert screen.state == "code_form"
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_devloop_flow_clean(phone, server, alias, "tiktok")


def test_tiktok_signup_live_devloop_reads_code_without_gmail_or_dumpsys(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "amber.river57@devloop.store"
    code = "846201"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=TIKTOK_PKG)
        screen = tiktok_signup_ui(phone, handle="@amber_river57")
        tt = TikTokLogin(phone, screen, None, user=11)
        res = tt.signup_account(alias, Secret("TestPass!123"), TIKTOK_PKG)
        assert res.ok is True and res.logged_in is True and res.action == "signup"
        assert res.handle == "@amber_river57"
        assert alias in screen.typed
        assert code in screen.typed
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_devloop_flow_clean(phone, server, alias, "tiktok")


def test_tiktok_signup_dry_run_devloop_stops_safely(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "birch.cove57@devloop.store"
    code = "529104"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=TIKTOK_PKG)
        screen = tiktok_signup_ui(phone)
        tt = TikTokLogin(phone, screen, None, user=11)
        res = tt.signup_account(alias, Secret("TestPass!123"), TIKTOK_PKG, dry_run=True)
        assert res.ok is True and res.dry_run is True and res.logged_in is False
        assert res.stopped_on == "tiktok_signup_code_form"
        assert screen.state == "code_form"
        assert code not in screen.typed
        assert screen.secrets_typed == []
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_devloop_flow_clean(phone, server, alias, "tiktok")


def test_tiktok_login_gmail_regression_uses_gmail_reader(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    alias = "brandyt@gmail.com"
    code = "246810"
    with LocalServer(lambda req: (200, {"code": "999999"})) as dev_server:
        monkeypatch.setenv("DEVLOOP_API_URL", dev_server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=TIKTOK_PKG, accounts_user11=[alias])
        screen = tiktok_login_ui(phone, handle="@brandyt")

        def _deliver_notification() -> None:
            phone.notification_dump = (
                "NotificationRecord(0x1 pkg=com.google.android.gm user=11)\n"
                "  android.title=TikTok\n"
                "  android.text=Your code is 246810\n"
            )

        screen.on_code_screen = _deliver_notification
        tt = TikTokLogin(phone, screen, None, user=11)
        res = tt.login_account(alias, Secret("TestPass!123"), TIKTOK_PKG)
        assert res.ok is True and res.logged_in is True
        assert res.handle == "@brandyt"
        assert code in screen.typed
        assert "dumpsys notification --noredact" in phone.shell_log
        assert "dumpsys account" in phone.shell_log
        assert dev_server.requests == []


# -- 4b. Direct Instagram flows --------------------------------------------------------------------

def test_instagram_login_live_devloop_reads_code_without_gmail_or_dumpsys(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "clover.bay42@devloop.store"
    code = "864209"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=INSTAGRAM_PKG)
        screen = instagram_login_ui(phone)
        ig = InstagramLogin(phone, screen, None, user=11)
        res = ig.login_account(alias, Secret("TestPass!123"), INSTAGRAM_PKG)
        assert res.ok is True and res.logged_in is True and res.action == "login"
        assert res.handle == "@vtubersclips90"
        assert alias in screen.typed
        assert code in screen.typed
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_devloop_flow_clean(phone, server, alias, "instagram")


def test_instagram_login_dry_run_devloop_never_submits(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "clover.bay43@devloop.store"
    code = "752198"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=INSTAGRAM_PKG)
        screen = instagram_login_ui(phone)
        ig = InstagramLogin(phone, screen, None, user=11)
        res = ig.login_account(alias, Secret("TestPass!123"), INSTAGRAM_PKG, dry_run=True)
        assert res.ok is True and res.dry_run is True and res.logged_in is False
        assert res.stopped_on == "instagram_login_form:Log in"
        assert "Log in" not in screen.taps
        assert code not in screen.typed
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_no_dumpsys_notification_or_account(phone)


def test_instagram_signup_live_devloop_reads_code_without_gmail_or_dumpsys(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "amber.river57@devloop.store"
    code = "630471"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=INSTAGRAM_PKG)
        screen = instagram_signup_ui(phone)
        ig = InstagramLogin(phone, screen, None, user=11)
        res = ig.signup_account(alias, Secret("TestPass!123"), INSTAGRAM_PKG)
        assert res.ok is True and res.logged_in is True and res.action == "signup"
        assert res.handle == "@vtubersclips90"
        assert alias in screen.typed
        assert code in screen.typed
        assert calls == {"google_add": 0, "sync_gmail": 0}
        assert_devloop_flow_clean(phone, server, alias, "instagram")


def test_instagram_signup_dry_run_devloop_stops_before_terms(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "birch.cove57@devloop.store"
    code = "418075"
    with LocalServer(lambda req: (200, {"code": code})) as server:
        monkeypatch.setenv("DEVLOOP_API_URL", server.url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)
        phone = FlowPhone(fore=INSTAGRAM_PKG)
        screen = instagram_signup_ui(phone)
        ig = InstagramLogin(phone, screen, None, user=11)
        res = ig.signup_account(alias, Secret("TestPass!123"), INSTAGRAM_PKG, dry_run=True)
        assert res.ok is True and res.dry_run is True and res.logged_in is False
        assert res.stopped_on == "instagram_signup_code_form"
        assert "I agree" not in screen.taps
        assert code not in screen.typed
        assert screen.secrets_typed == []
        assert screen.state == "su_code"
        assert_devloop_flow_clean(phone, server, alias, "instagram")
    assert calls == {"google_add": 0, "sync_gmail": 0}


# -- 4c. --fake account CLI ------------------------------------------------------------------------

def install_cli_env(monkeypatch, chameleon_url: str, devloop_url: str | None = None, tmp_path: Path | None = None) -> None:
    if tmp_path is not None:
        monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CHAMELEON_API_URL", chameleon_url)
    monkeypatch.setenv("CHAMELEON_TOKEN", CHAMELEON_TOKEN)
    monkeypatch.setenv("ROBOT_TEST_PASSWORD", "TestPass!123")
    if devloop_url is not None:
        monkeypatch.setenv("DEVLOOP_API_URL", devloop_url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", DEVLOOP_TOKEN)


def run_fake_cli(monkeypatch, phone: FlowPhone, screen: ReplayScreen, argv: list[str]) -> int:
    monkeypatch.setattr(cli_mod, "require_window", lambda mode="post": None)

    class _Lock:
        def acquire(self, *args, **kwargs):
            return None

        def release(self):
            return True

    monkeypatch.setattr(cli_mod, "PhoneLock", lambda *args, **kwargs: _Lock())

    def _fake_build(args, settings, *, mode="post", sync_wifi=True):
        assert args.fake is True
        return phone, None

    monkeypatch.setattr(cli_mod, "build", _fake_build)
    monkeypatch.setattr(cli_mod, "screen_for", lambda phone_arg, settings, **kwargs: screen)
    return cli_mod.main(argv)


def test_cli_fake_account_tiktok_login_devloop_live_and_dry_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "clover.bay42@devloop.store"
    code = "615204"
    chameleon = FakeChameleon([devloop_account(alias)])
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    with LocalServer(lambda req: (200, {"code": code})) as dev_server:
        install_cli_env(monkeypatch, chameleon.url, dev_server.url, tmp_path)
        try:
            phone = FlowPhone(fore=TIKTOK_PKG)
            screen = tiktok_login_ui(phone, handle="@clover_bay42")
            rc = run_fake_cli(
                monkeypatch,
                phone,
                screen,
                ["--fake", "account", "login", "--app", "tiktok", "--user", "11", "--email", alias],
            )
            assert rc == cli_mod.EXIT_OK
            acct_events = [e for e in events if e.get("t") == "account"]
            assert acct_events and acct_events[-1]["ok"] is True
            assert acct_events[-1]["dry_run"] is False and acct_events[-1]["logged_in"] is True
            assert alias in screen.typed and code in screen.typed
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_devloop_flow_clean(phone, dev_server, alias, "tiktok")
            assert any("/v1/profiles/tt-cli-prof/platform-password" in r["path"] for r in chameleon.server.requests)

            events.clear()
            dry_alias = "amber.river57@devloop.store"
            phone_dry = FlowPhone(fore=TIKTOK_PKG)
            screen_dry = tiktok_login_ui(phone_dry)
            rc_dry = run_fake_cli(
                monkeypatch,
                phone_dry,
                screen_dry,
                ["--fake", "account", "login", "--app", "tiktok", "--user", "11", "--email", dry_alias, "--dry-run"],
            )
            assert rc_dry == cli_mod.EXIT_OK
            acct_dry = [e for e in events if e.get("t") == "account"]
            assert acct_dry and acct_dry[-1]["ok"] is True and acct_dry[-1]["dry_run"] is True
            assert acct_dry[-1]["logged_in"] is False
            assert "Log in" not in screen_dry.taps
            assert code not in screen_dry.typed
            assert screen_dry.state == "code_form"
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_no_dumpsys_notification_or_account(phone_dry)
        finally:
            chameleon.close()


def test_cli_fake_account_instagram_login_devloop_live_and_dry_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "clover.bay42@devloop.store"
    code = "864209"
    chameleon = FakeChameleon([devloop_account(alias)])
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    with LocalServer(lambda req: (200, {"code": code})) as dev_server:
        install_cli_env(monkeypatch, chameleon.url, dev_server.url, tmp_path)
        try:
            phone = FlowPhone(fore=INSTAGRAM_PKG)
            screen = instagram_login_ui(phone)
            rc = run_fake_cli(
                monkeypatch,
                phone,
                screen,
                ["--fake", "account", "login", "--app", "instagram", "--user", "11", "--email", alias],
            )
            assert rc == cli_mod.EXIT_OK
            acct_events = [e for e in events if e.get("t") == "account"]
            assert acct_events and acct_events[-1]["ok"] is True
            assert acct_events[-1]["dry_run"] is False and acct_events[-1]["logged_in"] is True
            assert alias in screen.typed and code in screen.typed
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_devloop_flow_clean(phone, dev_server, alias, "instagram")
            assert any("/v1/profiles/ig-cli-prof/platform-password" in r["path"] for r in chameleon.server.requests)

            events.clear()
            dry_alias = "amber.river57@devloop.store"
            phone_dry = FlowPhone(fore=INSTAGRAM_PKG)
            screen_dry = instagram_login_ui(phone_dry)
            rc_dry = run_fake_cli(
                monkeypatch,
                phone_dry,
                screen_dry,
                ["--fake", "account", "login", "--app", "instagram", "--user", "11", "--email", dry_alias, "--dry-run"],
            )
            assert rc_dry == cli_mod.EXIT_OK
            acct_dry = [e for e in events if e.get("t") == "account"]
            assert acct_dry and acct_dry[-1]["ok"] is True and acct_dry[-1]["dry_run"] is True
            assert acct_dry[-1]["logged_in"] is False
            assert "Log in" not in screen_dry.taps
            assert code not in screen_dry.typed
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_no_dumpsys_notification_or_account(phone_dry)
        finally:
            chameleon.close()


def test_cli_fake_account_tiktok_signup_devloop_live_and_dry_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "amber.river57@devloop.store"
    code = "846201"
    chameleon = FakeChameleon([devloop_account(alias)])
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    with LocalServer(lambda req: (200, {"code": code})) as dev_server:
        install_cli_env(monkeypatch, chameleon.url, dev_server.url, tmp_path)
        try:
            phone = FlowPhone(fore=TIKTOK_PKG)
            screen = tiktok_signup_ui(phone, handle="@amber_river57")
            rc = run_fake_cli(
                monkeypatch,
                phone,
                screen,
                ["--fake", "account", "signup", "--app", "tiktok", "--user", "11", "--email", alias],
            )
            assert rc == cli_mod.EXIT_OK
            acct_events = [e for e in events if e.get("t") == "account"]
            assert acct_events and acct_events[-1]["ok"] is True
            assert acct_events[-1]["action"] == "signup" and acct_events[-1]["dry_run"] is False
            assert alias in screen.typed and code in screen.typed
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_devloop_flow_clean(phone, dev_server, alias, "tiktok")

            events.clear()
            dry_alias = "birch.cove57@devloop.store"
            phone_dry = FlowPhone(fore=TIKTOK_PKG)
            screen_dry = tiktok_signup_ui(phone_dry)
            rc_dry = run_fake_cli(
                monkeypatch,
                phone_dry,
                screen_dry,
                ["--fake", "account", "signup", "--app", "tiktok", "--user", "11", "--email", dry_alias, "--dry-run"],
            )
            assert rc_dry == cli_mod.EXIT_OK
            acct_dry = [e for e in events if e.get("t") == "account"]
            assert acct_dry and acct_dry[-1]["ok"] is True and acct_dry[-1]["dry_run"] is True
            assert acct_dry[-1]["logged_in"] is False
            assert screen_dry.state == "code_form"
            assert code not in screen_dry.typed
            assert screen_dry.secrets_typed == []
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_no_dumpsys_notification_or_account(phone_dry)
        finally:
            chameleon.close()


def test_cli_fake_account_instagram_signup_devloop_live_and_dry_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = install_no_gmail_spies(monkeypatch)
    alias = "amber.river57@devloop.store"
    code = "630471"
    chameleon = FakeChameleon([devloop_account(alias)])
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    with LocalServer(lambda req: (200, {"code": code})) as dev_server:
        install_cli_env(monkeypatch, chameleon.url, dev_server.url, tmp_path)
        try:
            phone = FlowPhone(fore=INSTAGRAM_PKG)
            screen = instagram_signup_ui(phone)
            rc = run_fake_cli(
                monkeypatch,
                phone,
                screen,
                ["--fake", "account", "signup", "--app", "instagram", "--user", "11", "--email", alias],
            )
            assert rc == cli_mod.EXIT_OK
            acct_events = [e for e in events if e.get("t") == "account"]
            assert acct_events and acct_events[-1]["ok"] is True
            assert acct_events[-1]["action"] == "signup" and acct_events[-1]["dry_run"] is False
            assert alias in screen.typed and code in screen.typed
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_devloop_flow_clean(phone, dev_server, alias, "instagram")

            events.clear()
            dry_alias = "birch.cove57@devloop.store"
            phone_dry = FlowPhone(fore=INSTAGRAM_PKG)
            screen_dry = instagram_signup_ui(phone_dry)
            rc_dry = run_fake_cli(
                monkeypatch,
                phone_dry,
                screen_dry,
                ["--fake", "account", "signup", "--app", "instagram", "--user", "11", "--email", dry_alias, "--dry-run"],
            )
            assert rc_dry == cli_mod.EXIT_OK
            acct_dry = [e for e in events if e.get("t") == "account"]
            assert acct_dry and acct_dry[-1]["ok"] is True and acct_dry[-1]["dry_run"] is True
            assert acct_dry[-1]["logged_in"] is False
            assert acct_dry[-1]["stopped_on"] == "instagram_signup_code_form"
            assert "I agree" not in screen_dry.taps
            assert code not in screen_dry.typed
            assert screen_dry.secrets_typed == []
            assert screen_dry.state == "su_code"
            assert calls == {"google_add": 0, "sync_gmail": 0}
            assert_no_dumpsys_notification_or_account(phone_dry)
            dry_requests = [
                r for r in dev_server.requests
                if urllib.parse.parse_qs(urllib.parse.urlparse(r["path"]).query).get("to") == [dry_alias]
            ]
            assert dry_requests
        finally:
            chameleon.close()


def test_cli_rejects_youtube_and_google_add_for_devloop_email(monkeypatch, tmp_path) -> None:
    alias = "clover.bay42@devloop.store"
    chameleon = FakeChameleon([devloop_account(alias)])
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    install_cli_env(monkeypatch, chameleon.url, tmp_path=tmp_path)
    try:
        phone = FlowPhone(fore=TIKTOK_PKG)
        screen = ReplayScreen("empty", {"empty": [el("Nothing")]}, phone)

        rc_yt = run_fake_cli(
            monkeypatch,
            phone,
            screen,
            ["--fake", "account", "login", "--app", "youtube", "--user", "11", "--email", alias],
        )
        assert rc_yt != 0 and rc_yt == cli_mod.EXIT_ERROR
        assert any(
            e.get("t") == "error" and "not @devloop.store" in str(e.get("reason", ""))
            for e in events
        ), events

        events.clear()
        rc_ga = run_fake_cli(
            monkeypatch,
            phone,
            screen,
            ["--fake", "account", "google-add", "--user", "11", "--email", alias],
        )
        assert rc_ga != 0 and rc_ga == cli_mod.EXIT_ERROR
        assert any(
            e.get("t") == "error" and "not @devloop.store" in str(e.get("reason", ""))
            for e in events
        ), events

        events.clear()
        rc_login_yt = run_fake_cli(
            monkeypatch,
            phone,
            screen,
            ["--fake", "login", "youtube", "--user", "11", "--profile-id", "yt-cli-prof", "--email", alias],
        )
        assert rc_login_yt != 0 and rc_login_yt == cli_mod.EXIT_ERROR
        assert any(
            e.get("t") == "error" and "not @devloop.store" in str(e.get("reason", ""))
            for e in events
        ), events
    finally:
        chameleon.close()


def test_devloop_dry_run_does_not_consume_code() -> None:
    alias = "dry.reuse@devloop.store"
    with LocalServer(lambda req: (200, {"code": "482913"})) as server:
        dry_code = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=1700000000,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            dry_run=True,
            wait_s=2.0,
            sleep=lambda s: None,
        )
        assert dry_code == "482913"
        assert (alias, "482913") not in DevloopCodeReader._CONSUMED_CODES
        live_code = DevloopCodeReader.poll_fresh_code(
            None,
            email=alias,
            app="tiktok",
            since=1700000000,
            base_url=server.url,
            token=DEVLOOP_TOKEN,
            dry_run=False,
            wait_s=2.0,
            sleep=lambda s: None,
        )
        assert live_code == "482913"
        assert (alias, "482913") in DevloopCodeReader._CONSUMED_CODES


def test_devloop_rejects_non_6_digit_codes_for_tiktok_and_instagram() -> None:
    for app in ("tiktok", "instagram"):
        DevloopCodeReader._CONSUMED_CODES.clear()
        responses = [(200, {"code": "1234"}), (200, {"code": "12345678"}), (200, {"code": "654321"})]
        with LocalServer(lambda req: responses.pop(0)) as server:
            code = DevloopCodeReader.poll_fresh_code(
                None,
                email=f"six.{app}@devloop.store",
                app=app,
                since=100,
                base_url=server.url,
                token=DEVLOOP_TOKEN,
                wait_s=5.0,
                poll_interval_s=0.1,
                sleep=lambda s: None,
            )
            assert code == "654321"
            assert len(server.requests) == 3


def test_cli_make_alias_rejects_unknown_brand_and_ambiguous_profile_id(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))
    reg = Registry(tmp_path / "data" / "robot.db")
    reg.add_brand("brand-known", "Known Brand", {"home": "ID"})
    reg.close()
    chameleon = FakeChameleon([])
    install_cli_env(monkeypatch, chameleon.url, tmp_path=tmp_path)
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    try:
        rc_unknown = cli_mod.main([
            "account", "make-alias",
            "--platform", "tiktok",
            "--brand-id", "brand-missing",
        ])
        assert rc_unknown == cli_mod.EXIT_ERROR
        assert chameleon.created == []
        assert any(e.get("t") == "error" and "brand-missing" in str(e.get("reason", "")) for e in events)

        events.clear()
        rc_ambig = cli_mod.main([
            "account", "make-alias",
            "--platform", "both",
            "--brand-id", "brand-known",
            "--profile-id", "single-prof",
        ])
        assert rc_ambig == cli_mod.EXIT_ERROR
        assert chameleon.created == []
        assert any(e.get("t") == "error" and "--tiktok-profile-id" in str(e.get("reason", "")) for e in events)
    finally:
        chameleon.close()


def test_cmd_login_devloop_non_tty_never_polls_gmail_notifications(monkeypatch, tmp_path) -> None:
    import sys as _sys

    alias = "clover.bay42@devloop.store"
    chameleon = FakeChameleon([devloop_account(alias)])
    install_cli_env(monkeypatch, chameleon.url, tmp_path=tmp_path)
    events: list[dict] = []
    monkeypatch.setattr(cli_mod, "emit", events.append)
    monkeypatch.setattr(cli_mod, "_poll_gmail_notification_code", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Gmail notification poller must not run for @devloop.store")))
    monkeypatch.setattr(_sys.stdin, "isatty", lambda: False)

    seen: dict[str, str] = {}

    class _FakeTikTokLogin:
        def __init__(self, phone, screen, cham, *, emit=None, shots_dir=None, code_provider=None, user=0):
            self.code_provider = code_provider

        def login(self, profile_id, email, package):
            seen["code"] = self.code_provider()
            return type("Res", (), {"logged_in": False, "handle": None, "channel": None})()

    monkeypatch.setattr("robotapp.login.tiktok.TikTokLogin", _FakeTikTokLogin)
    monkeypatch.setattr("robotapp.login.devloop.DevloopCodeReader.poll_fresh_code", classmethod(lambda cls, *a, **kw: ""))
    try:
        phone = FlowPhone(fore=TIKTOK_PKG)
        screen = ReplayScreen("empty", {"empty": []}, phone)
        rc = run_fake_cli(
            monkeypatch,
            phone,
            screen,
            ["--fake", "login", "tiktok", "--user", "11", "--profile-id", "tt-cli-prof", "--email", alias],
        )
        assert rc == cli_mod.EXIT_ERROR
        assert seen["code"] == ""
        assert_no_dumpsys_notification_or_account(phone)
    finally:
        chameleon.close()

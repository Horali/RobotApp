"""Integration tests for RobotApp's DevloopCodeReader against a local fake Devloop /code API."""

from __future__ import annotations

import email.utils
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from robotapp.login.devloop import DevloopCodeReader

CODE_TTL_S = 600


class LocalFakeDevloopApi:
    """Faithful local HTTP fake of Devloop/src/worker.js GET /code."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.lock = threading.Lock()
        self.entries: dict[str, list[dict[str, Any]]] = {}
        self.requests: list[dict[str, Any]] = []
        self.clock_offset_s = 0
        self.force_status: list[int] = []
        self.redirect_to: str = ""
        api = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                return

            def date_time_string(self, timestamp=None):
                return email.utils.formatdate(time.time() + api.clock_offset_s, usegmt=True)

            def _send(self, status: int, body: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                params = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
                auth = self.headers.get("Authorization", "")
                with api.lock:
                    api.requests.append({
                        "path": parsed.path,
                        "params": params,
                        "auth_ok": auth == f"Bearer {api.token}",
                    })
                    if api.redirect_to:
                        self._send(302, {"error": "redirect"}, {"Location": api.redirect_to})
                        return
                    if auth != f"Bearer {api.token}":
                        self._send(401, {"error": "unauthorized"})
                        return
                    if parsed.path != "/code":
                        self._send(404, {"error": "not_found"})
                        return
                    if api.force_status:
                        st = api.force_status.pop(0)
                        self._send(st, {"error": f"injected_{st}"})
                        return
                    alias = (params.get("to") or "").strip().lower()
                    if not alias or "@" not in alias:
                        self._send(400, {"error": "invalid to"})
                        return
                    since_raw = params.get("since", "0")
                    if not since_raw.isdigit():
                        self._send(400, {"error": "invalid since"})
                        return
                    since = int(since_raw)
                    sender_filter = (params.get("sender") or "").strip().lower()
                    now_s = int(time.time()) + api.clock_offset_s
                    best: dict[str, Any] | None = None
                    for item in api.entries.get(alias, []):
                        t = int(item["time"])
                        if now_s - t > CODE_TTL_S or t < since:
                            continue
                        if sender_filter and sender_filter not in str(item["sender"]).lower():
                            continue
                        if best is None or t >= int(best["time"]):
                            best = dict(item)
                    if best is None:
                        self._send(404, {"error": "not_found"})
                        return
                    self._send(200, best)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def push_code(self, *, alias: str, sender: str, code: str, ts: int | None = None) -> None:
        key = alias.strip().lower()
        t = int(time.time()) + self.clock_offset_s if ts is None else int(ts)
        with self.lock:
            self.entries.setdefault(key, []).append({
                "alias": key,
                "sender": sender,
                "code": code,
                "time": t,
            })

    def __enter__(self) -> "LocalFakeDevloopApi":
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _write_deploy_style_dotenv(path: Path, *, url: str, token: str) -> Path:
    """Write .env in the exact format produced by Devloop/tools/deploy_codes.ps1."""
    path.write_text(
        f"EXISTING_OTHER=keep_me\nDEVLOOP_API_URL={url}\nDEVLOOP_API_TOKEN={token}\n",
        encoding="utf-8",
    )
    return path


def _clear_reader_state() -> None:
    DevloopCodeReader._CONSUMED_CODES.clear()
    DevloopCodeReader._SNAPSHOT_SINCE.clear()


def test_robotapp_reader_loads_deploy_dotenv_polls_404_503_then_reads_tiktok_and_instagram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_reader_state()
    monkeypatch.delenv("DEVLOOP_API_URL", raising=False)
    monkeypatch.delenv("DEVLOOP_API_TOKEN", raising=False)
    token = "fake_deploy_token_abc123XYZ_0987654321"
    alias = "maple.oak42@devloop.store"

    with LocalFakeDevloopApi(token) as api:
        env_file = _write_deploy_style_dotenv(tmp_path / ".env", url=api.url, token=token)
        # Seed a stale code from before snapshot + a code from the wrong sender.
        t0 = int(time.time())
        api.push_code(alias=alias, sender="no-reply@tiktokmail.com", code="111111", ts=t0 - 30)
        api.push_code(alias=alias, sender="security@mail.instagram.com", code="222222", ts=t0 + 1)
        api.force_status.extend([503])

        DevloopCodeReader.snapshot_existing(app="tiktok", email=alias, now=t0)

        polls = {"n": 0}
        events: list[dict[str, object]] = []

        def fake_sleep(_s: float) -> None:
            polls["n"] += 1
            if polls["n"] == 2:
                api.push_code(alias=alias, sender="no-reply@tiktokmail.com", code="482917", ts=t0 + 2)

        got_tt = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="tiktok",
            wait_s=10.0,
            poll_interval_s=0.01,
            sleep=fake_sleep,
            emit=events.append,
            env_file=env_file,
        )
        assert got_tt == "482917"
        assert all(token not in json.dumps(ev) for ev in events), "Bearer token leaked in emitted events"

        # Consumed code is not returned twice on live poll.
        second = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="tiktok",
            wait_s=0.05,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            env_file=env_file,
        )
        assert second == ""

        # Instagram code on the same alias is isolated by sender and succeeds cleanly.
        DevloopCodeReader.snapshot_existing(app="instagram", email=alias, now=t0)
        got_ig = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="instagram",
            wait_s=5.0,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            env_file=env_file,
        )
        assert got_ig == "222222"


def test_robotapp_reader_401_fail_fast_ttl_expiry_and_redirect_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_reader_state()
    monkeypatch.delenv("DEVLOOP_API_URL", raising=False)
    monkeypatch.delenv("DEVLOOP_API_TOKEN", raising=False)
    real_token = "real_secret_token_zzzzzzzzzz9999"
    wrong_token = "wrong_secret_token_aaaaaaaaa1111"
    alias = "pine.river19@devloop.store"

    with LocalFakeDevloopApi(real_token) as api:
        # 1. 401 fails immediately after 1 request (no retry storm) and never leaks token.
        bad_env = _write_deploy_style_dotenv(tmp_path / "bad.env", url=api.url, token=wrong_token)
        events: list[dict[str, object]] = []
        res_401 = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="tiktok",
            wait_s=15.0,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            emit=events.append,
            env_file=bad_env,
        )
        assert res_401 == ""
        assert len(api.requests) == 1
        assert any("401" in str(e.get("reason") or "") for e in events)
        assert all(wrong_token not in json.dumps(e) for e in events)

        # 2. Expired code (> 600s TTL) returns 404 -> reader returns empty.
        good_env = _write_deploy_style_dotenv(tmp_path / "good.env", url=api.url, token=real_token)
        now_s = int(time.time())
        api.push_code(alias=alias, sender="no-reply@tiktokmail.com", code="739201", ts=now_s - 605)
        res_exp = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="tiktok",
            since=now_s - 700,
            wait_s=0.01,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            env_file=good_env,
        )
        assert res_exp == ""

        # 3. 302 redirect is refused immediately so Authorization Bearer is never forwarded.
        api.redirect_to = "https://evil.example/steal"
        ev_redir: list[dict[str, object]] = []
        res_redir = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="tiktok",
            wait_s=10.0,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            emit=ev_redir.append,
            env_file=good_env,
        )
        assert res_redir == ""
        assert any("redirect" in str(e.get("reason") or "").lower() for e in ev_redir)
        assert all(real_token not in json.dumps(e) for e in ev_redir)


def test_robotapp_reader_clock_skew_adjustment_and_dry_run_no_consume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_reader_state()
    monkeypatch.delenv("DEVLOOP_API_URL", raising=False)
    monkeypatch.delenv("DEVLOOP_API_TOKEN", raising=False)
    token = "skew_test_token_1234567890abcdef"
    alias = "cedar.brook88@devloop.store"

    with LocalFakeDevloopApi(token) as api:
        # Simulate worker clock 20s behind local clock (Date header adjusts effective_since).
        api.clock_offset_s = -20
        env_file = _write_deploy_style_dotenv(tmp_path / ".env", url=api.url, token=token)
        local_now = int(time.time())
        DevloopCodeReader.snapshot_existing(app="instagram", email=alias, now=local_now)
        # Worker stamps the email at worker_now = local_now - 20 (+1s).
        api.push_code(alias=alias, sender="security@mail.instagram.com", code="604129", ts=local_now - 19)

        # First call in dry_run must return the code WITHOUT marking it consumed.
        dry_code = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="instagram",
            dry_run=True,
            wait_s=3.0,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            env_file=env_file,
        )
        assert dry_code == "604129"
        assert (alias, "604129") not in DevloopCodeReader._CONSUMED_CODES

        # Subsequent live call still receives and consumes the code.
        live_code = DevloopCodeReader.poll_fresh_code(
            email=alias,
            app="instagram",
            dry_run=False,
            wait_s=3.0,
            poll_interval_s=0.01,
            sleep=lambda _s: None,
            env_file=env_file,
        )
        assert live_code == "604129"
        assert (alias, "604129") in DevloopCodeReader._CONSUMED_CODES

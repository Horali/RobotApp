"""Offline tests for ClipMaker bridge phone events client, durable outbox, and WarmupBridgeSink."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from robotapp import cli
from robotapp.bridge_events import (
    EVENT_KINDS,
    NEEDS_YOU_DETAILS,
    SWAP_STATES,
    BridgeClient,
    BridgeError,
    WarmupBridgeSink,
    make_phone_event,
)
from robotapp.log import Secret


class _FakeBridgeServer:
    """In-process HTTP server mirroring ClipMaker bridge/routes/phone.py security and payloads."""

    def __init__(self, *, token: str = "test-bridge-tok", fail_mode: str = "") -> None:
        self.token = token
        self.fail_mode = fail_mode
        self.events: list[dict[str, Any]] = []
        self.job_updates: list[tuple[str, dict[str, Any]]] = []
        self.queued_jobs: list[dict[str, Any]] = []
        self.slots: list[dict[str, Any]] = []
        self.seen_headers: list[dict[str, str]] = []
        self._fail_once_remaining = 0

        server_ref = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def _auth_ok(self) -> bool:
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                server_ref.seen_headers.append(hdrs)
                if "origin" in hdrs:
                    self._send_json(403, {"error": "origin_forbidden"})
                    return False
                if server_ref.token and hdrs.get("authorization") != f"Bearer {server_ref.token}":
                    self._send_json(401, {"error": "unauthorized"})
                    return False
                return True

            def _send_json(self, status: int, body: Any) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                return json.loads(raw)

            def do_GET(self) -> None:  # noqa: N802
                if not self._auth_ok():
                    return
                if server_ref.fail_mode == "500":
                    self._send_json(500, {"error": "internal"})
                    return
                if self.path == "/v1/phone/slots":
                    self._send_json(200, {"slots": server_ref.slots})
                elif self.path.startswith("/v1/phone/swap-jobs"):
                    self._send_json(200, {"jobs": server_ref.queued_jobs, "items": server_ref.queued_jobs})
                else:
                    self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._auth_ok():
                    return
                if server_ref._fail_once_remaining > 0:
                    server_ref._fail_once_remaining -= 1
                    self._send_json(503, {"error": "temporary_unavailable"})
                    return
                if server_ref.fail_mode == "500":
                    self._send_json(500, {"error": "internal"})
                    return
                body = self._read_json()
                if self.path == "/v1/phone/events":
                    # Mirror ClipMaker PhoneEventIn extra='forbid'
                    allowed = {"brand_id", "user", "app", "kind", "ts", "data"}
                    if set(body.keys()) - allowed:
                        self._send_json(422, {"error": "extra_fields_forbidden"})
                        return
                    server_ref.events.append(body)
                    self._send_json(200, {"ok": True, "id": len(server_ref.events), "deduplicated": False})
                elif self.path.startswith("/v1/phone/swap-jobs/"):
                    job_id = self.path.rsplit("/", 1)[-1]
                    allowed = {"state", "app", "detail", "handle"}
                    if set(body.keys()) - allowed:
                        self._send_json(422, {"error": "extra_fields_forbidden"})
                        return
                    if body.get("state") == "needs_you":
                        det = str(body.get("detail") or "")
                        prefix = det.split(":", 1)[0].strip().lower()
                        if prefix not in NEEDS_YOU_DETAILS:
                            self._send_json(422, {"error": "invalid_needs_you_detail"})
                            return
                    server_ref.job_updates.append((job_id, body))
                    self._send_json(200, {"ok": True, "job": {"job_id": job_id, **body}})
                else:
                    self._send_json(404, {"error": "not_found"})

        self._httpd = HTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def test_make_phone_event_accepts_all_ten_contract_kinds_and_strips_secrets() -> None:
    expected = {
        "session_start",
        "session_end",
        "watch",
        "like",
        "follow",
        "subscribe",
        "skip_offniche",
        "guard_ok",
        "guard_fail",
        "swap",
    }
    assert EVENT_KINDS == expected
    for kind in sorted(expected):
        ev = make_phone_event(
            brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
            user=11,
            app="tiktok",
            kind=kind,
            data={
                "ok": True,
                "password": "leaked-password",
                "api_token": "leaked-token",
                "auth_header": "Bearer leaked",
                "nested": {"secret_key": "nope", "safe": 42},
                "masked_val": Secret("very-secret"),
            },
        )
        assert ev["kind"] == kind
        assert "password" not in ev["data"]
        assert "api_token" not in ev["data"]
        assert "auth_header" not in ev["data"]
        assert "secret_key" not in ev["data"]["nested"]
        assert ev["data"]["nested"]["safe"] == 42
        assert ev["data"]["masked_val"] == "***"
        assert "leaked-password" not in json.dumps(ev)
        assert "very-secret" not in json.dumps(ev)

    with pytest.raises(ValueError):
        make_phone_event(brand_id="b1", user=11, app="tiktok", kind="unknown_kind")


def test_bridge_client_sends_bearer_without_origin_and_queues_then_flushes_fifo(tmp_path: Path) -> None:
    srv = _FakeBridgeServer(token="secret-tok-123")
    outbox = tmp_path / "bridge_outbox.jsonl"
    now = [100.0]
    try:
        # Start with bridge returning 500 -> events queue cleanly to outbox without raising
        srv.fail_mode = "500"
        client = BridgeClient(
            srv.url,
            "secret-tok-123",
            outbox_path=outbox,
            down_cooldown_s=15.0,
            clock=lambda: now[0],
            sleep=lambda _s: None,
        )
        assert "secret-tok-123" not in repr(client)
        assert client.record_event(brand_id="b1", user=11, app="tiktok", kind="session_start", data={"seq": 1}) is False
        assert client.record_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"seq": 2, "watch_s": 12}) is False
        assert client.outbox_count() == 2
        assert srv.events == []

        # Inject a corrupt JSON line to verify flush skips it without dropping valid queued events
        with outbox.open("a", encoding="utf-8") as fh:
            fh.write("{corrupt-json\n")

        # Bridge recovers and cooldown passes -> sending event #3 flushes #1, #2, then #3 in exact FIFO order
        srv.fail_mode = ""
        now[0] += 20.0
        assert client.record_event(brand_id="b1", user=11, app="tiktok", kind="session_end", data={"seq": 3, "outcome": "done"}) is True
        assert client.outbox_count() == 0
        assert not outbox.exists()
        assert [e["data"]["seq"] for e in srv.events] == [1, 2, 3]
        assert [e["kind"] for e in srv.events] == ["session_start", "watch", "session_end"]
        # Verify Bearer header sent and Origin header NEVER sent
        assert all(h.get("authorization") == "Bearer secret-tok-123" for h in srv.seen_headers)
        assert all("origin" not in h for h in srv.seen_headers)
    finally:
        srv.close()


def test_bridge_client_unconfigured_url_never_raises_and_writes_outbox(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    client = BridgeClient("", "", outbox_path=outbox)
    assert client.configured is False
    assert client.record_event(brand_id="b1", user=11, app="youtube", kind="guard_ok", data={"expected": "vtubersclips90"}) is False
    assert client.outbox_count() == 1
    sent, remaining = client.flush_outbox()
    assert (sent, remaining) == (0, 1)


def test_bridge_client_swap_jobs_and_retry_on_5xx(tmp_path: Path) -> None:
    srv = _FakeBridgeServer(token="tok")
    srv.queued_jobs = [{"job_id": "swap_1", "user": 11, "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95", "state": "queued"}]
    srv._fail_once_remaining = 1
    try:
        client = BridgeClient(srv.url, "tok", outbox_path=tmp_path / "o.jsonl", sleep=lambda _s: None)
        jobs = client.list_swap_jobs(state="queued")
        assert len(jobs) == 1 and jobs[0]["job_id"] == "swap_1"

        res = client.update_swap_job("swap_1", state="running", app="tiktok", detail="switching", handle="@vtubersclips70")
        assert res["ok"] is True
        assert srv.job_updates[-1] == (
            "swap_1",
            {"state": "running", "app": "tiktok", "detail": "switching", "handle": "vtubersclips70"},
        )

        # Invalid needs_you detail returns 422 and is NOT retried as 5xx
        with pytest.raises(BridgeError) as exc_info:
            client.update_swap_job("swap_1", state="needs_you", app="tiktok", detail="made_up_reason")
        assert exc_info.value.status_code == 422

        # Valid needs_you detail succeeds
        res2 = client.update_swap_job("swap_1", state="needs_you", app="tiktok", detail="needs_signup: empty handle")
        assert res2["ok"] is True
    finally:
        srv.close()


def test_warmup_bridge_sink_translates_runner_events_to_contract_fields(tmp_path: Path) -> None:
    srv = _FakeBridgeServer(token="tok")
    try:
        client = BridgeClient(srv.url, "tok", outbox_path=tmp_path / "o.jsonl")
        sink = WarmupBridgeSink(
            client,
            brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
            user=11,
            app="tiktok",
            job_id="warm-1",
            profile_id="prof-tt",
            day_index=2,
            target_watch_s=120,
        )
        sink.session_start(expected_handle="@vtubersclips70")
        sink.on_runner_event({"t": "guard_ok", "expected_handle": "vtubersclips70", "actual_handle": "@vtubersclips70", "reason": "ok"})
        sink.on_runner_event({"t": "watch_item", "kind": "niche", "mode": "watch", "watched_s": 18, "pct": 0.9})
        sink.on_runner_event({"t": "watch_item", "kind": "off", "mode": "quick_skip", "watched_s": 2, "pct": 0.1})
        sink.on_runner_event({"t": "engagement", "action_type": "like", "author_handle": "@hololive", "backfill": False})
        sink.on_runner_event({"t": "engagement", "action_type": "like", "author_handle": "@ignored", "backfill": True})
        sink.on_runner_event({"t": "engagement", "action_type": "follow", "author_handle": "@ironmouse", "backfill": False})
        sink.on_runner_event({
            "t": "warmup_done",
            "outcome": "done",
            "watch_s": 20,
            "videos_seen": 2,
            "likes": 1,
            "follows": 1,
            "handle": "@vtubersclips70",
            "battery_temp_c": 39.2,
        })
        kinds = [e["kind"] for e in srv.events]
        assert kinds == ["session_start", "guard_ok", "watch", "skip_offniche", "like", "follow", "session_end"]
        # Every event shares the same session_id and matches ClipMaker phone_sync field names
        assert all(e["data"]["session_id"] == "warm-1" for e in srv.events)
        assert srv.events[0]["data"]["target_watch_s"] == 120
        assert srv.events[1]["data"]["expected"] == "vtubersclips70"
        assert srv.events[1]["data"]["actual"] == "vtubersclips70"
        assert srv.events[2]["data"]["watch_s"] == 18 and srv.events[2]["data"]["niche"] is True
        assert srv.events[3]["data"]["watch_s"] == 2 and srv.events[3]["data"]["niche"] is False
        assert srv.events[4]["data"]["target"] == "@hololive"
        assert srv.events[-1]["data"]["temp_c"] == 39.2
    finally:
        srv.close()


def test_cli_flush_outbox_delivers_queued_events(monkeypatch, tmp_path: Path, capsys) -> None:
    srv = _FakeBridgeServer(token="tok-cli")
    data_dir = tmp_path / "data"
    outbox = data_dir / "bridge_outbox.jsonl"
    try:
        BridgeClient("", "", outbox_path=outbox).record_event(
            brand_id="a3fbbea9b9fb493bb1473577aa94ad95",
            user=11,
            app="instagram",
            kind="guard_ok",
            data={"expected": "horalixscripts8", "actual": "horalixscripts8"},
        )
        assert outbox.is_file()
        monkeypatch.setattr(
            "robotapp.config.Settings.load",
            classmethod(lambda cls: cls(data_dir=data_dir, bridge_url=srv.url, bridge_token="tok-cli")),
        )
        rc = cli.main(["flush-outbox"])
        assert rc == cli.EXIT_OK
        out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert out["t"] == "bridge_outbox"
        assert out["sent"] == 1 and out["remaining"] == 0
        assert len(srv.events) == 1
        assert srv.events[0]["app"] == "instagram"
    finally:
        srv.close()

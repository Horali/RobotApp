"""Tests for Step 1: search-plan bridge client, durable outbox, and daily query memory."""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

from robotapp.warmup.search_plan import (
    QueryMemory,
    SearchPlanBridgeClient,
    SessionSearchPlan,
    build_fallback_plan,
)
from robotapp.warmup.seed_steer import SeedTarget
from robotapp.window import WIB

VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
DAY1 = datetime(2026, 12, 16, 1, 30, tzinfo=WIB)
DAY2 = datetime(2026, 12, 17, 1, 30, tzinfo=WIB)


class _FakeResp:
    def __init__(self, body: dict | str, status: int = 200) -> None:
        self._raw = (json.dumps(body) if isinstance(body, dict) else body).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_bridge_fetch_mark_used_and_no_side_repeat_same_day(tmp_path: Path) -> None:
    calls: list[tuple[str, str, dict | None, str | None]] = []

    def fake_opener(req, timeout=4.0):
        raw = req.data.decode("utf-8") if req.data else None
        payload = json.loads(raw) if raw else None
        calls.append((req.get_method(), req.full_url, payload, req.headers.get("Authorization")))
        if req.get_method() == "GET":
            return _FakeResp(
                {
                    "queries": [
                        {"id": 1, "text": "hololive", "kind": "core"},
                        {"id": 2, "text": "koseki bijou clips", "kind": "side"},
                        {"id": 3, "text": "hololive english", "kind": "core"},
                        {"id": 4, "text": "fuwamoco moments", "kind": "side"},
                    ],
                    "creators": [
                        {"id": 10, "text": "KosekiBijou"},
                    ],
                }
            )
        return _FakeResp({"ok": True})

    mem = QueryMemory(tmp_path / "query_memory.json")
    client = SearchPlanBridgeClient(
        "http://127.0.0.1:8765",
        "super-secret-token",
        outbox_path=tmp_path / "bridge_outbox.jsonl",
        opener=fake_opener,
    )
    assert "super-secret-token" not in repr(client)

    s1 = SessionSearchPlan.load(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="youtube",
        memory=mem,
        client=client,
        wall_clock=lambda: DAY1,
    )
    assert s1.plan.source == "bridge"
    # Bridge ordering still enforces >= 60% core share on every prefix (2 cores before 1st side).
    assert [q.text for q in s1.ordered_queries()] == [
        "hololive",
        "hololive english",
        "koseki bijou clips",
        "hololive",
        "fuwamoco moments",
    ]
    assert calls[0][0] == "GET"
    assert f"/v1/brands/{VTUBERS}/search-plan?app=youtube&day=2026-12-16" in calls[0][1]
    assert calls[0][3] == "Bearer super-secret-token"

    # Session 1 uses q1 (core) and q2 (side).
    s1.mark_query_used("hololive", ok=True)
    s1.mark_query_used("koseki bijou clips", ok=True)
    used_posts = [c for c in calls if c[0] == "POST" and c[1].endswith("/search-plan/used")]
    assert len(used_posts) == 2
    assert used_posts[1][2]["app"] == "youtube"
    assert used_posts[1][2]["id"] == 2

    # Session 2 on the same day: even if bridge still returns q2, local QueryMemory blocks q2,
    # and unused core q3 rotates ahead of already-used core q1!
    s2 = SessionSearchPlan.load(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="youtube",
        memory=mem,
        client=client,
        wall_clock=lambda: DAY1 + timedelta(minutes=25),
    )
    s2_texts = [q.text for q in s2.ordered_queries()]
    assert "koseki bijou clips" not in s2_texts
    assert s2_texts[0] == "hololive english"
    assert "fuwamoco moments" in s2_texts

    # Next WIB day: q2 (side) is allowed again.
    s3 = SessionSearchPlan.load(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="youtube",
        memory=mem,
        client=client,
        wall_clock=lambda: DAY2,
    )
    assert "koseki bijou clips" in [q.text for q in s3.ordered_queries()]


def test_bridge_down_falls_back_to_spec_and_brand_file_with_60pct_core_share(tmp_path: Path) -> None:
    def failing_opener(req, timeout=4.0):
        raise urllib.error.URLError("connection refused")

    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    (brands_dir / f"{VTUBERS}.json").write_text(
        json.dumps(
            {
                "brand_id": VTUBERS,
                "name": "vtubers Clips",
                "niche": {
                    "topic": "vtubers",
                    "search_queries": [
                        "hololive",
                        "koseki bijou clips",
                        "fuwamoco highlights",
                        "mori calliope songs",
                    ],
                },
            }
        ),
        encoding="utf-8",
    )

    mem = QueryMemory(tmp_path / "query_memory.json")
    client = SearchPlanBridgeClient(
        "http://127.0.0.1:8765",
        outbox_path=tmp_path / "bridge_outbox.jsonl",
        opener=failing_opener,
    )

    # Simulate 5 single-search sessions on the same day.
    picked: list[tuple[str, str]] = []
    for idx in range(5):
        sp = SessionSearchPlan.load(
            brand_id=VTUBERS,
            brand_name="vtubers Clips",
            app="tiktok",
            memory=mem,
            client=client,
            wall_clock=lambda i=idx: DAY1 + timedelta(minutes=25 * i),
            brand_files_dir=brands_dir,
        )
        assert sp.plan.source == "brand_file"
        q = sp.next_query()
        assert q is not None
        sp.mark_query_used(q.text, ok=True)
        picked.append((q.text, q.kind))

    # Every prefix keeps >= 60% core share, and no side search repeats on the same day.
    core_so_far = 0
    seen_sides: set[str] = set()
    for step, (txt, kind) in enumerate(picked, start=1):
        if kind == "core":
            core_so_far += 1
        else:
            assert txt not in seen_sides, f"side query repeated: {txt}"
            seen_sides.add(txt)
        assert core_so_far / step >= 0.60, f"step {step} core share {core_so_far}/{step} < 60%"
    assert len(seen_sides) == 2


def test_shared_outbox_queues_when_down_flushes_and_preserves_phone_events(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    # Pre-seed an unrelated phone event line (from feat/phone-slot-swap).
    phone_event_line = json.dumps(
        {"brand_id": VTUBERS, "user": 11, "app": "tiktok", "kind": "watch", "ts": DAY1.isoformat(), "data": {}}
    )
    outbox.write_text(phone_event_line + "\n", encoding="utf-8")

    fail_mode = {"status": 404}
    delivered: list[tuple[str, dict]] = []

    def opener(req, timeout=4.0):
        if fail_mode["status"] == 404:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))
        body = json.loads(req.data.decode("utf-8")) if req.data else {}
        delivered.append((req.full_url, body))
        return _FakeResp({"ok": True})

    t = {"now": 100.0}
    client = SearchPlanBridgeClient(
        "http://127.0.0.1:8765",
        outbox_path=outbox,
        clock=lambda: t["now"],
        opener=opener,
    )

    assert not client.post_used(VTUBERS, "instagram", 10, ts=DAY1.isoformat(timespec="seconds"))
    assert not client.post_discovery(
        VTUBERS,
        app="instagram",
        kind="creator",
        text="nerissa_ravencroft",
        where="suggested_accounts",
        query_id=10,
        ts=DAY1.isoformat(timespec="seconds"),
    )
    # 404 stays queued; phone event line is preserved.
    lines = outbox.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert lines[0] == phone_event_line

    # When the bridge endpoint comes online, flush delivers only search-plan lines and keeps phone_event_line.
    fail_mode["status"] = 200
    t["now"] += 30.0
    sent, rem = client.flush_outbox()
    assert (sent, rem) == (2, 0)
    assert len(delivered) == 2
    assert delivered[0][0].endswith(f"/v1/brands/{VTUBERS}/search-plan/used")
    assert delivered[1][0].endswith(f"/v1/brands/{VTUBERS}/discoveries")
    assert outbox.read_text(encoding="utf-8").splitlines() == [phone_event_line]


def test_rank_seed_targets_promotes_vetted_plan_creators_without_loosening_allowlist(tmp_path: Path) -> None:
    def fake_opener(req, timeout=4.0):
        return _FakeResp(
            {
                "queries": [{"id": "q1", "text": "hololive", "kind": "core"}],
                "creators": [
                    {"id": "c-unlisted", "text": "random_unlisted_user"},
                    {"id": "c-bijou", "text": "KosekiBijou"},
                ],
            }
        )

    mem = QueryMemory(tmp_path / "query_memory.json")
    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=fake_opener)
    sp = SessionSearchPlan.load(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="youtube",
        memory=mem,
        client=client,
        wall_clock=lambda: DAY1,
    )
    targets = [
        SeedTarget(query="hololive", handle="hololive"),
        SeedTarget(query="Koseki Bijou", handle="kosekibijou"),
    ]
    ranked = sp.rank_seed_targets(targets)
    assert [t.handle for t in ranked] == ["kosekibijou", "hololive"]
    assert all(t.handle != "random_unlisted_user" for t in ranked)


def test_fallback_plan_preserves_order_and_never_loses_queries() -> None:
    fb = build_fallback_plan(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        anchor_query="",
        search_queries=["hololive", "vtuber"],
    )
    assert [(q.text, q.kind) for q in fb.queries] == [("hololive", "core"), ("vtuber", "side")]


def test_post_used_supports_null_id_fallback_payload(tmp_path: Path) -> None:
    sent: list[dict] = []

    def fake_opener(req, timeout=4.0):
        sent.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=tmp_path / "ob.jsonl", opener=fake_opener)
    ok = client.post_used(VTUBERS, "youtube", None, ts=DAY1.isoformat(timespec="seconds"), text="hololive", kind="core")
    assert ok is True
    assert sent == [{"app": "youtube", "id": None, "text": "hololive", "kind": "core", "ts": DAY1.isoformat(timespec="seconds")}]


def test_numeric_ids_coerce_to_int_and_long_text_truncates_to_120_chars(tmp_path: Path) -> None:
    sent: list[dict] = []

    def fake_opener(req, timeout=4.0):
        sent.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=tmp_path / "ob.jsonl", opener=fake_opener)
    assert client.post_used(VTUBERS, "youtube", "101", ts=DAY1.isoformat(timespec="seconds")) is True
    assert client.post_discovery(
        VTUBERS,
        app="youtube",
        kind="topic",
        text="x" * 200,
        where="title",
        query_id="101",
        ts=DAY1.isoformat(timespec="seconds"),
    ) is True
    assert sent[0]["id"] == 101 and isinstance(sent[0]["id"], int)
    assert sent[1]["query_id"] == 101 and isinstance(sent[1]["query_id"], int)
    assert len(sent[1]["text"]) == 100

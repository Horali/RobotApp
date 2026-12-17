"""Adversarial red-team regression suite for feat/watch-variety (RT-055 .. RT-063).

Offline only: uses fake phones/screens and tmp_path storage.
"""

from __future__ import annotations

import io
import json
import os
import random
import threading
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.adb import AdbLinkLostError
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.discoveries import (
    DiscoveryCandidate,
    DiscoveryReporter,
    extract_ig_suggested_accounts,
    extract_others_searched,
)
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.niche_writes import maybe_like_current_niche_item
from robotapp.warmup.search_plan import (
    PlanCreator,
    PlanQuery,
    QueryMemory,
    SearchPlan,
    SearchPlanBridgeClient,
    SessionSearchPlan,
    _coerce_plan_id,
    load_brand_file_queries,
)
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.watch_variety import (
    clean_youtube_watch_meta,
    niche_like_probability,
    open_youtube_channel_older_upload,
)
from robotapp.warmup.watched_memory import (
    WatchedVideoMemory,
    _creators_compatible,
    extract_card_creator_and_title,
)
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB, LockHeld, OutsideWindow

VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
GTA6_FULL = "a71775cde9e44208b00c71b2be00fdce"
GTA6_SHORT = "a71775cd"
T0 = datetime(2026, 12, 16, 1, 30, tzinfo=WIB)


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


class _StubScreen:
    def __init__(self, elements: list[Element] | None = None) -> None:
        self._elements = list(elements or [])
        self.taps: list[Element] = []
        self.backs = 0
        self.swipes = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        return list(self._elements)

    def tap(self, el: Element) -> None:
        self.taps.append(el)

    def press_back(self) -> None:
        self.backs += 1

    def swipe_curve(self, _plan) -> None:
        self.swipes += 1


def _make_spec(
    platform: str = "tiktok",
    *,
    brand: str = "vtubers Clips",
    brand_id: str = VTUBERS,
    account_handle: str | None = None,
    own_handles: list[str] | None = None,
    day_index: int = 3,
    watch_time_s: int = 120,
    likes: int = 4,
    follows: int = 2,
    subscribes: int = 2,
    anchor_query: str = "",
    search_queries: list[str] | None = None,
    niche_keywords: list[str] | None = None,
    engage_after_s: float | None = None,
    test_mode: bool = True,
) -> WarmupSpec:
    if account_handle is None:
        account_handle = (
            "horalixscripts8" if platform == "instagram"
            else ("vtubersclips90" if platform == "youtube" else "vtubersclips70")
        )
    body: dict = {
        "proto": 1,
        "job_id": f"rt-{platform}",
        "brand": brand,
        "brand_id": brand_id,
        "user": 11,
        "profile_id": f"rt-prof-{platform}",
        "platform": platform,
        "account_handle": account_handle,
        "own_handles": list(own_handles or []),
        "day_index": day_index,
        "targets": {
            "watch_time_s": watch_time_s,
            "likes": likes,
            "saves": 0,
            "follows": follows,
            "subscribes": subscribes,
            "comments": 0,
        },
        "anchor_query": anchor_query,
        "search_queries": list(search_queries or []),
        "niche_keywords": list(niche_keywords if niche_keywords is not None else ["hololive", "vtuber", "biboo"]),
        "test_mode": test_mode,
    }
    if engage_after_s is not None:
        body["engage_after_s"] = engage_after_s
    return WarmupSpec.from_json(body)


def _make_driver(
    spec: WarmupSpec,
    screen=None,
    *,
    tmp_path: Path | None = None,
    events: list[dict] | None = None,
    client: SearchPlanBridgeClient | None = None,
    wall_clock=None,
) -> WarmupSessionDriver:
    ev = events if events is not None else []
    return WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        screen or _StubScreen(),
        ev.append,
        sleep=lambda _s: None,
        wall_clock=wall_clock or (lambda: T0),
        rng=random.Random(7),
        query_memory_path=(tmp_path / "qm.json") if tmp_path else None,
        watched_memory_path=(tmp_path / "wm.json") if tmp_path else None,
        search_plan_client=client,
    )


# =============================================================================
# RT-055: Outbox corruption, lockless clobber, 403 HOL stall, discovery hygiene
# =============================================================================


def test_rt055_flush_outbox_survives_corrupt_utf8_and_delivers_valid_lines(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    phone_ev = json.dumps({"endpoint": "/v1/phone/events", "body": {"kind": "watch"}}).encode("utf-8")
    valid_sp = json.dumps(
        {
            "endpoint": f"/v1/brands/{VTUBERS}/search-plan/used",
            "method": "POST",
            "body": {"app": "youtube", "id": 11, "ts": T0.isoformat(timespec="seconds")},
            "ts": T0.isoformat(timespec="seconds"),
        }
    ).encode("utf-8")
    outbox.write_bytes(b"\xff\xfe\x80corrupt-line\n" + phone_ev + b"\n" + valid_sp + b"\n")

    delivered: list[str] = []

    def opener(req, timeout=4.0):
        delivered.append(req.full_url)
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox, opener=opener)
    sent, rem = client.flush_outbox()
    assert (sent, rem) == (1, 0)
    assert len(delivered) == 1
    remaining = outbox.read_text(encoding="utf-8", errors="replace").splitlines()
    assert any("/v1/phone/events" in ln for ln in remaining)


def test_rt055_trim_outbox_survives_corrupt_utf8(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    # Exceed 4 MiB threshold with invalid UTF-8 bytes inside.
    chunk = b"\xff\xfe" + (b"x" * 500) + b"\n"
    outbox.write_bytes(chunk * 10500)
    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox)
    client._trim_outbox_if_oversized()
    lines = [ln for ln in outbox.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    assert len(lines) <= 10000


def test_rt055_flush_outbox_merges_concurrent_appends_without_clobber(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    first_sp = json.dumps(
        {
            "endpoint": f"/v1/brands/{VTUBERS}/search-plan/used",
            "method": "POST",
            "body": {"app": "tiktok", "id": 1, "ts": T0.isoformat(timespec="seconds")},
            "ts": T0.isoformat(timespec="seconds"),
        }
    )
    phone_ev = json.dumps({"endpoint": "/v1/phone/events", "body": {"kind": "heartbeat"}})
    outbox.write_text(first_sp + "\n" + phone_ev + "\n", encoding="utf-8")

    concurrent_phone = json.dumps({"endpoint": "/v1/phone/events", "body": {"kind": "post_during_flush"}})
    concurrent_sp = json.dumps(
        {
            "endpoint": f"/v1/brands/{VTUBERS}/discoveries",
            "method": "POST",
            "body": {"app": "tiktok", "kind": "topic", "text": "hololive advent", "where": "caption", "query_id": 1, "ts": T0.isoformat(timespec="seconds")},
            "ts": T0.isoformat(timespec="seconds"),
        }
    )

    def opener(req, timeout=4.0):
        # Simulate another thread/process appending while the HTTP request is in flight!
        with outbox.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(concurrent_phone + "\n")
            fh.write(concurrent_sp + "\n")
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox, opener=opener)
    sent, _rem = client.flush_outbox()
    assert sent == 1
    assert (tmp_path / "bridge_outbox.jsonl.lock").exists()
    remaining = outbox.read_text(encoding="utf-8").splitlines()
    assert phone_ev in remaining
    assert concurrent_phone in remaining
    assert concurrent_sp in remaining
    assert first_sp not in remaining

    # Concurrent multi-thread appends must not lose lines.
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            for j in range(10):
                client._append_outbox(
                    f"/v1/brands/{VTUBERS}/search-plan/used",
                    {"app": "tiktok", "id": idx * 100 + j + 10, "ts": T0.isoformat(timespec="seconds")},
                    T0.isoformat(timespec="seconds"),
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors
    all_lines = [ln for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(all_lines) == len(remaining) + 40


def test_rt055_flush_outbox_drops_403_without_blocking_subsequent_lines(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    lines = [
        json.dumps(
            {
                "endpoint": f"/v1/brands/{GTA6_FULL}/discoveries",
                "method": "POST",
                "body": {"app": "youtube", "kind": "topic", "text": "off limits", "where": "title", "query_id": None, "ts": T0.isoformat(timespec="seconds")},
                "ts": T0.isoformat(timespec="seconds"),
            }
        ),
        json.dumps(
            {
                "endpoint": f"/v1/brands/{VTUBERS}/discoveries",
                "method": "POST",
                "body": {"app": "youtube", "kind": "topic", "text": "bad payload", "where": "title", "query_id": None, "ts": T0.isoformat(timespec="seconds")},
                "ts": T0.isoformat(timespec="seconds"),
            }
        ),
        json.dumps(
            {
                "endpoint": f"/v1/brands/{VTUBERS}/search-plan/used",
                "method": "POST",
                "body": {"app": "youtube", "id": 7, "ts": T0.isoformat(timespec="seconds")},
                "ts": T0.isoformat(timespec="seconds"),
            }
        ),
    ]
    outbox.write_text("\n".join(lines) + "\n", encoding="utf-8")

    statuses = iter([403, 400, 200])
    seen_urls: list[str] = []

    def opener(req, timeout=4.0):
        seen_urls.append(req.full_url)
        st = next(statuses)
        if st >= 400:
            raise urllib.error.HTTPError(req.full_url, st, "Err", {}, io.BytesIO(b"{}"))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox, opener=opener)
    sent, rem = client.flush_outbox()
    assert (sent, rem) == (1, 0)
    assert len(seen_urls) == 3
    assert not outbox.exists() or not outbox.read_text(encoding="utf-8").strip()


def test_rt055_post_discovery_strips_control_chars_rejects_urls_and_enforces_kind_caps(tmp_path: Path) -> None:
    sent: list[dict] = []

    def opener(req, timeout=4.0):
        sent.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=tmp_path / "ob.jsonl", opener=opener)
    ts = T0.isoformat(timespec="seconds")

    # Rejects URLs and pure control chars.
    assert client.post_discovery(VTUBERS, app="tiktok", kind="topic", text="https://evil.example/watch", where="caption", ts=ts) is False
    assert client.post_discovery(VTUBERS, app="tiktok", kind="topic", text="http://t.co/abc", where="caption", ts=ts) is False
    assert client.post_discovery(VTUBERS, app="tiktok", kind="creator", text="www.spam.com/user", where="channel", ts=ts) is False
    assert client.post_discovery(VTUBERS, app="tiktok", kind="topic", text="\x00\x07\x1b\x1f", where="caption", ts=ts) is False
    assert sent == []

    # Strips ASCII control chars (Cc) and enforces per-kind max lengths (creator<=80, topic<=100, hashtag<=48).
    assert client.post_discovery(VTUBERS, app="tiktok", kind="creator", text="biboo\x00\x07_" + ("a" * 120), where="channel", ts=ts) is True
    assert client.post_discovery(VTUBERS, app="tiktok", kind="topic", text="holo\x1blive\n" + ("b" * 150), where="caption", ts=ts) is True
    assert client.post_discovery(VTUBERS, app="tiktok", kind="hashtag", text="#holo\x07" + ("c" * 90), where="caption", ts=ts) is True

    assert len(sent) == 3
    for rec in sent:
        assert all(ord(ch) >= 32 and ord(ch) != 127 for ch in rec["text"])
    assert len(sent[0]["text"]) <= 80
    assert len(sent[1]["text"]) <= 100
    assert len(sent[2]["text"]) <= 48


def test_rt055_coerce_plan_id_returns_none_for_non_positive_or_string_ids() -> None:
    assert _coerce_plan_id(42) == 42
    assert _coerce_plan_id("101") == 101
    for bad in (None, "", "  ", "q-10", "q1", "abc", 0, -3, "0", "-5", True, False, "²"):
        assert _coerce_plan_id(bad) is None, f"expected None for {bad!r}"


def test_rt055_discovery_reporter_blocks_off_limits_8hex_and_gta6_aliases(tmp_path: Path) -> None:
    posted: list[dict] = []

    def opener(req, timeout=4.0):
        posted.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=tmp_path / "ob.jsonl", opener=opener)
    cand = [DiscoveryCandidate(kind="topic", text="hololive advent", where="title")]
    for bad_brand in (GTA6_FULL, GTA6_SHORT, "gta6", "GTA VI", "gta 6", "GTA-6 Clips"):
        rep = DiscoveryReporter(brand_id=bad_brand, app="youtube", client=client, wall_clock=lambda: T0)
        assert rep.report(cand, query_id="1") == 0
    assert posted == []


def test_rt055_extract_ig_suggested_accounts_rejects_ui_chrome() -> None:
    els = [
        Element(text="kosekibijou", bounds=(120, 120, 500, 190)),
        Element(text="Suggested for you", bounds=(40, 800, 460, 860)),
        Element(text="Verified", bounds=(60, 900, 260, 950)),
        Element(text="Highlights", bounds=(300, 900, 520, 950)),
        Element(text="Tagged", bounds=(560, 900, 740, 950)),
        Element(text="Threads", bounds=(780, 900, 980, 950)),
        Element(text="Like", bounds=(60, 980, 200, 1030)),
        Element(text="Share", bounds=(240, 980, 400, 1030)),
        Element(text="Save", bounds=(440, 980, 600, 1030)),
        Element(text="fuwamoco_ch", resource_id="com.instagram.android:id/suggested_entity_card_name", bounds=(60, 1060, 420, 1120)),
    ]
    cands = extract_ig_suggested_accounts(els, current_handle="kosekibijou")
    assert [c.text for c in cands] == ["fuwamoco_ch"]


def test_rt055_extract_others_searched_bounded_against_video_cards_and_far_noise() -> None:
    els = [
        Element(text="Others searched for", bounds=(40, 800, 460, 860)),
        Element(text="hololive advent karaoke", bounds=(40, 890, 520, 960), clickable=True),
        # Next section starts with a video card / sponsored header — must not bleed through!
        Element(text="Sponsored", bounds=(40, 1020, 300, 1070)),
        Element(text="buy cheap shoes today", bounds=(40, 1100, 600, 1170), clickable=True),
        Element(text="Unrelated video 120K views 2 days ago", bounds=(40, 1200, 1000, 1600), clickable=True),
        Element(text="totally unrelated far button", bounds=(40, 1650, 600, 1720), clickable=True),
    ]
    cands = extract_others_searched(els, platform="tiktok", current_query="hololive")
    assert [c.text for c in cands] == ["hololive advent karaoke"]


# =============================================================================
# RT-056: >= 60% core share in bridge + fallback, creator accounting, no raw[0]
# =============================================================================


def test_rt056_fetch_search_plan_preserves_repeated_core_entries_only() -> None:
    def opener(req, timeout=4.0):
        return _FakeResp(
            {
                "queries": [
                    {"id": 1, "text": "hololive", "kind": "core"},
                    {"id": 1, "text": "hololive", "kind": "core"},
                    {"id": 2, "text": "koseki bijou clips", "kind": "side"},
                    {"id": 2, "text": "koseki bijou clips", "kind": "side"},
                    {"id": 1, "text": "hololive", "kind": "core"},
                ],
                "creators": [],
            }
        )

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=opener)
    plan = client.fetch_search_plan(VTUBERS, "youtube", "2026-12-16")
    assert plan is not None
    assert [(q.text, q.kind) for q in plan.queries] == [
        ("hololive", "core"),
        ("hololive", "core"),
        ("koseki bijou clips", "side"),
        ("hololive", "core"),
    ]


def test_rt056_bridge_ordered_queries_enforces_60pct_prefix_when_bridge_puts_sides_first(tmp_path: Path) -> None:
    def opener(req, timeout=4.0):
        return _FakeResp(
            {
                "queries": [
                    {"id": 10, "text": "koseki bijou clips", "kind": "side"},
                    {"id": 11, "text": "fuwamoco karaoke", "kind": "side"},
                    {"id": 1, "text": "hololive", "kind": "core"},
                ],
                "creators": [],
            }
        )

    mem = QueryMemory(tmp_path / "qm.json")
    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=opener)
    sp = SessionSearchPlan.load(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="youtube",
        memory=mem,
        client=client,
        wall_clock=lambda: T0,
    )
    seq = sp.ordered_queries()
    assert len(seq) >= 5
    cores = 0
    for idx, q in enumerate(seq, start=1):
        if q.is_core:
            cores += 1
        assert cores / idx >= 0.60, f"prefix {idx} core share {cores}/{idx} < 60%: {[x.kind for x in seq]}"


def test_rt056_fallback_ordered_queries_cycles_single_core_to_keep_60pct_share(tmp_path: Path) -> None:
    mem = QueryMemory(tmp_path / "qm.json")
    sp = SessionSearchPlan.load(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="tiktok",
        anchor_query="hololive",
        search_queries=["hololive", "biboo moments", "fuwamoco karaoke", "calliope concert"],
        memory=mem,
        wall_clock=lambda: T0,
        allow_brand_file_fallback=False,
    )
    seq = sp.ordered_queries()
    assert len(seq) >= 5
    cores = 0
    seen_sides: set[str] = set()
    for idx, q in enumerate(seq, start=1):
        if q.is_core:
            cores += 1
        else:
            assert q.norm not in seen_sides
            seen_sides.add(q.norm)
        assert cores / idx >= 0.60, f"fallback prefix {idx} core share {cores}/{idx} < 60%: {[x.kind for x in seq]}"


def test_rt056_next_query_for_research_never_excludes_sole_core_query(tmp_path: Path) -> None:
    mem = QueryMemory(tmp_path / "qm.json")
    plan = SearchPlan(
        queries=(
            PlanQuery(id="", text="hololive", kind="core"),
            PlanQuery(id="", text="biboo clips", kind="side"),
        ),
        source="spec",
    )
    sp = SessionSearchPlan(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="tiktok",
        plan=plan,
        memory=mem,
        wall_clock=lambda: T0,
    )
    picked = sp.next_query(for_re_search=True, advance=True)
    assert picked is not None
    assert picked.is_core is True
    assert picked.text == "hololive"


def test_rt056_day_counts_ignores_creator_and_plan_query_for_recognizes_plan_creators(tmp_path: Path) -> None:
    mem = QueryMemory(tmp_path / "qm.json")
    day = T0.strftime("%Y-%m-%d")
    mem.record_used(VTUBERS, "instagram", "hololive", kind="core", now=T0)
    mem.record_used(VTUBERS, "instagram", "KosekiBijou", kind="creator", plan_id="55", now=T0)
    mem.record_used(VTUBERS, "instagram", "biboo clips", kind="side", now=T0)
    mem.record_used(VTUBERS, "instagram", "#holoadvent", kind="hashtag", now=T0)
    assert mem.day_counts(VTUBERS, "instagram", day) == (1, 2)

    plan = SearchPlan(
        queries=(PlanQuery(id="1", text="hololive", kind="core"),),
        creators=(PlanCreator(id="55", text="KosekiBijou"),),
        source="bridge",
    )
    sp = SessionSearchPlan(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="instagram",
        plan=plan,
        memory=mem,
        wall_clock=lambda: T0,
    )
    pq = sp.plan_query_for("Koseki Bijou")
    assert pq.kind == "creator"
    assert pq.id == "55"


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_rt056_no_raw_search_queries_zero_bypass_tt_ig_yt(platform: str, tmp_path: Path) -> None:
    # Seed query memory so the only side query in search_queries was ALREADY used today,
    # and bridge returns only that used side query (no cores, anchor_query="").
    qmem = tmp_path / "qm.json"
    mem = QueryMemory(qmem)
    mem.record_used(VTUBERS, platform, "biboo clips", kind="side", now=T0)

    def bridge_opener(req, timeout=4.0):
        return _FakeResp({"queries": [{"id": 9, "text": "biboo clips", "kind": "side"}], "creators": []})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=bridge_opener)
    spec = _make_spec(
        platform,
        anchor_query="",
        search_queries=["biboo clips"],
        watch_time_s=0 if platform != "youtube" else 20,
    )
    driver = _make_driver(spec, _StubScreen(), tmp_path=tmp_path, client=client)
    searched: list[str] = []

    if platform == "tiktok":
        worker = TikTokWarmup(driver)
        worker.poster._open = lambda: None
        worker.poster._handle = lambda _exp="": "vtubersclips70"
        worker._return_to_foryou = lambda: None
        worker._search_steer = lambda q, **kw: searched.append(q)
        worker._feed_loop = lambda: None
        worker.run()
    elif platform == "instagram":
        worker = InstagramWarmup(driver)
        worker.poster._open = lambda: None
        worker.poster._handle = lambda _exp="": "horalixscripts8"
        worker._open_reels_tab = lambda: None
        worker._search_steer = lambda q, **kw: searched.append(q)
        worker._reels_loop = lambda: None
        worker.run()
    else:
        worker = YouTubeWarmup(driver)
        worker._run_search_query = lambda q: (searched.append(q), [])[1]
        worker._search_and_watch_long(10.0)

    assert searched == [], f"{platform} bypassed search plan with raw search_queries[0]: {searched}"


# =============================================================================
# RT-057: Max-1-hop drift enforcement
# =============================================================================


def test_rt057_session_search_plan_set_active_source_and_clear_active_query(tmp_path: Path) -> None:
    mem = QueryMemory(tmp_path / "qm.json")
    plan = SearchPlan(
        queries=(PlanQuery(id="1", text="hololive", kind="core"),),
        creators=(PlanCreator(id="42", text="KosekiBijou"),),
        source="bridge",
    )
    sp = SessionSearchPlan(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app="instagram",
        plan=plan,
        memory=mem,
        wall_clock=lambda: T0,
    )
    sp.set_active_source("42", text="KosekiBijou", kind="creator")
    assert sp.active_query_id == "42"
    # Unlisted search text during a creator visit must NOT clear active_query_id!
    sp.mark_query_used("Koseki Bijou official", ok=True, kind="creator", preserve_active_source=True)
    assert sp.active_query_id == "42"
    sp.clear_active_query()
    assert sp.active_query_id is None


def test_rt057_ig_seed_visit_keeps_plan_creator_id_and_blocks_chained_profile_discoveries(tmp_path: Path) -> None:
    posted_discoveries: list[dict] = []

    def bridge_opener(req, timeout=4.0):
        if req.get_method() == "GET":
            return _FakeResp(
                {
                    "queries": [{"id": 1, "text": "hololive", "kind": "core"}],
                    "creators": [{"id": 42, "text": "kosekibijou"}],
                }
            )
        if req.full_url.endswith("/discoveries"):
            posted_discoveries.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=bridge_opener)
    spec = _make_spec("instagram", account_handle="horalixscripts8", watch_time_s=60)
    profile_els = [
        Element(text="kosekibijou", resource_id="com.instagram.android:id/action_bar_title", bounds=(120, 120, 500, 190)),
        Element(text="Suggested for you", bounds=(40, 820, 440, 880)),
        Element(text="nerissa_ravencroft", resource_id="com.instagram.android:id/suggested_entity_card_name", bounds=(60, 960, 340, 1020)),
    ]
    screen = _StubScreen(profile_els)
    driver = _make_driver(spec, screen, tmp_path=tmp_path, client=client)

    # 1) Active source set for PlanCreator(id=42), preserved across emit_search.
    driver.search_plan.set_active_source("42", text="kosekibijou", kind="creator")
    driver.emit_search("Koseki Bijou", ok=True, kind="creator", preserve_active_source=True)
    assert driver.search_plan.active_query_id == "42"
    driver.report_screen_discoveries(profile_els, current_handle="kosekibijou")
    assert posted_discoveries and posted_discoveries[-1]["query_id"] == 42

    # 2) Entering _reels_loop clears active_query_id.
    worker = InstagramWarmup(driver)
    driver.watch_s = float(spec.targets["watch_time_s"])  # Exit immediately after clearing
    worker._reels_loop()
    assert driver.search_plan.active_query_id is None

    # 3) Non-seed _chain_creator_reels must NEVER emit "Suggested for you" or profile-chain discoveries!
    posted_discoveries.clear()
    driver.watch_s = 0.0
    reel_els = [
        Element(desc="Double tap to play or pause", resource_id="com.instagram.android:id/clips_viewer_container", bounds=(0, 0, 1080, 2200)),
        Element(text="kosekibijou", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1850, 400, 1920), clickable=True),
        Element(text="Hololive Advent Biboo funny clip #holoadvent", resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1940, 820, 2060)),
    ]
    worker._profile_title = lambda _els: "kosekibijou"
    worker._select_profile_reel_tiles = lambda _els, expected_handle="": []
    worker._open_reels_tab = lambda: None
    assert worker._chain_creator_reels(reel_els) is True
    assert posted_discoveries == [], f"non-seed chained IG profile leaked discoveries: {posted_discoveries}"


def test_rt057_tt_chained_profile_emits_no_discoveries_and_feed_loop_clears_query_id(tmp_path: Path) -> None:
    posted_discoveries: list[dict] = []

    def bridge_opener(req, timeout=4.0):
        if req.get_method() == "GET":
            return _FakeResp({"queries": [{"id": 1, "text": "hololive", "kind": "core"}], "creators": []})
        if req.full_url.endswith("/discoveries"):
            posted_discoveries.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=bridge_opener)
    spec = _make_spec("tiktok", watch_time_s=60)
    grid_tile = Element(text="tile1", resource_id="com.zhiliaoapp.musically:id/cover", bounds=(40, 800, 340, 1300), clickable=True)
    player_els = [
        Element(text="kosekibijou", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
        Element(text="Hololive Advent Biboo clip #holoadvent", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
        Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
    ]

    class _ProfScreen(_StubScreen):
        def __init__(self) -> None:
            super().__init__()
            self.in_player = False

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return player_els if self.in_player else [grid_tile]

        def tap(self, el: Element) -> None:
            self.taps.append(el)
            self.in_player = True

        def press_back(self) -> None:
            self.backs += 1
            self.in_player = False

    screen = _ProfScreen()
    driver = _make_driver(spec, screen, tmp_path=tmp_path, client=client)
    driver.search_plan.set_active_source("1", text="hololive", kind="core")
    worker = TikTokWarmup(driver)
    worker._profile_tiles = lambda els, w, h, scrolled=False: [grid_tile]
    worker._video_identity = lambda els, h, dn="": (True, ("kosekibijou", "2d", "orig"))
    worker._profile_still_verified = lambda h, els, scrolled=False: True

    # Non-seed profile watch (seed=False, e.g. from _chain_feed_creator) must emit ZERO discoveries.
    watched = worker._watch_profile_videos("kosekibijou", deadline=driver.clock() + 30.0, count=1, seed=False)
    assert watched == 1
    assert posted_discoveries == []

    # Entering _feed_loop clears active_query_id.
    driver.search_plan.set_active_source("1", text="hololive", kind="core")
    driver.watch_s = float(spec.targets["watch_time_s"])
    worker._feed_loop()
    assert driver.search_plan.active_query_id is None


def test_rt057_yt_feed_channel_visit_emits_no_discoveries_and_shorts_loop_clears_query_id(tmp_path: Path) -> None:
    posted_discoveries: list[dict] = []

    def bridge_opener(req, timeout=4.0):
        if req.get_method() == "GET":
            return _FakeResp({"queries": [{"id": 1, "text": "hololive", "kind": "core"}], "creators": []})
        if req.full_url.endswith("/discoveries"):
            posted_discoveries.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=bridge_opener)
    spec = _make_spec("youtube", account_handle="vtubersclips90", watch_time_s=60)
    driver = _make_driver(spec, _StubScreen(), tmp_path=tmp_path, client=client)
    worker = YouTubeWarmup(driver)

    # _shorts_loop clears active_query_id even if returning early.
    driver.search_plan.set_active_source("1", text="hololive", kind="core")
    worker._open_shorts_tab = lambda: True
    driver.watch_s = 60.0
    worker._shorts_loop(60.0)
    assert driver.search_plan.active_query_id is None

    # Non-seed feed channel visit passes allow_discoveries=False (no discoveries emitted).
    captured: dict = {}

    def fake_watch_seed(handle, title, deadline, *, max_long=2, **kw):
        captured.update(kw)
        return 1

    driver.watch_s = 0.0
    worker._seed_playing = lambda els, shorts=True: True
    worker._verify_seed_channel = lambda h, t: h
    worker._watch_seed_channel = fake_watch_seed
    feed_els = [
        Element(text="@kosekibijou", bounds=(40, 1700, 420, 1780), clickable=True),
    ]
    assert worker._visit_feed_channel(feed_els, "@kosekibijou") is True
    assert captured.get("allow_discoveries") is False


# =============================================================================
# RT-058: Off-niche & unverified clips never liked or emit discoveries
# =============================================================================


def test_rt058_tiktok_watch_profile_videos_enforces_is_niche_when_not_seed(tmp_path: Path) -> None:
    posted_discoveries: list[dict] = []

    def bridge_opener(req, timeout=4.0):
        if req.get_method() == "GET":
            return _FakeResp({"queries": [{"id": 1, "text": "hololive", "kind": "core"}], "creators": []})
        if req.full_url.endswith("/discoveries"):
            posted_discoveries.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=bridge_opener)
    spec = _make_spec("tiktok", watch_time_s=60, likes=3, follows=2)
    grid_tile = Element(text="pasta", resource_id="com.zhiliaoapp.musically:id/cover", bounds=(40, 800, 340, 1300), clickable=True)
    off_niche_player = [
        Element(text="dailychef", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
        Element(text="Homemade pasta cooking tutorial #food", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
        Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
        Element(desc="Follow dailychef", bounds=(900, 1080, 1060, 1180), clickable=True),
    ]

    class _OffProfScreen(_StubScreen):
        def __init__(self) -> None:
            super().__init__()
            self.in_player = False

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            return off_niche_player if self.in_player else [grid_tile]

        def tap(self, el: Element) -> None:
            self.taps.append(el)
            self.in_player = True

        def press_back(self) -> None:
            self.backs += 1
            self.in_player = False

    screen = _OffProfScreen()
    driver = _make_driver(spec, screen, tmp_path=tmp_path, client=client)
    worker = TikTokWarmup(driver)
    worker._profile_tiles = lambda els, w, h, scrolled=False: [grid_tile]
    worker._video_identity = lambda els, h, dn="": (True, ("dailychef", "1d", "kitchen"))
    worker._profile_still_verified = lambda h, els, scrolled=False: True

    watched = worker._watch_profile_videos("dailychef", deadline=driver.clock() + 30.0, count=1, seed=False)
    assert watched == 0
    assert driver.likes == 0
    assert driver.follows == 0
    assert posted_discoveries == []


def test_rt058_youtube_watch_seed_channel_blocks_ads_and_off_niche_without_guarded_screen(tmp_path: Path) -> None:
    posted_discoveries: list[dict] = []

    def bridge_opener(req, timeout=4.0):
        if req.get_method() == "GET":
            return _FakeResp({"queries": [{"id": 1, "text": "hololive", "kind": "core"}], "creators": []})
        if req.full_url.endswith("/discoveries"):
            posted_discoveries.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True})

    client = SearchPlanBridgeClient("http://127.0.0.1:8765", opener=bridge_opener)
    spec = _make_spec("youtube", account_handle="vtubersclips90", day_index=3, watch_time_s=120, likes=3, test_mode=False)
    spec.engage_after_s = 0.0

    shorts_tab = Element(text="Shorts", bounds=(500, 460, 720, 540), clickable=True, selected=True)
    tile_ad = Element(desc="Play short ad", bounds=(40, 620, 360, 1180), clickable=True)
    tile_off = Element(desc="Play short off", bounds=(380, 620, 700, 1180), clickable=True)

    ad_player = [
        Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button"),
        Element(text="@randompromo", bounds=(40, 1840, 420, 1910)),
        Element(text="Sponsored Install Now #promo", bounds=(40, 1920, 820, 2040)),
        Element(desc="Like this video", bounds=(900, 1300, 1060, 1450), clickable=True),
    ]
    off_player = [
        Element(desc="Pause video", resource_id="com.google.android.youtube:id/reel_play_pause_button"),
        Element(text="@dailychef", bounds=(40, 1840, 420, 1910)),
        Element(text="Easy pasta recipe in 5 minutes #cooking", bounds=(40, 1920, 820, 2040)),
        Element(desc="Like this video", bounds=(900, 1300, 1060, 1450), clickable=True),
    ]

    class _SeedChanScreen(_StubScreen):
        def __init__(self) -> None:
            super().__init__()
            self.mode = "grid"

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.mode == "ad":
                return ad_player
            if self.mode == "off":
                return off_player
            return [shorts_tab, tile_ad, tile_off]

        def tap(self, el: Element) -> None:
            self.taps.append(el)
            if el.desc == "Play short ad":
                self.mode = "ad"
            elif el.desc == "Play short off":
                self.mode = "off"

        def press_back(self) -> None:
            self.backs += 1
            self.mode = "grid"

    screen = _SeedChanScreen()
    driver = _make_driver(spec, screen, tmp_path=tmp_path, client=client)
    worker = YouTubeWarmup(driver)
    assert worker._uses_guarded_screen() is False
    worker._back_to_channel = lambda _h: setattr(screen, "mode", "grid")

    worker._watch_seed_channel("randomcreator", "Random Creator", driver.clock() + 40.0, max_long=0)
    assert driver.likes == 0
    assert posted_discoveries == []


def test_rt058_niche_like_probability_and_can_write_fail_closed_on_unknown_and_none() -> None:
    spec = _make_spec("instagram", day_index=3, watch_time_s=600, likes=4, test_mode=False)
    driver = _make_driver(spec)

    # item is None -> fail closed!
    driver.end_item()
    assert niche_like_probability(driver, 4, 10.0) == 0.0
    assert driver.can_write("like") is False

    # kind == "unknown", "off", "owed", "ad" -> ALL fail closed even at 100% watched!
    for bad_kind in ("unknown", "off", "owed", "ad"):
        driver.begin_item(bad_kind, est_len_s=20.0, len_src="given", mode="full")
        driver.watch_slice_loop(20.0)
        assert niche_like_probability(driver, 4, 10.0) == 0.0, bad_kind
        assert driver.can_write("like") is False, bad_kind
        driver.end_item()

    # kind == "niche" at 100% watched -> passes!
    driver.begin_item("niche", est_len_s=20.0, len_src="given", mode="full")
    driver.watch_slice_loop(20.0)
    assert niche_like_probability(driver, 4, 10.0) > 0.0
    assert driver.can_write("like") is True


# =============================================================================
# RT-059: open_youtube_channel_older_upload fatal stop & channel/card/player checks
# =============================================================================


@pytest.mark.parametrize(
    "fatal_exc",
    [
        NonRecoverableStop("CAPTCHA detected", scope="brand", kind="captcha"),
        SessionCutoff("window_cutoff", "past 04:55 WIB cutoff"),
    ],
)
def test_rt059_open_yt_channel_older_upload_skips_finally_ui_on_fatal_stop(fatal_exc: Exception) -> None:
    spec = _make_spec("youtube", account_handle="vtubersclips90", watch_time_s=120)
    post_stop_calls: list[str] = []
    raised = {"hit": False}

    class _FatalScreen(_StubScreen):
        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if raised["hit"]:
                post_stop_calls.append("elements")
            return [
                Element(text="@KosekiBijou", bounds=(40, 1800, 420, 1890), clickable=True),
                Element(text="Videos", bounds=(260, 460, 480, 540), clickable=True),
            ]

        def press_back(self) -> None:
            if raised["hit"]:
                post_stop_calls.append("press_back")
            self.backs += 1

    screen = _FatalScreen()
    driver = _make_driver(spec, screen)

    def boom(_els=None):
        raised["hit"] = True
        raise fatal_exc

    driver.check_environment = boom  # type: ignore[method-assign]
    worker = YouTubeWarmup(driver)

    with pytest.raises(type(fatal_exc)):
        open_youtube_channel_older_upload(worker, screen.elements(), "@KosekiBijou", watch_left_s=90.0)

    assert post_stop_calls == [], f"touched phone in finally after fatal stop: {post_stop_calls}"


def test_rt059_open_yt_channel_older_upload_rejects_wrong_channel_and_unsafe_videos_tab() -> None:
    spec = _make_spec("youtube", account_handle="vtubersclips90", watch_time_s=120)

    class _WrongChannelScreen(_StubScreen):
        def __init__(self, mode: str) -> None:
            super().__init__()
            self.mode = mode
            self.state = "shorts"

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.state == "shorts":
                return [
                    Element(text="@KosekiBijou", bounds=(40, 1800, 420, 1890), clickable=True),
                    Element(desc="Shorts", bounds=(270, 2200, 540, 2340), clickable=True),
                ]
            if self.mode == "wrong_channel":
                return [
                    Element(text="@CompletelyDifferentChef", bounds=(40, 220, 520, 300)),
                    Element(text="Videos", bounds=(260, 460, 480, 540), clickable=True),
                ]
            # Unsafe videos tab label containing forbidden press label
            return [
                Element(text="@KosekiBijou", bounds=(40, 220, 420, 300)),
                Element(text="Videos", desc="Create video", bounds=(260, 460, 480, 540), clickable=True),
            ]

        def tap(self, el: Element) -> None:
            self.taps.append(el)
            if el.text == "@KosekiBijou":
                self.state = "channel"

        def press_back(self) -> None:
            self.backs += 1
            self.state = "shorts"

    for mode in ("wrong_channel", "unsafe_tab"):
        screen = _WrongChannelScreen(mode)
        driver = _make_driver(spec, screen)
        worker = YouTubeWarmup(driver)
        assert open_youtube_channel_older_upload(worker, screen.elements(), "@KosekiBijou", watch_left_s=90.0) is False
        assert not any(t.text == "Videos" for t in screen.taps)


def test_rt059_open_yt_channel_older_upload_rejects_off_niche_card_and_non_player_after_tap(tmp_path: Path) -> None:
    spec = _make_spec("youtube", account_handle="vtubersclips90", watch_time_s=120)

    class _BadCardOrNonPlayerScreen(_StubScreen):
        def __init__(self, *, off_niche_card: bool) -> None:
            super().__init__()
            self.off_niche_card = off_niche_card
            self.state = "shorts"

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.state == "shorts":
                return [
                    Element(text="@randomguy", bounds=(40, 1800, 420, 1890), clickable=True),
                    Element(desc="Shorts", bounds=(270, 2200, 540, 2340), clickable=True),
                ]
            if self.state == "channel":
                card_desc = (
                    "Cooking Pasta Recipe - 12 minutes, 10 seconds - Go to channel - randomguy - 2 years ago - play video"
                    if self.off_niche_card
                    else "Hololive Advent Funny Clip - 12 minutes, 10 seconds - Go to channel - randomguy - 2 years ago - play video"
                )
                return [
                    Element(text="@randomguy", bounds=(40, 220, 420, 300)),
                    Element(text="Videos", bounds=(260, 460, 480, 540), clickable=True, selected=True),
                    Element(desc=card_desc, bounds=(40, 620, 1040, 1180), clickable=True),
                ]
            # Tapped card landed on an ad / non-player screen (no play_pause_button)!
            return [Element(text="Install App Now", bounds=(200, 800, 800, 900), clickable=True)]

        def tap(self, el: Element) -> None:
            self.taps.append(el)
            if "@randomguy" in (el.text or ""):
                self.state = "channel"
            elif "play video" in (el.desc or "").lower():
                self.state = "broken_watch"

        def press_back(self) -> None:
            self.backs += 1
            self.state = "shorts"

    for off_niche_card in (True, False):
        screen = _BadCardOrNonPlayerScreen(off_niche_card=off_niche_card)
        driver = _make_driver(spec, screen, tmp_path=tmp_path)
        worker = YouTubeWarmup(driver)
        ok = open_youtube_channel_older_upload(worker, screen.elements(), "@randomguy", watch_left_s=90.0)
        assert ok is False
        assert driver.watch_s == 0.0
        assert driver.watched_memory.count_active(VTUBERS, "youtube", now=T0) == 0


# =============================================================================
# RT-060: Own-account like guard & engage_after_s
# =============================================================================


def test_rt060_driver_is_own_handle_nfkc_and_all_sources() -> None:
    spec = _make_spec(
        "tiktok",
        account_handle="vtubersclips70",
        own_handles=["brand_alt_one"],
    )
    driver = _make_driver(spec)
    driver.handle = "@live_runtime_handle"

    assert driver.is_own_handle("vtubersclips70") is True
    assert driver.is_own_handle("@brand_alt_one") is True
    assert driver.is_own_handle("live_runtime_handle") is True
    # Fullwidth NFKC + zero-width/bidi obfuscation must still be caught!
    assert driver.is_own_handle("＠ｖｔｕｂｅｒｓｃｌｉｐｓ７０") is True
    assert driver.is_own_handle("\u200b\u202e@LIVE_RUNTIME_HANDLE") is True
    assert driver.is_own_handle("@kosekibijou") is False


def test_rt060_maybe_like_current_niche_item_blocks_own_author_and_own_live_author() -> None:
    spec = _make_spec("tiktok", account_handle="vtubersclips70", own_handles=["own_alt"], test_mode=True)
    own_like_els = [
        Element(text="vtubersclips70", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
        Element(text="Hololive clip #hololive", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
        Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
    ]
    screen = _StubScreen(own_like_els)
    driver = _make_driver(spec, screen)
    driver.handle = "@runtime_own"
    worker = TikTokWarmup(driver)

    driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    driver.watch_slice_loop(20.0)

    # 1) Direct own author_handle == live screen handle (both are own!) -> MUST be blocked!
    assert maybe_like_current_niche_item(worker, own_like_els, target_id="t0", author_handle="vtubersclips70") is False
    # 2) Direct own author_handle blocked (NFKC fullwidth & driver.handle)
    assert maybe_like_current_niche_item(worker, own_like_els, target_id="t1", author_handle="＠ｖｔｕｂｅｒｓｃｌｉｐｓ７０") is False
    assert maybe_like_current_niche_item(worker, own_like_els, target_id="t2", author_handle="runtime_own") is False
    # 3) Empty expected author_handle (so _author_matches returns True), but live screen author is our own handle!
    assert maybe_like_current_niche_item(worker, own_like_els, target_id="t3", author_handle="") is False
    # 4) Expected author external, live screen author is own handle!
    assert maybe_like_current_niche_item(worker, own_like_els, target_id="t4", author_handle="kosekibijou") is False
    assert driver.likes == 0
    assert screen.taps == []


def test_rt060_maybe_like_current_niche_item_enforces_engage_after_s() -> None:
    spec = _make_spec(
        "tiktok",
        account_handle="vtubersclips70",
        day_index=3,
        watch_time_s=600,
        likes=5,
        engage_after_s=180.0,
        test_mode=False,
    )
    els = [
        Element(text="kosekibijou", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
        Element(text="Hololive clip #hololive", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
        Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
    ]
    screen = _StubScreen(els)
    driver = _make_driver(spec, screen)
    worker = TikTokWarmup(driver)
    driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    driver.watch_slice_loop(20.0)
    assert driver.watch_s < 180.0
    assert maybe_like_current_niche_item(worker, els, target_id="tt:biboo:1", author_handle="kosekibijou", prob=1.0) is False
    assert driver.likes == 0

    driver.watch_s = 185.0
    assert maybe_like_current_niche_item(worker, els, target_id="tt:biboo:1", author_handle="kosekibijou", prob=1.0) is True
    assert driver.likes == 1


def test_rt060_tt_yt_ig_block_own_account_in_search_and_after_fresh_els_drift(tmp_path: Path) -> None:
    # 1) TikTok _watch_search_videos with own_handles=[] but spec.account_handle == creator
    tt_spec = _make_spec("tiktok", account_handle="vtubersclips70", own_handles=[], watch_time_s=30, likes=3)
    tt_tile = Element(text="Hololive clip", bounds=(40, 600, 500, 1100), clickable=True)
    tt_own_player = [
        Element(text="vtubersclips70", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
        Element(text="Hololive funny clip #hololive", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
        Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
    ]
    tt_screen = _StubScreen(tt_own_player)
    tt_driver = _make_driver(tt_spec, tt_screen, tmp_path=tmp_path)
    tt_worker = TikTokWarmup(tt_driver)
    tt_worker._return_to_foryou = lambda: None
    tt_worker._watch_search_videos("hololive", [tt_tile], off_niche=False, max_videos=1)
    assert tt_driver.likes == 0

    # 2) YouTube _search_and_watch_long with own_handles=[] but driver.handle == creator
    yt_spec = _make_spec("youtube", account_handle="vtubersclips90", own_handles=[], watch_time_s=40, likes=3)
    yt_card = Element(
        desc="Hololive Clip - 6 minutes, 0 seconds - Go to channel - vtubersclips90 - 2 days ago - play video",
        bounds=(40, 600, 1040, 1100),
        clickable=True,
    )
    yt_watch = [
        Element(text="Hololive Clip", bounds=(40, 680, 960, 760)),
        Element(text="@vtubersclips90", bounds=(40, 780, 450, 850)),
        Element(desc="like this video", bounds=(60, 900, 260, 980), clickable=True),
    ]
    yt_screen = _StubScreen(yt_watch)
    yt_driver = _make_driver(yt_spec, yt_screen, tmp_path=tmp_path)
    yt_driver.handle = "@vtubersclips90"
    yt_worker = YouTubeWarmup(yt_driver)
    yt_worker._run_search_query = lambda _q: [yt_card]
    yt_worker.poster._back_to_feed = lambda: None
    yt_worker._search_and_watch_long(20.0, query_override="hololive")
    assert yt_driver.likes == 0

    # 3) Instagram _reels_loop: initial read is external creator, fresh_els drifts to own handle!
    ig_spec = _make_spec("instagram", account_handle="horalixscripts8", own_handles=[], watch_time_s=4, likes=3)
    ext_reel = [
        Element(text="kosekibijou", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1850, 400, 1920)),
        Element(text="Hololive Advent Biboo #hololive", resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1940, 820, 2060)),
        Element(desc="Like", resource_id="com.instagram.android:id/like_button", bounds=(900, 1220, 1060, 1350), clickable=True),
    ]
    own_reel = [
        Element(text="horalixscripts8", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1850, 400, 1920)),
        Element(text="Hololive Advent Biboo #hololive", resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1940, 820, 2060)),
        Element(desc="Like", resource_id="com.instagram.android:id/like_button", bounds=(900, 1220, 1060, 1350), clickable=True),
    ]

    class _DriftScreen(_StubScreen):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            self.calls += 1
            return ext_reel if self.calls == 1 else own_reel

    ig_driver = _make_driver(ig_spec, _DriftScreen(), tmp_path=tmp_path)
    ig_worker = InstagramWarmup(ig_driver)
    ig_worker._reels_loop()
    assert ig_driver.likes == 0


# =============================================================================
# RT-061: watched_memory false skips, corrupt JSON quarantine, empty spec.brand
# =============================================================================


def test_rt061_extract_card_and_clean_youtube_meta_preserve_hyphenated_titles(tmp_path: Path) -> None:
    card1 = (
        "Hololive EN - Biboo vs Fuwamoco - 12 minutes, 10 seconds - "
        "Go to channel - Takopon Clips - 100K views - 2 days ago - play video"
    )
    card2 = (
        "Hololive EN - Calliope Concert - 15 minutes, 0 seconds - "
        "Go to channel - Takopon Clips - 80K views - 3 days ago - play video"
    )
    c1, t1 = extract_card_creator_and_title(card1)
    c2, t2 = extract_card_creator_and_title(card2)
    assert c1 == "takopon clips"
    assert t1 == "hololive en - biboo vs fuwamoco"
    assert t2 == "hololive en - calliope concert"

    mem = WatchedVideoMemory(tmp_path / "wm.json")
    mem.record_watched(VTUBERS, "youtube", card_label=card1, now=T0)
    assert mem.has_watched(VTUBERS, "youtube", card_label=card1, now=T0) is True
    assert mem.has_watched(VTUBERS, "youtube", card_label=card2, now=T0) is False

    clean_t, clean_c = clean_youtube_watch_meta("0 minutes 12 seconds of 12 minutes 10 seconds", "Go to channel", card1)
    assert clean_t == "Hololive EN - Biboo vs Fuwamoco"
    assert clean_c == "takopon clips"


def test_rt061_captionless_search_clip_never_records_query_as_title_tt_ig(tmp_path: Path) -> None:
    # TikTok captionless clip on query "hololive clips"
    tt_spec = _make_spec("tiktok", watch_time_s=30)
    tt_tile = Element(text="tile", bounds=(40, 600, 500, 1100), clickable=True)
    tt_no_cap = [
        Element(text="kosekibijou", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
    ]
    tt_driver = _make_driver(tt_spec, _StubScreen(tt_no_cap), tmp_path=tmp_path)
    tt_worker = TikTokWarmup(tt_driver)
    tt_worker._return_to_foryou = lambda: None
    tt_worker._watch_search_videos("hololive clips", [tt_tile], off_niche=False, max_videos=1)
    assert tt_driver.has_watched_video(creator="kosekibijou", title="hololive clips") is False

    # Instagram captionless clip on query "hololive clips"
    ig_spec = _make_spec("instagram", watch_time_s=30)
    ig_tile = Element(desc="Reel tile", bounds=(40, 560, 500, 1100), clickable=True)
    ig_no_cap = [
        Element(text="kosekibijou", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1850, 400, 1920)),
    ]
    ig_driver = _make_driver(ig_spec, _StubScreen(ig_no_cap), tmp_path=tmp_path)
    ig_worker = InstagramWarmup(ig_driver)
    ig_worker._watch_search_reels("hololive clips", [ig_tile], off_niche=False, max_reels=1)
    assert ig_driver.has_watched_video(creator="kosekibijou", title="hololive clips") is False


def test_rt061_creators_compatible_min_len_4_and_creatorless_substr_min_len_20(tmp_path: Path) -> None:
    assert _creators_compatible("tv", "vtuberstv") is False
    assert _creators_compatible("abc", "abcdef") is False
    assert _creators_compatible("holo", "hololiveen") is True

    mem = WatchedVideoMemory(tmp_path / "wm.json")
    mem.record_watched(VTUBERS, "youtube", creator="", title="hololive clip 01", now=T0)  # len 16 < 20
    assert mem.has_watched(VTUBERS, "youtube", creator="", title="hololive clip 01 compilation", now=T0) is False

    mem.record_watched(VTUBERS, "youtube", creator="", title="hololive advent debut stream", now=T0)  # len 28 >= 20
    assert mem.has_watched(VTUBERS, "youtube", creator="", title="hololive advent debut stream highlights", now=T0) is True


def test_rt061_corrupt_json_quarantined_and_oserror_refuses_overwrite_both_memories(tmp_path: Path, monkeypatch) -> None:
    # 1) WatchedVideoMemory corrupt JSON -> quarantined to *.corrupt.<ts>
    wm_path = tmp_path / "watched.json"
    wm_path.write_text("{corrupt json!!!", encoding="utf-8")
    wm = WatchedVideoMemory(wm_path)
    wm.record_watched(VTUBERS, "youtube", creator="@biboo", title="Valid video title here", now=T0)
    quarantined_wm = list(tmp_path.glob("watched.json.corrupt.*"))
    assert quarantined_wm, "corrupt watched_memory JSON was silently wiped instead of quarantined"
    assert quarantined_wm[0].read_text(encoding="utf-8") == "{corrupt json!!!"

    # 2) QueryMemory corrupt JSON -> quarantined to *.corrupt.<ts>
    qm_path = tmp_path / "query.json"
    qm_path.write_text("{{not-valid", encoding="utf-8")
    qm = QueryMemory(qm_path)
    qm.record_used(VTUBERS, "youtube", "hololive", kind="core", now=T0)
    quarantined_qm = list(tmp_path.glob("query.json.corrupt.*"))
    assert quarantined_qm, "corrupt query_memory JSON was silently wiped instead of quarantined"

    # 3) Transient OSError during load must refuse to overwrite valid disk file in _save()!
    valid_wm_before = wm_path.read_text(encoding="utf-8")
    valid_qm_before = qm_path.read_text(encoding="utf-8")
    orig_read_text = Path.read_text

    def failing_read_text(self, *args, **kwargs):
        if self in (wm_path, qm_path):
            raise PermissionError("locked by another process")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing_read_text)
    wm.record_watched(VTUBERS, "youtube", creator="@other", title="Should not wipe existing disk history", now=T0)
    qm.record_used(VTUBERS, "youtube", "new side query", kind="side", now=T0)
    monkeypatch.undo()

    assert wm_path.read_text(encoding="utf-8") == valid_wm_before
    assert qm_path.read_text(encoding="utf-8") == valid_qm_before


def test_rt061_empty_spec_brand_still_uses_brand_id_for_watched_memory(tmp_path: Path) -> None:
    custom_id = "11223344556677889900aabbccddeeff"
    spec = _make_spec("youtube", brand="", brand_id=custom_id, watch_time_s=60)
    driver = _make_driver(spec, tmp_path=tmp_path)
    driver.record_watched_video(creator="@newcreator", title="Unique Custom Brand Episode One")
    assert driver.has_watched_video(creator="@newcreator", title="Unique Custom Brand Episode One") is True


# =============================================================================
# RT-062: Deep-scroll check_environment & Sponsored/LIVE/unsafe search tiles
# =============================================================================


@pytest.mark.parametrize("platform", ["youtube", "tiktok", "instagram"])
def test_rt062_deep_scroll_calls_check_environment_after_read_yt_tt_ig(platform: str, tmp_path: Path) -> None:
    spec = _make_spec(platform, watch_time_s=60, test_mode=False)
    spec.engage_after_s = 0.0
    captcha_els = [Element(text="Verify you are human", bounds=(100, 600, 900, 800))]

    class _DeepScrollCaptchaScreen(_StubScreen):
        def __init__(self) -> None:
            super().__init__()
            self.scrolled = False

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.scrolled:
                return captcha_els
            if platform == "youtube":
                return [
                    Element(
                        desc="Hololive Clip - 8 minutes, 0 seconds - Go to channel - Takopon - 2 days ago - play video",
                        bounds=(40, 600, 1040, 1100),
                        clickable=True,
                    )
                ]
            if platform == "tiktok":
                return [Element(text="Hololive Advent clip", bounds=(40, 600, 500, 1100), clickable=True)]
            return [Element(desc="Reel by kosekibijou. Hololive clip", bounds=(40, 560, 500, 1100), clickable=True)]

        def swipe_curve(self, _plan) -> None:
            self.swipes += 1
            self.scrolled = True

    screen = _DeepScrollCaptchaScreen()
    driver = _make_driver(spec, screen, tmp_path=tmp_path)
    # Force deep scroll deterministically.
    driver.variety_rng = random.Random(0)
    checked_post_scroll = {"captcha_checked": False}
    orig_check = driver.check_environment

    def spy_check(els=None):
        if els and any("Verify you are human" in (e.text or "") for e in els):
            checked_post_scroll["captcha_checked"] = True
            raise NonRecoverableStop("captcha", scope="brand", kind="captcha")
        return orig_check(els)

    driver.check_environment = spy_check  # type: ignore[method-assign]

    # Force plan_deep_scrolls to trigger by patching RNG random() -> 0.0
    class _AlwaysDeepRng(random.Random):
        def random(self) -> float:
            return 0.0

    driver.variety_rng = _AlwaysDeepRng(1)

    with pytest.raises(NonRecoverableStop):
        if platform == "youtube":
            w = YouTubeWarmup(driver)
            w._run_search_query = lambda _q: screen.elements()
            w._search_and_watch_long(30.0, query_override="hololive")
        elif platform == "tiktok":
            w = TikTokWarmup(driver)
            w._watch_search_videos("hololive", screen.elements(), off_niche=False, max_videos=1)
        else:
            w = InstagramWarmup(driver)
            w._watch_search_reels("hololive", screen.elements(), off_niche=False, max_reels=1)

    assert checked_post_scroll["captcha_checked"] is True
    assert screen.taps == []


@pytest.mark.parametrize("platform", ["tiktok", "instagram"])
def test_rt062_tt_ig_search_tiles_exclude_sponsored_live_and_unsafe_targets(platform: str, tmp_path: Path) -> None:
    spec = _make_spec(platform, watch_time_s=30, test_mode=True)
    bad_tiles = [
        Element(text="Sponsored · Shop Now", bounds=(40, 560, 500, 960), clickable=True),
        Element(text="Ad · Install game", bounds=(540, 560, 1020, 960), clickable=True),
        Element(text="Promoted deal", bounds=(40, 980, 500, 1380), clickable=True),
        Element(text="LIVE · 2.1K watching", bounds=(540, 980, 1020, 1380), clickable=True),
        Element(text="Upload short", desc="Create video", bounds=(40, 1400, 500, 1780), clickable=True),
        Element(text="Hololive Advent Biboo funny clip #holoadvent", bounds=(540, 1400, 1020, 1780), clickable=True),
    ]
    screen = _StubScreen(bad_tiles)
    driver = _make_driver(spec, screen, tmp_path=tmp_path)
    tapped: list[str] = []
    orig_tap = driver.safe_tap

    def spy_tap(el: Element) -> bool:
        tapped.append(f"{el.text} {el.desc}".strip())
        # Stop after recording the chosen tile.
        return False

    driver.safe_tap = spy_tap  # type: ignore[method-assign]
    if platform == "tiktok":
        w = TikTokWarmup(driver)
        w._return_to_foryou = lambda: None
        w._watch_search_videos("hololive", bad_tiles, off_niche=False, max_videos=1)
    else:
        w = InstagramWarmup(driver)
        w._watch_search_reels("hololive", bad_tiles, off_niche=False, max_reels=1)

    assert tapped == ["Hololive Advent Biboo funny clip #holoadvent"]


def test_rt062_tiktok_watch_search_videos_checks_safe_tap_return_value(tmp_path: Path) -> None:
    spec = _make_spec("tiktok", watch_time_s=30, test_mode=True)
    tile = Element(text="Hololive Advent Biboo clip", bounds=(40, 600, 500, 1100), clickable=True)
    events: list[dict] = []
    driver = _make_driver(spec, _StubScreen([tile]), tmp_path=tmp_path, events=events)
    driver.safe_tap = lambda _el: False  # type: ignore[method-assign]
    worker = TikTokWarmup(driver)
    worker._return_to_foryou = lambda: None

    ok = worker._watch_search_videos("hololive", [tile], off_niche=False, max_videos=1)
    assert ok is False
    assert driver.videos_seen == 0
    assert any(ev.get("t") == "search" and ev.get("ok") is False for ev in events)


# =============================================================================
# RT-063: Path traversal GTA 6 bypass, anchor_queries, brand_file offline, fatal stops
# =============================================================================


def test_rt063_load_brand_file_blocks_path_traversal_and_off_limits_gta6(tmp_path: Path) -> None:
    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    # Secret GTA 6 file outside brands_dir targeted via ../
    (tmp_path / "escape.json").write_text(
        json.dumps({"brand_id": "escape", "name": "Escaped", "niche": {"search_queries": ["leaked"]}}),
        encoding="utf-8",
    )
    # Disguised file inside brands_dir with off-limits brand_id / name
    (brands_dir / "sneaky.json").write_text(
        json.dumps({"brand_id": GTA6_SHORT, "name": "GTA 6 Clips", "niche": {"search_queries": ["gta 6 trailer"]}}),
        encoding="utf-8",
    )
    (brands_dir / "sneaky2.json").write_text(
        json.dumps({"brand_id": "normalid99", "name": "GTA VI Official", "niche": {"search_queries": ["gta vi"]}}),
        encoding="utf-8",
    )

    assert load_brand_file_queries("../escape", brand_files_dir=brands_dir) == ("", [])
    assert load_brand_file_queries("..\\escape", brand_files_dir=brands_dir) == ("", [])
    assert load_brand_file_queries("sneaky", brand_files_dir=brands_dir) == ("", [])
    assert load_brand_file_queries("sneaky2", brand_files_dir=brands_dir) == ("", [])
    assert load_brand_file_queries(GTA6_SHORT, brand_files_dir=brands_dir) == ("", [])


def test_rt063_load_brand_file_reads_anchor_queries_first(tmp_path: Path) -> None:
    brands_dir = tmp_path / "brands"
    brands_dir.mkdir()
    (brands_dir / f"{VTUBERS}.json").write_text(
        json.dumps(
            {
                "brand_id": VTUBERS,
                "name": "vtubers Clips",
                "niche": {
                    "topic": "vtubers",
                    "anchor_queries": ["hololive english", "hololive"],
                    "search_queries": ["koseki bijou clips", "fuwamoco karaoke"],
                },
            }
        ),
        encoding="utf-8",
    )
    anchor, queries = load_brand_file_queries(VTUBERS, brand_files_dir=brands_dir)
    assert anchor == "hololive english"
    assert queries == ["koseki bijou clips", "fuwamoco karaoke"]


@pytest.mark.parametrize("platform", ["youtube", "tiktok", "instagram"])
def test_rt063_brand_file_source_executes_search_offline_yt_tt_ig(platform: str, tmp_path: Path) -> None:
    spec = _make_spec(platform, anchor_query="", search_queries=[], watch_time_s=20, test_mode=True)
    driver = _make_driver(spec, _StubScreen(), tmp_path=tmp_path)
    # Inject a brand_file plan (bridge offline, spec.search_queries empty).
    driver.search_plan = SessionSearchPlan(
        brand_id=VTUBERS,
        brand_name="vtubers Clips",
        app=platform,
        plan=SearchPlan(
            queries=(PlanQuery(id="", text="hololive", kind="core"),),
            source="brand_file",
        ),
        memory=driver.query_memory,
        wall_clock=lambda: T0,
    )
    searched: list[str] = []

    if platform == "tiktok":
        w = TikTokWarmup(driver)
        w.poster._open = lambda: None
        w.poster._handle = lambda _e="": "vtubersclips70"
        w._return_to_foryou = lambda: None
        w._search_steer = lambda q, **kw: searched.append(q)
        w._feed_loop = lambda: None
        w.run()
    elif platform == "instagram":
        w = InstagramWarmup(driver)
        w.poster._open = lambda: None
        w.poster._handle = lambda _e="": "horalixscripts8"
        w._open_reels_tab = lambda: None
        w._search_steer = lambda q, **kw: searched.append(q)
        w._reels_loop = lambda: None
        w.run()
    else:
        w = YouTubeWarmup(driver)
        w.poster._open = lambda: None
        w._read_you_channel_and_handle = lambda: ("VTubers", "@vtubersclips90")
        w._search_and_watch_long = lambda _s, **kw: searched.append("long_search")
        w._shorts_loop = lambda _t: None
        w.run()

    assert searched, f"{platform} skipped search when search_plan.source == 'brand_file'"


@pytest.mark.parametrize("platform", ["tiktok", "instagram"])
@pytest.mark.parametrize(
    "exc",
    [
        NeedsHuman("captcha"),
        OutsideWindow("outside window"),
        LockHeld("lock held"),
        AdbLinkLostError(["adb", "shell"], 1, "adb lost"),
    ],
)
def test_rt063_tt_ig_reraise_fatal_stops(platform: str, exc: Exception) -> None:
    spec = _make_spec(platform, watch_time_s=30)
    driver = _make_driver(spec, _StubScreen())

    def raise_exc(*_a, **_kw):
        raise exc

    if platform == "tiktok":
        w = TikTokWarmup(driver)
        w.poster._open = raise_exc
    else:
        w = InstagramWarmup(driver)
        w.poster._open = raise_exc

    with pytest.raises(type(exc)):
        w.run()


def test_rt063_in_tiktok_app_reraises_fatal_stop() -> None:
    spec = _make_spec("tiktok", watch_time_s=30)
    driver = _make_driver(spec, _StubScreen())
    driver.phone.fore_app = lambda: (_ for _ in ()).throw(AdbLinkLostError(["adb", "shell"], 1, "usb dropped"))  # type: ignore[method-assign]
    worker = TikTokWarmup(driver)
    with pytest.raises(AdbLinkLostError):
        worker._in_tiktok_app()

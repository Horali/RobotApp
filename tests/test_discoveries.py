"""Tests for Step 4: close-to-niche discovery extraction and bridge reporting."""

from __future__ import annotations

import json
import urllib.error
from datetime import datetime
from pathlib import Path

from robotapp.ui import Element
from robotapp.warmup.discoveries import (
    DiscoveryReporter,
    extract_ig_suggested_accounts,
    extract_niche_video_discoveries,
    extract_others_searched,
)
from robotapp.warmup.search_plan import SearchPlanBridgeClient
from robotapp.window import WIB

VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
T0 = datetime(2026, 12, 16, 2, 0, tzinfo=WIB)


def test_extract_niche_video_discoveries_filters_own_and_generic_hashtags() -> None:
    cands = extract_niche_video_discoveries(
        "tiktok",
        creator="@holoclipsdaily",
        title_or_caption="Collab with @gigi_murin_vt #fyp #viral #holojustice #vtuberclips",
        search_topic="hololive justice debut",
        own_handles={"vtubersclips70"},
    )
    triples = [(c.kind, c.text, c.where) for c in cands]
    assert ("creator", "holoclipsdaily", "channel") in triples
    assert ("creator", "gigi_murin_vt", "caption") in triples
    assert ("hashtag", "#holojustice", "caption") in triples
    assert ("hashtag", "#vtuberclips", "caption") in triples
    assert ("topic", "hololive justice debut", "others_searched") in triples
    assert all(t[1] not in ("#fyp", "#viral") for t in triples)


def test_extract_ig_suggested_accounts_reads_handles_below_header() -> None:
    els = [
        Element(text="kureijiollie", resource_id="com.instagram.android:id/action_bar_title", bounds=(120, 120, 500, 190)),
        Element(text="Suggested for you", bounds=(40, 820, 440, 880)),
        Element(text="See all", bounds=(860, 820, 1020, 880), clickable=True),
        Element(text="nerissa_ravencroft", resource_id="com.instagram.android:id/suggested_entity_card_name", bounds=(60, 960, 340, 1020)),
        Element(text="Follow", bounds=(60, 1040, 340, 1110), clickable=True),
        Element(text="raorapanthera_holoen", resource_id="com.instagram.android:id/suggested_entity_card_name", bounds=(400, 960, 720, 1020)),
        Element(text="horalixscripts8", resource_id="com.instagram.android:id/suggested_entity_card_name", bounds=(760, 960, 1020, 1020)),
    ]
    cands = extract_ig_suggested_accounts(
        els,
        own_handles={"horalixscripts8"},
        current_handle="kureijiollie",
    )
    assert [(c.kind, c.text, c.where) for c in cands] == [
        ("creator", "nerissa_ravencroft", "suggested_accounts"),
        ("creator", "raorapanthera_holoen", "suggested_accounts"),
    ]


def test_extract_others_searched_reads_tiktok_suggestions() -> None:
    els = [
        Element(text="Others searched for", bounds=(40, 1200, 460, 1260)),
        Element(text="hololive advent karaoke", bounds=(40, 1300, 520, 1380), clickable=True),
        Element(text="fuwamoco morning stream", bounds=(540, 1300, 1020, 1380), clickable=True),
        Element(text="hololive", bounds=(40, 1400, 420, 1480), clickable=True),
        Element(text="Feedback", bounds=(820, 1400, 1020, 1480), clickable=True),
    ]
    cands = extract_others_searched(els, platform="tiktok", current_query="hololive")
    assert [(c.kind, c.text, c.where) for c in cands] == [
        ("topic", "hololive advent karaoke", "others_searched"),
        ("topic", "fuwamoco morning stream", "others_searched"),
    ]


def test_discovery_reporter_dedupes_caps_and_queues_to_outbox_when_bridge_down(tmp_path: Path) -> None:
    def failing_opener(req, timeout=4.0):
        raise urllib.error.URLError("bridge offline")

    outbox = tmp_path / "bridge_outbox.jsonl"
    client = SearchPlanBridgeClient("http://127.0.0.1:8765", outbox_path=outbox, opener=failing_opener)
    events: list[dict] = []
    reporter = DiscoveryReporter(
        brand_id=VTUBERS,
        app="youtube",
        client=client,
        emit=events.append,
        wall_clock=lambda: T0,
        max_per_session=2,
    )
    cands = extract_niche_video_discoveries(
        "youtube",
        creator="@Kowkarot",
        title_or_caption="Hololive Myth collab #holomyth #holoen #holojustice",
        search_topic="hololive english",
    )
    # Dedupe + max_per_session=2 cap.
    assert reporter.report(cands, query_id="q-core-1") == 2
    assert reporter.report(cands, query_id="q-core-1") == 0
    assert len(events) == 2
    assert all(ev["t"] == "discovery" and ev["query_id"] == "q-core-1" for ev in events)

    lines = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2
    assert lines[0]["endpoint"] == f"/v1/brands/{VTUBERS}/discoveries"
    assert lines[0]["body"]["query_id"] == "q-core-1"
    assert lines[0]["body"]["app"] == "youtube"

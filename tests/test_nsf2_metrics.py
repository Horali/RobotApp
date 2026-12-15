"""Offline unit tests for tools/nsf2_metrics.py."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.nsf2_metrics import score


def _watch(
    video_id: str | None = "v1",
    *,
    verified_playback: bool = True,
    full_watch: bool = True,
    is_niche: bool | None = True,
    eligible: bool = True,
    seconds: float = 15.0,
    phase: str = "seed",
) -> dict:
    return {
        "kind": "watch",
        "video_id": video_id,
        "verified_playback": verified_playback,
        "full_watch": full_watch,
        "is_niche": is_niche,
        "eligible": eligible,
        "seconds": seconds,
        "phase": phase,
    }


def test_empty_session_no_divide_by_zero():
    res = score([])
    assert res["searches"] == 0
    assert res["niche_watches"] == 0
    assert res["niche_watches_per_search"] == 0.0
    assert res["niche_watch_share"] == 0.0
    assert res["per_search_buckets"] == []


def test_ten_valid_first_search_then_failed_second_search():
    events = [{"kind": "search", "phase": "seed"}]
    events.extend(_watch(f"vid_{i}", seconds=12.0, phase="seed") for i in range(1, 11))
    events.append({"kind": "search", "phase": "seed"})

    res = score(events)
    assert res["searches"] == 2
    assert res["niche_watches"] == 10
    assert res["niche_watches_per_search"] == 5.0
    assert res["niche_watch_share"] == 1.0
    assert res["niche_watch_s"] == 120.0
    assert res["all_watch_s"] == 120.0
    assert [b["niche_watches"] for b in res["per_search_buckets"]] == [10, 0]


def test_search_free_session_gets_zero_ratio_credit():
    events = [_watch("v1"), _watch("v2")]
    res = score(events)
    assert res["searches"] == 0
    assert res["niche_watches"] == 0
    assert res["niche_watches_per_search"] == 0.0
    assert res["pre_search_niche_watches"] == 2
    assert res["niche_watch_share"] == 1.0


def test_pre_search_excluded_from_ratio_post_search_included():
    events = [
        _watch("pre_1", phase="feed"),
        {"kind": "search", "phase": "seed"},
        _watch("post_1", phase="seed"),
    ]
    res = score(events)
    assert res["searches"] == 1
    assert res["niche_watches"] == 1
    assert res["niche_watches_per_search"] == 1.0
    assert res["pre_search_niche_watches"] == 1


def test_duplicates_and_missing_ids_not_counted():
    events = [
        {"kind": "search", "phase": "seed"},
        _watch("v1", seconds=10.0),
        _watch("v1", seconds=10.0),
        _watch("", seconds=10.0),
        _watch(None, seconds=10.0),
        {"kind": "search", "phase": "feed"},
        _watch("v1", seconds=10.0),
        _watch("v2", seconds=10.0),
    ]
    res = score(events)
    assert res["searches"] == 2
    assert res["niche_watches"] == 2
    assert res["niche_watches_per_search"] == 1.0
    assert res["duplicate_watches_ignored"] == 2
    assert res["missing_id_watches_ignored"] == 2
    assert [b["niche_watches"] for b in res["per_search_buckets"]] == [1, 1]
    # Dwell: v1 deduped (10s) + v2 (10s) = 20s niche; + 2 missing-ID watches (20s) = 40s total
    assert res["niche_watch_s"] == 20.0
    assert res["all_watch_s"] == 40.0
    assert res["niche_watch_share"] == 0.5


def test_share_includes_partial_off_and_unknown_niche_and_excludes_unverified_or_ineligible():
    events = [
        {"kind": "search", "phase": "seed"},
        _watch("full_niche", full_watch=True, is_niche=True, seconds=20.0),
        _watch("partial_niche", full_watch=False, is_niche=True, seconds=10.0),
        _watch("off_niche", full_watch=True, is_niche=False, seconds=10.0),
        _watch("unknown_niche", full_watch=True, is_niche=None, seconds=10.0),
        _watch("unverified", verified_playback=False, is_niche=True, seconds=50.0),
        _watch("ad_item", eligible=False, is_niche=True, seconds=50.0),
        _watch("zero_sec", seconds=0.0),
    ]
    res = score(events)
    assert res["niche_watches"] == 1
    assert res["niche_watches_per_search"] == 1.0
    assert res["niche_watch_s"] == 30.0
    assert res["all_watch_s"] == 50.0
    assert res["niche_watch_share"] == 0.6
    assert res["ineligible_or_unverified_watches"] == 3


@pytest.mark.parametrize(
    "bad_events",
    [
        None,
        "not-a-list",
        ["not-a-dict"],
        [{"kind": "tap"}],
        [{}],
        [{"kind": "search", "phase": ""}],
        [_watch("v1", verified_playback=1)],  # type: ignore[arg-type]
        [_watch("v1", full_watch="true")],  # type: ignore[arg-type]
        [_watch("v1", eligible=None)],  # type: ignore[arg-type]
        [_watch("v1", is_niche=1)],  # type: ignore[arg-type]
        [_watch("v1", is_niche="yes")],  # type: ignore[arg-type]
        [_watch("v1", seconds=-0.1)],
        [_watch("v1", seconds=math.nan)],
        [_watch("v1", seconds=math.inf)],
        [_watch("v1", seconds=True)],  # type: ignore[arg-type]
        [_watch("v1", seconds="10")],  # type: ignore[arg-type]
        [_watch("v1", phase="")],
        [_watch("v1", phase="   ")],
        [_watch(123)],  # type: ignore[arg-type]
        [{"kind": "watch", "video_id": "v1", "verified_playback": True}],
    ],
)
def test_rejects_malformed_inputs_fail_closed(bad_events):
    with pytest.raises(ValueError):
        score(bad_events)

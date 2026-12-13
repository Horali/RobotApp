"""Tests for C9 / W2 in RobotApp: TikTok live warmup enforces no comments days 1-2, max 5 follows/day."""

from __future__ import annotations

from robotapp.warmup.base import PROTO, WarmupSpec


def test_tiktok_live_warmup_spec_enforces_w2_limits():
    d1 = WarmupSpec.from_json({
        "proto": PROTO,
        "job_id": "w-d1",
        "brand": "b",
        "brand_id": "brand-1",
        "user": 12,
        "profile_id": "p1",
        "platform": "tiktok",
        "day_index": 1,
        "targets": {"watch_time_s": 1800, "likes": 15, "follows": 9, "comments": 6},
    })
    assert d1.targets["comments"] == 0
    # S2 (2026-12-13): Day-1 clamp from the TikTok research (Recipe:85-88): 0-4 likes, 0-1 follow.
    assert d1.targets["follows"] == 1
    assert d1.targets["likes"] == 4

    d2 = WarmupSpec.from_json({
        "proto": PROTO,
        "job_id": "w-d2",
        "brand": "b",
        "brand_id": "brand-1",
        "user": 12,
        "profile_id": "p1",
        "platform": "tiktok",
        "day_index": 2,
        "targets": {"watch_time_s": 1800, "likes": 15, "follows": 8, "comments": 4},
    })
    assert d2.targets["comments"] == 0
    assert d2.targets["follows"] == 5

    d3 = WarmupSpec.from_json({
        "proto": PROTO,
        "job_id": "w-d3",
        "brand": "b",
        "brand_id": "brand-1",
        "user": 12,
        "profile_id": "p1",
        "platform": "tiktok",
        "day_index": 3,
        "targets": {"watch_time_s": 1200, "likes": 8, "follows": 7, "comments": 2},
    })
    assert d3.targets["comments"] == 2
    assert d3.targets["follows"] == 5

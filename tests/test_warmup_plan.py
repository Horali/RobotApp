"""Unit tests for pure warmup planning rules, niche gating, watch math, and hard brand guards."""

import random

import pytest

from robotapp.errors import RobotError
from robotapp.human import Humanizer
from robotapp.warmup.base import WarmupSpec
from robotapp.warmup.plan import (
    G2G_BRAND_ID,
    OFF_LIMITS_BRANDS,
    action_probability,
    is_off_niche,
    is_own_account,
    likes_owed,
    niche_keywords,
    niche_match,
    norm_handle,
    off_niche_quota,
    parse_duration_s,
    pick_off_niche_query,
    plan_long_watch_s,
    plan_short_watch_s,
    save_probability,
    stable_target_id,
)


def _base_spec(**overrides) -> dict:
    body = {
        "proto": 1,
        "job_id": "w-1",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "proxy-1",
        "profile_id": "prof-1",
        "platform": "tiktok",
        "account_handle": "vtubersclips70",
        "day_index": 1,
        "targets": {"watch_time_s": 600, "likes": 5, "saves": 2, "follows": 2, "comments": 1},
        "search_queries": ["vtuber clips"],
    }
    body.update(overrides)
    return body


def test_own_account_and_niche_gates() -> None:
    assert norm_handle("/@SpeedClips?x=1") == "speedclips"
    own = {"@vtubersclips70", "timmyclips56"}
    assert is_own_account("@VTubersClips70", own) is True
    assert is_own_account("some_other_creator", own) is False

    kw = niche_keywords(["IShowSpeed travel"], ["Speed", "Expedia", "trip"])
    assert niche_match("IShowSpeed funny trip moment", kw)
    assert is_off_niche("Golden retriever puppy eating pasta", kw) is True
    assert is_off_niche("", kw) is False


def test_off_niche_and_save_math() -> None:
    rng = random.Random(42)
    assert off_niche_quota(1, rng) == 0
    assert 2 <= off_niche_quota(2, rng) <= 3
    assert off_niche_quota(2, rng, test_mode=True) == 1
    kw = niche_keywords(["vtuber clips"], ["vtuber"])
    q = pick_off_niche_query(rng, kw)
    assert not niche_match(q, kw)

    assert likes_owed(5, 3, 4, 1) == 3  # keeps likes >= saves when both targets exist
    assert save_probability(2, 4, test_mode=False) == 0.5
    assert action_probability(0, 10, test_mode=True) == 0.0


def test_short_and_long_watch_plans_and_skip_guard() -> None:
    h = Humanizer(seed=7)
    skipped_prev = False
    skips = 0
    for idx in range(40):
        dur, is_skip = plan_short_watch_s(
            h,
            is_niche=False,
            off_niche_owed=0,
            skipped_prev=skipped_prev,
            skips_so_far=skips,
            seen_so_far=idx,
            test_mode=False,
        )
        if is_skip:
            assert not skipped_prev, "must never skip two in a row"
            skips += 1
            assert skips / (idx + 1) <= 0.16
            assert 2.0 <= dur <= 5.5
        else:
            assert 14.0 <= dur <= 36.0
        skipped_prev = is_skip

    niche_dur, niche_skip = plan_short_watch_s(
        h, is_niche=True, off_niche_owed=0, skipped_prev=False, skips_so_far=0, seen_so_far=0
    )
    assert niche_skip is False
    assert 18.0 <= niche_dur <= 54.0

    rng = random.Random(3)
    assert 15.0 <= plan_long_watch_s(rng, 45.0) <= 45.0 * 0.95
    assert parse_duration_s("Highlight 12:34") == 754.0
    assert parse_duration_s("YUY_IX Vtuber Clips - 2 minutes, 8 seconds") == 128.0
    assert stable_target_id("tiktok", "@Foo", "Big clip") == stable_target_id("tiktok", "foo", "  big   clip ")
    assert stable_target_id("tiktok", "", "") == ""
    assert stable_target_id("youtube", "   ", " ") == ""


def test_spec_rejects_gta6_and_non_g2g_user0() -> None:
    gta = next(iter(OFF_LIMITS_BRANDS))
    with pytest.raises(RobotError):
        WarmupSpec.from_json(_base_spec(brand_id=gta))
    with pytest.raises(RobotError):
        WarmupSpec.from_json(_base_spec(user=0, brand_id="other-brand"))
    g2g = WarmupSpec.from_json(_base_spec(user=0, brand_id=G2G_BRAND_ID))
    assert g2g.user == 0

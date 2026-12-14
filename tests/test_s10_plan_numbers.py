"""S10: day-plan numbers (niche_searches, off_niche_videos) reach the phone runners. Old plans keep their behavior."""

from __future__ import annotations

import random

import pytest

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.warmup import InstagramWarmup, TikTokWarmup, WarmupSessionDriver, WarmupSpec, YouTubeWarmup
from robotapp.warmup.fake_screen import FakeWarmupScreen
from robotapp.warmup.plan import resolve_off_niche_quota

_CLS = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}


def _body(platform: str = "tiktok", **extra) -> dict:
    body = {
        "proto": 1,
        "job_id": f"s10-{platform}",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "profile_id": f"prof-{platform}",
        "platform": platform,
        "day_index": 3,
        "targets": {"watch_time_s": 40, "likes": 0, "saves": 0, "follows": 0, "subscribes": 0, "comments": 0},
        "search_queries": ["vtuber clips"],
        "anchor_query": "vtubers",
        "niche_keywords": ["vtuber", "vtubers", "clutch"],
        "test_mode": True,
    }
    body.update(extra)
    return body


def _run(platform: str, **extra):
    spec = WarmupSpec.from_json(_body(platform, **extra))
    events: list[dict] = []
    driver = WarmupSessionDriver(
        spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), events.append, sleep=lambda _s: None,
    )
    worker = _CLS[platform](driver)
    worker.poster._open = lambda: None
    res = worker.run()
    return res, [e for e in events if e.get("t") == "search" and not e.get("off_niche")]


def _with_targets(**numbers) -> dict:
    return {"watch_time_s": 40, "likes": 0, "saves": 0, "follows": 0, "subscribes": 0, "comments": 0, **numbers}


def test_spec_reads_niche_searches_for_stamped_plans_only() -> None:
    stamped = WarmupSpec.from_json(_body(plan_version="1", targets=_with_targets(niche_searches=0)))
    assert stamped.niche_searches == 0
    one = WarmupSpec.from_json(_body(plan_version="1", targets=_with_targets(niche_searches=1)))
    assert one.niche_searches == 1
    old = WarmupSpec.from_json(_body(targets=_with_targets(niche_searches=0)))
    assert old.niche_searches is None, "old accounts (no plan_version) keep their behavior"
    no_number = WarmupSpec.from_json(_body(plan_version="1"))
    assert no_number.niche_searches is None


def test_stamped_light_visit_without_a_number_gets_no_search() -> None:
    light = WarmupSpec.from_json(_body(plan_version="1", light=True))
    assert light.niche_searches == 0 and light.light is True
    old_light = WarmupSpec.from_json(_body(light=True))
    assert old_light.niche_searches is None


def test_off_niche_quota_uses_plan_number_exactly_when_the_plan_sends_numbers() -> None:
    rng = random.Random(1)
    planned_zero = WarmupSpec.from_json(_body(plan_version="1", targets=_with_targets(niche_searches=0, off_niche=0)))
    assert resolve_off_niche_quota(planned_zero, rng) == 0  # default would owe 2-3 on day 3
    planned_two = WarmupSpec.from_json(_body(plan_version="1", targets=_with_targets(niche_searches=1, off_niche=2)))
    assert resolve_off_niche_quota(planned_two, rng) == 2
    legacy = WarmupSpec.from_json(_body(targets=_with_targets(off_niche=0), test_mode=False))
    assert resolve_off_niche_quota(legacy, rng) >= 2, "old plans keep the default day quota"


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_zero_planned_searches_means_no_niche_search(platform: str) -> None:
    res, searches = _run(platform, plan_version="1", seed_and_steer=False, targets=_with_targets(niche_searches=0))
    assert res.outcome == "done"
    assert searches == []


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_stamped_light_visit_does_not_search(platform: str) -> None:
    res, searches = _run(platform, plan_version="1", seed_and_steer=False, light=True)
    assert res.outcome == "done"
    assert searches == []


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_old_plan_and_no_number_still_search(platform: str) -> None:
    _, searches = _run(platform)  # old plan: no stamp, no numbers
    assert searches, "old accounts keep their search"
    _, searches = _run(platform, plan_version="1", seed_and_steer=False, targets=_with_targets(niche_searches=1))
    assert len(searches) == 1


def test_driver_counts_niche_searches_against_the_cap() -> None:
    spec = WarmupSpec.from_json(_body(plan_version="1", targets=_with_targets(niche_searches=1)))
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), lambda _e: None,
                                 sleep=lambda _s: None)
    assert driver.take_niche_search() is True
    assert driver.niche_search_left() is False
    assert driver.take_niche_search() is False


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_zero_planned_searches_blocks_the_seed_phase(platform: str) -> None:
    spec = WarmupSpec.from_json(_body(platform, plan_version="1", targets=_with_targets(niche_searches=0)))
    assert spec.seed_and_steer is True
    events: list[dict] = []
    driver = WarmupSessionDriver(
        spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), events.append, sleep=lambda _s: None,
    )
    worker = _CLS[platform](driver)
    assert worker._run_seed_phase() is False
    assert not any(e.get("t") in ("seed_search_attempt", "search", "step") for e in events)

"""Tests for Bug #3: cooldown/budget-deferred seed searches must not burn the day's niche_searches slot."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.search_budget import record_live_search
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB


class _MinimalScreen:
    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        return []


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_seed_phase_cooldown_does_not_burn_niche_search_quota(tmp_path: Path, platform: str) -> None:
    ledger = tmp_path / "live_search_ledger.json"
    now = datetime(2026, 12, 17, 5, 28, 54, tzinfo=WIB)
    # Record a live search 19m48s ago -> 12s cooldown left (20m min gap)
    record_live_search(platform, "hololive", mode="attempt", ok=True, ledger_path=ledger, now=now - timedelta(minutes=19, seconds=48))

    events: list[dict] = []
    spec = WarmupSpec(
        job_id=f"bug3-cooldown-{platform}",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id=f"prof-{platform}",
        platform=platform,
        day_index=1,
        targets={"watch_time_s": 480, "likes": 0, "follows": 0, "subscribes": 0, "saves": 0, "comments": 0, "niche_searches": 1},
        niche_searches=1,
        account_handle="vtubersclips90",
        seed_and_steer=True,
        test_mode=False,
    )
    phone = FakePhone(guard=fake_warmup_guard())
    phone.serial = "test-live-serial"
    cur_wall = [now]
    driver = WarmupSessionDriver(
        spec,
        phone,
        _MinimalScreen(),
        events.append,
        clock=lambda: 100.0,
        sleep=lambda _s: None,
        wall_clock=lambda: cur_wall[0],
        search_ledger_path=ledger,
    )
    worker = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[platform](driver)

    # Blocked by 12s cooldown -> must return False AND keep the day's 1 niche_search slot intact!
    assert worker._run_seed_phase() is False
    assert driver.niche_searches_started == 0
    assert driver.niche_search_left() is True

    # Also verify _search_steer on TikTok/Instagram releases quota if reserve_live_search rejects
    if platform in ("tiktok", "instagram"):
        worker._search_steer("hololive", off_niche=False)
        assert driver.niche_searches_started == 0
        assert driver.niche_search_left() is True

"""Unit tests for watching niche feed items and fast-skipping off-niche items in probes."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import robotapp.warmup.nichebench as bench
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.human import Humanizer
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec


class _FeedWatchScreen:
    def __init__(self, frames: list[list[Element]]) -> None:
        self._frames = list(frames)
        self._idx = 0
        self.human = Humanizer()

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self) -> list[Element]:
        return list(self._frames[min(self._idx, len(self._frames) - 1)])

    def tap(self, _el: Element) -> None:
        pass

    def swipe_curve(self, _plan) -> None:
        if self._idx + 1 < len(self._frames):
            self._idx += 1

    def detach(self) -> None:
        pass


class _StubPoster:
    def _back_to_feed(self) -> None:
        pass


class _StubWorker:
    def __init__(self, driver: WarmupSessionDriver) -> None:
        self.driver = driver
        self.screen = driver.screen
        self.spec = driver.spec
        self.poster = _StubPoster()

    def _extract_meta(self, els: list[Element]) -> tuple[str, str]:
        creator = next((e.text for e in els if e.resource_id.endswith(":id/title")), "")
        caption = next((e.text for e in els if e.resource_id.endswith(":id/desc")), "")
        return creator, caption

    def _on_foryou(self, els: list[Element]) -> bool:
        return any(e.says("For You") for e in els)


def _tt_frame(creator: str, caption: str, *, seek_text: str = "") -> list[Element]:
    els = [
        Element(text="For You", bounds=(500, 120, 680, 190), clickable=True, selected=True),
        Element(text="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", bounds=(0, 2190, 216, 2330), clickable=True),
        Element(text="1,200", bounds=(920, 1200, 1060, 1300)),
        Element(text=creator, resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1700, 400, 1760)),
        Element(text=caption, resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1780, 700, 1850)),
    ]
    if seek_text:
        els.append(Element(text=seek_text, resource_id="com.zhiliaoapp.musically:id/seekbar", bounds=(40, 2120, 1040, 2160)))
    return els


def test_sample_probe_feed_watches_niche_and_skips_off_niche() -> None:
    events: list[dict] = []
    clock = SimClock(start=100.0)
    now_t = [datetime(2026, 12, 15, 22, 50, 0, tzinfo=bench.WIB)]

    def sim_sleep(seconds: float) -> None:
        clock.sleep(seconds)
        now_t[0] += timedelta(seconds=seconds)

    frames = [
        _tt_frame("@hololive_official", "hololive production #vtuber live singing stream!", seek_text="0:02 / 0:15"),
        _tt_frame("@random_chef", "easy butter pasta recipe for weeknight dinner"),
    ]
    screen = _FeedWatchScreen(frames)
    driver = WarmupSessionDriver(
        build_vtubers_spec("tiktok", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=sim_sleep,
        rng=random.Random(3),
    )
    worker = _StubWorker(driver)
    result = bench.CaseResult("live_fw", "tiktok", "seed")
    bench.sample_probe_feed(
        worker,
        result,
        2,
        deadline=now_t[0] + timedelta(seconds=90),
        now=lambda: now_t[0],
        watch_niche=True,
    )
    assert result.feed_hits == 1
    assert result.feed_total == 2
    assert result.checkpoints["feed_niche_watched"] == 1
    assert result.checkpoints["feed_off_skipped"] == 1
    assert 10.0 <= result.checkpoints["feed_niche_watch_s"] <= 20.0
    niche_evs = [ev for ev in events if ev.get("t") == "feed_niche_watch"]
    assert len(niche_evs) == 1
    assert niche_evs[0]["est_len_s"] == 15.0
    assert niche_evs[0]["len_src"] == "ui"
    stats = driver.watch_stats()
    assert stats["niche"] == 1
    assert stats["off_quick_skips"] == 1


def test_sample_probe_feed_fast_sampling_when_watch_niche_false() -> None:
    events: list[dict] = []
    clock = SimClock(start=100.0)
    frames = [
        _tt_frame("@hololive_official", "hololive production #vtuber live singing stream!", seek_text="0:02 / 0:15"),
        _tt_frame("@random_chef", "easy butter pasta recipe for weeknight dinner"),
    ]
    screen = _FeedWatchScreen(frames)
    driver = WarmupSessionDriver(
        build_vtubers_spec("tiktok", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
    )
    worker = _StubWorker(driver)
    result = bench.CaseResult("live_fast", "tiktok", "feed")
    bench.sample_probe_feed(worker, result, 2, watch_niche=False)
    assert result.feed_hits == 1
    assert "feed_niche_watched" not in result.checkpoints
    assert not any(ev.get("t") == "feed_niche_watch" for ev in events)
    assert driver.watch_s == 0.0


def test_sample_probe_feed_keeps_watched_niche_item_on_post_watch_window_cutoff(monkeypatch) -> None:
    from robotapp.warmup.base import SessionCutoff

    events: list[dict] = []
    clock = SimClock(start=100.0)
    now_t = [datetime(2026, 12, 16, 4, 10, 0, tzinfo=bench.WIB)]

    def sim_sleep(seconds: float) -> None:
        clock.sleep(seconds)
        now_t[0] += timedelta(seconds=seconds)

    frames = [_tt_frame("@hololive_official", "hololive production #vtuber live singing stream! 0:02 / 0:15")]
    screen = _FeedWatchScreen(frames)
    driver = WarmupSessionDriver(
        build_vtubers_spec("tiktok", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=sim_sleep,
        rng=random.Random(3),
    )
    worker = _StubWorker(driver)
    result = bench.CaseResult("live_cutoff", "tiktok", "seed")

    def _raise_cutoff(*args, **kwargs):
        raise SessionCutoff("window_cutoff", "done")

    monkeypatch.setattr("robotapp.warmup.niche_writes.maybe_like_current_niche_item", _raise_cutoff)
    bench.sample_probe_feed(
        worker, result, 2, deadline=now_t[0] + timedelta(seconds=90), now=lambda: now_t[0], watch_niche=True,
    )
    assert result.feed_hits == 1
    assert result.feed_total == 1
    assert result.checkpoints["feed_niche_watched"] == 1


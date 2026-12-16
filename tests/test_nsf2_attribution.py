"""Offline red-then-green tests for strict NSF2 watch attribution and scoring."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from robotapp.ui import Element
from robotapp.warmup import creators, nichebench as bench
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.search_budget import record_live_search


def _scene(phase: int, *, width: int = 360, height: int = 820) -> Image.Image:
    img = Image.new("RGB", (width, height), (20, 24, 34))
    draw = ImageDraw.Draw(img)
    shift_x = (phase * 37) % width
    shift_y = (phase * 43) % height
    for row in range(12):
        for col in range(8):
            x = (col * 48 + shift_x) % width
            y = (row * 68 + shift_y) % height
            r = 40 + (row * 29 + phase * 53) % 190
            g = 50 + (col * 37 + phase * 71) % 180
            b = 60 + ((row + col) * 23 + phase * 41) % 170
            draw.rectangle((x, y, min(width, x + 34), min(height, y + 48)), fill=(r, g, b))
    for k in range(6):
        cx = int(((k * 67 + phase * 59) % (width - 40)) + 20)
        cy = int(((k * 113 + phase * 83) % (height - 40)) + 20)
        draw.ellipse((cx - 28, cy - 28, cx + 28, cy + 28), fill=(240, 120 + (k * 20) % 120, 90))
    return img


def _ig_reel(author: str, caption: str, *, ad: bool = False) -> list[Element]:
    els = [
        Element(resource_id="com.instagram.android:id/clips_video_container", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.instagram.android:id/clips_author_username", text=author, bounds=(40, 1850, 500, 1910)),
        Element(resource_id="com.instagram.android:id/clips_caption_text", text=caption, bounds=(40, 1920, 880, 2020)),
        Element(resource_id="com.instagram.android:id/like_button", desc="Like", bounds=(940, 1500, 1040, 1600)),
        Element(desc="Pause", bounds=(480, 1100, 600, 1220)),
    ]
    if ad:
        els.append(Element(text="Sponsored", bounds=(40, 1800, 240, 1840)))
    return els


def _tt_video(author: str, caption: str, *, post_time: str = "2d ago", music: str = "original sound - hololive") -> list[Element]:
    return [
        Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text=f"@{author}", bounds=(40, 1850, 500, 1910)),
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text=caption, bounds=(40, 1920, 880, 2020)),
        Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text=post_time, bounds=(510, 1850, 660, 1910)),
        Element(resource_id="com.zhiliaoapp.musically:id/ptm", text=music, bounds=(40, 2040, 700, 2090)),
        Element(desc="Like video. 12K likes", bounds=(940, 1450, 1040, 1550)),
        Element(desc="Read or add comments. 300 comments", bounds=(940, 1600, 1040, 1700)),
    ]


class _FakePhone:
    def __init__(self, frame_count: int):
        self._frames = [_scene(i + 1) for i in range(frame_count)]
        self.serial = "fake:5555"

    def battery(self):
        return SimpleNamespace(temperature_c=35.0, level=88)

    def screencap(self, local: Path) -> None:
        img = self._frames.pop(0)
        local.parent.mkdir(parents=True, exist_ok=True)
        img.save(local, format="PNG")


class _SeqScreen:
    def __init__(self, seq: list[list[Element]]):
        self._seq = list(seq)
        self._last = seq[-1] if seq else []

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self._seq:
            self._last = self._seq.pop(0)
        return self._last

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def detach(self) -> None:
        return None


class _StubWorker:
    def __init__(self, app: str, driver: WarmupSessionDriver):
        self.driver = driver
        self.spec = driver.spec
        self.phone = driver.phone
        self.screen = driver.screen
        self.app = app

    def _extract_meta(self, elements: list[Element]) -> tuple[str, str]:
        author = next((e.text for e in elements if e.resource_id.endswith(":id/title")), "")
        caption = next((e.text for e in elements if e.resource_id.endswith(":id/desc")), "")
        return author, caption


def _make_harness(tmp_path: Path, app: str, screen_seq: list[list[Element]], *, frame_count: int = 30, require_proof: bool = True):
    clock = SimClock()
    ledger = tmp_path / "live_search_ledger.json"
    phone = _FakePhone(frame_count)
    screen = _SeqScreen(screen_seq)
    spec = build_vtubers_spec(app)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        lambda _ev: None,
        search_ledger_path=ledger,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 15, 3, 0, tzinfo=bench.WIB),
    )
    driver.rng.seed(0)
    worker = _StubWorker(app, driver)
    watch = bench.WatchEvidence(worker, require_playback_proof=require_proof, evidence_dir=tmp_path)
    return driver, watch, ledger


def test_flush_pending_never_grants_full_or_niche_credit_but_keeps_real_dwell_in_denominator(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive karaoke clip 1"),
            _ig_reel("kureijiollie", "hololive karaoke clip 1"),
            _ig_reel("kureijiollie", "hololive karaoke clip 1"),
        ],
    )
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    # Missing seed_watch event: score() flushes pending.
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("missing_ev", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["niche_watches"] == 0
    assert metrics["niche_watch_s"] == 0.0
    assert metrics["all_watch_s"] == 10.0
    assert metrics["niche_watch_share"] == 0.0
    assert result.verified_seeds == 0
    assert result.niche_watch_s == 0.0
    assert result.all_watch_s == 10.0
    assert result.passed is False


def test_ads_and_chrome_are_not_counted_as_watches_or_denominator(tmp_path):
    chrome = [Element(text="Home", bounds=(0, 2200, 200, 2400)), Element(text="Reels", bounds=(200, 2200, 400, 2400))]
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive sponsored clip", ad=True),
            _ig_reel("kureijiollie", "hololive sponsored clip", ad=True),
            _ig_reel("kureijiollie", "hololive sponsored clip", ad=True),
            chrome,
            chrome,
            chrome,
        ],
    )
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})

    driver.begin_item("ad", mode="ad", est_len_s=5.0)
    driver.watch_slice_loop(5.0)
    driver.begin_item("niche", est_len_s=5.0)
    driver.watch_slice_loop(5.0)
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("ads_chrome", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["niche_watches"] == 0
    assert metrics["all_watch_s"] == 0.0
    assert result.all_watch_s == 0.0
    assert result.niche_watch_s == 0.0
    assert result.verified_seeds == 0


def test_late_duplicate_and_mismatched_events_never_consume_different_item(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive clip 1"),
            _ig_reel("kureijiollie", "hololive clip 1"),
            _ig_reel("kureijiollie", "hololive clip 1"),
            _ig_reel("kureijiollie", "hololive clip 2"),
            _ig_reel("kureijiollie", "hololive clip 2"),
            _ig_reel("kureijiollie", "hololive clip 2"),
        ],
    )
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})

    # Item 1 watched, NO seed_watch emitted before Item 2 begins.
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)

    # Item 2 begins and is watched.
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)

    # Mismatched events must NOT consume Item 2 or grant credit.
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "long", "full_watch": True})
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "hololive", "kind": "reel", "full_watch": True})

    # Matching event for Item 2 succeeds.
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    # Duplicate / late extra event must NOT grant another credit.
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("mismatch", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["niche_watches"] == 1
    assert result.verified_seeds == 1
    assert metrics["niche_watch_s"] == 10.0
    assert metrics["all_watch_s"] == 20.0
    assert metrics["niche_watch_share"] == 0.5


def test_profile_temporal_order_and_wrong_profile_clears_active_profile(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            # Watch 0: BEFORE seed_profile
            _ig_reel("kureijiollie", "hololive before profile"),
            _ig_reel("kureijiollie", "hololive before profile"),
            _ig_reel("kureijiollie", "hololive before profile"),
            # Watch 1: while kureijiollie is active
            _ig_reel("kureijiollie", "hololive active profile"),
            _ig_reel("kureijiollie", "hololive active profile"),
            _ig_reel("kureijiollie", "hololive active profile"),
            # Watch 2: after wrong_profile cleared active profile
            _ig_reel("kureijiollie", "hololive after wrong profile"),
            _ig_reel("kureijiollie", "hololive after wrong profile"),
            _ig_reel("kureijiollie", "hololive after wrong profile"),
            # Watch 3: after switching active profile to hololiveproduction_en
            _ig_reel("kureijiollie", "hololive stale creator"),
            _ig_reel("kureijiollie", "hololive stale creator"),
            _ig_reel("kureijiollie", "hololive stale creator"),
        ],
    )
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)

    # Watch 0 before seed_profile
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})

    # Watch 1 while kureijiollie is active
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})

    # Wrong profile clears active profile
    driver.emit({"t": "seed_profile", "ok": False, "wrong_profile": True, "expected": "hololive", "actual": "impostor"})
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})

    # Switch to another valid profile; old handle must not be attributed
    driver.emit({"t": "seed_profile", "ok": True, "expected": "hololiveproduction_en", "actual": "hololiveproduction_en"})
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("temporal", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["niche_watches"] == 1
    assert result.verified_seeds == 1
    assert result.passed is False


def test_strict_is_niche_rejects_non_niche_video_from_allowlisted_creator_and_keeps_denominator(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(bench, "_allowed_seed_handles", lambda _p: {"plainseedcreator"})
    assert not creators.is_niche("plainseedcreator Morning coffee routine", "vtubers")
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("plainseedcreator", "Morning coffee routine"),
            _ig_reel("plainseedcreator", "Morning coffee routine"),
            _ig_reel("plainseedcreator", "Morning coffee routine"),
        ],
    )
    record_live_search("instagram", "plainseedcreator", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "plainseedcreator", "actual": "plainseedcreator"})
    driver.begin_item("niche", est_len_s=12.0)
    driver.watch_slice_loop(12.0)
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "plainseedcreator", "kind": "reel", "full_watch": True})
    driver.emit_search("plainseedcreator", ok=True)

    result = bench.CaseResult("strict_niche", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["niche_watches"] == 0
    assert metrics["niche_watch_s"] == 0.0
    assert metrics["all_watch_s"] == 12.0
    assert metrics["niche_watch_share"] == 0.0
    assert result.verified_seeds == 0
    assert result.niche_watch_s == 0.0
    assert result.all_watch_s == 12.0
    assert result.passed is False


def test_tiktok_rolling_post_time_does_not_double_count_verified_seeds(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "tiktok",
        [
            _tt_video("hololive_official", "hololive dance 1", post_time="· 59m ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 59m ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 59m ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 1h ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 1h ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 1h ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 2h ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 2h ago"),
            _tt_video("hololive_official", "hololive dance 1", post_time="· 2h ago"),
        ],
    )
    record_live_search("tiktok", "hololive_official", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "hololive_official", "actual": "hololive_official"})
    for _ in range(3):
        driver.begin_item("niche", est_len_s=10.0)
        driver.watch_slice_loop(10.0)
        driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "hololive_official", "kind": "video", "full_watch": True})
    driver.emit_search("hololive_official", ok=True)

    result = bench.CaseResult("rolling_pt", "tiktok", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["niche_watches"] == 1
    assert result.verified_seeds == 1
    assert result.passed is False


def test_pre_search_watches_do_not_count_toward_strict_seed_ok(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive pre 1"),
            _ig_reel("kureijiollie", "hololive pre 1"),
            _ig_reel("kureijiollie", "hololive pre 1"),
            _ig_reel("kureijiollie", "hololive pre 2"),
            _ig_reel("kureijiollie", "hololive pre 2"),
            _ig_reel("kureijiollie", "hololive pre 2"),
            _ig_reel("kureijiollie", "hololive pre 3"),
            _ig_reel("kureijiollie", "hololive pre 3"),
            _ig_reel("kureijiollie", "hololive pre 3"),
        ],
    )
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})
    for _ in range(3):
        driver.begin_item("niche", est_len_s=10.0)
        driver.watch_slice_loop(10.0)
        driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})

    # Search happens AFTER all 3 watches.
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("pre_search", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 0
    assert metrics["pre_search_niche_watches"] == 3
    assert result.verified_seeds == 0
    assert result.passed is False


def test_ledger_day_rollover_and_list_replacement_keeps_failed_and_unanswered_reservations(tmp_path):
    ledger = tmp_path / "live_search_ledger.json"
    # Pre-existing 3 entries from yesterday BEFORE WatchEvidence starts.
    ledger.write_text(
        json.dumps({
            "entries": [
                {"ts": "2026-12-14T23:50:00+07:00", "wib_date": "2026-12-14", "app": "instagram", "query": "old1", "mode": "attempt", "ok": False},
                {"ts": "2026-12-14T23:55:00+07:00", "wib_date": "2026-12-14", "app": "instagram", "query": "old2", "mode": "attempt", "ok": False},
                {"ts": "2026-12-14T23:59:00+07:00", "wib_date": "2026-12-14", "app": "instagram", "query": "old3", "mode": "attempt", "ok": False},
            ]
        }),
        encoding="utf-8",
    )
    driver, watch, _ = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive clip 1"),
            _ig_reel("kureijiollie", "hololive clip 1"),
            _ig_reel("kureijiollie", "hololive clip 1"),
            _ig_reel("kureijiollie", "hololive clip 2"),
            _ig_reel("kureijiollie", "hololive clip 2"),
            _ig_reel("kureijiollie", "hololive clip 2"),
            _ig_reel("kureijiollie", "hololive clip 3"),
            _ig_reel("kureijiollie", "hololive clip 3"),
            _ig_reel("kureijiollie", "hololive clip 3"),
        ],
    )
    # Day rollover replaces ledger list with 1 new unanswered failed reservation.
    ledger.write_text(
        json.dumps({
            "entries": [
                {"ts": "2026-12-15T00:01:00+07:00", "wib_date": "2026-12-15", "app": "instagram", "query": "hololive", "mode": "attempt", "ok": False},
            ]
        }),
        encoding="utf-8",
    )
    # Trigger sync via an unrelated event before Search 2.
    driver.emit({"t": "step", "name": "retry"})

    # Search 2 appends to rolled-over ledger and succeeds.
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})
    for _ in range(3):
        driver.begin_item("niche", est_len_s=10.0)
        driver.watch_slice_loop(10.0)
        driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("rollover", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["searches"] == 2
    assert metrics["niche_watches"] == 3
    assert metrics["niche_watches_per_search"] == 1.5
    assert [b["niche_watches"] for b in metrics["per_search_buckets"]] == [0, 3]


def test_unanswered_reservation_not_eaten_by_different_query_search_event(tmp_path):
    driver, watch, ledger = _make_harness(tmp_path, "instagram", [_ig_reel("kureijiollie", "hololive 1")])
    record_live_search("instagram", "hololive", mode="attempt", ok=False, ledger_path=ledger)
    # Unreserved search event for a different query must NOT consume the unanswered 'hololive' reservation.
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("diff_query", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]
    assert metrics["searches"] == 2


def test_nsf2_verified_count_callback_reports_strict_credited_without_granting_pending(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive cb 1"),
            _ig_reel("kureijiollie", "hololive cb 1"),
            _ig_reel("kureijiollie", "hololive cb 1"),
            _ig_reel("kureijiollie", "hololive cb 1"),  # duplicate
            _ig_reel("kureijiollie", "hololive cb 1"),
            _ig_reel("kureijiollie", "hololive cb 1"),
            _ig_reel("kureijiollie", "hololive cb 2"),
            _ig_reel("kureijiollie", "hololive cb 2"),
            _ig_reel("kureijiollie", "hololive cb 2"),
        ],
    )
    assert callable(getattr(driver, "nsf2_verified_count", None))
    assert driver.nsf2_verified_count() == 0

    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})

    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    # Pending watch must NOT be credited or flushed when querying callback!
    assert driver.nsf2_verified_count() == 0
    assert watch.pending is not None

    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    assert driver.nsf2_verified_count() == 1

    # Duplicate watch must not increment count.
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    assert driver.nsf2_verified_count() == 1

    # Second distinct watch increments count only after matching event.
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    assert driver.nsf2_verified_count() == 1
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    assert driver.nsf2_verified_count() == 2

    # Non-opt-in WatchEvidence does not expose nsf2_verified_count.
    non_opt_driver, _, _ = _make_harness(tmp_path / "non_opt", "instagram", [], require_proof=False)
    assert getattr(non_opt_driver, "nsf2_verified_count", None) is None


def test_aba_identity_change_across_watch_frames_grants_no_credit(tmp_path):
    driver, watch, ledger = _make_harness(
        tmp_path,
        "instagram",
        [
            _ig_reel("kureijiollie", "hololive clip A"),
            _ig_reel("kureijiollie", "hololive clip B"),
            _ig_reel("kureijiollie", "hololive clip A"),
        ],
    )
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("aba", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]
    assert metrics["niche_watches"] == 0
    assert result.verified_seeds == 0
    assert result.passed is False

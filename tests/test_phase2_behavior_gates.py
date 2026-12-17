"""Phase 2 RobotApp tests: 4-regime bimodal dwell, deterministic per-account persona seeds,
reverse-scroll / hold-to-pause / comment-drawer browse, Upload Sandwich in sitting.py,
TikTok Like-Stick Check gate abort, FYP >=60% niche gate, and IG WarmupSpec save cap."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_tz
from types import SimpleNamespace

import pytest

from robotapp import engage as engage_mod, sitting as sitting_mod
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_guard, fake_warmup_guard
from robotapp.human import Humanizer, persona_for_account
from robotapp.journal import Journal
from robotapp.post.base import POSTED, PostResult
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec, load_liked_hints, record_liked_hint
from robotapp.warmup.plan import evaluate_fyp_niche_ratio, evaluate_like_stick
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.window import WIB


# ---------------------------------------------------------------------------
# 2.3 Persona seeds & 4-regime bimodal dwell
# ---------------------------------------------------------------------------
def test_per_account_persona_seeds_are_deterministic_and_distinct() -> None:
    p1 = persona_for_account("Speed:tiktok:prof1")
    p1_again = persona_for_account("Speed:tiktok:prof1")
    p2 = persona_for_account("Timmy:tiktok:prof2")
    p3 = persona_for_account("Vtubers:instagram:prof3")
    assert p1 == p1_again
    assert len({p1.seed, p2.seed, p3.seed}) == 3
    assert len({p1.swipe_x_bias, p2.swipe_x_bias, p3.swipe_x_bias}) == 3
    assert abs(sum(p1.regime_weights) - 1.0) < 1e-6


def test_four_regime_bimodal_dwell_distribution_matches_bounds_and_weights() -> None:
    h = Humanizer.for_account("Speed:tiktok:dist-test")
    counts = {"instant_skip": 0, "quick_glance": 0, "full_watch": 0, "rewatch_loop": 0}
    bounds = {
        "instant_skip": (1.0, 2.8),
        "quick_glance": (3.0, 7.5),
        "full_watch": (10.0, 35.0),
        "rewatch_loop": (35.0, 75.0),
    }
    n = 2000
    for _ in range(n):
        regime, sec = h.bimodal_dwell()
        lo, hi = bounds[regime]
        assert lo <= sec <= hi, (regime, sec)
        counts[regime] += 1
    assert 0.18 <= counts["instant_skip"] / n <= 0.42
    assert 0.15 <= counts["quick_glance"] / n <= 0.35
    assert 0.20 <= counts["full_watch"] / n <= 0.40
    assert 0.08 <= counts["rewatch_loop"] / n <= 0.25


def test_engage_detailed_runs_micro_behaviors_through_input_driver_without_adb_swipes(monkeypatch) -> None:
    wib = dt_tz(timedelta(hours=7))
    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0],
        time=lambda: 1765080000.0 + now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + max(0.0, float(s))),
    )
    fixed_dt = SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 7, 7, 0, tzinfo=wib))
    monkeypatch.setattr(engage_mod, "time", clock)
    monkeypatch.setattr(engage_mod, "datetime", fixed_dt)

    class RichDriver:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def feed_swipe(self, w: int, h: int) -> None:
            self.calls.append("feed_swipe")

        def swipe_points(self, pts, duration_s: float = 0.25) -> None:
            self.calls.append("swipe_points")

        def long_press(self, x: int, y: int, duration_ms: int = 1500, width: int = 1080, height: int = 2400) -> None:
            self.calls.append("long_press")

        def tap(self, x: int, y: int, width: int = 1080, height: int = 2400) -> None:
            self.calls.append("tap")

    driver = RichDriver()
    phone = FakePhone(guard=fake_guard())
    # Force high probabilities on a seeded persona to deterministically verify every micro-behavior runs.
    h = Humanizer.for_account("Speed:tiktok:micro", session_salt="fixed")
    base_p = h.persona
    assert base_p is not None
    h.persona = base_p.__class__(
        account_key=base_p.account_key,
        seed=base_p.seed,
        hand=base_p.hand,
        swipe_x_bias=base_p.swipe_x_bias,
        watch_speed_mult=1.0,
        regime_weights=(0.15, 0.15, 0.45, 0.25),
        reverse_scroll_prob=0.35,
        hold_pause_prob=0.60,
        comment_browse_prob=0.60,
        session_jitter_mult=1.0,
    )
    stats = engage_mod.engage_detailed(phone, minutes=(10.0, 10.0), human=h, input_driver=driver)
    assert stats.swipes >= 5
    assert stats.reverse_scrolls >= 1
    assert stats.hold_pauses >= 1
    assert stats.comment_opens >= 1
    assert "feed_swipe" in driver.calls
    assert "swipe_points" in driver.calls
    assert "long_press" in driver.calls
    assert "tap" in driver.calls
    assert not any(c.startswith("input swipe") for c in phone.commands)


# ---------------------------------------------------------------------------
# 2.3 Upload Sandwich in sitting.py (bounded to window)
# ---------------------------------------------------------------------------
def test_bounded_sandwich_minutes_respects_window_and_deadline(monkeypatch) -> None:
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: False)
    now = datetime(2026, 12, 7, 9, 45, tzinfo=WIB)
    # 10 min left until 09:55; reserve 5 min -> capped to 5 min max.
    assert sitting_mod.bounded_sandwich_minutes((6.0, 10.0), now, reserve_min=5.0) == (5.0, 5.0)
    # Tight must_finish_by caps further to (0, 0).
    assert sitting_mod.bounded_sandwich_minutes((6.0, 10.0), now, must_finish_by=now + timedelta(minutes=3), reserve_min=5.0) == (0.0, 0.0)


def test_sitting_runs_upload_sandwich_pre_browse_and_post_stay(tmp_path, monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"small")
    order: list[str] = []

    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/external/video/media/1")
    monkeypatch.setattr(
        sitting_mod,
        "engage",
        lambda p, mins, **kw: (order.append(f"engage:{mins}:{kw.get('account_key', '')}"), 10.0)[1],
    )

    class StubPoster:
        def __init__(self, *a, **kw) -> None:
            pass

        def post(self, spec, dry_run=False):
            order.append(f"post:{spec.platform}")
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://www.instagram.com/reel/ABC123/")

    monkeypatch.setattr(sitting_mod, "InstagramPoster", StubPoster)

    sitting = sitting_mod.Sitting.from_json({
        "proto": 1,
        "job_id": "sand-1",
        "brand": "Speed",
        "user": 10,
        "upload_sandwich": {"pre_browse_minutes": [5, 8], "post_stay_minutes": [8, 12]},
        "posts": [{"upload_id": "up1", "platform": "instagram", "video": str(clip), "profile_id": "ig1"}],
    })
    events: list[dict] = []
    results = sitting_mod.run(sitting, phone, FakeScreen(), journal, chameleon=None, emit=events.append, dry_run=False)
    assert len(results) == 1 and results[0].outcome == POSTED
    assert order == [
        "engage:(5.0, 8.0):Speed:instagram:ig1",
        "post:instagram",
        "engage:(8.0, 12.0):Speed:instagram:ig1",
    ]
    step_names = [e.get("name") for e in events if e.get("t") == "step"]
    assert "upload_sandwich_pre_browse" in step_names
    assert "upload_sandwich_post_stay" in step_names


# ---------------------------------------------------------------------------
# 2.2 Like-Stick Check gate abort & FYP >=60% niche gate & IG WarmupSpec guard
# ---------------------------------------------------------------------------
def test_like_stick_check_passes_when_stuck_and_aborts_action_blocked_when_dropped(tmp_path, monkeypatch) -> None:
    from robotapp.warmup import brand_files

    brands_dir = tmp_path / "brands"
    brand_files.save_brand_file(
        brand_files.build_brand_data(
            brand_id="b1",
            name="Speed",
            topic="gaming",
            platforms=["tiktok"],
            handles={"tiktok": "speedclips"},
            device_mode="phone",
            phone_space_user=10,
            proxy_id="p-ny",
        ),
        brands_dir,
    )
    monkeypatch.setenv("BRAND_FILES_DIR", str(brands_dir))
    brand_files.clear_cache()

    stick_file = tmp_path / "like_stick.json"
    record_liked_hint("tt_prof", "tiktok", "jynxzi", path=stick_file)
    assert load_liked_hints("tt_prof", "tiktok", path=stick_file) == ["jynxzi"]

    ok_res = evaluate_like_stick(["jynxzi"], ["Liked videos", "Jynxzi 1v5 clutch clip"])
    assert ok_res["ok"] is True and ok_res["stuck"] == 1

    fail_res = evaluate_like_stick(["jynxzi"], ["Liked videos", "No liked videos yet"])
    assert fail_res["ok"] is False and fail_res["stuck"] == 0

    # End-to-end TikTokWarmup Like-Stick gate abort on vanished likes!
    spec = WarmupSpec.from_json({
        "proto": 1,
        "job_id": "ls-abort",
        "brand": "Speed",
        "brand_id": "b1",
        "user": 10,
        "profile_id": "tt_prof",
        "platform": "tiktok",
        "account_handle": "speedclips",
        "day_index": 4,
        "targets": {"watch_time_s": 5, "likes": 1},
        "gates": ["like_stick_check"],
        "like_stick_path": str(stick_file),
    })
    screen = FakeScreen([
        Element(text="For You", bounds=(400, 80, 600, 140)),
        Element(text="Profile", bounds=(860, 2240, 1040, 2360), clickable=True),
        Element(text="Liked videos", bounds=(600, 900, 800, 980), clickable=True),
        Element(text="No liked videos", bounds=(200, 1200, 800, 1300)),
    ])
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), screen, events.append, sleep=lambda _: None)
    wu = TikTokWarmup(driver)
    wu.poster._open = lambda: None
    wu.poster._handle = lambda _h: "speedclips"
    wu.poster._tap_nav = lambda _name: True

    with pytest.raises(NonRecoverableStop) as caught:
        wu.run()
    assert caught.value.kind == "action_blocked"
    assert caught.value.scope == "brand"
    assert any(e.get("t") == "needs" and e.get("kind") == "action_blocked" and e.get("pause_hours") == 36 for e in events)


def test_fyp_niche_ratio_gate_and_instagram_warmup_spec_save_clamp() -> None:
    kw = {"jynxzi", "siege", "gaming", "twitch"}
    good = evaluate_fyp_niche_ratio(
        ["jynxzi clutch", "siege ranked", "gaming funny", "cooking pasta", "twitch highlight"],
        kw,
        min_ratio=0.60,
    )
    assert good["ok"] is True and good["ratio"] == 0.8

    bad = evaluate_fyp_niche_ratio(
        ["cooking pasta", "cute dogs", "street food", "travel vlog", "jynxzi clutch"],
        kw,
        min_ratio=0.60,
    )
    assert bad["ok"] is False and bad["ratio"] == 0.2

    ig_spec = WarmupSpec.from_json({
        "proto": 1,
        "job_id": "ig-cap",
        "brand": "Speed",
        "brand_id": "b1",
        "user": 10,
        "profile_id": "ig1",
        "platform": "instagram",
        "day_index": 2,
        "targets": {"watch_time_s": 600, "likes": 6, "saves": 15, "comments": 5},
    })
    assert ig_spec.targets["saves"] == 2  # floor(6 * 0.35)
    assert ig_spec.targets["comments"] == 0  # Days 1-2 zero comments


def test_warmup_feed_that_does_not_move_presses_back_then_stops_cleanly() -> None:
    """2026-12-11: 3 swipes on the same screen -> Back; still stuck after 2 Backs -> SessionCutoff(feed_stuck)."""
    from robotapp.warmup.base import SessionCutoff

    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "stuck-1", "brand": "Speed", "brand_id": "b1", "user": 10,
        "profile_id": "tt_prof", "platform": "tiktok", "day_index": 4, "targets": {"watch_time_s": 5},
    })
    screen = FakeScreen([Element(text="Profile page that never scrolls", bounds=(100, 900, 900, 980))])
    backs: list[int] = []
    screen.press_back = lambda: backs.append(1)
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), screen, lambda e: None,
                                 sleep=lambda _: None)
    with pytest.raises(SessionCutoff) as stop:
        for _ in range(20):
            driver.swipe_next_feed_item()
    assert stop.value.reason_code == "feed_stuck"
    assert len(backs) == 2


def test_feed_swipe_logs_movement_and_retries_first_miss_slow_and_long() -> None:
    spec = WarmupSpec.from_json({
        "proto": 1, "job_id": "swipe-retry-1", "brand": "Speed", "brand_id": "b1", "user": 10,
        "profile_id": "yt_prof", "platform": "youtube", "day_index": 2, "targets": {"watch_time_s": 60},
    })
    events: list[dict] = []
    plans = []

    class _RetryScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__([Element(text="Video 0", bounds=(50, 200, 900, 300))])
            self.item_idx = 0

        def swipe_curve(self, plan) -> None:
            plans.append(plan)
            # First swipe (fast normal) leaves Video 0 stuck; retry (slower) advances to Video 1;
            # subsequent swipe advances directly to Video 2.
            if len(plans) >= 2:
                self.item_idx += 1

        def elements(self, *, force_ocr: bool = False):
            return [Element(text=f"Video {self.item_idx}", bounds=(50, 200, 900, 300))]

    screen = _RetryScreen()
    screen._size = (1080, 2400)
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), screen, events.append,
                                 sleep=lambda _: None)

    driver.swipe_next_feed_item()
    assert len(plans) == 2
    retry = plans[1]
    assert 0.45 <= retry.duration_s <= 0.60
    assert retry.points[0][1] >= 0.75 * 2400
    assert retry.points[-1][1] <= 0.25 * 2400
    assert getattr(driver, "_feed_stuck", 0) == 0

    driver.swipe_next_feed_item()
    assert len(plans) == 3

    swipes = [ev for ev in events if ev.get("t") == "feed_swipe"]
    assert swipes == [
        {"t": "feed_swipe", "app": "youtube", "moved": False, "retry": False},
        {"t": "feed_swipe", "app": "youtube", "moved": True, "retry": True},
        {"t": "feed_swipe", "app": "youtube", "moved": True, "retry": False},
    ]

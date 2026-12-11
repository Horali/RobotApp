"""Tests for the balanced posting routine (docs/debate/05-opus-reply.md §4).

Covers:
- Skewed log-normal duration draws (`Humanizer.skewed_duration`)
- Pre-browse safe mid-screen double-tap likes (0-2, via InputDriver, zero follows/comments)
- Post-stay minimum floor (3-5 min) + calm upload-wait extension until upload done or `max_wait_minutes`
- `Sitting` first-app (3-5 min) vs later-app (2-4 min) pre-browse and post-stay upload-wait wiring
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_tz
from statistics import median
from types import SimpleNamespace

from robotapp import engage as engage_mod, sitting as sitting_mod
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.human import Humanizer
from robotapp.journal import Journal
from robotapp.post.base import POSTED, PostResult
from robotapp.upload_watch import UploadStatus


def _fake_clock(monkeypatch, hour: int = 7, minute: int = 0) -> list[float]:
    wib = dt_tz(timedelta(hours=7))
    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0],
        time=lambda: 1765080000.0 + now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + max(0.0, float(s))),
    )
    fixed_dt = SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 7, hour, minute, tzinfo=wib) + timedelta(seconds=now[0]))
    monkeypatch.setattr(engage_mod, "time", clock)
    monkeypatch.setattr(engage_mod, "datetime", fixed_dt)
    return now


class _SpyDriver:
    def __init__(self) -> None:
        self.taps: list[tuple[int, int]] = []
        self.swipes: int = 0

    def feed_swipe(self, w: int, h: int) -> None:
        self.swipes += 1

    def swipe_points(self, pts, duration_s: float = 0.25) -> None:
        self.swipes += 1

    def long_press(self, x: int, y: int, duration_ms: int = 1500, width: int = 1080, height: int = 2400) -> None:
        pass

    def tap(self, x: int, y: int, width: int = 1080, height: int = 2400) -> None:
        self.taps.append((x, y))


def test_skewed_duration_is_bounded_varied_and_right_skewed() -> None:
    h = Humanizer(seed=20261207)
    samples = [h.skewed_duration(180.0, 300.0) for _ in range(2000)]
    assert all(180.0 <= s <= 300.0 for s in samples)
    assert min(samples) < 195.0
    assert max(samples) > 275.0
    # Right-skewed log-normal: median sits below the midpoint (240s), with a natural upper tail.
    assert median(samples) < 236.0
    assert len({round(s, 2) for s in samples}) > 1500
    assert h.skewed_duration(120.0, 120.0) == 120.0
    assert h.skewed_duration(120.0, 90.0) == 120.0


def test_engage_pre_browse_double_tap_likes_use_input_driver_and_stay_mid_screen(monkeypatch) -> None:
    _fake_clock(monkeypatch)
    phone = FakePhone(guard=fake_guard())
    driver = _SpyDriver()

    # Try a handful of deterministic seeds so we observe both likes == 0/1/2 and at least one like event.
    observed_likes: list[int] = []
    for salt in range(12):
        h = Humanizer.for_account("Speed:tiktok:like-test", session_salt=f"s{salt}")
        stats = engage_mod.engage_detailed(
            phone,
            minutes=(3.0, 5.0),
            human=h,
            input_driver=driver,
            allow_comment_drawer=False,
            max_likes=2,
        )
        assert 0 <= stats.likes <= 2
        assert stats.comment_opens == 0
        observed_likes.append(stats.likes)

    assert max(observed_likes) >= 1
    assert len(driver.taps) >= 2
    assert len(driver.taps) % 2 == 0  # Every like is a double-tap pair.
    # Mid-screen safe zone (never touches right action rail at x > 0.85 * 1080).
    for x, y in driver.taps:
        assert 400 <= x <= 640, (x, y)
        assert 950 <= y <= 1350, (x, y)
    assert not any(c.startswith("input tap") or c.startswith("input swipe") for c in phone.commands)


def test_engage_post_stay_waits_for_upload_done_and_respects_floor_and_cap(monkeypatch) -> None:
    now = _fake_clock(monkeypatch)
    phone = FakePhone(guard=fake_guard())
    driver = _SpyDriver()

    # Case 1: upload already done at t=0 -> still stays at least the drawn 3-5 min target.
    h1 = Humanizer.for_account("Speed:instagram:post1", session_salt="already-done")
    stats1 = engage_mod.engage_detailed(
        phone,
        minutes=(3.0, 5.0),
        human=h1,
        input_driver=driver,
        allow_comment_drawer=False,
        upload_done_fn=lambda: True,
        max_wait_minutes=15.0,
    )
    assert stats1.seconds >= 180.0
    assert stats1.extended_for_upload is False

    # Case 2: upload finishes at t = 7 min -> extends past the 3-5 min target and exits once done.
    now[0] = 0.0
    h2 = Humanizer.for_account("Speed:instagram:post2", session_salt="slow-vpn")
    stats2 = engage_mod.engage_detailed(
        phone,
        minutes=(3.0, 5.0),
        human=h2,
        input_driver=driver,
        allow_comment_drawer=False,
        upload_done_fn=lambda: now[0] >= 420.0,
        max_wait_minutes=15.0,
    )
    assert stats2.extended_for_upload is True
    assert 420.0 <= stats2.seconds <= 470.0

    # Case 3: upload never reports done -> stops cleanly at max_wait_minutes (HOLD_MINUTES cap).
    now[0] = 0.0
    h3 = Humanizer.for_account("Speed:instagram:post3", session_salt="stuck-upload")
    stats3 = engage_mod.engage_detailed(
        phone,
        minutes=(3.0, 5.0),
        human=h3,
        input_driver=driver,
        allow_comment_drawer=False,
        upload_done_fn=lambda: False,
        max_wait_minutes=8.0,
    )
    assert stats3.extended_for_upload is True
    assert 480.0 <= stats3.seconds <= 515.0


def test_sitting_balanced_routine_first_vs_later_pre_browse_and_post_stay_upload_wait(tmp_path, monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video-bytes")

    calls: list[dict] = []

    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/external/video/media/1")

    active_state = {"active": True}
    monkeypatch.setattr(
        sitting_mod,
        "read_upload_notifications",
        lambda p, pkg, u: UploadStatus(active=active_state["active"], done=not active_state["active"]),
    )

    def _spy_engage(p, mins, **kw):
        rec = {
            "minutes": mins,
            "max_likes": kw.get("max_likes"),
            "allow_comment_drawer": kw.get("allow_comment_drawer"),
            "max_wait_minutes": kw.get("max_wait_minutes"),
            "has_upload_fn": kw.get("upload_done_fn") is not None,
        }
        if kw.get("upload_done_fn") is not None:
            active_state["active"] = True
            rec["done_when_active"] = kw["upload_done_fn"]()
            active_state["active"] = False
            rec["done_when_finished"] = kw["upload_done_fn"]()
        calls.append(rec)
        return 10.0

    monkeypatch.setattr(sitting_mod, "engage", _spy_engage)

    class _IGPoster:
        def __init__(self, *a, **kw) -> None:
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://www.instagram.com/reel/IG1/")

    feed_returns: list[str] = []

    class _TTPoster:
        def __init__(self, *a, **kw) -> None:
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://www.tiktok.com/@a/video/123")

        def _back_to_feed(self) -> None:
            feed_returns.append("tiktok")

    monkeypatch.setattr(sitting_mod, "InstagramPoster", _IGPoster)
    monkeypatch.setattr(sitting_mod, "TikTokPoster", _TTPoster)

    sitting = sitting_mod.Sitting.from_json({
        "proto": 1,
        "job_id": "bal-1",
        "brand": "Speed",
        "user": 10,
        "hold": {"release_file": "", "max_minutes": 18},
        "upload_sandwich": {
            "first_pre_browse_minutes": [3.0, 5.0],
            "pre_browse_minutes": [2.0, 4.0],
            "post_stay_minutes": [3.0, 5.0],
            "pre_browse_max_likes": 2,
            "post_stay_wait_upload": True,
        },
        "posts": [
            {"upload_id": "up1", "platform": "instagram", "video": str(clip), "profile_id": "ig1"},
            {"upload_id": "up2", "platform": "tiktok", "video": str(clip), "profile_id": "tt1"},
        ],
    })
    events: list[dict] = []
    results = sitting_mod.run(sitting, phone, FakeScreen(), journal, chameleon=None, emit=events.append, dry_run=False)
    assert len(results) == 2 and all(r.outcome == POSTED for r in results)

    # Expect 4 engage calls: first pre-browse (3-5), first post-stay (3-5), second pre-browse (2-4), second post-stay (3-5).
    assert len(calls) == 4
    assert calls[0]["minutes"] == (3.0, 5.0)
    assert calls[0]["max_likes"] == 2
    assert calls[0]["allow_comment_drawer"] is False
    assert calls[0]["has_upload_fn"] is False

    assert calls[1]["minutes"] == (3.0, 5.0)
    assert calls[1]["has_upload_fn"] is True
    assert calls[1]["max_wait_minutes"] == 18.0
    assert calls[1]["done_when_active"] is False
    assert calls[1]["done_when_finished"] is True

    assert calls[2]["minutes"] == (2.0, 4.0)
    assert calls[2]["max_likes"] == 2
    assert calls[2]["allow_comment_drawer"] is False

    assert calls[3]["minutes"] == (3.0, 5.0)
    assert calls[3]["has_upload_fn"] is True
    assert calls[3]["max_wait_minutes"] == 18.0
    # 2026-12-11: pre_browse and post_stay go back to the feed first (a poster without _back_to_feed is skipped).
    assert feed_returns == ["tiktok", "tiktok"]


def test_engage_enforces_strict_max_wait_and_stop_at_and_logs(monkeypatch, caplog) -> None:
    """engage_detailed strictly honors max_wait_minutes (even < target) and stop_at, and logs during upload wait."""
    import logging

    now = _fake_clock(monkeypatch, hour=9, minute=50)
    phone = FakePhone(guard=fake_guard())
    driver = _SpyDriver()
    wib = dt_tz(timedelta(hours=7))

    # Case 1: max_wait_minutes tighter than requested minutes -> strictly capped at 120s.
    h1 = Humanizer.for_account("Speed:tiktok:cap1", session_salt="cap1")
    stats1 = engage_mod.engage_detailed(
        phone,
        minutes=(3.0, 5.0),
        human=h1,
        input_driver=driver,
        allow_comment_drawer=False,
        max_wait_minutes=2.0,
        screen_probe=lambda: None,
    )
    assert stats1.seconds <= 121.0

    # Case 2: stop_at (must_finish_by) 45s ahead -> never oversleeps past stop_at.
    now[0] = 0.0
    stop_at = datetime(2026, 12, 7, 9, 50, 45, tzinfo=wib)
    h2 = Humanizer.for_account("Speed:tiktok:cap2", session_salt="cap2")
    stats2 = engage_mod.engage_detailed(
        phone,
        minutes=(3.0, 5.0),
        stop_at=stop_at,
        human=h2,
        input_driver=driver,
        allow_comment_drawer=False,
        upload_done_fn=lambda: False,
        max_wait_minutes=20.0,
        screen_probe=lambda: None,
    )
    assert stats2.seconds <= 46.0
    assert stats2.stopped_reason == "deadline"

    # Case 3: upload_done_fn stays False -> logs extension + swipes and stops right at max_wait_minutes.
    now[0] = 0.0
    h3 = Humanizer.for_account("Speed:tiktok:cap3", session_salt="cap3")
    with caplog.at_level(logging.INFO, logger="robotapp"):
        stats3 = engage_mod.engage_detailed(
            phone,
            minutes=(1.0, 1.5),
            human=h3,
            input_driver=driver,
            allow_comment_drawer=False,
            upload_done_fn=lambda: False,
            max_wait_minutes=3.0,
            screen_probe=lambda: None,
        )
    assert stats3.extended_for_upload is True
    assert stats3.seconds <= 181.0
    assert stats3.stopped_reason == "hard_cap"
    assert any("entering upload-wait extension" in r.message for r in caplog.records)
    assert any("upload wait (cap 180 s)" in r.message for r in caplog.records)


def test_engage_stops_early_when_swipes_do_not_change_screen(monkeypatch) -> None:
    """Stops after max_stuck_swipes when either the frame dHash is frozen or the same video loops."""
    now = _fake_clock(monkeypatch)
    phone = FakePhone(guard=fake_guard())
    driver = _SpyDriver()

    # Frozen frame (same dHash, empty OCR)
    h1 = Humanizer.for_account("Speed:tiktok:stuck1", session_salt="stuck1")
    stats1 = engage_mod.engage_detailed(
        phone,
        minutes=(5.0, 6.0),
        human=h1,
        input_driver=driver,
        allow_comment_drawer=False,
        screen_probe=lambda: (0x123456789ABCDEF0, ""),
        max_stuck_swipes=3,
    )
    assert stats1.stopped_reason == "screen_stuck"
    assert stats1.stuck_swipes == 3
    assert stats1.swipes == 3
    assert stats1.seconds < 200.0

    # Looping same video (dHash changes per frame, bottom-left overlay text stays identical)
    now[0] = 0.0
    frame_n = [0]

    def _looping_probe():
        frame_n[0] += 1
        return (frame_n[0] * 0x0F0F0F0F0F0F0F0F, "@creator same video caption")

    h2 = Humanizer.for_account("Speed:tiktok:stuck2", session_salt="stuck2")
    stats2 = engage_mod.engage_detailed(
        phone,
        minutes=(5.0, 6.0),
        human=h2,
        input_driver=driver,
        allow_comment_drawer=False,
        screen_probe=_looping_probe,
        max_stuck_swipes=3,
    )
    assert stats2.stopped_reason == "screen_stuck"
    assert stats2.stuck_swipes == 3
    assert stats2.swipes == 3

    # Normal changing feed: distinct dHash + distinct caption -> reaches target cleanly.
    now[0] = 0.0
    feed_n = [0]

    def _moving_probe():
        feed_n[0] += 1
        return (feed_n[0] * 0x1111111111111111, f"@user{feed_n[0]} clip number {feed_n[0]}")

    h3 = Humanizer.for_account("Speed:tiktok:moving", session_salt="moving")
    stats3 = engage_mod.engage_detailed(
        phone,
        minutes=(1.0, 1.5),
        human=h3,
        input_driver=driver,
        allow_comment_drawer=False,
        screen_probe=_moving_probe,
        max_stuck_swipes=3,
    )
    assert stats3.stopped_reason == "target_reached"
    assert stats3.stuck_swipes == 0


def test_sitting_post_stay_exits_on_sticky_100_notification(tmp_path, monkeypatch) -> None:
    """post_stay treats a sticky 'Uploading... 100%' notification with no real upload burst as done after 60s."""
    phone = FakePhone(guard=fake_guard())
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video-bytes")

    clock_now = [0.0]
    monkeypatch.setattr(sitting_mod.time, "monotonic", lambda: clock_now[0])
    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/external/video/media/1")
    monkeypatch.setattr(
        sitting_mod,
        "read_upload_notifications",
        lambda p, pkg, u: UploadStatus(active=True, done=False, progress_pct=100.0, detail="Uploading... 100%"),
    )
    tx_val = [1_000_000]

    def _small_acks(p, user=0):
        tx_val[0] += 32 * 1024  # small feed ACK, well under 256 KB
        return tx_val[0]

    monkeypatch.setattr(sitting_mod, "read_tx_bytes", _small_acks)

    probes: list[bool] = []

    def _spy_engage(p, mins, **kw):
        fn = kw.get("upload_done_fn")
        if fn is not None:
            clock_now[0] = 0.0
            probes.append(fn())   # t=0 -> False (starts 60s timer)
            clock_now[0] = 30.0
            probes.append(fn())   # t=30 -> False
            clock_now[0] = 65.0
            probes.append(fn())   # t=65 -> True (sticky 100% resolved)
        return 10.0

    monkeypatch.setattr(sitting_mod, "engage", _spy_engage)

    class _TTPoster:
        def __init__(self, *a, **kw) -> None:
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://www.tiktok.com/@a/video/123")

    monkeypatch.setattr(sitting_mod, "TikTokPoster", _TTPoster)

    sitting = sitting_mod.Sitting.from_json({
        "proto": 1,
        "job_id": "sticky-post-stay",
        "brand": "Speed",
        "user": 10,
        "hold": {"release_file": "", "max_minutes": 18},
        "upload_sandwich": {
            "first_pre_browse_minutes": [0.0, 0.0],
            "post_stay_minutes": [3.0, 5.0],
            "post_stay_wait_upload": True,
        },
        "posts": [{"upload_id": "up1", "platform": "tiktok", "video": str(clip), "profile_id": "tt1"}],
    })
    results = sitting_mod.run(sitting, phone, FakeScreen(), journal, chameleon=None, emit=lambda e: None, dry_run=False)
    assert len(results) == 1 and results[0].outcome == POSTED
    assert probes == [False, False, True]


def test_ensure_live_upload_sandwich_backfills_only_when_omitted() -> None:
    """2026-12-08 regression: stale ClipMaker omitting upload_sandwich still gets default pre-browse on live runs."""
    base = {"proto": 1, "job_id": "stale-1", "brand": "Speed", "user": 10, "posts": []}
    s_omitted = sitting_mod.Sitting.from_json(base)
    assert s_omitted.first_pre_browse_minutes == (0.0, 0.0)
    assert sitting_mod.ensure_live_upload_sandwich(s_omitted, base) is True
    assert s_omitted.first_pre_browse_minutes == (3.0, 5.0)
    assert s_omitted.pre_browse_minutes == (2.0, 4.0)
    assert s_omitted.post_stay_minutes == (3.0, 5.0)
    assert s_omitted.pre_browse_max_likes == 2
    assert s_omitted.post_stay_wait_upload is True

    # Explicit opt-out is respected.
    opt_out = {**base, "upload_sandwich": False}
    s_off = sitting_mod.Sitting.from_json(opt_out)
    assert sitting_mod.ensure_live_upload_sandwich(s_off, opt_out) is False
    assert s_off.first_pre_browse_minutes == (0.0, 0.0)

    opt_out_dict = {**base, "upload_sandwich": {"enabled": False}}
    s_off2 = sitting_mod.Sitting.from_json(opt_out_dict)
    assert sitting_mod.ensure_live_upload_sandwich(s_off2, opt_out_dict) is False
    assert s_off2.first_pre_browse_minutes == (0.0, 0.0)

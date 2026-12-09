"""Tests for A1 (P1 + P4): upload progress tracking, file-size timeout scaling, and hold extension."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from robotapp import sitting as sm
from robotapp import upload_watch as uw
from robotapp.fake import FakePhone, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import PostSpec
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.post.tiktok import TIKTOK_US, TikTokPoster
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.sitting import Sitting
from robotapp.ui import Element


def _el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


def _fake_clock():
    now = [0.0]

    def monotonic() -> float:
        return now[0]

    def sleep(s: float) -> None:
        now[0] += s

    return now, SimpleNamespace(monotonic=monotonic, sleep=sleep, time=monotonic)


def test_upload_timeout_scales_with_file_size(tmp_path: Path) -> None:
    small = tmp_path / "small.mp4"
    small.write_bytes(b"\x00" * (2 * 1024 * 1024))
    big = tmp_path / "big.mp4"
    big.write_bytes(b"\x00" * (20 * 1024 * 1024))

    assert uw.upload_timeout_s(None) == 300.0
    assert uw.upload_timeout_s(tmp_path / "missing.mp4") == 300.0
    assert uw.upload_timeout_s(small) == 300.0
    # 20 MB at 25 KB/s floor + 120 s margin = 939.2 s
    assert 900.0 < uw.upload_timeout_s(big) < 1000.0
    assert uw.hard_timeout_s(big) > uw.upload_timeout_s(big)


def test_parse_upload_notifications_distinguishes_active_done_and_user() -> None:
    dump = """
  NotificationRecord(0x1 pkg=com.google.android.youtube user=UserHandle{10} id=1)
    extras={
      android.title=String (Uploading 1 video)
      android.text=String (45% uploaded)
      android.progress=Integer (45)
      android.progressMax=Integer (100)
    }
  NotificationRecord(0x2 pkg=com.google.android.youtube user=UserHandle{12} id=2)
    extras={
      android.title=String (Uploaded to your videos)
      android.text=String (Ready to watch)
    }
"""
    st10 = uw.parse_upload_notifications(dump, YOUTUBE, user=10)
    assert st10.active is True
    assert st10.done is False
    assert st10.progress_pct == 45.0

    st12 = uw.parse_upload_notifications(dump, YOUTUBE, user=12)
    assert st12.active is False
    assert st12.done is True


def test_parse_upload_notifications_active_beats_stale_done() -> None:
    dump = """
  NotificationRecord(0x1 pkg=com.instagram.android user=UserHandle{12} id=1)
    extras={
      android.title=String (Instagram)
      android.text=String (Your reel has been shared)
    }
  NotificationRecord(0x2 pkg=com.instagram.android user=UserHandle{12} id=2)
    extras={
      android.title=String (Instagram)
      android.text=String (Posting...)
      android.progress=Integer (30)
      android.progressMax=Integer (100)
    }
"""
    st = uw.parse_upload_notifications(dump, INSTAGRAM, user=12)
    assert st.active is True
    assert st.done is False
    assert st.progress_pct == 30.0


def test_parse_tx_bytes_prefers_tun_for_vpn_spaces() -> None:
    proc = """
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:   1000       10    0    0    0     0          0         0     1000       10    0    0    0     0       0          0
 wlan0: 500000      400    0    0    0     0          0         0   999999      200    0    0    0     0       0          0
  tun0: 120000      100    0    0    0     0          0         0   250000       80    0    0    0     0       0          0
"""
    assert uw.parse_tx_bytes(proc, prefer_vpn=True) == 250000
    assert uw.parse_tx_bytes(proc, prefer_vpn=False) == 999999


def test_instagram_wait_shared_waits_for_posting_banner_on_home_before_returning(tmp_path: Path, monkeypatch) -> None:
    """P1: Instagram returns to HOME while 'Posting...' is still active; _wait_shared must keep waiting."""
    from robotapp.post import instagram as ig_mod

    now, clock = _fake_clock()
    monkeypatch.setattr(ig_mod, "time", clock)

    reads = [0]

    class _Screen:
        def elements(self):
            reads[0] += 1
            base = [_el("For you"), _el("Your story")]
            if reads[0] <= 4:
                return [*base, _el("Posting... 40%")]
            return base

        def press_back(self):
            pass

        def screenshot(self, path):
            pass

    phone = FakePhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    j.start_job("j1", "post")
    events: list[dict] = []
    poster = InstagramPoster(phone, _Screen(), j, "j1", user=12, emit=events.append)
    poster._wait_shared()
    j.close()

    assert reads[0] >= 5


def test_tiktok_wait_uploaded_waits_for_notification_and_extends_while_bytes_move(tmp_path: Path, monkeypatch) -> None:
    """P1 + P4: active notification blocks finish even on HOME, and moving TX bytes extend past base timeout."""
    from robotapp.post import tiktok as tt_mod

    now, clock = _fake_clock()
    monkeypatch.setattr(tt_mod, "time", clock)

    class _ProgressPhone(FakePhone):
        def __init__(self):
            super().__init__(guard=fake_guard())
            self.tx = 100_000

        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                if now[0] < 340.0:
                    return (
                        "NotificationRecord(0x1 pkg=com.zhiliaoapp.musically user=UserHandle{12} id=9)\n"
                        "  android.title=String (TikTok)\n"
                        f"  android.text=String (Uploading {min(99, int(now[0] / 3.5))}%)\n"
                    )
                return ""
            if "/proc/net/dev" in command:
                if now[0] < 340.0:
                    self.tx += 64 * 1024
                return f"  tun0: 1000 10 0 0 0 0 0 0 {self.tx} 10 0 0 0 0 0 0\n"
            return super().shell(command, timeout=timeout)

    class _HomeScreen:
        def elements(self):
            return [_el("For You"), _el("Following"), _el("Profile")]

        def press_back(self):
            pass

    phone = _ProgressPhone()
    j = Journal(tmp_path / "robot.db")
    j.start_job("j1", "post")
    events: list[dict] = []
    poster = TikTokPoster(phone, _HomeScreen(), j, "j1", package=TIKTOK_US, user=12, emit=events.append)
    poster._wait_uploaded()
    j.close()

    assert now[0] >= 340.0
    assert any(e.get("name") == "upload wait extended" for e in events)
    beats = [e for e in events if e.get("name") == "waiting for upload"]
    assert beats and any(b.get("tx_kb_total", 0) > 0 for b in beats)


def test_youtube_wait_uploaded_waits_until_notification_clears(tmp_path: Path, monkeypatch) -> None:
    from robotapp.post import youtube as yt_mod

    now, clock = _fake_clock()
    monkeypatch.setattr(yt_mod, "time", clock)

    class _YtPhone(FakePhone):
        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                if now[0] < 40.0:
                    return (
                        "NotificationRecord(0x1 pkg=com.google.android.youtube user=UserHandle{12} id=5)\n"
                        "  android.title=String (Uploading 1 video)\n"
                        "  android.text=String (60% uploaded)\n"
                    )
                return (
                    "NotificationRecord(0x1 pkg=com.google.android.youtube user=UserHandle{12} id=5)\n"
                    "  android.title=String (Uploaded to your videos)\n"
                )
            return super().shell(command, timeout=timeout)

    class _HomeScreen:
        def elements(self):
            return [_el("Home"), _el("Shorts"), _el("You")]

    j = Journal(tmp_path / "robot.db")
    j.start_job("j1", "post")
    poster = YouTubePoster(_YtPhone(), _HomeScreen(), j, "j1", user=12)
    poster._wait_uploaded()
    j.close()

    assert now[0] >= 40.0


def test_sitting_hold_extends_while_bytes_move_and_reports_progress(tmp_path: Path) -> None:
    """P4: hold extends past hold_minutes while bytes advance, reports bytes in beats, and releases when done."""
    release = tmp_path / "release"
    s = Sitting.from_json({
        "proto": 1,
        "job_id": "j-hold",
        "brand": "timmy",
        "user": 12,
        "posts": [{"upload_id": "u1", "platform": "instagram", "video": str(tmp_path / "v.mp4")}],
        "hold": {"release_file": str(release), "max_minutes": 1},
    })
    now, clock = _fake_clock()
    events: list[dict] = []
    kb_total = [0.0]

    def progress():
        if now[0] <= 120.0:
            kb_total[0] += 128.0
            return {
                "active": True,
                "done": False,
                "moving": True,
                "progress_pct": min(95.0, round(now[0] / 1.5, 1)),
                "tx_kb_delta": 128.0,
                "tx_kb_total": kb_total[0],
                "detail": "Posting...",
            }
        return {"active": False, "done": True, "moving": False, "tx_kb_delta": 0.0, "tx_kb_total": kb_total[0]}

    def sleep(sec: float) -> None:
        clock.sleep(sec)
        if now[0] >= 120.0:
            release.write_text("ok", encoding="utf-8")

    out = sm.hold(s, events.append, clock=clock.monotonic, sleep=sleep, progress=progress, max_extend_minutes=5.0)
    assert out == "released"
    assert any(e.get("name") == "hold extended" for e in events)
    holding_beats = [e for e in events if e.get("name") == "holding" and "tx_kb_total" in e]
    assert holding_beats and holding_beats[-1]["tx_kb_total"] > 0


def test_tiktok_wait_uploaded_exits_on_sticky_100_percent_despite_feed_acks(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """2026-12-08 regression: sticky 'Uploading... 100%' + small feed ACKs must finish in ~60s, not 36 min."""
    import logging
    from robotapp.post import tiktok as tt_mod

    now, clock = _fake_clock()
    monkeypatch.setattr(tt_mod, "time", clock)

    class _StickyPhone(FakePhone):
        def __init__(self):
            super().__init__(guard=fake_guard())
            self.tx = 500_000

        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                return (
                    "NotificationRecord(0x1 pkg=com.zhiliaoapp.musically user=UserHandle{10} id=9)\n"
                    "  android.title=String (TikTok)\n"
                    "  android.text=String (Uploading... 100%)\n"
                    "  android.progress=Integer (100)\n"
                    "  android.progressMax=Integer (100)\n"
                )
            if "/proc/net/dev" in command:
                # 32 KB feed ACKs per sample (above old 16 KB threshold, below 256 KB real-upload burst).
                self.tx += 32 * 1024
                return f"  tun0: 1000 10 0 0 0 0 0 0 {self.tx} 10 0 0 0 0 0 0\n"
            return super().shell(command, timeout=timeout)

    class _StickyScreen:
        def elements(self):
            return [
                _el("For You"),
                _el("Following"),
                _el("Profile"),
                Element(
                    text="",
                    desc="TikTok notification: Uploading... 100%",
                    bounds=(0, 0, 1080, 100),
                    resource_id="com.android.systemui:id/notification_icon",
                ),
            ]

        def press_back(self):
            pass

    big = tmp_path / "clip.mp4"
    big.write_bytes(b"\x00" * (24 * 1024 * 1024))
    j = Journal(tmp_path / "robot.db")
    j.start_job("j-sticky", "post")
    events: list[dict] = []
    with caplog.at_level(logging.INFO, logger="robotapp"):
        poster = TikTokPoster(_StickyPhone(), _StickyScreen(), j, "j-sticky", package=TIKTOK_US, user=10, emit=events.append)
        poster._wait_uploaded(big)
    j.close()

    assert 55.0 <= now[0] <= 90.0
    assert any("stayed at 100%" in rec.message for rec in caplog.records)
    assert any("waiting for upload" in rec.message for rec in caplog.records)


def test_tiktok_wait_uploaded_enforces_hold_cap_and_must_finish_by_and_logs(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """Upload wait strictly stops at max_upload_wait_s (HOLD_MINUTES) and must_finish_by, logging beats."""
    import logging
    from datetime import datetime, timedelta
    import pytest
    from robotapp.post import tiktok as tt_mod
    from robotapp.window import WIB

    now, clock = _fake_clock()
    monkeypatch.setattr(tt_mod, "time", clock)
    base_dt = datetime(2026, 12, 8, 9, 50, 0, tzinfo=WIB)
    fake_dt = SimpleNamespace(now=lambda tz=None: base_dt + timedelta(seconds=now[0]))
    monkeypatch.setattr(tt_mod, "datetime", fake_dt)
    monkeypatch.setattr(uw, "datetime", fake_dt)

    class _SlowUploadPhone(FakePhone):
        def __init__(self):
            super().__init__(guard=fake_guard())
            self.tx = 100_000

        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                return (
                    "NotificationRecord(0x1 pkg=com.zhiliaoapp.musically user=UserHandle{10} id=9)\n"
                    "  android.title=String (TikTok)\n"
                    "  android.text=String (Uploading 42%)\n"
                )
            if "/proc/net/dev" in command:
                self.tx += 128 * 1024
                return f"  tun0: 1000 10 0 0 0 0 0 0 {self.tx} 10 0 0 0 0 0 0\n"
            return super().shell(command, timeout=timeout)

    class _HomeScreen:
        def elements(self):
            return [_el("For You"), _el("Following"), _el("Profile")]

        def press_back(self):
            pass

    big = tmp_path / "big.mp4"
    big.write_bytes(b"\x00" * (24 * 1024 * 1024))
    j = Journal(tmp_path / "robot.db")
    j.start_job("j-cap", "post")

    # Cap 1: max_upload_wait_s (HOLD_MINUTES) = 120s
    with caplog.at_level(logging.INFO, logger="robotapp"):
        poster = TikTokPoster(
            _SlowUploadPhone(), _HomeScreen(), j, "j-cap", package=TIKTOK_US, user=10,
            max_upload_wait_s=120.0,
        )
        with pytest.raises(RuntimeError, match="hard cap"):
            poster._wait_uploaded(big)
    assert 120.0 <= now[0] <= 125.0
    assert any("tiktok: waiting for upload" in rec.message for rec in caplog.records)
    assert any("hit hard cap" in rec.message for rec in caplog.records)

    # Cap 2: must_finish_by 75s ahead beats a larger max_upload_wait_s
    now[0] = 0.0
    poster2 = TikTokPoster(
        _SlowUploadPhone(), _HomeScreen(), j, "j-cap", package=TIKTOK_US, user=10,
        max_upload_wait_s=600.0,
        must_finish_by=base_dt + timedelta(seconds=75),
    )
    with pytest.raises(RuntimeError, match="hard cap"):
        poster2._wait_uploaded(big)
    j.close()
    assert 75.0 <= now[0] <= 80.0


def test_tiktok_post_never_retries_wait_uploaded_on_timeout(tmp_path: Path, monkeypatch) -> None:
    """2026-12-08 regression: budget=0 on wait for upload so a timed-out wait never doubles to 72 min."""
    from robotapp.fake import FakeScreen

    j = Journal(tmp_path / "robot.db")
    j.start_job("j-noretry", "post")
    phone = FakePhone(guard=fake_guard())
    screen = FakeScreen()
    home_els = [_el("For You"), _el("Following"), _el("Profile"), _el("Create", clickable=True)]
    editor_els = [_el("Edit"), _el("Next", clickable=True)]
    post_els = [_el("Add description"), _el("Post", clickable=True)]
    screen.current = home_els
    poster = TikTokPoster(phone, screen, j, "j-noretry", package=TIKTOK_US, user=10)

    monkeypatch.setattr(poster, "_open", lambda: setattr(screen, "current", home_els))
    monkeypatch.setattr(poster, "_check_and_verify_handle", lambda s: "")
    monkeypatch.setattr(poster, "_pick_to_editor", lambda s: setattr(screen, "current", editor_els))
    monkeypatch.setattr(poster, "_editor_to_post", lambda s: setattr(screen, "current", post_els))
    monkeypatch.setattr(poster, "_write_caption", lambda s: None)
    monkeypatch.setattr(poster, "_ensure_public", lambda: None)
    monkeypatch.setattr(poster, "_find_post", lambda: None)
    monkeypatch.setattr(poster, "_guard_no_prior_publish", lambda *a, **k: None)
    monkeypatch.setattr(poster, "_tap_exact", lambda label: None)

    wait_calls = [0]

    def _fail_wait(video=None):
        wait_calls[0] += 1
        raise RuntimeError("the upload wait hit its hard cap after 1200s")

    monkeypatch.setattr(poster, "_wait_uploaded", _fail_wait)

    spec = PostSpec(upload_id="u-noretry", platform="tiktok", video=tmp_path / "v.mp4", caption="hi")
    res = poster.post(spec)
    j.close()

    assert wait_calls[0] == 1
    assert res.outcome == "unsure_after_post"
    assert "hard cap" in (res.reason or "")


def test_hold_stops_at_must_finish_by_before_hold_minutes(tmp_path: Path, monkeypatch) -> None:
    """hold() stops immediately at must_finish_by even when hold_minutes has not elapsed."""
    from datetime import datetime, timedelta
    from robotapp.window import WIB

    now, clock = _fake_clock()
    base_dt = datetime(2026, 12, 8, 9, 54, 0, tzinfo=WIB)
    monkeypatch.setattr(
        sm,
        "datetime",
        SimpleNamespace(
            now=lambda tz=None: base_dt + timedelta(seconds=now[0]),
            fromisoformat=datetime.fromisoformat,
        ),
    )

    s = Sitting.from_json({
        "proto": 1,
        "job_id": "j-deadline",
        "brand": "Speed",
        "user": 10,
        "must_finish_by": (base_dt + timedelta(seconds=45)).isoformat(),
        "posts": [{"upload_id": "u1", "platform": "tiktok", "video": str(tmp_path / "v.mp4")}],
        "hold": {"release_file": str(tmp_path / "release"), "max_minutes": 20},
    })
    events: list[dict] = []
    out = sm.hold(s, events.append, clock=clock.monotonic, sleep=clock.sleep, beat_s=30.0)
    assert out == "timeout"
    assert 45.0 <= now[0] <= 46.0
    assert events[-1]["name"] == "hold timeout"
    assert events[-1].get("reason") == "must_finish_by"

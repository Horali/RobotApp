"""RED->GREEN Tier B Batch 3 regression tests: H9, H13, H17/H18, H27/H28."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup import nichebench, youtube_route
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YOUTUBE, YouTubeWarmup
from robotapp.window import WIB, LockHeld, OutsideWindow


# ---------------------------------------------------------------------------
# H9: sample_probe_feed catches SessionCutoff("window_cutoff") during pre-loop setup
# ---------------------------------------------------------------------------
def test_h9_sample_probe_feed_catches_window_cutoff_before_loop(monkeypatch) -> None:
    ended = []

    class _PreLoopCutoffDriver:
        def check_environment(self, _els=None):
            raise SessionCutoff("window_cutoff", "deadline hit during pre-loop check")

        def end_item(self):
            ended.append(True)

    worker = SimpleNamespace(
        spec=SimpleNamespace(platform="tiktok", user=11),
        driver=_PreLoopCutoffDriver(),
        screen=SimpleNamespace(size=lambda: (1080, 2400), elements=lambda: []),
        poster=SimpleNamespace(_back_to_feed=lambda: None),
    )
    res = nichebench.CaseResult("live_h9", "tiktok", "feed")
    # Must NOT crash with unhandled SessionCutoff("window_cutoff")!
    nichebench.sample_probe_feed(worker, res, limit=5, require_organic_surface=True)
    assert ended == [True]
    assert res.checkpoints["feed_positions_read"] == 0

    # Non-window cutoffs (e.g. heat) must STILL propagate!
    class _PreLoopHeatDriver(_PreLoopCutoffDriver):
        def check_environment(self, _els=None):
            raise SessionCutoff("heat", "battery >= 45 C")

    worker_heat = SimpleNamespace(
        spec=SimpleNamespace(platform="tiktok", user=11),
        driver=_PreLoopHeatDriver(),
        screen=SimpleNamespace(size=lambda: (1080, 2400), elements=lambda: []),
        poster=SimpleNamespace(_back_to_feed=lambda: None),
    )
    with pytest.raises(SessionCutoff) as exc_h:
        nichebench.sample_probe_feed(worker_heat, nichebench.CaseResult("live_h9h", "tiktok", "feed"), limit=5)
    assert exc_h.value.reason_code == "heat"


# ---------------------------------------------------------------------------
# H13: run_live must NOT create run directories before PhoneLock / WindowGuard
# ---------------------------------------------------------------------------
def test_h13_run_live_does_not_create_orphan_dir_on_lock_held_or_outside_window(tmp_path: Path, monkeypatch) -> None:
    out_root = tmp_path / "runs"
    out_root.mkdir()
    ok_time = datetime(2026, 12, 17, 1, 30, 0, tzinfo=WIB)
    dirs_seen_during_acquire: list[list[Path]] = []

    class _LockedPhoneLock:
        def __init__(self, *a, **kw):
            pass

        def acquire(self, *a, **kw):
            dirs_seen_during_acquire.append(list(out_root.iterdir()))
            raise LockHeld("held by night-dryrun")

        def release(self):
            return True

    monkeypatch.setattr(nichebench, "PhoneLock", _LockedPhoneLock)
    monkeypatch.setattr(nichebench, "check_probe_window", lambda _t: None)

    rep = nichebench.run_live(
        "tiktok",
        minutes=3.0,
        sample_feed=5,
        label="h13lock",
        out_dir=out_root,
        allow_writes=False,
        now=lambda: ok_time,
        sleep=lambda _s: None,
    )
    # Run dir must NOT be created before PhoneLock.acquire() runs; LockHeld writes a populated report.json.
    assert dirs_seen_during_acquire == [[]]
    assert rep["cases"][0]["reason"] == "LockHeld"
    assert (Path(rep["output_dir"]) / "report.json").is_file()

    # OutsideWindow after lock acquisition must leave ZERO directories in out_root!
    out_root_win = tmp_path / "runs_win"
    out_root_win.mkdir()
    calls = [0]

    def _window_second_call(_t):
        calls[0] += 1
        if calls[0] >= 2:
            raise OutsideWindow("posting window started")

    class _FreeLock:
        def __init__(self, *a, **kw):
            self.released = False

        def acquire(self, *a, **kw):
            pass

        def release(self):
            self.released = True
            return True

    monkeypatch.setattr(nichebench, "PhoneLock", _FreeLock)
    monkeypatch.setattr(nichebench, "check_probe_window", _window_second_call)
    with pytest.raises(OutsideWindow):
        nichebench.run_live(
            "tiktok",
            minutes=3.0,
            sample_feed=5,
            label="h13win",
            out_dir=out_root_win,
            allow_writes=False,
            now=lambda: ok_time,
            sleep=lambda _s: None,
        )
    assert list(out_root_win.iterdir()) == [], f"orphan dir created on OutsideWindow: {list(out_root_win.iterdir())}"


# ---------------------------------------------------------------------------
# H17 & H18: youtube_route blank grid with chip/ad, user check, fresh post_page, multi-handle, hyphenated titles
# ---------------------------------------------------------------------------
def test_h18_match_authorized_shorts_shelf_handle_preserves_hyphenated_verified_titles() -> None:
    identities = {
        "hololive": "hololive ホロライブ - VTuber Group",
        "hololiveenglish": "hololive English",
    }
    label = "Best collab clip - hololive ホロライブ - VTuber Group - 1.2M views - play video"
    assert youtube_route._match_authorized_shorts_shelf_handle(label, identities) == "hololive"

    # Lookalike suffix must still be rejected.
    fake = "Best clip - hololive ホロライブ - VTuber Group FanClub - 50K views"
    assert youtube_route._match_authorized_shorts_shelf_handle(fake, identities) is None


def test_h17_blank_litho_grid_ignores_small_chip_and_ad_node_while_rejecting_real_card() -> None:
    base_blank = [
        Element(resource_id="com.google.android.youtube:id/search_query", text="hololive", bounds=(120, 120, 880, 210)),
        Element(resource_id="com.google.android.youtube:id/results", bounds=(0, 320, 1080, 2240)),
        # Blank 2x2 Litho Shorts tiles (left + right columns)
        Element(bounds=(24, 520, 520, 1340), clickable=False, enabled=True),
        Element(bounds=(560, 520, 1056, 1340), clickable=False, enabled=True),
        # Small filter chip + Sponsored banner above tiles inside :id/results
        Element(text="Shorts", bounds=(24, 340, 200, 410), clickable=True, enabled=True),
        Element(text="Sponsored", bounds=(24, 420, 300, 470), clickable=False, enabled=True),
    ]
    assert youtube_route.is_blank_litho_shorts_grid(base_blank, (1080, 2460), expected_query="hololive") is True

    # Adding a real playable clickable card must make it False.
    with_card = base_blank + [
        Element(
            desc="Real Hololive Clip - 10 minutes - 50K views - play video",
            bounds=(24, 1380, 1056, 1980),
            clickable=True,
            enabled=True,
        ),
    ]
    assert youtube_route.is_blank_litho_shorts_grid(with_card, (1080, 2460), expected_query="hololive") is False


def test_h17_recover_checks_android_user_and_multi_handle_bio_and_refreshes_post_page() -> None:
    # 1. Wrong Android user on fore_app() must fail closed with unrelated_app.
    worker_wrong_user = SimpleNamespace(
        spec=SimpleNamespace(user=11),
        phone=SimpleNamespace(fore_app=lambda: (YOUTUBE, 0)),
        screen=SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: []),
        driver=SimpleNamespace(check_environment=lambda _e=None: None),
    )
    res_u = youtube_route.recover_from_blank_shorts_grid(worker_wrong_user, expected_query="hololive")
    assert res_u.ok is False and res_u.reason == "unrelated_app"

    # 2. _verify_exact_channel_handle allows official primary @hololive when bio also mentions @hololiveEnglish!
    channel_page = [
        Element(text="hololive ホロライブ - VTuber Group", bounds=(40, 220, 820, 290)),
        Element(text="@hololive", bounds=(40, 310, 340, 360)),
        Element(text="Sister branch: @hololiveEnglish", bounds=(40, 420, 740, 470)),
        Element(text="Shorts", bounds=(240, 620, 420, 690), clickable=True),
    ]
    worker_ch = SimpleNamespace(
        screen=SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: channel_page),
        _verify_seed_channel=lambda h, _t: h,
        _with_optional_ocr=lambda fn: (fn(channel_page), channel_page, False),
    )
    assert youtube_route._verify_exact_channel_handle(worker_ch, "hololive", "hololive ホロライブ - VTuber Group") == "hololive"

    # But a wrong primary handle (@fakehololive) mentioning @hololive in bio MUST still fail closed!
    wrong_ch_page = [
        Element(text="Fake Channel", bounds=(40, 220, 520, 290)),
        Element(text="@fakehololive", bounds=(40, 310, 420, 360)),
        Element(text="Fan of @hololive", bounds=(40, 420, 540, 470)),
        Element(text="Shorts", bounds=(240, 620, 420, 690), clickable=True),
    ]
    worker_wrong = SimpleNamespace(
        screen=SimpleNamespace(size=lambda: (1080, 2460), elements=lambda: wrong_ch_page),
        _verify_seed_channel=lambda h, _t: h,
        _with_optional_ocr=lambda fn: (fn(wrong_ch_page), wrong_ch_page, False),
    )
    assert youtube_route._verify_exact_channel_handle(worker_wrong, "hololive", "hololive ホロライブ - VTuber Group") is None


# ---------------------------------------------------------------------------
# H27 / H28: TikTok _follow_creator ignores :id/tf5 stat counter, checks env/clock, verifies profile handle
# ---------------------------------------------------------------------------
def test_h27_h28_tiktok_follow_creator_ignores_tf5_stat_checks_env_and_verifies_handle() -> None:
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "h27-tt",
            "brand": "vtubers Clips",
            "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
            "user": 11,
            "profile_id": "p-tt",
            "platform": "tiktok",
            "account_handle": "vtubersclips70",
            "day_index": 3,
            "targets": {"watch_time_s": 30, "follows": 1},
            "test_mode": True,
        }
    )

    # Case 1: Profile has :id/tf5 stat counter "Following" (NOT follow button!) + real clickable "Follow" button.
    class _ProfileScreen:
        def __init__(self, profile_handle: str) -> None:
            self.profile_handle = profile_handle
            self.followed = False
            self.taps: list[str] = []
            self.backs = 0

        def size(self):
            return (1080, 2400)

        def elements(self):
            btn_text = "Following" if self.followed else "Follow"
            return [
                Element(text=f"@{self.profile_handle}", resource_id="com.zhiliaoapp.musically:id/user_id", bounds=(200, 320, 680, 380)),
                Element(text="Following", resource_id="com.zhiliaoapp.musically:id/tf5", bounds=(120, 520, 320, 570), clickable=False),
                Element(text="Followers", resource_id="com.zhiliaoapp.musically:id/tf6", bounds=(400, 520, 620, 570), clickable=False),
                Element(text=btn_text, resource_id="com.zhiliaoapp.musically:id/follow_btn", bounds=(240, 640, 740, 740), clickable=True),
            ]

        def tap(self, el: Element):
            lbl = el.text or el.desc
            self.taps.append(lbl)
            if lbl == "Follow":
                self.followed = True

        def press_back(self):
            self.backs += 1

    feed_els = [
        Element(desc="kosekibijou profile", bounds=(920, 1100, 1060, 1240), clickable=True),
    ]

    # Right profile: must NOT be fooled by :id/tf5 "Following" stat label -> taps Follow -> returns True!
    sc_ok = _ProfileScreen("kosekibijou")
    env_checks = []
    driver_ok = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), sc_ok, lambda _e: None, sleep=lambda _s: None)
    orig_check = driver_ok.check_environment
    driver_ok.check_environment = lambda els=None: (env_checks.append(True), orig_check(els))[1]  # type: ignore[method-assign]
    w_ok = TikTokWarmup(driver_ok)
    w_ok._return_to_foryou = lambda: None  # type: ignore[method-assign]
    assert w_ok._follow_creator(feed_els, 1080, expected_creator="kosekibijou") is True
    assert "Follow" in sc_ok.taps
    assert len(env_checks) >= 1, "_follow_creator must call driver.check_environment()"

    # Wrong profile opened (e.g. avatar shifted to @random_stranger): MUST NOT tap Follow!
    sc_wrong = _ProfileScreen("random_stranger")
    driver_w = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), sc_wrong, lambda _e: None, sleep=lambda _s: None)
    w_wrong = TikTokWarmup(driver_w)
    w_wrong._return_to_foryou = lambda: None  # type: ignore[method-assign]
    assert w_wrong._follow_creator(feed_els, 1080, expected_creator="kosekibijou") is False
    assert "Follow" not in sc_wrong.taps

"""Unit tests for Batch B #5: TikTok seed 10 verified watches per search."""

from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.clip_length import LiveClipLengthTracker
from robotapp.warmup.playback_proof import PlaybackProofObserver
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.seed_steer import Nsf2VerifiedLoopState
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.window import WIB


def _el(suffix: str, bounds: tuple[int, int, int, int] = (0, 0, 100, 100), **kwargs: Any) -> Element:
    return Element(resource_id=f"com.zhiliaoapp.musically:id/{suffix}", bounds=bounds, **kwargs)


def _tt_video_elements(
    author: str,
    caption: str,
    *,
    post_time: str = "4d ago",
    include_seek_bar: bool = True,
    extra: list[Element] | None = None,
) -> list[Element]:
    els = [
        _el("long_press_layout", (0, 0, 1080, 2193), desc="Video"),
        _el("ggb", (888, 1287, 1080, 1467), desc="Like video. 1,015 likes", clickable=True),
        _el("title", (36, 1983, 563, 2049), text=author),
        _el("desc", (36, 2073, 840, 2181), text=caption),
        _el("tv_post_time", (200, 1983, 400, 2030), text=post_time),
        _el("dvc", (36, 1881, 564, 1959), text="volatile auto caption"),
    ]
    if include_seek_bar:
        els.append(_el("video_seek_bar", (0, 2148, 1080, 2232)))
    if extra:
        els.extend(extra)
    return els


class _TtSeedPhone(FakePhone):
    def __init__(self) -> None:
        super().__init__(guard=fake_warmup_guard())

    def current_user(self) -> int:
        return 11

    def fore_app(self) -> tuple[str, int]:
        return ("com.zhiliaoapp.musically", 11)

    def focused_window(self) -> str:
        return "com.zhiliaoapp.musically/com.ss.android.ugc.aweme.splash.SplashActivity"


class _TtSeedScreen(FakeScreen):
    def __init__(self, *, delayed_grid_reads: int = 1, stick_swipe_once: bool = True) -> None:
        super().__init__()
        self.delayed_grid_reads = delayed_grid_reads
        self.stick_swipe_once = stick_swipe_once
        self.profile_reads = 0
        self.state = "creator_profile"
        self.idx = 0
        self.videos: list[list[Element]] = [
            _tt_video_elements(
                "hololive production",
                "# RoDchallenge Post Campaign #hololive",
                include_seek_bar=False,
                extra=[
                    _el("title", (36, 1836, 840, 1905), text="# RoDchallenge Post Campaign.."),
                    _el("rdd", (0, 108, 1080, 2193)),
                ],
            ),
            *[
                _tt_video_elements("hololive production", f"Hololive clip {i} #hololive", post_time=f"{i}d ago")
                for i in range(1, 12)
            ],
        ]

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "creator_profile":
            self.profile_reads += 1
            base = [
                _el("ta5", (36, 382, 382, 427), text="@hololive_official"),
                Element(text="Videos", bounds=(376, 966, 704, 1086), clickable=True, selected=True),
            ]
            if self.profile_reads <= self.delayed_grid_reads:
                return base
            return [
                *base,
                _el("f_g", (0, 1214, 358, 1691), clickable=True),
                _el("f_g", (361, 1214, 719, 1691), clickable=True),
            ]
        if self.state == "player":
            return self.videos[self.idx]
        return []

    def tap(self, element: Element) -> None:
        super().tap(element)
        if element.resource_id.endswith(":id/f_g"):
            self.state = "player"
            self.idx = 0

    def swipe_curve(self, plan: Any) -> None:
        super().swipe_curve(plan)
        if self.state == "player":
            if self.idx == 2 and self.stick_swipe_once:
                self.stick_swipe_once = False
                return
            if self.idx + 1 < len(self.videos):
                self.idx += 1

    def press_back(self) -> None:
        super().press_back()
        if self.state == "player":
            self.state = "creator_profile"


def _make_worker(screen: FakeScreen, clock: SimClock, tmp_path: Path) -> tuple[TikTokWarmup, WarmupSessionDriver, list[dict[str, Any]]]:
    phone = _TtSeedPhone()
    spec = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=600, day_index=1, test_mode=False)
    spec.niche_searches = 1
    events: list[dict[str, Any]] = []
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: base_wall + timedelta(seconds=clock.now()),
        search_ledger_path=tmp_path / "live_search_ledger.json",
    )
    driver.rng.seed(0)
    driver.nsf2_long_session = True  # type: ignore[attr-defined]
    worker = TikTokWarmup(driver)
    worker.app_package = "com.zhiliaoapp.musically"
    driver.app_package = "com.zhiliaoapp.musically"
    return worker, driver, events


def test_extract_meta_filters_repost_and_dvc_and_detects_photo_post(tmp_path: Path) -> None:
    clock = SimClock()
    screen = _TtSeedScreen()
    worker, _, _ = _make_worker(screen, clock, tmp_path)

    photo_els = _tt_video_elements(
        "hololive production",
        "Holo caption #hololive",
        include_seek_bar=False,
        extra=[
            _el("title", (36, 1836, 840, 1905), text="# RoDchallenge Post Campaign.."),
            _el("rdd", (0, 108, 1080, 2193)),
            _el("tv_upvote", (54, 1893, 483, 1941), text="Repost to followers"),
            _el("u99", (54, 1940, 483, 1980), text="Try TikTok template"),
        ],
    )
    assert worker._is_tiktok_photo_post(photo_els) is True

    video_els = _tt_video_elements(
        "hololive production",
        "Real video caption #hololive",
        include_seek_bar=True,
        extra=[
            _el("tv_upvote", (54, 1893, 483, 1941), text="Repost to followers"),
            Element(bounds=(36, 1840, 400, 1900), text="Try TikTok template"),
        ],
    )
    assert worker._is_tiktok_photo_post(video_els) is False
    author, caption = worker._extract_meta(video_els)
    assert author == "hololive production"
    assert "Real video caption #hololive" in caption
    assert "Repost to followers" not in caption
    assert "Try TikTok template" not in caption
    assert "volatile auto caption" not in caption


def test_watch_profile_videos_retries_grid_skips_photo_post_and_reaches_ten(tmp_path: Path) -> None:
    clock = SimClock()
    screen = _TtSeedScreen(delayed_grid_reads=1, stick_swipe_once=True)
    worker, driver, events = _make_worker(screen, clock, tmp_path)
    worker._verified_display_names["hololive_official"] = "hololive production"

    verified_state = Nsf2VerifiedLoopState(driver, target=10)
    watched = worker._watch_profile_videos(
        "hololive_official",
        deadline=clock.now() + 500.0,
        count=10,
        seed=True,
        verified_state=verified_state,
    )

    assert watched == 10
    watch_evs = [e for e in events if e.get("t") == "seed_watch"]
    assert len(watch_evs) == 10
    # Ensure photo post was skipped (never watched as full_watch) and stuck swipe recovered
    assert screen.idx == 10


def test_playback_proof_fires_middle_on_elapsed_wall_clock(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TtSeedScreen()
    phone = _TtSeedPhone()
    _, driver, _ = _make_worker(screen, clock, tmp_path)

    # Distinct frames for start / middle / end
    def _frame_bytes(phase: int) -> bytes:
        img = Image.new("RGB", (300, 500), (20, 20, 20))
        draw = ImageDraw.Draw(img)
        draw.rectangle((40 + phase * 35, 100 + phase * 30, 160 + phase * 35, 280), fill=(240, 240, 240))
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    frame_seq = iter([_frame_bytes(0), _frame_bytes(1), _frame_bytes(2)])
    phone.screencap = lambda path: path.write_bytes(next(frame_seq))  # type: ignore[method-assign]
    observer = PlaybackProofObserver(phone, "tiktok", clock=clock.now, require_live_guards=False, min_gap_s=0.5)

    stages_at_call: list[tuple[str, float]] = []

    def watch_fn(_s: float) -> float:
        # Simulate slow ADB RTT: sleep 2.0 s per chunk, plus 11.0 s extra elapsed per call
        driver.sleep(2.0)
        clock.sleep(11.0)
        driver.sleep(2.0)
        stages_at_call.append(("after_second_sleep", clock.now()))
        return 15.0

    state = {"identity": ("hololive production", "clip"), "ad_detected": False, "real_player": True, "paused_or_loading": False, "player_time_s": None}
    _, verdict, _ = observer.observe_watch(
        driver, watch_fn, 30.0, long_form=False, start_state=state, read_end_state=lambda: state,
    )
    assert verdict.verified is True
    # middle should be captured during watch_fn (around 13-15s), well before end after 15s
    middle_ts = verdict.frame_summaries[1]["ts"]
    end_ts = verdict.frame_summaries[2]["ts"]
    assert 12.0 <= middle_ts <= 15.1
    assert end_ts >= middle_ts


def test_clip_length_tracker_detects_loop_via_crop_history() -> None:
    clock = SimClock(start=0.0)
    frames_by_step: list[Image.Image] = []
    for k in range(5):
        img = Image.new("RGB", (1080, 2460), (25, 25, 25))
        draw = ImageDraw.Draw(img)
        if k == 0:
            draw.rectangle((200, 500, 340, 800), fill=(220, 40, 40))
        elif k in (1, 4):
            # Step 1 (t=3s) and Step 4 (t=12s) share matching loop phase (9.0s loop)
            draw.rectangle((450, 600, 750, 1200), fill=(230, 230, 230))
        elif k == 2:
            draw.rectangle((180, 1000, 480, 1450), fill=(40, 220, 40))
        else:
            draw.ellipse((350, 500, 780, 1100), fill=(40, 120, 240))
        frames_by_step.append(img)

    idx = 0

    class _LoopPhone(FakePhone):
        def screencap_bytes(self) -> bytes:
            nonlocal idx
            buf = BytesIO()
            frames_by_step[min(idx, len(frames_by_step) - 1)].save(buf, format="PNG")
            idx += 1
            return buf.getvalue()

    loop_phone = _LoopPhone(guard=fake_warmup_guard())
    loop_phone.serial = "live:test"
    tracker = LiveClipLengthTracker(
        loop_phone,
        None,
        "tiktok",
        [],
        factor=1.0,
        clock=clock.now,
    )
    res = None
    for t in (0.0, 3.0, 6.0, 9.0, 12.0):
        if t > clock.now():
            clock.sleep(t - clock.now())
        found = tracker.sample(t)
        if found is not None:
            res = found
            break
    assert res == (9.0, "loop")


def test_watch_profile_videos_skips_inline_ad_and_scrolls_page_after_two_watches(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)

    class _AdAndScrollScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.state = "creator_profile"
            self.page = 0
            self.idx = 0
            self.tapped_tiles: list[tuple[int, int, int, int]] = []
            self.page0_videos = [
                _tt_video_elements("hololive production", "Hololive 1 #hololive", post_time="1d ago"),
                _tt_video_elements("hololive production", "Sponsored ad", post_time="1h ago", extra=[
                    Element(text="Sponsored", bounds=(36, 1700, 300, 1740)),
                ]),
                _tt_video_elements("hololive production", "Hololive 2 #hololive", post_time="2d ago"),
                # Loop back to video 0 on 4th swipe -> exits player after 2 watches
                _tt_video_elements("hololive production", "Hololive 1 #hololive", post_time="1d ago"),
            ]
            self.page1_videos = [
                _tt_video_elements("hololive production", f"Hololive P2 {i} #hololive", post_time=f"{i+3}d ago")
                for i in range(4)
            ]

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, *, force_ocr: bool = False) -> list[Element]:
            if self.state == "creator_profile":
                if self.page == 0:
                    return [
                        _el("ta5", (36, 382, 382, 427), text="@hololive_official"),
                        Element(text="Videos", bounds=(376, 966, 704, 1086), clickable=True, selected=True),
                        _el("f_g", (0, 1214, 358, 1691), clickable=True),
                        _el("f_g", (361, 1214, 719, 1691), clickable=True),
                        _el("f_g", (722, 1214, 1080, 1691), clickable=True),
                    ]
                return [
                    Element(text="Videos", bounds=(376, 400, 704, 520), clickable=True, selected=True),
                    _el("f_g", (0, 800, 358, 1280), clickable=True),
                ]
            if self.state == "player":
                vids = self.page0_videos if self.page == 0 else self.page1_videos
                return vids[self.idx]
            return []

        def tap(self, element: Element) -> None:
            super().tap(element)
            if element.resource_id.endswith(":id/f_g"):
                self.tapped_tiles.append(element.bounds)
                self.state = "player"
                self.idx = 0

        def swipe_curve(self, plan: Any) -> None:
            super().swipe_curve(plan)
            if self.state == "player":
                vids = self.page0_videos if self.page == 0 else self.page1_videos
                if self.idx + 1 < len(vids):
                    self.idx += 1
            elif self.state == "creator_profile":
                self.page += 1

        def press_back(self) -> None:
            super().press_back()
            if self.state == "player":
                self.state = "creator_profile"

    screen = _AdAndScrollScreen()
    worker, driver, events = _make_worker(screen, clock, tmp_path)
    worker._verified_display_names["hololive_official"] = "hololive production"
    verified_state = Nsf2VerifiedLoopState(driver, target=5)

    watched = worker._watch_profile_videos(
        "hololive_official", deadline=clock.now() + 500.0, count=5, seed=True, verified_state=verified_state,
    )

    assert watched == 5
    # Should tap tile[0] on page 0, swipe through inline ad + 2nd video, then scroll to page 1 (NOT tap page 0 tile[1] or tile[2])
    assert screen.tapped_tiles == [(0, 1214, 358, 1691), (0, 800, 358, 1280)]


def test_tiktok_vxb_seekbar_resolves_length_without_screencap() -> None:
    clock = SimClock(start=100.0)
    screencaps = 0

    class _NoCapPhone(FakePhone):
        def screencap_bytes(self) -> bytes:
            nonlocal screencaps
            screencaps += 1
            return b""

    class _VxbScreen:
        def __init__(self) -> None:
            self.val = "1396.0"

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self) -> list[Element]:
            return [
                _el("video_seek_bar", (0, 2148, 1080, 2232)),
                _el("vxb", (36, 2148, 1044, 2232), text=self.val),
            ]

    phone = _NoCapPhone(guard=fake_warmup_guard())
    phone.serial = "live:test"
    screen = _VxbScreen()
    init_els = [
        _el("video_seek_bar", (0, 2148, 1080, 2232)),
        _el("vxb", (36, 2148, 1044, 2232), text="558.0"),
    ]
    tracker = LiveClipLengthTracker(phone, screen, "tiktok", init_els, factor=0.85, clock=clock.now)
    assert tracker.sample(0.0, allow_screen_read=False) is None
    clock.sleep(2.9)
    found = tracker.sample(2.9, allow_screen_read=True)
    assert found is not None
    est_s, src = found
    assert src == "progress_bar"
    assert 33.5 <= est_s <= 35.5
    assert screencaps == 0
    assert tracker.is_active() is False


def test_tiktok_short_clip_without_vxb_uses_short_live_estimate(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = FakeScreen()
    worker, driver, _ = _make_worker(screen, clock, tmp_path)
    driver.spec.test_mode = False
    driver.phone.serial = "live:test"
    els = [
        _el("video_seek_bar", (0, 2148, 1080, 2232)),
        _el("desc", (36, 2000, 840, 2100), text="#hololive short dance"),
    ]
    spent, full = driver.watch_niche_item(els, limit_s=120.0, min_watch_s=3.0)
    assert full is True
    assert 15.0 <= spent <= 29.0
    assert driver.items_log[-1]["est_len_s"] == 22.0


def test_tiktok_is_ad_or_live_detects_exact_ad_badge() -> None:
    ad_els = _tt_video_elements("regan aliyah", "every creative side needs a @Fanta", post_time="6d ago", extra=[
        _el("igz", (36, 2060, 120, 2100), text="Ad"),
    ])
    normal_els = _tt_video_elements("hololive production", "We had a great time #hololive", post_time="1d ago")
    assert TikTokWarmup._is_ad_or_live(ad_els) is True
    assert TikTokWarmup._is_ad_or_live(normal_els) is False




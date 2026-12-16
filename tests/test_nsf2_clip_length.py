"""Unit tests for adaptive clip length detection and 70-130% niche watch timing."""

from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.clip_length import LiveClipLengthTracker, measure_bar_fraction, parse_ui_clip_len_s
from robotapp.warmup.plan import estimate_clip_len_s
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeLengthPhone(FakePhone):
    def __init__(self, frames: list[bytes]) -> None:
        super().__init__(guard=fake_warmup_guard())
        self.serial = "live-mock:5555"
        self._frames = list(frames)
        self._idx = 0

    def screencap_bytes(self, timeout: int = 30) -> bytes:
        del timeout
        data = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        return data


class _FakeIgScreen:
    def __init__(self, element_seq: list[list[Element]]) -> None:
        self._seq = list(element_seq)
        self._idx = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self) -> list[Element]:
        els = self._seq[min(self._idx, len(self._seq) - 1)]
        self._idx += 1
        return els

    def detach(self) -> None:
        self.detached = True


def test_watch_niche_item_skips_detach_when_tracker_active_and_caps_ig_screencaps() -> None:
    clock = SimClock(start=10.0)
    static_dark = _png_bytes(Image.new("RGB", (1080, 2460), (15, 15, 15)))
    cap_calls = 0

    class _CountingPhone(_FakeLengthPhone):
        def screencap_bytes(self, timeout: int = 30) -> bytes:
            nonlocal cap_calls
            cap_calls += 1
            return super().screencap_bytes(timeout=timeout)

    phone = _CountingPhone([static_dark] * 8)
    init_els = [Element(text="1000.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))]
    seq_els = [
        [Element(text="4500.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
        [Element(text="8000.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
        [Element(text="11500.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
        [Element(text="15000.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
    ]
    screen = _FakeIgScreen(seq_els)
    screen.detached = False
    spec = build_vtubers_spec("instagram", watch_time_s=600)
    driver = WarmupSessionDriver(
        spec, phone, screen, lambda _ev: None, clock=clock.now, sleep=clock.sleep, rng=random.Random(1),
    )
    spent, _ = driver.watch_niche_item(init_els, limit_s=20.0)
    assert spent >= 10.0
    assert screen.detached is False
    assert cap_calls <= 2


def test_parse_ui_clip_len_s_words_and_pair() -> None:
    assert parse_ui_clip_len_s(["0 minutes 0 seconds of 0 minutes 17 seconds"]) == 17.0
    assert parse_ui_clip_len_s(["1 minute, 2 seconds of 1 minute, 30 seconds"]) == 90.0
    assert parse_ui_clip_len_s(["5 seconds of 14 seconds"]) == 14.0
    assert parse_ui_clip_len_s(["0:12 / 0:45"]) == 45.0
    assert parse_ui_clip_len_s(["0 minutes 0 seconds of 0 minutes 0 seconds"]) is None
    assert parse_ui_clip_len_s(["3 of 10 videos"]) is None
    assert estimate_clip_len_s(["0 minutes 0 seconds of 0 minutes 17 seconds"], "youtube") == (17.0, "ui")


def test_measure_bar_fraction_detects_bright_fill_on_dark_track() -> None:
    img = Image.new("RGB", (1080, 2460), (20, 20, 20))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 2236, 1080, 2246), fill=(40, 40, 40))
    draw.rectangle((0, 2238, 377, 2242), fill=(245, 245, 245))
    hit = measure_bar_fraction(img, (0, 2226, 1080, 2256))
    assert hit is not None
    row_y, frac = hit
    assert 10 <= row_y <= 20
    assert abs(frac - (378 / 1080)) < 0.01


def test_live_clip_length_tracker_ig_scrubber_wrap_and_visual_loop() -> None:
    clock = SimClock(start=100.0)
    static_dark = _png_bytes(Image.new("RGB", (1080, 2460), (15, 15, 15)))
    phone = _FakeLengthPhone([static_dark] * 5)
    init_els = [Element(text="2000.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))]
    seq_els = [
        [Element(text="6000.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
        [Element(text="10000.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
        [Element(text="1500.0", desc="Seekbar", resource_id="com.instagram.android:id/scrubber", bounds=(0, 2226, 1080, 2256))],
    ]
    screen = _FakeIgScreen(seq_els)
    tracker = LiveClipLengthTracker(phone, screen, "instagram", init_els, factor=1.1, clock=clock.now)
    assert tracker.sample(0.0, allow_screen_read=False) is None
    clock.sleep(4.0)
    assert tracker.sample(4.0) is None
    clock.sleep(4.0)
    assert tracker.sample(8.0) is None
    clock.sleep(4.0)
    found = tracker.sample(12.0)
    assert found == (12.5, "loop")

    # Visual replay loop check without scrubber
    img0 = Image.new("RGB", (400, 800), (20, 20, 20))
    ImageDraw.Draw(img0).rectangle((60, 150, 280, 480), fill=(230, 230, 230))
    img_mid = Image.new("RGB", (400, 800), (235, 235, 235))
    ImageDraw.Draw(img_mid).rectangle((80, 200, 260, 400), fill=(15, 15, 15))
    v_clock = SimClock(start=200.0)
    v_phone = _FakeLengthPhone([_png_bytes(img0), _png_bytes(img_mid), _png_bytes(img0)])
    v_screen = _FakeIgScreen([])
    v_tracker = LiveClipLengthTracker(v_phone, v_screen, "tiktok", [], factor=1.0, clock=v_clock.now)
    assert v_tracker.sample(0.0, allow_screen_read=False) is None
    v_clock.sleep(5.0)
    assert v_tracker.sample(5.0) is None
    v_clock.sleep(5.5)
    assert v_tracker.sample(10.5) == (10.5, "loop")


def test_watch_niche_item_random_70_to_130_percent() -> None:
    watched_durations: list[float] = []
    for seed in range(12):
        clock = SimClock(start=50.0)
        phone = FakePhone(guard=fake_warmup_guard())
        screen = _FakeIgScreen([])
        spec = build_vtubers_spec("youtube", watch_time_s=600)
        driver = WarmupSessionDriver(
            spec, phone, screen, lambda _ev: None, clock=clock.now, sleep=clock.sleep, rng=random.Random(seed),
        )
        els = [Element(desc="0 minutes 0 seconds of 0 minutes 20 seconds", bounds=(0, 1979, 1080, 2123))]
        spent, full = driver.watch_niche_item(els)
        assert full is True
        assert 14.0 <= spent <= 26.0
        assert driver.items_log[-1]["len_src"] == "ui"
        assert driver.items_log[-1]["est_len_s"] == 20.0
        watched_durations.append(round(spent, 2))
    assert len(set(watched_durations)) >= 6


def test_tiktok_vxb_resets_baseline_on_wrap_instead_of_inflating_length() -> None:
    clock = SimClock(start=100.0)
    phone = _FakeLengthPhone([])
    init_els = [
        Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
        Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="915.0", bounds=(36, 2148, 1044, 2232)),
    ]
    seq_els = [
        # Long gap (>15s) where the clip looped around and landed at 384.0 (< 915.0)
        [
            Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
            Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="384.0", bounds=(36, 2148, 1044, 2232)),
        ],
        # 5.0 s later, seekbar advanced by +2135 (21.35% of clip -> ~23.4 s clip, NOT 161.6 s!)
        [
            Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
            Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="2519.0", bounds=(36, 2148, 1044, 2232)),
        ],
    ]
    screen = _FakeIgScreen(seq_els)
    tracker = LiveClipLengthTracker(phone, screen, "tiktok", init_els, factor=1.0, clock=clock.now)
    clock.sleep(21.0)
    assert tracker.sample(21.0) is None
    clock.sleep(5.0)
    found = tracker.sample(26.0)
    assert found is not None
    est_s, src = found
    assert src == "progress_bar"
    assert 20.0 <= est_s <= 27.0


def test_tiktok_vxb_ignores_zero_buffer_and_low_restart_drop() -> None:
    clock = SimClock(start=100.0)
    phone = _FakeLengthPhone([])
    init_els = [
        Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
        Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="0.0", bounds=(36, 2148, 1044, 2232)),
    ]
    seq_els = [
        # M-C10-1: buffering at 0.0 -> 915.0 must NOT compute dv from 0.0
        [
            Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
            Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="915.0", bounds=(36, 2148, 1044, 2232)),
        ],
        # M-C10-2: player restart 915.0 -> 50.0 (< 4000) must NOT resolve as a 5s "loop"
        [
            Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
            Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="50.0", bounds=(36, 2148, 1044, 2232)),
        ],
        # Clean monotonic playback: 50.0 -> 2050.0 in 4.0s -> 20.0s clip
        [
            Element(resource_id="com.zhiliaoapp.musically:id/video_seek_bar", bounds=(0, 2148, 1080, 2232)),
            Element(resource_id="com.zhiliaoapp.musically:id/vxb", text="2050.0", bounds=(36, 2148, 1044, 2232)),
        ],
    ]
    screen = _FakeIgScreen(seq_els)
    tracker = LiveClipLengthTracker(phone, screen, "tiktok", init_els, factor=1.0, clock=clock.now)
    clock.sleep(3.0)
    assert tracker.sample(3.0) is None
    clock.sleep(3.0)
    assert tracker.sample(6.0) is None
    clock.sleep(4.0)
    found = tracker.sample(10.0)
    assert found == (20.0, "progress_bar")



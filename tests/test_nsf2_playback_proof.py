"""Offline tests for NSF2 positive playback proof and per-search yield integration."""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from robotapp.ui import Element
from robotapp.warmup import nichebench as bench
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.playback_proof import (
    PlaybackProofObserver,
    analyze_crop_image,
    capture_central_crop,
    crop_box_for,
    evaluate_playback_proof,
    extract_player_time_s,
    is_paused_or_loading,
)
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.search_budget import record_live_search


# ---------------------------------------------------------------------------
# Synthetic frame generators (1080x2460 portrait phone frames)
# ---------------------------------------------------------------------------

def _make_scene_frame(phase: int, *, width: int = 360, height: int = 820, banner_text: str = "SECRET_NOTIF") -> Image.Image:
    """Create a textured multi-region scene that moves smoothly across the whole video area."""
    img = Image.new("RGB", (width, height), (20, 24, 34))
    draw = ImageDraw.Draw(img)
    # Top status bar (must be cropped out)
    draw.rectangle((0, 0, width, int(height * 0.08)), fill=(255, 255, 255))
    draw.text((10, 8), banner_text, fill=(0, 0, 0))
    # Moving textured video content across the entire frame (works for short-form and YT long-form)
    shift_x = (phase * 37) % width
    shift_y = (phase * 43) % height
    for row in range(12):
        for col in range(8):
            x = (col * 48 + shift_x) % width
            y = (row * 68 + shift_y) % height
            r = (40 + (row * 29 + phase * 53) % 190)
            g = (50 + (col * 37 + phase * 71) % 180)
            b = (60 + ((row + col) * 23 + phase * 41) % 170)
            draw.rectangle((x, y, min(width, x + 34), min(height, y + 48)), fill=(r, g, b))
    # Moving diagonal shapes to guarantee broad spatial motion
    for k in range(6):
        cx = int(((k * 67 + phase * 59) % (width - 40)) + 20)
        cy = int(((k * 113 + phase * 83) % (height - 40)) + 20)
        draw.ellipse((cx - 28, cy - 28, cx + 28, cy + 28), fill=(240, 120 + (k * 20) % 120, 90))
    return img


def _make_blank_frame(*, width: int = 360, height: int = 820, color=(12, 12, 12)) -> Image.Image:
    return Image.new("RGB", (width, height), color)


def _make_spinner_frame(base: Image.Image, angle_step: int) -> Image.Image:
    """Copy a static scene and animate ONLY a small centered loading spinner inside the crop."""
    img = base.copy()
    draw = ImageDraw.Draw(img)
    w, h = img.size
    x1, y1, x2, y2 = crop_box_for("instagram", w, h, long_form=False)
    cx = (x1 + x2) // 2
    cy = (y1 + y2) // 2
    r = min(x2 - x1, y2 - y1) // 10
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(25, 25, 25))
    start_deg = (angle_step * 90) % 360
    draw.pieslice((cx - r, cy - r, cx + r, cy + r), start=start_deg, end=start_deg + 90, fill=(245, 245, 245))
    return img


def _make_caption_overlay_frame(base: Image.Image, step: int) -> Image.Image:
    """Copy a static scene and change ONLY a bottom caption/subtitle band inside the crop."""
    img = base.copy()
    draw = ImageDraw.Draw(img)
    w, h = img.size
    x1, y1, x2, y2 = crop_box_for("tiktok", w, h, long_form=False)
    crop_h = y2 - y1
    band_top = y2 - int(crop_h * 0.16)
    fill = (240, 240, 240) if step % 2 == 0 else (20, 20, 20)
    stripe = (30, 30, 30) if step % 2 == 0 else (235, 235, 235)
    draw.rectangle((x1, band_top, x2, y2), fill=fill)
    for idx in range(x1 + 8, x2 - 8, 22):
        draw.rectangle((idx, band_top + 6, idx + 12, y2 - 6), fill=stripe)
    return img


def _make_edge_chrome_frame(base: Image.Image, step: int) -> Image.Image:
    """Copy a static scene and animate ONLY a narrow right-edge vertical strip inside the crop."""
    img = base.copy()
    draw = ImageDraw.Draw(img)
    w, h = img.size
    x1, y1, x2, y2 = crop_box_for("tiktok", w, h, long_form=False)
    crop_w = x2 - x1
    strip_left = x2 - int(crop_w * 0.14)
    color = (250, 40, 120) if step % 2 == 0 else (20, 220, 250)
    draw.rectangle((strip_left, y1, x2, y2), fill=color)
    return img


# ---------------------------------------------------------------------------
# Player UI element fixtures per app
# ---------------------------------------------------------------------------

def _ig_player_elements(author: str = "kureijiollie", caption: str = "hololive karaoke clip", *, paused: bool = False, ad: bool = False) -> list[Element]:
    els = [
        Element(resource_id="com.instagram.android:id/clips_video_container", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.instagram.android:id/clips_author_username", text=author, bounds=(40, 1850, 500, 1910)),
        Element(resource_id="com.instagram.android:id/clips_caption_text", text=caption, bounds=(40, 1920, 880, 2020)),
        Element(resource_id="com.instagram.android:id/like_button", desc="Like", bounds=(940, 1500, 1040, 1600)),
        Element(desc="Play" if paused else "Pause", bounds=(480, 1100, 600, 1220)),
    ]
    if ad:
        els.append(Element(text="Sponsored", bounds=(40, 1800, 240, 1840)))
    return els


def _tt_player_elements(author: str = "hololive_official", caption: str = "hololive vtuber dance", *, post_time: str = "2d ago", music: str = "original sound - hololive") -> list[Element]:
    return [
        Element(resource_id="com.zhiliaoapp.musically:id/player_view", desc="Video", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.zhiliaoapp.musically:id/title", text=f"@{author}", bounds=(40, 1850, 500, 1910)),
        Element(resource_id="com.zhiliaoapp.musically:id/desc", text=caption, bounds=(40, 1920, 880, 2020)),
        Element(resource_id="com.zhiliaoapp.musically:id/tv_post_time", text=post_time, bounds=(510, 1850, 660, 1910)),
        Element(resource_id="com.zhiliaoapp.musically:id/ptm", text=music, bounds=(40, 2040, 700, 2090)),
        Element(desc="Like video. 12K likes", bounds=(940, 1450, 1040, 1550)),
        Element(desc="Read or add comments. 300 comments", bounds=(940, 1600, 1040, 1700)),
    ]


def _yt_shorts_elements(author: str = "hololive", caption: str = "hololive shorts highlight", *, time_text: str = "") -> list[Element]:
    els = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_player", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.google.android.youtube:id/reel_player_overlay_root", bounds=(0, 0, 1080, 2460)),
        Element(resource_id="com.google.android.youtube:id/reel_time_bar", text=time_text, bounds=(0, 2240, 1080, 2260)),
        Element(resource_id="com.google.android.youtube:id/reel_play_pause_button", desc="Pause video", enabled=True, bounds=(480, 1100, 600, 1220)),
        Element(desc=f"Go to channel @{author}", text=f"@{author}", bounds=(40, 1880, 500, 1940)),
        Element(resource_id="com.google.android.youtube:id/reel_main_title", text=caption, bounds=(40, 1960, 880, 2050)),
        Element(desc="like this video along with 4,000 other people", bounds=(940, 1500, 1040, 1600)),
        Element(desc="Remix this Short", bounds=(940, 1700, 1040, 1800)),
    ]
    return els


def _yt_long_elements(author: str = "hololive", caption: str = "hololive concert stage", *, time_text: str = "0:04 / 5:20") -> list[Element]:
    return [
        Element(resource_id="com.google.android.youtube:id/play_pause_button", desc="Pause video", enabled=True, bounds=(480, 300, 600, 420)),
        Element(resource_id="com.google.android.youtube:id/time_bar_current_time", text=time_text, bounds=(40, 640, 260, 680)),
        Element(text=caption, bounds=(40, 720, 980, 790)),
        Element(text=f"@{author}", bounds=(40, 820, 420, 870)),
    ]


class _FakeScreencapPhone:
    """Offline phone stub that serves predetermined PIL frames through guarded screencap."""

    def __init__(self, frames: list[Image.Image | Exception | None]):
        self._frames = list(frames)
        self.calls = 0
        self.guard_checks = 0
        self.serial = "fake:5555"

    def battery(self):
        return SimpleNamespace(temperature_c=35.0, level=88)

    def screencap(self, local: Path) -> None:
        self.guard_checks += 1
        self.calls += 1
        if not self._frames:
            raise RuntimeError("no more frames")
        item = self._frames.pop(0)
        if isinstance(item, Exception):
            raise item
        if item is None:
            local.write_bytes(b"")
            return
        local.parent.mkdir(parents=True, exist_ok=True)
        item.save(local, format="PNG")


class _StubWorker:
    """Minimal worker exposing platform metadata extractors for WatchEvidence offline tests."""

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

    def _extract_shorts_meta(self, elements: list[Element]) -> tuple[str, str]:
        author = next((e.text for e in elements if e.text.startswith("@")), "")
        caption = next((e.text for e in elements if e.resource_id.endswith(":id/reel_main_title")), "")
        return author, caption

    def _extract_watch_meta(self, elements: list[Element]) -> tuple[str, str]:
        author = next((e.text for e in elements if e.text.startswith("@")), "")
        caption = next((e.text for e in elements if e.text and not e.text.startswith("@") and "/" not in e.text), "")
        return caption, author


class _SequenceScreen:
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


# ---------------------------------------------------------------------------
# 1. Unit tests: crop privacy, positive motion, and negative rejection cases
# ---------------------------------------------------------------------------

def test_capture_central_crop_excludes_status_bar_and_deletes_raw_file(tmp_path):
    phone = _FakeScreencapPhone([_make_scene_frame(1, banner_text="OTP_123456")])
    save_path = tmp_path / "crops" / "watch-001-start.png"
    frame, err = capture_central_crop(
        phone,
        "instagram",
        stage="start",
        ts=1.0,
        long_form=False,
        save_path=save_path,
        rel_root=tmp_path,
    )
    assert err == ""
    assert frame is not None and frame.non_blank is True
    assert frame.crop_path == "crops/watch-001-start.png"
    assert save_path.is_file()
    with Image.open(save_path) as saved:
        assert saved.size == (160, 160)
    # Only the cropped thumbnail exists under tmp_path (never a full-size raw screenshot).
    assert list(tmp_path.rglob("*.png")) == [save_path]


@pytest.mark.parametrize("app,long_form", [
    ("instagram", False),
    ("tiktok", False),
    ("youtube", False),
    ("youtube", True),
])
def test_positive_moving_frames_verified_across_all_apps(app, long_form):
    phone = _FakeScreencapPhone([_make_scene_frame(1), _make_scene_frame(2), _make_scene_frame(3)])
    frames = []
    for idx, (stage, ts) in enumerate((("start", 10.0), ("middle", 14.0), ("end", 18.0))):
        f, err = capture_central_crop(phone, app, stage=stage, ts=ts, long_form=long_form)
        assert err == "" and f is not None
        frames.append(f)

    verdict = evaluate_playback_proof(
        app=app,
        long_form=long_form,
        start_identity=("hololive", "hololive clip"),
        middle_identity=("hololive", "hololive clip"),
        end_identity=("hololive", "hololive clip"),
        frames=frames,
        start_time_s=2.0 if long_form else None,
        end_time_s=10.0 if long_form else None,
    )
    assert verdict.verified is True
    assert verdict.reason == "verified_motion_and_identity"
    assert len(verdict.pairs) == 2
    assert all(p["passed"] for p in verdict.pairs)
    if long_form:
        assert verdict.time_advanced is True


def test_negative_static_frames_rejected():
    static = _make_scene_frame(1)
    phone = _FakeScreencapPhone([static, static.copy(), static.copy()])
    frames = [capture_central_crop(phone, "instagram", stage=s, ts=t)[0] for s, t in (("start", 0.0), ("middle", 5.0), ("end", 10.0))]
    verdict = evaluate_playback_proof(
        app="instagram",
        long_form=False,
        start_identity=("kureijiollie", "hololive karaoke"),
        middle_identity=("kureijiollie", "hololive karaoke"),
        end_identity=("kureijiollie", "hololive karaoke"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.reason == "static_frames"


def test_negative_blank_frame_rejected():
    phone = _FakeScreencapPhone([_make_scene_frame(1), _make_blank_frame(), _make_scene_frame(3)])
    frames = [capture_central_crop(phone, "tiktok", stage=s, ts=t)[0] for s, t in (("start", 0.0), ("middle", 5.0), ("end", 10.0))]
    verdict = evaluate_playback_proof(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "hololive clip"),
        middle_identity=("hololive_official", "hololive clip"),
        end_identity=("hololive_official", "hololive clip"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.reason == "blank_frame"


def test_negative_spinner_on_static_background_rejected():
    base = _make_scene_frame(1)
    phone = _FakeScreencapPhone([
        _make_spinner_frame(base, 0),
        _make_spinner_frame(base, 1),
        _make_spinner_frame(base, 2),
    ])
    frames = [capture_central_crop(phone, "instagram", stage=s, ts=t)[0] for s, t in (("start", 0.0), ("middle", 4.0), ("end", 8.0))]
    verdict = evaluate_playback_proof(
        app="instagram",
        long_form=False,
        start_identity=("kureijiollie", "hololive clip"),
        middle_identity=("kureijiollie", "hololive clip"),
        end_identity=("kureijiollie", "hololive clip"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.reason in {"static_frames", "spinner_or_localized_motion", "overlay_band_motion", "edge_chrome_motion"}


def test_negative_caption_overlay_band_on_static_video_rejected():
    base = _make_scene_frame(2)
    phone = _FakeScreencapPhone([
        _make_caption_overlay_frame(base, 0),
        _make_caption_overlay_frame(base, 1),
        _make_caption_overlay_frame(base, 2),
    ])
    frames = [capture_central_crop(phone, "tiktok", stage=s, ts=t)[0] for s, t in (("start", 0.0), ("middle", 4.0), ("end", 8.0))]
    verdict = evaluate_playback_proof(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "hololive subtitle clip"),
        middle_identity=("hololive_official", "hololive subtitle clip"),
        end_identity=("hololive_official", "hololive subtitle clip"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.reason == "overlay_band_motion"


def test_negative_edge_chrome_strip_rejected():
    base = _make_scene_frame(2)
    phone = _FakeScreencapPhone([
        _make_edge_chrome_frame(base, 0),
        _make_edge_chrome_frame(base, 1),
        _make_edge_chrome_frame(base, 2),
    ])
    frames = [capture_central_crop(phone, "tiktok", stage=s, ts=t)[0] for s, t in (("start", 0.0), ("middle", 4.0), ("end", 8.0))]
    verdict = evaluate_playback_proof(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "hololive disc clip"),
        middle_identity=("hololive_official", "hololive disc clip"),
        end_identity=("hololive_official", "hololive disc clip"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.reason in {"edge_chrome_motion", "static_frames"}


def test_negative_paused_ad_identity_change_and_stalled_time_rejected():
    frames = [
        analyze_crop_image(_make_scene_frame(1), stage="start", ts=0.0),
        analyze_crop_image(_make_scene_frame(2), stage="middle", ts=5.0),
        analyze_crop_image(_make_scene_frame(3), stage="end", ts=10.0),
    ]
    assert is_paused_or_loading("instagram", _ig_player_elements(paused=True)) is True
    assert extract_player_time_s(_yt_long_elements(time_text="1:05 / 5:20")) == 65.0

    v_pause = evaluate_playback_proof(
        app="instagram", long_form=False, start_identity=("a", "b"), middle_identity=("a", "b"), end_identity=("a", "b"),
        frames=frames, paused_or_loading=True,
    )
    assert not v_pause.verified and v_pause.reason == "paused_or_loading"

    v_ad = evaluate_playback_proof(
        app="instagram", long_form=False, start_identity=("a", "b"), middle_identity=("a", "b"), end_identity=("a", "b"),
        frames=frames, ad_detected=True,
    )
    assert not v_ad.verified and v_ad.reason == "ad_detected"

    v_change = evaluate_playback_proof(
        app="instagram", long_form=False, start_identity=("a", "clip 1"), middle_identity=("a", "clip 1"), end_identity=("a", "clip 2"),
        frames=frames,
    )
    assert not v_change.verified and v_change.reason == "identity_changed"

    v_stall = evaluate_playback_proof(
        app="youtube", long_form=True, start_identity=("hololive", "concert"), middle_identity=("hololive", "concert"), end_identity=("hololive", "concert"),
        frames=frames, start_time_s=12.0, end_time_s=12.0,
    )
    assert not v_stall.verified and v_stall.reason == "player_time_stalled"


# ---------------------------------------------------------------------------
# 2. WatchEvidence integration: search reservation, duplicates, partial,
#    wrong creator, skipped evidence, and tools.nsf2_metrics.score
# ---------------------------------------------------------------------------

def test_watch_evidence_counts_search_reservation_before_watches_without_double_count(tmp_path):
    clock = SimClock()
    ledger = tmp_path / "live_search_ledger.json"
    # 3 distinct verified videos (3 frames each = 9 frames)
    frames = [_make_scene_frame(i) for i in range(1, 10)]
    phone = _FakeScreencapPhone(frames)
    screen = _SequenceScreen([
        _ig_player_elements("kureijiollie", "hololive clip one"),
        _ig_player_elements("kureijiollie", "hololive clip one"),
        _ig_player_elements("kureijiollie", "hololive clip one"),
        _ig_player_elements("kureijiollie", "hololive clip two"),
        _ig_player_elements("kureijiollie", "hololive clip two"),
        _ig_player_elements("kureijiollie", "hololive clip two"),
        _ig_player_elements("kureijiollie", "hololive clip three"),
        _ig_player_elements("kureijiollie", "hololive clip three"),
        _ig_player_elements("kureijiollie", "hololive clip three"),
    ])
    sleep_calls = []

    def guarded_sleep(s: float) -> None:
        sleep_calls.append(s)
        clock.sleep(s)

    spec = build_vtubers_spec("instagram")
    driver = WarmupSessionDriver(
        spec, phone, screen, lambda _ev: None,
        search_ledger_path=ledger, clock=clock.now, sleep=guarded_sleep,
        wall_clock=lambda: datetime(2026, 12, 15, 3, 0, tzinfo=bench.WIB),
    )
    driver.rng.seed(0)
    worker = _StubWorker("instagram", driver)
    watch = bench.WatchEvidence(worker, require_playback_proof=True, evidence_dir=tmp_path)

    # Search reservation happens in ledger BEFORE any watch (just like reserve_live_search)
    record_live_search("instagram", "kureiji ollie", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "kureijiollie", "actual": "kureijiollie"})

    for _ in range(3):
        driver.begin_item("niche", est_len_s=10.0)
        driver.watch_slice_loop(10.0)
        driver.emit({"t": "seed_watch", "app": "instagram", "handle": "kureijiollie", "kind": "reel", "full_watch": True})

    # Runner emits search event AFTER watches (must NOT count a second search!)
    driver.emit_search("kureiji ollie", ok=True)

    result = bench.CaseResult("live_ig_test", "instagram", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert result.passed is True
    assert result.verified_seeds == 3
    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 3
    assert metrics["niche_watches_per_search"] == 3.0
    assert metrics["pre_search_niche_watches"] == 0
    assert len(metrics["per_search_buckets"]) == 1
    assert metrics["per_search_buckets"][0]["niche_watches"] == 3
    assert len(metrics["per_search_buckets"][0]["video_ids"]) == 3
    assert sum(sleep_calls) == pytest.approx(30.0)
    assert phone.guard_checks == 9


def test_watch_evidence_rejects_partial_wrong_creator_skipped_and_duplicate_watches(tmp_path):
    clock = SimClock()
    ledger = tmp_path / "live_search_ledger.json"
    # Watch 1: valid full watch (3 frames)
    # Watch 2: duplicate of Watch 1 (3 frames)
    # Watch 3: partial watch (full_watch=False, 3 frames)
    # Watch 4: wrong creator (unallowlisted handle, 3 frames)
    # Watch 5: skipped screencap (raises error -> 0 frames)
    frames: list[Image.Image | Exception] = (
        [_make_scene_frame(1), _make_scene_frame(2), _make_scene_frame(3)]
        + [_make_scene_frame(4), _make_scene_frame(5), _make_scene_frame(6)]
        + [_make_scene_frame(7), _make_scene_frame(8), _make_scene_frame(9)]
        + [_make_scene_frame(10), _make_scene_frame(11), _make_scene_frame(12)]
        + [RuntimeError("screencap failed"), RuntimeError("screencap failed"), RuntimeError("screencap failed")]
    )
    phone = _FakeScreencapPhone(frames)
    screen = _SequenceScreen([
        # Watch 1 (valid)
        _tt_player_elements("hololive_official", "hololive dance 1", post_time="1d"),
        _tt_player_elements("hololive_official", "hololive dance 1", post_time="1d"),
        _tt_player_elements("hololive_official", "hololive dance 1", post_time="1d"),
        # Watch 2 (duplicate of Watch 1)
        _tt_player_elements("hololive_official", "hololive dance 1", post_time="1d"),
        _tt_player_elements("hololive_official", "hololive dance 1", post_time="1d"),
        _tt_player_elements("hololive_official", "hololive dance 1", post_time="1d"),
        # Watch 3 (partial)
        _tt_player_elements("hololive_official", "hololive dance 2", post_time="2d"),
        _tt_player_elements("hololive_official", "hololive dance 2", post_time="2d"),
        _tt_player_elements("hololive_official", "hololive dance 2", post_time="2d"),
        # Watch 4 (wrong creator)
        _tt_player_elements("random_non_seed", "hololive reposted clip", post_time="3d"),
        _tt_player_elements("random_non_seed", "hololive reposted clip", post_time="3d"),
        _tt_player_elements("random_non_seed", "hololive reposted clip", post_time="3d"),
        # Watch 5 (screencap failure)
        _tt_player_elements("hololive_official", "hololive dance 3", post_time="4d"),
        _tt_player_elements("hololive_official", "hololive dance 3", post_time="4d"),
        _tt_player_elements("hololive_official", "hololive dance 3", post_time="4d"),
    ])
    spec = build_vtubers_spec("tiktok")
    driver = WarmupSessionDriver(
        spec, phone, screen, lambda _ev: None,
        search_ledger_path=ledger, clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 15, 3, 0, tzinfo=bench.WIB),
    )
    driver.rng.seed(0)
    worker = _StubWorker("tiktok", driver)
    watch = bench.WatchEvidence(worker, require_playback_proof=True, evidence_dir=tmp_path)

    record_live_search("tiktok", "hololive_official", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "hololive_official", "actual": "hololive_official"})

    # 1. Valid full watch
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "hololive_official", "kind": "video", "full_watch": True})

    # 2. Duplicate of Watch 1
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "hololive_official", "kind": "video", "full_watch": True})

    # 3. Partial watch (full_watch=False)
    driver.begin_item("niche", est_len_s=20.0)
    driver.watch_slice_loop(8.0)
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "hololive_official", "kind": "video", "full_watch": False})

    # 4. Wrong creator
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "random_non_seed", "kind": "video", "full_watch": True})

    # 5. Skipped / failed screencap evidence
    driver.begin_item("niche", est_len_s=10.0)
    driver.watch_slice_loop(10.0)
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "hololive_official", "kind": "video", "full_watch": True})

    # 6. Emitted seed_watch with NO watch_slice_loop at all (completely skipped evidence)
    driver.emit({"t": "seed_watch", "app": "tiktok", "handle": "hololive_official", "kind": "video", "full_watch": True})

    driver.emit_search("hololive_official", ok=True)
    result = bench.CaseResult("live_tt_neg", "tiktok", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert result.verified_seeds == 1
    assert result.passed is False
    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 1
    assert metrics["duplicate_watches_ignored"] == 1
    assert metrics["ineligible_or_unverified_watches"] == 3  # wrong creator + failed screencap + skipped watch
    assert result.checkpoints["playback_verified_watches"] == 4  # 4 watches had real video motion, 1 failed screencap


def test_run_live_vtubers_build_probe_integrates_nsf2_metrics_and_evidence_file(tmp_path, monkeypatch):
    """Offline mock of run_live(..., vtubers_build_probe=True) emits nsf2_metrics & playback_evidence.json."""
    (tmp_path / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")
    ledger_path = tmp_path / "sst-tmp" / "live_search_ledger.json"

    clock = SimClock()
    frames = [_make_scene_frame(i) for i in range(1, 10)]
    phone_stub = _FakeScreencapPhone(frames)

    def make_phone(_adb, _serial, guard, **_kw):
        active_user = [11]
        return SimpleNamespace(
            guard=guard,
            serial="0953925324001286",
            expected_model=bench.MODEL,
            shell=lambda command, timeout=60: (
                str(active_user[0])
                if command == "am get-current-user"
                else (
                    "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
                    if "/proc/meminfo" in command
                    else ("1.85 1.42 1.18 2/1120 14820\n" if "/proc/loadavg" in command else "30000")
                )
            ),
            switch_user=lambda u: active_user.__setitem__(0, int(u)),
            stop_user=lambda _u: None,
            battery=lambda: SimpleNamespace(temperature_c=36.0, level=90),
            screencap=phone_stub.screencap,
        )

    screen_frames = [
        [Element(text="YouTube")],  # initial check_environment
        _yt_shorts_elements("hololive", "hololive short 1"),
        _yt_shorts_elements("hololive", "hololive short 1"),
        _yt_shorts_elements("hololive", "hololive short 1"),
        _yt_shorts_elements("hololive", "hololive short 2"),
        _yt_shorts_elements("hololive", "hololive short 2"),
        _yt_shorts_elements("hololive", "hololive short 2"),
        _yt_shorts_elements("hololive", "hololive short 3"),
        _yt_shorts_elements("hololive", "hololive short 3"),
        _yt_shorts_elements("hololive", "hololive short 3"),
    ]
    seq_screen = _SequenceScreen(screen_frames)
    raw_screen = SimpleNamespace(
        elements=seq_screen.elements,
        detach=lambda: None,
        size=lambda: (1080, 2460),
    )

    class LiveProofWorker:
        package = "com.google.android.youtube"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def _read_you_channel_and_handle(self):
            return ("vtubers", "vtubersclips90")

        def _extract_shorts_meta(self, elements):
            author = next((e.text for e in elements if e.text.startswith("@")), "")
            caption = next((e.text for e in elements if e.resource_id.endswith(":id/reel_main_title")), "")
            return author, caption

        def _run_seed_phase(self):
            record_live_search("youtube", "hololive", mode="attempt", ok=False, ledger_path=self.driver.search_ledger_path)
            self.driver.emit({"t": "seed_profile", "ok": True, "expected": "hololive", "actual": "hololive"})
            for _ in range(3):
                self.driver.begin_item("niche", est_len_s=6.0)
                self.driver.watch_slice_loop(6.0)
                self.driver.emit({"t": "seed_watch", "app": "youtube", "handle": "hololive", "kind": "short", "full_watch": True})
            self.driver.emit_search("hololive", ok=True)

    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path)
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path)
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_kw: None, release=lambda: True))
    monkeypatch.setattr(bench, "can_live_search", lambda *_args, **_kw: (True, ""))
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "0953925324001286")
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(
        bench,
        "open_pinned_usb_phone",
        lambda adb, guard, **_kw: make_phone(adb, "0953925324001286", guard),
    )
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_args, **_kw: True)
    import robotapp.vpn as vpn_mod

    monkeypatch.setattr(vpn_mod, "vpn_state", lambda *_args, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(vpn_mod, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_args, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_args, **_kw: raw_screen)
    monkeypatch.setitem(bench.RUNNERS, "youtube", LiveProofWorker)
    monkeypatch.setattr(bench, "verify_probe_account", lambda *_args, **_kw: "vtubersclips90")
    monkeypatch.setattr(bench, "default_ledger_path", lambda _p: ledger_path)
    orig_probe_driver = bench.ProbeDriver
    monkeypatch.setattr(
        bench,
        "ProbeDriver",
        lambda *args, **kwargs: orig_probe_driver(*args, clock=clock.now, **kwargs),
    )

    report = bench.run_live(
        "youtube",
        minutes=8.0,
        sample_feed=0,
        label="ytproof",
        out_dir=tmp_path / "out",
        allow_writes=False,
        vtubers_build_probe=True,
        now=lambda: datetime(2026, 12, 15, 14, 30, tzinfo=bench.WIB),
        sleep=clock.sleep,
    )
    assert report["vtubers_build_probe"] is True
    assert report["seed_ok"] is True
    metrics = report["nsf2_metrics"]
    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 3
    assert metrics["niche_watches_per_search"] == 3.0
    assert metrics["niche_watch_share"] == 1.0
    assert metrics["niche_watch_share_ge_90"] is True
    assert len(metrics["per_search_buckets"]) == 1
    assert metrics["per_search_buckets"][0]["niche_watches"] == 3

    out_dir = Path(report["output_dir"])
    ev_file = out_dir / "playback_evidence.json"
    assert ev_file.is_file()
    saved = json.loads(ev_file.read_text(encoding="utf-8"))
    assert saved["nsf2_metrics"] == metrics
    assert len(list((out_dir / "playback_crops").glob("*.png"))) == 9


def test_negative_frames_not_separated_rejected():
    frames = [
        analyze_crop_image(_make_scene_frame(1), stage="start", ts=10.0),
        analyze_crop_image(_make_scene_frame(2), stage="middle", ts=10.1),
        analyze_crop_image(_make_scene_frame(3), stage="end", ts=10.2),
    ]
    verdict = evaluate_playback_proof(
        app="youtube",
        long_form=False,
        start_identity=("hololive", "hololive short"),
        middle_identity=("hololive", "hololive short"),
        end_identity=("hololive", "hololive short"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.reason == "frames_not_separated"


def test_multiple_search_buckets_keep_zero_yield_and_nonzero_buckets(tmp_path):
    clock = SimClock()
    ledger = tmp_path / "live_search_ledger.json"
    frames = [_make_scene_frame(i) for i in range(1, 10)]
    phone = _FakeScreencapPhone(frames)
    screen = _SequenceScreen([
        _yt_shorts_elements("hololive", "hololive bucket clip 1"),
        _yt_shorts_elements("hololive", "hololive bucket clip 1"),
        _yt_shorts_elements("hololive", "hololive bucket clip 1"),
        _yt_shorts_elements("hololive", "hololive bucket clip 2"),
        _yt_shorts_elements("hololive", "hololive bucket clip 2"),
        _yt_shorts_elements("hololive", "hololive bucket clip 2"),
        _yt_shorts_elements("hololive", "hololive bucket clip 3"),
        _yt_shorts_elements("hololive", "hololive bucket clip 3"),
        _yt_shorts_elements("hololive", "hololive bucket clip 3"),
    ])
    spec = build_vtubers_spec("youtube")
    driver = WarmupSessionDriver(
        spec, phone, screen, lambda _ev: None,
        search_ledger_path=ledger, clock=clock.now, sleep=clock.sleep,
        wall_clock=lambda: datetime(2026, 12, 15, 3, 0, tzinfo=bench.WIB),
    )
    driver.rng.seed(0)
    worker = _StubWorker("youtube", driver)
    watch = bench.WatchEvidence(worker, require_playback_proof=True, evidence_dir=tmp_path)

    # Search 1 fails before any watches (0-yield bucket)
    record_live_search("youtube", "hololive", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit_search("hololive", ok=False)

    # Search 2 succeeds and yields 3 distinct verified watches
    record_live_search("youtube", "hololive shorts", mode="attempt", ok=False, ledger_path=ledger)
    driver.emit({"t": "seed_profile", "ok": True, "expected": "hololive", "actual": "hololive"})
    for _ in range(3):
        driver.begin_item("niche", est_len_s=8.0)
        driver.watch_slice_loop(8.0)
        driver.emit({"t": "seed_watch", "app": "youtube", "handle": "hololive", "kind": "short", "full_watch": True})
    driver.emit_search("hololive shorts", ok=True)

    result = bench.CaseResult("live_yt_buckets", "youtube", "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]

    assert metrics["searches"] == 2
    assert metrics["niche_watches"] == 3
    assert metrics["niche_watches_per_search"] == 1.5
    assert [b["niche_watches"] for b in metrics["per_search_buckets"]] == [0, 3]


def test_non_opt_in_run_live_preserves_stock_report_shape(tmp_path, monkeypatch):
    (tmp_path / "status.json").write_text(json.dumps({"state": "idle"}), encoding="utf-8")
    ledger_path = tmp_path / "sst-tmp" / "live_search_ledger.json"

    def make_phone(_adb, _serial, guard, **_kw):
        return SimpleNamespace(
            guard=guard,
            serial="0953925324001286",
            expected_model=bench.MODEL,
            shell=lambda command: "11" if command == "am get-current-user" else "30000",
            switch_user=lambda _u: None,
            stop_user=lambda _u: None,
            battery=lambda: SimpleNamespace(temperature_c=36.0, level=90),
        )

    raw_screen = SimpleNamespace(
        elements=lambda *, force_ocr=False: [Element(text="YouTube")],
        detach=lambda: None,
        size=lambda: (1080, 2460),
    )

    class StockWorker:
        package = "com.google.android.youtube"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.phone = driver.phone
            self.screen = driver.screen
            self.poster = SimpleNamespace(_open=lambda: None, _back_to_feed=lambda: None)

        def _read_you_channel_and_handle(self):
            return ("vtubers", "vtubersclips90")

        def _run_seed_phase(self):
            return None

    monkeypatch.setattr(bench, "SHARED_DATA", tmp_path)
    monkeypatch.setattr(bench, "WORKTREE_DATA", tmp_path)
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_kw: None, release=lambda: True))
    monkeypatch.setattr(bench, "can_live_search", lambda *_args, **_kw: (True, ""))
    monkeypatch.setattr(bench, "discover_serial", lambda _adb: "0953925324001286")
    monkeypatch.setattr(bench, "AdbPhone", make_phone)
    monkeypatch.setattr(
        bench,
        "open_pinned_usb_phone",
        lambda adb, guard, **_kw: make_phone(adb, "0953925324001286", guard),
    )
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "restore_screen_timeout", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_args, **_kw: True)
    import robotapp.vpn as vpn_mod

    monkeypatch.setattr(vpn_mod, "vpn_state", lambda *_args, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(vpn_mod, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_args, **_kw: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _st: True)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_args, **_kw: None)
    monkeypatch.setattr(bench.U2Screen, "connect", lambda *_args, **_kw: raw_screen)
    monkeypatch.setitem(bench.RUNNERS, "youtube", StockWorker)
    monkeypatch.setattr(bench, "default_ledger_path", lambda _p: ledger_path)

    report = bench.run_live(
        "youtube",
        minutes=3.0,
        sample_feed=0,
        label="stock",
        out_dir=tmp_path / "out",
        allow_writes=False,
        vtubers_build_probe=False,
        now=lambda: datetime(2026, 12, 15, 3, 12, tzinfo=bench.WIB),
        sleep=lambda _s: None,
    )
    assert report["vtubers_build_probe"] is False
    assert "nsf2_metrics" not in report
    assert not (Path(report["output_dir"]) / "playback_evidence.json").exists()


"""Offline safety tests for NSF2 guarded playback-proof capture (no live phone or adb)."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.ui import Element
from robotapp.warmup.base import SessionCutoff, WarmupSessionDriver
from robotapp.warmup.playback_proof import (
    ANALYSIS_SIZE,
    PlaybackProofObserver,
    analyze_crop_image,
    capture_central_crop,
    evaluate_playback_proof,
    stable_watch_id,
)
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.window import LockHeld, OutsideWindow, WIB, WindowGuard


def _png_bytes(phase: int, *, width: int = 360, height: int = 820) -> bytes:
    img = Image.new("RGB", (width, height), (20, 24, 34))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, width, int(height * 0.08)), fill=(255, 255, 255))
    draw.text((10, 8), "SENSITIVE_TOP_BAR", fill=(0, 0, 0))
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
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_mock_adb_phone(
    monkeypatch,
    *,
    frames_png: list[bytes],
    user_seq: list[int] | None = None,
    fore_seq: list[tuple[str, int]] | None = None,
    temp_seq: list[float] | None = None,
    level_seq: list[int] | None = None,
    guard: WindowGuard | None = None,
    screencap_exc: Exception | None = None,
):
    """Build a real AdbPhone with subprocess.run mocked (zero real adb / phone)."""
    users = list(user_seq or [11])
    fores = list(fore_seq or [("com.zhiliaoapp.musically", 11)])
    temps = list(temp_seq or [36.0])
    levels = list(level_seq or [88])
    pngs = list(frames_png)
    calls: dict[str, int] = {"screencap": 0, "shell": 0, "start_app": 0}
    seen_commands: list[list[str]] = []

    def pop_or_last(seq):
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def fake_run(cmd, *args, **kwargs):
        del args, kwargs
        seen_commands.append(list(cmd))
        assert "-s" in cmd and cmd[cmd.index("-s") + 1] == "0953925324001286"
        if "exec-out" in cmd and "screencap" in cmd:
            calls["screencap"] += 1
            if screencap_exc is not None:
                raise screencap_exc
            payload = pop_or_last(pngs) if pngs else b""
            return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr=b"")
        if "shell" in cmd:
            calls["shell"] += 1
            shell_cmd = cmd[-1]
            if shell_cmd == "am get-current-user":
                out = f"{pop_or_last(users)}\n".encode("utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=b"")
            if "dumpsys battery" in shell_cmd:
                temp_tenths = int(round(pop_or_last(temps) * 10))
                lvl = int(pop_or_last(levels))
                out = f"level: {lvl}\ntemperature: {temp_tenths}\nstatus: 2\n".encode("utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=b"")
            if "dumpsys activity activities" in shell_cmd:
                pkg, usr = pop_or_last(fores)
                out = f"  topResumedActivity=ActivityRecord{{abc u{usr} {pkg}/.MainActivity t1}}\n".encode("utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=b"")
            if "am start" in shell_cmd:
                calls["start_app"] += 1
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    win_guard = guard or WindowGuard(
        clock=lambda: datetime(2026, 12, 15, 3, 0, tzinfo=WIB),
        mode="warmup",
        allow_outside=False,
    )
    phone = AdbPhone(Path("adb"), "0953925324001286", win_guard, expected_model="Infinix_X6815D")
    return phone, calls, seen_commands


def _write_status(tmp_path: Path, state: str = "idle", job: str = "") -> Path:
    path = tmp_path / "status.json"
    body = {"state": state}
    if job:
        body["job"] = job
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _make_driver(
    phone,
    *,
    app: str = "tiktok",
    clock: SimClock | None = None,
    ensure_vpn=None,
    wall_time: datetime | None = None,
) -> WarmupSessionDriver:
    sim_clock = clock or SimClock()
    screen = SimpleNamespace(
        elements=lambda *, force_ocr=False: [Element(text="ok")],
        size=lambda: (1080, 2460),
        detach=lambda: None,
    )
    spec = build_vtubers_spec(app)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        lambda _ev: None,
        ensure_vpn=ensure_vpn,
        vpn_check_interval_s=0.0,
        clock=sim_clock.now,
        sleep=sim_clock.sleep,
        wall_clock=lambda: wall_time or datetime(2026, 12, 15, 3, 0, tzinfo=WIB),
    )
    if app == "instagram":
        driver.app_package = "com.instagram.android"
    elif app == "youtube":
        driver.app_package = "com.google.android.youtube"
    else:
        driver.app_package = "com.zhiliaoapp.musically"
    return driver


# ---------------------------------------------------------------------------
# 1. Control stops must NEVER be swallowed and must stop extra captures
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "exc",
    [
        NeedsHuman("captcha on screen"),
        NonRecoverableStop("captcha detected", scope="brand", kind="captcha"),
        OutsideWindow("posting window 05:30-10:00 WIB"),
        SessionCutoff("thermal_pause", "battery >= 45 C"),
        SessionCutoff("window_cutoff", "deadline reached"),
        SessionCutoff("main_busy", "main RobotApp is busy"),
        LockHeld("phone locked by morning run"),
        AdbLinkLostError(["adb", "exec-out"], 1, "device offline", dead_s=125.0),
    ],
)
def test_capture_central_crop_propagates_control_stops_without_swallowing(tmp_path, monkeypatch, exc):
    status_path = _write_status(tmp_path, "idle")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        screencap_exc=exc,
    )
    with pytest.raises(type(exc)):
        capture_central_crop(
            phone,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=tmp_path / "crops" / "watch-001-start.png",
            rel_root=tmp_path,
            status_path=status_path,
        )
    assert calls["screencap"] == 1
    assert list(tmp_path.rglob("*.png")) == []


def test_observer_stops_immediately_on_middle_guard_failure_with_zero_extra_captures(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    # start pre=36, start post=36, middle pre=45.2 -> must stop BEFORE middle screencap
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
        temp_seq=[36.0, 36.0, 45.2],
    )
    clock = SimClock()
    driver = _make_driver(phone, app="tiktok", clock=clock)
    observer = PlaybackProofObserver(
        phone,
        "tiktok",
        clock=clock.now,
        crop_dir=tmp_path / "playback_crops",
        rel_root=tmp_path,
        status_path=status_path,
    )
    start_state = {
        "identity": ("hololive_official", "hololive clip"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }
    end_reads = 0

    def read_end():
        nonlocal end_reads
        end_reads += 1
        return start_state

    with pytest.raises(SessionCutoff) as exc_info:
        observer.observe_watch(
            driver,
            lambda s: (driver.sleep(s), s)[1],
            10.0,
            long_form=False,
            start_state=start_state,
            read_end_state=read_end,
        )
    assert exc_info.value.reason_code == "thermal_pause"
    assert calls["screencap"] == 1  # only start ran; middle and end never captured
    assert end_reads == 0


# ---------------------------------------------------------------------------
# 2. In-memory guarded bytes on AdbPhone (zero raw files on disk) & normal crops
# ---------------------------------------------------------------------------

def test_adb_phone_live_capture_uses_in_memory_bytes_and_writes_zero_raw_files(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    phone, calls, seen = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
        temp_seq=[36.5],
    )
    # Any attempt to create a temp directory for a raw screenshot MUST fail the test.
    monkeypatch.setattr(
        tempfile,
        "TemporaryDirectory",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("raw temp file forbidden in live mode")),
    )
    clock = SimClock()
    driver = _make_driver(phone, app="tiktok", clock=clock)
    observer = PlaybackProofObserver(
        phone,
        "tiktok",
        clock=clock.now,
        crop_dir=tmp_path / "playback_crops",
        rel_root=tmp_path,
        status_path=status_path,
    )
    start_state = {
        "identity": ("hololive_official", "hololive dance clip"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }
    spent, verdict, _ = observer.observe_watch(
        driver,
        lambda s: (driver.sleep(s), s)[1],
        10.0,
        long_form=False,
        start_state=start_state,
        read_end_state=lambda: start_state,
    )
    assert spent == 10.0
    assert verdict.verified is True
    assert calls["screencap"] == 3
    assert any("exec-out" in c and "screencap" in c for c in seen)
    saved_pngs = sorted((tmp_path / "playback_crops").glob("*.png"))
    assert len(saved_pngs) == 3
    for summary in verdict.frame_summaries:
        png_path = tmp_path / summary["crop_path"]
        assert png_path.is_file()
        with Image.open(png_path) as img:
            assert img.size == ANALYSIS_SIZE
            reloaded = analyze_crop_image(img, stage=summary["stage"], ts=summary["ts"], crop_path=summary["crop_path"])
            assert reloaded.sha256 == summary["sha256"]


def test_save_path_under_tracked_repo_dir_is_refused_and_outside_window_blocks_screencap_bytes(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    tracked_bad = Path(__file__).resolve().parents[1] / "robotapp" / "never_write_crop.png"
    frame, err = capture_central_crop(
        phone,
        "tiktok",
        stage="start",
        ts=1.0,
        save_path=tracked_bad,
        status_path=status_path,
    )
    assert frame is None
    assert err == "start:unsafe_save_path"
    assert not tracked_bad.exists()
    assert calls["screencap"] == 0

    closed_guard = WindowGuard(
        clock=lambda: datetime(2026, 12, 15, 7, 30, tzinfo=WIB),
        mode="warmup",
        allow_outside=False,
    )
    closed_phone, closed_calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        guard=closed_guard,
    )
    with pytest.raises(OutsideWindow):
        closed_phone.screencap_bytes()
    assert closed_calls["screencap"] == 0


def test_live_adb_phone_cannot_bypass_guards_with_flag(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "running", job="morning_post")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    with pytest.raises(SessionCutoff) as exc_info:
        capture_central_crop(
            phone,
            "tiktok",
            stage="start",
            ts=1.0,
            status_path=status_path,
            require_live_guards=False,
        )
    assert exc_info.value.reason_code == "main_busy"
    assert calls["screencap"] == 0


# ---------------------------------------------------------------------------
# 3. Wrong Android user & wrong foreground app (pre-capture and post-capture drift)
# ---------------------------------------------------------------------------

def test_wrong_android_user_blocks_before_capture_and_discards_on_post_drift(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    # Pre-capture wrong user (User 0 instead of 11)
    phone_pre, calls_pre, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[0],
        fore_seq=[("com.zhiliaoapp.musically", 0)],
    )
    with pytest.raises(SessionCutoff) as exc_pre:
        capture_central_crop(
            phone_pre,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=tmp_path / "pre" / "start.png",
            status_path=status_path,
        )
    assert exc_pre.value.reason_code == "user_guard"
    assert calls_pre["screencap"] == 0
    assert not (tmp_path / "pre" / "start.png").exists()

    # Post-capture user drift (User 11 before capture -> User 0 after capture)
    phone_post, calls_post, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11, 0],
        fore_seq=[("com.zhiliaoapp.musically", 11), ("com.zhiliaoapp.musically", 0)],
    )
    with pytest.raises(SessionCutoff) as exc_post:
        capture_central_crop(
            phone_post,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=tmp_path / "post" / "start.png",
            status_path=status_path,
        )
    assert exc_post.value.reason_code == "user_guard"
    assert calls_post["screencap"] == 1
    assert not (tmp_path / "post" / "start.png").exists()


def test_wrong_foreground_app_blocks_before_capture_and_discards_on_post_drift(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    # Pre-capture wrong app (launcher in front instead of TikTok)
    phone_pre, calls_pre, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11],
        fore_seq=[("com.transsion.XOSLauncher", 11)],
    )
    frame, err = capture_central_crop(
        phone_pre,
        "tiktok",
        stage="start",
        ts=1.0,
        save_path=tmp_path / "pre_app" / "start.png",
        status_path=status_path,
    )
    assert frame is None
    assert "wrong_foreground_app" in err
    assert calls_pre["screencap"] == 0
    assert not (tmp_path / "pre_app" / "start.png").exists()

    # Post-capture foreground drift (TikTok before capture -> Instagram after capture)
    phone_post, calls_post, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11, 11],
        fore_seq=[("com.zhiliaoapp.musically", 11), ("com.instagram.android", 11)],
    )
    frame2, err2 = capture_central_crop(
        phone_post,
        "tiktok",
        stage="start",
        ts=1.0,
        save_path=tmp_path / "post_app" / "start.png",
        status_path=status_path,
    )
    assert frame2 is None
    assert "foreground_drift" in err2
    assert calls_post["screencap"] == 1
    assert not (tmp_path / "post_app" / "start.png").exists()


# ---------------------------------------------------------------------------
# 4. Main status busy before end capture, no recursive watch, no app changes
# ---------------------------------------------------------------------------

def test_main_status_busy_before_end_capture_stops_without_end_screencap(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
        user_seq=[11],
        fore_seq=[("com.instagram.android", 11)],
    )
    clock = SimClock()
    driver = _make_driver(phone, app="instagram", clock=clock)
    observer = PlaybackProofObserver(
        phone,
        "instagram",
        clock=clock.now,
        crop_dir=tmp_path / "playback_crops",
        rel_root=tmp_path,
        status_path=status_path,
    )
    start_state = {
        "identity": ("kureijiollie", "hololive karaoke"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }

    def watch_and_flip_status(seconds: float) -> float:
        driver.sleep(seconds)
        _write_status(tmp_path, "running", job="posting")
        return seconds

    with pytest.raises(SessionCutoff) as exc_info:
        observer.observe_watch(
            driver,
            watch_and_flip_status,
            10.0,
            long_form=False,
            start_state=start_state,
            read_end_state=lambda: start_state,
        )
    assert exc_info.value.reason_code == "main_busy"
    assert calls["screencap"] == 2  # start + middle ran while idle; end blocked before screencap


def test_capture_guard_does_not_change_app_or_recurse(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    vpn_called = []
    play_sheet_called = []

    def bad_ensure_vpn():
        vpn_called.append(True)
        return True

    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    clock = SimClock()
    driver = _make_driver(phone, app="tiktok", clock=clock, ensure_vpn=bad_ensure_vpn)
    driver._close_play_sheet = lambda _els: play_sheet_called.append(True)
    observer = PlaybackProofObserver(
        phone,
        "tiktok",
        clock=clock.now,
        crop_dir=tmp_path / "playback_crops",
        rel_root=tmp_path,
        status_path=status_path,
    )
    start_state = {
        "identity": ("hololive_official", "hololive dance"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }
    _, verdict, _ = observer.observe_watch(
        driver,
        lambda s: (driver.sleep(s), s)[1],
        10.0,
        long_form=False,
        start_state=start_state,
        read_end_state=lambda: start_state,
    )
    assert verdict.verified is True
    assert vpn_called == []
    assert play_sheet_called == []
    assert calls["start_app"] == 0


# ---------------------------------------------------------------------------
# 5. Reject motion on identity drift & stable TikTok watch IDs across relative post times
# ---------------------------------------------------------------------------

def test_motion_rejected_on_identity_drift_even_with_valid_moving_crops():
    frames = [
        analyze_crop_image(Image.open(io.BytesIO(_png_bytes(1))), stage="start", ts=0.0),
        analyze_crop_image(Image.open(io.BytesIO(_png_bytes(2))), stage="middle", ts=5.0),
        analyze_crop_image(Image.open(io.BytesIO(_png_bytes(3))), stage="end", ts=10.0),
    ]
    verdict_end_drift = evaluate_playback_proof(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "hololive clip A"),
        end_identity=("hololive_official", "hololive clip B"),
        frames=frames,
    )
    assert verdict_end_drift.verified is False
    assert verdict_end_drift.reason == "identity_changed"

    verdict_mid_drift = evaluate_playback_proof(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "hololive clip A"),
        middle_identity=("hololive_official", "hololive clip B"),
        end_identity=("hololive_official", "hololive clip A"),
        frames=frames,
    )
    assert verdict_mid_drift.verified is False
    assert verdict_mid_drift.reason == "identity_changed"


def test_tiktok_relative_post_times_produce_identical_stable_watch_id():
    base = stable_watch_id(
        "tiktok",
        "@hololive_official",
        "hololive vtuber dance",
        post_time="",
        music_text="Original Sound - hololive",
    )
    assert base != ""
    for rel_time in ("just now", "45s", "59m ago", "1h ago", "23h", "1d ago", "2d", "6 days ago", "· 1w ago", "Yesterday"):
        got = stable_watch_id(
            "tiktok",
            "hololive_official",
            "hololive   vtuber dance",
            post_time=rel_time,
            music_text="original sound - hololive",
        )
        assert got == base, f"relative post_time {rel_time!r} changed TikTok stable_watch_id"

    # Distinct absolute dates or distinct music still produce distinct IDs.
    abs_a = stable_watch_id("tiktok", "hololive_official", "hololive vtuber dance", post_time="2025-11-04", music_text="original sound")
    abs_b = stable_watch_id("tiktok", "hololive_official", "hololive vtuber dance", post_time="2025-12-01", music_text="original sound")
    assert abs_a != abs_b
    music_a = stable_watch_id("tiktok", "hololive_official", "hololive vtuber dance", post_time="2d ago", music_text="song A")
    music_b = stable_watch_id("tiktok", "hololive_official", "hololive vtuber dance", post_time="2d ago", music_text="song B")
    assert music_a != music_b

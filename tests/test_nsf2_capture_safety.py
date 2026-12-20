"""Offline safety tests for NSF2 guarded playback-proof capture (no live phone or adb)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from robotapp.adb import AdbError, AdbLinkLostError, AdbPhone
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


@pytest.fixture
def live_crop_dir():
    root = Path(__file__).resolve().parents[1] / "data" / "nichebench" / f"_pytest_{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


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
def test_capture_central_crop_propagates_control_stops_without_swallowing(tmp_path, live_crop_dir, monkeypatch, exc):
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
            save_path=live_crop_dir / "crops" / "watch-001-start.png",
            rel_root=live_crop_dir,
            status_path=status_path,
        )
    assert calls["screencap"] == 1
    assert list(live_crop_dir.rglob("*.png")) == []


def test_observer_stops_immediately_on_middle_guard_failure_with_zero_extra_captures(tmp_path, live_crop_dir, monkeypatch):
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
        crop_dir=live_crop_dir / "playback_crops",
        rel_root=live_crop_dir,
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

def test_adb_phone_live_capture_uses_in_memory_bytes_and_writes_zero_raw_files(tmp_path, live_crop_dir, monkeypatch):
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
        crop_dir=live_crop_dir / "playback_crops",
        rel_root=live_crop_dir,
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
    saved_pngs = sorted((live_crop_dir / "playback_crops").glob("*.png"))
    assert len(saved_pngs) == 3
    for summary in verdict.frame_summaries:
        png_path = live_crop_dir / summary["crop_path"]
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

def test_wrong_android_user_blocks_before_capture_and_discards_on_post_drift(tmp_path, live_crop_dir, monkeypatch):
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
            save_path=live_crop_dir / "pre" / "start.png",
            status_path=status_path,
        )
    assert exc_pre.value.reason_code == "user_guard"
    assert calls_pre["screencap"] == 0
    assert not (live_crop_dir / "pre" / "start.png").exists()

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
            save_path=live_crop_dir / "post" / "start.png",
            status_path=status_path,
        )
    assert exc_post.value.reason_code == "user_guard"
    assert calls_post["screencap"] == 1
    assert not (live_crop_dir / "post" / "start.png").exists()


def test_wrong_foreground_app_blocks_before_capture_and_discards_on_post_drift(tmp_path, live_crop_dir, monkeypatch):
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
        save_path=live_crop_dir / "pre_app" / "start.png",
        status_path=status_path,
    )
    assert frame is None
    assert "wrong_foreground_app" in err
    assert calls_pre["screencap"] == 0
    assert not (live_crop_dir / "pre_app" / "start.png").exists()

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
        save_path=live_crop_dir / "post_app" / "start.png",
        status_path=status_path,
    )
    assert frame2 is None
    assert "foreground_drift" in err2
    assert calls_post["screencap"] == 1
    assert not (live_crop_dir / "post_app" / "start.png").exists()


# ---------------------------------------------------------------------------
# 4. Main status busy before end capture, no recursive watch, no app changes
# ---------------------------------------------------------------------------

def test_main_status_busy_before_end_capture_stops_without_end_screencap(tmp_path, live_crop_dir, monkeypatch):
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
        crop_dir=live_crop_dir / "playback_crops",
        rel_root=live_crop_dir,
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


def test_capture_guard_does_not_change_app_or_recurse(tmp_path, live_crop_dir, monkeypatch):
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
        crop_dir=live_crop_dir / "playback_crops",
        rel_root=live_crop_dir,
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
        middle_identity=("hololive_official", "hololive clip A"),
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


# ---------------------------------------------------------------------------
# 6. Static review 41120a1 regressions: midpoint state, live crop root,
#    no unguarded _run_bytes retry, and strict User 11 / canonical package
# ---------------------------------------------------------------------------

def _worktree_nichebench_dir(name: str) -> Path:
    root = Path(__file__).resolve().parents[1] / "data" / "nichebench" / name
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_observer_rejects_start_a_middle_b_end_a_via_callback(tmp_path, monkeypatch):
    import shutil

    status_path = _write_status(tmp_path, "idle")
    crop_root = _worktree_nichebench_dir("_pytest_mid_aba")
    try:
        phone, calls, _ = _make_mock_adb_phone(
            monkeypatch,
            frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
            user_seq=[11],
            fore_seq=[("com.zhiliaoapp.musically", 11)],
        )
        clock = SimClock()
        driver = _make_driver(phone, app="tiktok", clock=clock)
        observer = PlaybackProofObserver(
            phone,
            "tiktok",
            clock=clock.now,
            crop_dir=crop_root / "playback_crops",
            rel_root=crop_root,
            status_path=status_path,
        )
        state_a = {
            "identity": ("hololive_official", "hololive clip A"),
            "ad_detected": False,
            "real_player": True,
            "paused_or_loading": False,
            "player_time_s": None,
        }
        state_b = {
            "identity": ("hololive_official", "hololive clip B"),
            "ad_detected": False,
            "real_player": True,
            "paused_or_loading": False,
            "player_time_s": None,
        }
        seq = [state_b, state_a]
        reads = []

        def read_state():
            reads.append(len(reads) + 1)
            return seq.pop(0) if seq else state_a

        _, verdict, _ = observer.observe_watch(
            driver,
            lambda s: (driver.sleep(s), s)[1],
            10.0,
            long_form=False,
            start_state=state_a,
            read_end_state=read_state,
        )
        assert len(reads) == 2
        assert verdict.verified is False
        assert verdict.identity_stable is False
        assert verdict.reason == "identity_changed"
    finally:
        shutil.rmtree(crop_root, ignore_errors=True)


@pytest.mark.parametrize(
    "mid_state,expected_reason",
    [
        ({"identity": ("hololive_official", "clip A"), "ad_detected": True, "real_player": True, "paused_or_loading": False, "player_time_s": None}, "ad_detected"),
        ({"identity": ("hololive_official", "clip A"), "ad_detected": False, "real_player": True, "paused_or_loading": True, "player_time_s": None}, "paused_or_loading"),
        ({"identity": ("hololive_official", "clip A"), "ad_detected": False, "real_player": False, "paused_or_loading": False, "player_time_s": None}, "not_real_player"),
        ({"identity": None, "ad_detected": False, "real_player": True, "paused_or_loading": False, "player_time_s": None}, "identity_unreadable"),
    ],
)
def test_observer_rejects_midpoint_ad_paused_not_player_or_unreadable(tmp_path, monkeypatch, mid_state, expected_reason):
    status_path = _write_status(tmp_path, "idle")
    phone, _, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    clock = SimClock()
    driver = _make_driver(phone, app="tiktok", clock=clock)
    observer = PlaybackProofObserver(
        phone,
        "tiktok",
        clock=clock.now,
        crop_dir=None,
        status_path=status_path,
    )
    start_state = {
        "identity": ("hololive_official", "clip A"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }
    seq = [mid_state, start_state]
    reads = []

    def read_state():
        reads.append(len(reads) + 1)
        return seq.pop(0) if seq else start_state

    _, verdict, _ = observer.observe_watch(
        driver,
        lambda s: (driver.sleep(s), s)[1],
        10.0,
        long_form=False,
        start_state=start_state,
        read_end_state=read_state,
    )
    assert len(reads) == 2
    assert verdict.verified is False
    assert verdict.reason == expected_reason


@pytest.mark.parametrize(
    "exc",
    [
        NeedsHuman("captcha at midpoint"),
        NonRecoverableStop("heat abort", scope="phone", kind="heat"),
        OutsideWindow("window closed"),
        SessionCutoff("main_busy", "main busy"),
        LockHeld("lock held"),
        AdbLinkLostError(["adb"], 1, "device offline", dead_s=130.0),
    ],
)
def test_observer_propagates_control_stop_from_midpoint_callback(tmp_path, monkeypatch, exc):
    status_path = _write_status(tmp_path, "idle")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1), _png_bytes(2), _png_bytes(3)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    clock = SimClock()
    driver = _make_driver(phone, app="tiktok", clock=clock)
    observer = PlaybackProofObserver(
        phone,
        "tiktok",
        clock=clock.now,
        crop_dir=None,
        status_path=status_path,
    )
    start_state = {
        "identity": ("hololive_official", "clip A"),
        "ad_detected": False,
        "real_player": True,
        "paused_or_loading": False,
        "player_time_s": None,
    }

    def fail_at_mid():
        raise exc

    with pytest.raises(type(exc)):
        observer.observe_watch(
            driver,
            lambda s: (driver.sleep(s), s)[1],
            10.0,
            long_form=False,
            start_state=start_state,
            read_end_state=fail_at_mid,
        )
    assert calls["screencap"] == 2  # start + middle only; end never captured


def test_evaluate_playback_proof_requires_middle_identity():
    frames = [
        analyze_crop_image(Image.open(io.BytesIO(_png_bytes(1))), stage="start", ts=0.0),
        analyze_crop_image(Image.open(io.BytesIO(_png_bytes(2))), stage="middle", ts=5.0),
        analyze_crop_image(Image.open(io.BytesIO(_png_bytes(3))), stage="end", ts=10.0),
    ]
    verdict = evaluate_playback_proof(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "clip A"),
        middle_identity=None,
        end_identity=("hololive_official", "clip A"),
        frames=frames,
    )
    assert verdict.verified is False
    assert verdict.identity_stable is False
    assert verdict.reason == "identity_unreadable"


def test_live_crop_path_enforces_worktree_data_nichebench_and_rejects_outside_and_escapes(tmp_path, monkeypatch):
    import shutil

    status_path = _write_status(tmp_path, "idle")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    worktree_root = Path(__file__).resolve().parents[1]
    main_root = worktree_root.with_name("RobotApp")
    if main_root.resolve(strict=False) == worktree_root.resolve(strict=False):
        main_root = tmp_path / "RobotApp-mock-sibling"

    bad_paths = [
        tmp_path / "playback_crops" / "watch-001-start.png",
        main_root / "data" / "nichebench" / "_pytest_forbidden" / "watch-001-start.png",
        worktree_root / "data" / "nichebench" / ".." / "outside.png",
        worktree_root / "data" / "nichebench" / ".." / ".." / "robotapp" / "escape.png",
        worktree_root / "data" / "other_dir" / "watch-001-start.png",
    ]
    for bad_path in bad_paths:
        frame, err = capture_central_crop(
            phone,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=bad_path,
            status_path=status_path,
        )
        assert frame is None, f"expected rejection for {bad_path}"
        assert err == "start:unsafe_save_path", f"unexpected err {err!r} for {bad_path}"
        assert not bad_path.exists()
    assert calls["screencap"] == 0

    # Valid path under this worktree's ignored data/nichebench succeeds
    ok_dir = _worktree_nichebench_dir("_pytest_live_ok_path")
    try:
        ok_path = ok_dir / "watch-001-start.png"
        frame, err = capture_central_crop(
            phone,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=ok_path,
            rel_root=ok_dir,
            status_path=status_path,
        )
        assert err == ""
        assert frame is not None
        assert ok_path.is_file()
        assert calls["screencap"] == 1
    finally:
        shutil.rmtree(ok_dir, ignore_errors=True)


def test_live_crop_path_rejects_symlinks_and_ambiguous_links(tmp_path, monkeypatch):
    import shutil

    status_path = _write_status(tmp_path, "idle")
    phone, calls, _ = _make_mock_adb_phone(
        monkeypatch,
        frames_png=[_png_bytes(1)],
        user_seq=[11],
        fore_seq=[("com.zhiliaoapp.musically", 11)],
    )
    ok_dir = _worktree_nichebench_dir("_pytest_live_symlink")
    try:
        suspect_dir = ok_dir / "ambiguous_link"
        suspect_dir.mkdir(parents=True, exist_ok=True)
        target_path = suspect_dir / "watch-001-start.png"
        orig_is_symlink = Path.is_symlink

        def fake_is_symlink(self: Path) -> bool:
            if self == suspect_dir:
                return True
            return orig_is_symlink(self)

        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        frame, err = capture_central_crop(
            phone,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=target_path,
            status_path=status_path,
        )
        assert frame is None
        assert err == "start:unsafe_save_path"
        assert calls["screencap"] == 0
        assert not target_path.exists()
    finally:
        shutil.rmtree(ok_dir, ignore_errors=True)


def test_screencap_bytes_does_not_relink_or_retry_on_link_loss(tmp_path, monkeypatch):
    status_path = _write_status(tmp_path, "idle")
    calls = {"screencap": 0}

    def fake_run(cmd, *args, **kwargs):
        del args, kwargs
        if "exec-out" in cmd and "screencap" in cmd:
            calls["screencap"] += 1
            return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"error: device offline")
        if "shell" in cmd:
            shell_cmd = cmd[-1]
            if shell_cmd == "am get-current-user":
                return subprocess.CompletedProcess(cmd, 0, stdout=b"11\n", stderr=b"")
            if "dumpsys battery" in shell_cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=b"level: 88\ntemperature: 360\nstatus: 2\n", stderr=b"")
            if "dumpsys activity activities" in shell_cmd:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=b"  topResumedActivity=ActivityRecord{abc u11 com.zhiliaoapp.musically/.MainActivity t1}\n",
                    stderr=b"",
                )
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    win_guard = WindowGuard(
        clock=lambda: datetime(2026, 12, 15, 3, 0, tzinfo=WIB),
        mode="warmup",
        allow_outside=False,
    )
    phone = AdbPhone(Path("adb"), "0953925324001286", win_guard, expected_model="Infinix_X6815D")
    monkeypatch.setattr(
        phone,
        "_relink_rounds",
        lambda: (_ for _ in ()).throw(AssertionError("screencap_bytes must never relink or retry without fresh guards")),
    )

    with pytest.raises(AdbError):
        phone.screencap_bytes()
    assert calls["screencap"] == 1

    # Through capture_central_crop: fails closed for that sample with zero retry and zero saved file
    frame, err = capture_central_crop(
        phone,
        "tiktok",
        stage="start",
        ts=1.0,
        status_path=status_path,
    )
    assert frame is None
    assert "AdbError" in err
    assert calls["screencap"] == 2


def test_live_capture_rejects_spoofed_user_and_package_overrides(tmp_path, monkeypatch):
    import shutil

    status_path = _write_status(tmp_path, "idle")
    ok_dir = _worktree_nichebench_dir("_pytest_spoof_guard")
    try:
        # 1. Spoofed expected_user=0 when phone is actually on User 0
        phone_u0, calls_u0, _ = _make_mock_adb_phone(
            monkeypatch,
            frames_png=[_png_bytes(1)],
            user_seq=[0],
            fore_seq=[("com.zhiliaoapp.musically", 0)],
        )
        with pytest.raises(SessionCutoff) as exc_u0:
            capture_central_crop(
                phone_u0,
                "tiktok",
                stage="start",
                ts=1.0,
                save_path=ok_dir / "u0.png",
                expected_user=0,
                status_path=status_path,
            )
        assert exc_u0.value.reason_code == "user_guard"
        assert calls_u0["screencap"] == 0
        assert not (ok_dir / "u0.png").exists()

        # 2. Spoofed driver.spec.user=10
        phone_u10, calls_u10, _ = _make_mock_adb_phone(
            monkeypatch,
            frames_png=[_png_bytes(1)],
            user_seq=[10],
            fore_seq=[("com.zhiliaoapp.musically", 10)],
        )
        fake_driver_u10 = SimpleNamespace(spec=SimpleNamespace(user=10))
        with pytest.raises(SessionCutoff) as exc_u10:
            capture_central_crop(
                phone_u10,
                "tiktok",
                stage="start",
                ts=1.0,
                save_path=ok_dir / "u10.png",
                driver=fake_driver_u10,
                status_path=status_path,
            )
        assert exc_u10.value.reason_code == "user_guard"
        assert calls_u10["screencap"] == 0
        assert not (ok_dir / "u10.png").exists()

        # 3. Spoofed expected_package="com.transsion.XOSLauncher" when launcher is in front on User 11
        phone_pkg, calls_pkg, _ = _make_mock_adb_phone(
            monkeypatch,
            frames_png=[_png_bytes(1)],
            user_seq=[11],
            fore_seq=[("com.transsion.XOSLauncher", 11)],
        )
        frame_pkg, err_pkg = capture_central_crop(
            phone_pkg,
            "tiktok",
            stage="start",
            ts=1.0,
            save_path=ok_dir / "spoof_pkg.png",
            expected_package="com.transsion.XOSLauncher",
            status_path=status_path,
        )
        assert frame_pkg is None
        assert err_pkg != ""
        assert calls_pkg["screencap"] == 0
        assert not (ok_dir / "spoof_pkg.png").exists()

        # 4. Spoofed driver.app_package="com.android.settings"
        phone_drv, calls_drv, _ = _make_mock_adb_phone(
            monkeypatch,
            frames_png=[_png_bytes(1)],
            user_seq=[11],
            fore_seq=[("com.android.settings", 11)],
        )
        fake_driver_pkg = SimpleNamespace(
            app_package="com.android.settings",
            spec=SimpleNamespace(user=11),
        )
        frame_drv, err_drv = capture_central_crop(
            phone_drv,
            "instagram",
            stage="start",
            ts=1.0,
            save_path=ok_dir / "spoof_drv.png",
            driver=fake_driver_pkg,
            status_path=status_path,
        )
        assert frame_drv is None
        assert err_drv != ""
        assert calls_drv["screencap"] == 0
        assert not (ok_dir / "spoof_drv.png").exists()
    finally:
        shutil.rmtree(ok_dir, ignore_errors=True)

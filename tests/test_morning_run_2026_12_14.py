"""2026-12-14 morning run: 8 of 8 posted, but the sitting crashed twice in push_video (40 minutes lost).

Cause: a 1080x1920 60 fps yuvj420p clip is not remux-safe, so ffmpeg re-encoded it at the default x264 preset.
The sitting's background prep gave up after 120 s while ffmpeg still ran, push_video started a SECOND ffmpeg for
the same clip on the SAME temp file name, and the 300 s timeout raised subprocess.TimeoutExpired out of push_video.
"""

import concurrent.futures
import subprocess
import threading
import time
from pathlib import Path

import pytest

from robotapp import media, sitting


def _fake_probe(monkeypatch):
    monkeypatch.setattr(media, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        media, "probe_video_streams",
        lambda p: {"video_codec": "h264", "pix_fmt": "yuvj420p", "width": 1080, "height": 1920,
                   "audio_codec": "aac", "has_audio": True},
    )


def _clip(tmp_path: Path) -> Path:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x" * 4096)
    return clip


def test_slow_encode_retries_with_a_faster_preset(monkeypatch, tmp_path):
    _fake_probe(monkeypatch)
    calls = []

    def run(cmd, capture_output, timeout):
        calls.append((cmd[cmd.index("-preset") + 1], timeout))
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd, timeout)
        Path(cmd[-1]).write_bytes(b"ok")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    out = media.sanitize_video_for_upload(_clip(tmp_path), cache_dir=tmp_path / "cache")
    assert out.exists()
    assert calls == [("veryfast", 300), ("ultrafast", 600)]


def test_two_callers_run_one_ffmpeg_and_use_separate_temp_files(monkeypatch, tmp_path):
    _fake_probe(monkeypatch)
    clip, cache = _clip(tmp_path), tmp_path / "cache"
    runs, outs, gate = [], [], threading.Event()

    def run(cmd, capture_output, timeout):
        runs.append(cmd)
        outs.append(cmd[-1])
        gate.wait(2)
        Path(cmd[-1]).write_bytes(b"ok")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        first = pool.submit(media.sanitize_video_for_upload, clip, cache_dir=cache)
        time.sleep(0.2)
        second = pool.submit(media.sanitize_video_for_upload, clip, cache_dir=cache)
        time.sleep(0.2)
        gate.set()
        assert first.result(5) == second.result(5)
    assert len(runs) == 1  # the second caller waited, then hit the cache


def test_temp_names_differ_between_attempts(monkeypatch, tmp_path):
    _fake_probe(monkeypatch)
    outs = []

    def run(cmd, capture_output, timeout):
        outs.append(cmd[-1])
        if len(outs) == 1:
            raise subprocess.TimeoutExpired(cmd, timeout)
        Path(cmd[-1]).write_bytes(b"ok")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    media.sanitize_video_for_upload(_clip(tmp_path), cache_dir=tmp_path / "cache")
    assert len(set(outs)) == 2


def test_the_reencode_uses_a_fast_preset():
    cmd = media.build_sanitize_ffmpeg_cmd("ffmpeg", Path("a.mp4"), Path("b.mp4"), creation_time="t",
                                          can_remux=False, has_audio=True)
    assert cmd[cmd.index("-preset") + 1] == "veryfast"
    remux = media.build_sanitize_ffmpeg_cmd("ffmpeg", Path("a.mp4"), Path("b.mp4"), creation_time="t",
                                            can_remux=True, has_audio=True)
    assert "-preset" not in remux


def test_push_video_never_dies_on_a_failed_sanitize(monkeypatch, tmp_path):
    clip = _clip(tmp_path)
    seen = {}

    def boom(local, **kw):
        raise subprocess.TimeoutExpired("ffmpeg", 300)

    monkeypatch.setattr(media, "sanitize_video_for_upload", boom)

    class Stop(Exception):
        pass

    def stage(phone, source, user_id, name):
        seen["source"] = source
        raise Stop

    monkeypatch.setattr(media, "_push_via_mediastore", stage)
    with pytest.raises(Stop):
        media.push_video(object(), clip, 12)
    assert seen["source"] == clip  # it went on with the original clip


def test_sitting_waits_in_slices_and_logs(caplog):
    caplog.set_level("INFO", logger="robotapp")
    release = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        fut = pool.submit(release.wait, 5)
        threading.Timer(0.35, release.set).start()
        sitting._wait_clip_prep(fut, "clip.mp4", total_s=5, slice_s=0.1)
    assert any("still preparing clip.mp4" in r.message for r in caplog.records)


def test_sitting_gives_up_after_the_total_wait():
    release = threading.Event()
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        fut = pool.submit(release.wait, 5)
        with pytest.raises(concurrent.futures.TimeoutError):
            sitting._wait_clip_prep(fut, "clip.mp4", total_s=0.2, slice_s=0.1)
        release.set()

"""Offline regression tests: saved central crop reanalysis must equal capture analysis."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from robotapp.warmup.playback_proof import (
    ANALYSIS_SIZE,
    analyze_crop_image,
    capture_central_crop,
    compare_crop_pair,
    crop_box_for,
    evaluate_playback_proof,
)


class _ExactScreencapPhone:
    """Fake phone that writes the exact synthetic source frame to the requested local path."""

    def __init__(self, frames: list[Image.Image]):
        self._frames = list(frames)
        self.local_paths: list[Path] = []

    def screencap(self, local: Path) -> None:
        self.local_paths.append(Path(local))
        frame = self._frames.pop(0)
        local.parent.mkdir(parents=True, exist_ok=True)
        frame.save(local, format="PNG")


def _colorful_source(phase: int, *, width: int = 200, height: int = 450) -> Image.Image:
    """Nontrivial colorful gradient/checker source with chroma and luma variation."""
    img = Image.new("RGB", (width, height))
    px = img.load()
    for y in range(height):
        for x in range(width):
            r = (x * 7 + y * 3 + phase * 53) % 256
            g = (y * 5 + (x // 3) * 11 + phase * 71) % 256
            b = ((x ^ y) * 3 + phase * 29) % 256
            px[x, y] = (r, g, b)
    return img


def _reload_analyze(path: Path, *, stage: str, ts: float, crop_path: str):
    with Image.open(path) as saved:
        assert saved.size == ANALYSIS_SIZE
        assert saved.mode == "RGB"
        return analyze_crop_image(saved, stage=stage, ts=ts, crop_path=crop_path)


def test_saved_crop_reanalysis_matches_capture_and_direct_analysis(tmp_path):
    source = _colorful_source(1)
    phone = _ExactScreencapPhone([source])
    save_path = tmp_path / "crops" / "watch-001-start.png"

    frame, err = capture_central_crop(
        phone,
        "instagram",
        stage="start",
        ts=1.5,
        long_form=False,
        save_path=save_path,
        rel_root=tmp_path,
    )
    assert err == ""
    assert frame is not None
    assert save_path.is_file()
    assert phone.local_paths and phone.local_paths[0].name == "raw.png"
    assert phone.local_paths[0].parent != save_path.parent

    reloaded = _reload_analyze(save_path, stage="start", ts=1.5, crop_path=frame.crop_path)
    assert reloaded.sha256 == frame.sha256
    assert reloaded.luma_std == frame.luma_std
    assert reloaded.unique_bins == frame.unique_bins
    assert reloaded.non_blank == frame.non_blank
    assert reloaded.summary() == frame.summary()
    assert reloaded.image is not None and frame.image is not None
    assert reloaded.image.tobytes() == frame.image.tobytes()

    # No save/resave path: analyzing the cropped source directly gives the same canonical pixels.
    width, height = source.size
    box = crop_box_for("instagram", width, height, long_form=False)
    direct = analyze_crop_image(
        source.crop(box).convert("RGB"),
        stage="start",
        ts=1.5,
        crop_path=frame.crop_path,
    )
    assert direct.sha256 == frame.sha256
    assert direct.luma_std == frame.luma_std
    assert direct.unique_bins == frame.unique_bins
    assert direct.non_blank == frame.non_blank
    assert direct.summary() == frame.summary()
    assert direct.image is not None
    assert direct.image.tobytes() == frame.image.tobytes()


def test_saved_crop_reanalysis_z_preserves_motion_stats_and_verdict(tmp_path):
    sources = [_colorful_source(1), _colorful_source(2), _colorful_source(3)]
    phone = _ExactScreencapPhone(list(sources))
    stages = (("start", 10.0), ("middle", 14.0), ("end", 18.0))

    captured = []
    reloaded = []
    for stage, ts in stages:
        save_path = tmp_path / "crops" / f"watch-001-{stage}.png"
        frame, err = capture_central_crop(
            phone,
            "tiktok",
            stage=stage,
            ts=ts,
            long_form=False,
            save_path=save_path,
            rel_root=tmp_path,
        )
        assert err == ""
        assert frame is not None
        captured.append(frame)
        reloaded.append(_reload_analyze(save_path, stage=stage, ts=ts, crop_path=frame.crop_path))

    for cap, rel in zip(captured, reloaded):
        assert rel.sha256 == cap.sha256
        assert rel.luma_std == cap.luma_std
        assert rel.unique_bins == cap.unique_bins
        assert rel.non_blank == cap.non_blank
        assert rel.summary() == cap.summary()

    cap_pair_1 = compare_crop_pair(captured[0], captured[1], pair="start->middle").to_dict()
    cap_pair_2 = compare_crop_pair(captured[1], captured[2], pair="middle->end").to_dict()
    rel_pair_1 = compare_crop_pair(reloaded[0], reloaded[1], pair="start->middle").to_dict()
    rel_pair_2 = compare_crop_pair(reloaded[1], reloaded[2], pair="middle->end").to_dict()
    assert rel_pair_1 == cap_pair_1
    assert rel_pair_2 == cap_pair_2

    common = dict(
        app="tiktok",
        long_form=False,
        start_identity=("hololive_official", "hololive clip"),
        middle_identity=("hololive_official", "hololive clip"),
        end_identity=("hololive_official", "hololive clip"),
    )
    cap_verdict = evaluate_playback_proof(frames=captured, **common)
    rel_verdict = evaluate_playback_proof(frames=reloaded, **common)
    assert cap_verdict.verified is True
    assert rel_verdict.verified is True
    assert rel_verdict.to_dict() == cap_verdict.to_dict()


def test_temp_directory_cannot_authorize_checkout_writes(monkeypatch):
    from robotapp.warmup import playback_proof as proof

    repo = Path(__file__).resolve().parents[1]
    for temp in (repo, repo.parent):
        monkeypatch.setattr(proof.tempfile, "gettempdir", lambda: str(temp))
        assert not proof._save_path_allowed(repo / "robotapp" / "crop.png")
        scratch = repo / "pytest-of-test" / "test-crop" / "crop.png"
        assert proof._save_path_allowed(scratch)
        assert not proof._save_path_allowed(scratch, live_strict=True)


def test_offline_double_retains_temp_dir_but_rejects_tracked_repo_and_escapes(tmp_path):
    source = _colorful_source(1)
    phone = _ExactScreencapPhone([source, source])
    tracked_bad = Path(__file__).resolve().parents[1] / "robotapp" / "never_saved_offline.png"
    escape_bad = tmp_path / ".." / "escape.png"

    for bad in (tracked_bad, escape_bad):
        frame, err = capture_central_crop(
            phone,
            "instagram",
            stage="start",
            ts=1.0,
            save_path=bad,
        )
        assert frame is None
        assert err == "start:unsafe_save_path"
        assert not bad.exists()
    assert phone.local_paths == []

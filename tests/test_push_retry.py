"""2026-12-11: a slow Wi-Fi link made the first MediaStore stage fail in silence; Chrome timed out next."""

from pathlib import Path

from robotapp import adb, media


def test_push_timeout_grows_with_the_file(tmp_path: Path) -> None:
    small = tmp_path / "s.mp4"
    small.write_bytes(b"x" * 1000)
    big = tmp_path / "b.mp4"
    big.write_bytes(b"x" * 20_000_000)
    assert adb.push_timeout_s(small) == 300.0
    assert adb.push_timeout_s(big) == 60.0 + 20_000_000 / adb.PUSH_SLOW_BPS   # 560 s
    assert adb.push_timeout_s(tmp_path / "missing.mp4") == 300.0


def test_a_second_mediastore_try_comes_before_the_browser(tmp_path: Path, monkeypatch) -> None:
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x" * 10)
    tries: list[int] = []

    def stage(phone, local, user_id, remote_name):
        tries.append(user_id)
        return None if len(tries) == 1 else f"/storage/emulated/{user_id}/DCIM/Camera/{remote_name}"

    def browser(*a, **k):
        raise AssertionError("the browser fallback must not run when the second MediaStore try works")

    monkeypatch.setattr(media, "_push_via_mediastore", stage)
    monkeypatch.setattr(media, "_push_via_browser", browser)
    monkeypatch.setattr(media, "_record_staged", lambda *a: None)
    out = media.push_video(object(), clip, 12, "VID_x.mp4", sanitize=False)
    assert out.endswith("/VID_x.mp4") and tries == [12, 12]


def test_a_slow_first_try_goes_straight_to_the_browser(tmp_path: Path, monkeypatch) -> None:
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x" * 10)
    clock = iter([0.0, 500.0])          # the first try took 500 s: a slow link, no second MediaStore try
    tries: list[int] = []
    monkeypatch.setattr(media.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(media, "_push_via_mediastore", lambda *a: tries.append(1))
    monkeypatch.setattr(media, "_push_via_browser", lambda p, s, u, n: f"/storage/emulated/{u}/Download/{n}")
    monkeypatch.setattr(media, "_record_staged", lambda *a: None)
    out = media.push_video(object(), clip, 12, "VID_y.mp4", sanitize=False)
    assert out.endswith("/Download/VID_y.mp4") and tries == [1]


def test_profile_images_also_get_a_second_quick_try(tmp_path: Path, monkeypatch) -> None:
    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    tries: list[int] = []

    def stage(*a, **k):
        tries.append(1)
        return None if len(tries) == 1 else "/storage/emulated/11/Pictures/IMG_x.png"

    monkeypatch.setattr(media, "_stage_via_mediastore", stage)
    assert media.push_image(object(), img, 11, "IMG_x.png").endswith("IMG_x.png") and len(tries) == 2

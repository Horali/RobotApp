"""Regression tests for Upload Sandwich continuity settings, battery guard dedup, and TouchSynthesizer index cache."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from robotapp import sitting as sitting_mod
from robotapp.adb import Battery
from robotapp.config import Settings
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import POSTED, PostResult, PostSpec
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.post.tiktok import TIKTOK_US, TikTokPoster
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.sitting import Sitting
from robotapp.touch_model import TouchSynthesizer
from robotapp.ui import Element
from robotapp.window import WIB, WindowGuard


def _el(text: str = "", desc: str = "") -> Element:
    return Element(text=text, desc=desc, bounds=(0, 0, 100, 100), resource_id="", clickable=True, enabled=True)


def _run_sandwich_case(
    tmp_path: Path,
    monkeypatch,
    *,
    skip_poster_engage_with_post_stay: bool | None = None,
    reuse_prebrowse_app: bool | None = None,
    job_id: str = "j-sandwich",
) -> tuple[list[PostResult], list[tuple[bool, bool]], list[tuple[str, tuple[float, float]]]]:
    phone = FakePhone(guard=WindowGuard(clock=lambda: datetime(2026, 12, 10, 7, 30, tzinfo=WIB)))
    screen = FakeScreen([_el("For You"), _el("Profile")])
    journal = Journal(tmp_path / f"{job_id}.db")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"small-clip")

    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/external/video/media/9")
    monkeypatch.setattr(sitting_mod, "prune_robot_videos", lambda p, u: 0)
    monkeypatch.setattr(sitting_mod, "check_network_mode_for_platforms", lambda *a, **kw: None)

    sandwich_engages: list[tuple[str, tuple[float, float]]] = []
    monkeypatch.setattr(
        sitting_mod,
        "engage",
        lambda ph, mins=(3.0, 5.0), **kw: sandwich_engages.append((str(kw.get("platform")), tuple(mins))) or 180.0,
    )

    observed_flags: list[tuple[bool, bool]] = []

    class _SpyTikTokPoster:
        def __init__(self, *args, **kwargs) -> None:
            self.skip_engage = False
            self.already_open = False

        def post(self, spec: PostSpec, dry_run: bool = False):
            observed_flags.append((self.skip_engage, self.already_open))
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://www.tiktok.com/@b/video/1")

    monkeypatch.setattr(sitting_mod, "TikTokPoster", _SpyTikTokPoster)

    sitting = Sitting.from_json({
        "proto": 1,
        "job_id": job_id,
        "brand": "speed",
        "user": 10,
        "upload_sandwich": {
            "first_pre_browse_minutes": [3, 5],
            "pre_browse_minutes": [2, 4],
            "post_stay_minutes": [3, 5],
            "post_stay_wait_upload": True,
        },
        "posts": [{"upload_id": "u1", "platform": "tiktok", "video": str(clip)}],
    })
    results = sitting_mod.run(
        sitting,
        phone,
        screen,
        journal,
        None,
        lambda _e: None,
        shots_dir=tmp_path / "shots",
        skip_poster_engage_with_post_stay=skip_poster_engage_with_post_stay,
        reuse_prebrowse_app=reuse_prebrowse_app,
    )
    journal.close()
    return results, observed_flags, sandwich_engages


def test_sitting_upload_sandwich_settings_default_off_and_env_override(tmp_path: Path, monkeypatch) -> None:
    empty_env = tmp_path / ".env"
    monkeypatch.delenv("ROBOTAPP_SKIP_POSTER_ENGAGE_WITH_POST_STAY", raising=False)
    monkeypatch.delenv("ROBOTAPP_REUSE_PREBROWSE_APP", raising=False)

    assert Settings().skip_poster_engage_with_post_stay is False
    assert Settings().reuse_prebrowse_app is False
    loaded_off = Settings.load(empty_env)
    assert loaded_off.skip_poster_engage_with_post_stay is False
    assert loaded_off.reuse_prebrowse_app is False

    # Default OFF preserves exact old behavior: poster.skip_engage=False and poster.already_open=False.
    res_off, flags_off, engages_off = _run_sandwich_case(tmp_path, monkeypatch, job_id="j-off")
    assert len(res_off) == 1 and res_off[0].ok
    assert flags_off == [(False, False)]
    assert len(engages_off) == 2

    # Env vars ON enable both flags cleanly through Settings.load() and sitting.run().
    monkeypatch.setenv("ROBOTAPP_SKIP_POSTER_ENGAGE_WITH_POST_STAY", "1")
    monkeypatch.setenv("ROBOTAPP_REUSE_PREBROWSE_APP", "1")
    loaded_on = Settings.load(empty_env)
    assert loaded_on.skip_poster_engage_with_post_stay is True
    assert loaded_on.reuse_prebrowse_app is True
    res_env_on, flags_env_on, engages_env_on = _run_sandwich_case(tmp_path, monkeypatch, job_id="j-env-on")
    assert len(res_env_on) == 1 and res_env_on[0].ok
    assert flags_env_on == [(True, True)]
    assert len(engages_env_on) == 2


def test_sitting_upload_sandwich_sets_skip_engage_and_already_open_when_enabled(tmp_path: Path, monkeypatch) -> None:
    results, observed_flags, sandwich_engages = _run_sandwich_case(
        tmp_path,
        monkeypatch,
        skip_poster_engage_with_post_stay=True,
        reuse_prebrowse_app=True,
        job_id="j-on",
    )
    assert len(results) == 1 and results[0].ok
    assert observed_flags == [(True, True)]
    assert len(sandwich_engages) == 2


def test_posters_already_open_false_force_stops_and_true_reuses_home(tmp_path: Path) -> None:
    cases = [
        (TikTokPoster, TIKTOK_US, [_el("For You"), _el("Profile")]),
        (InstagramPoster, INSTAGRAM, [_el("For you"), _el("Your story")]),
        (YouTubePoster, YOUTUBE, [_el("Home"), _el("Shorts"), _el("You")]),
    ]
    for idx, (cls, pkg, home_els) in enumerate(cases):
        j = Journal(tmp_path / f"ao-{idx}.db")
        j.start_job(f"job-{idx}", "post")

        phone_off = FakePhone(guard=fake_guard())
        phone_off._fore = pkg
        poster_off = cls(phone_off, FakeScreen(home_els), j, f"job-{idx}", package=pkg, user=10, already_open=False)
        poster_off._open()
        assert any(c.startswith(f"am force-stop --user 10 {pkg}") for c in phone_off.commands)

        phone_on = FakePhone(guard=fake_guard())
        phone_on._fore = pkg
        poster_on = cls(phone_on, FakeScreen(home_els), j, f"job-{idx}", package=pkg, user=10, already_open=True)
        poster_on._open()
        assert not any(c.startswith(f"am force-stop --user 10 {pkg}") for c in phone_on.commands)
        assert poster_on.already_open is False
        j.close()


def test_guard_phone_reuses_fresh_battery_without_duplicate_dumpsys_and_enforces_limits(tmp_path: Path) -> None:
    spec = PostSpec(upload_id="u1", platform="tiktok", video=Path("clip.mp4"))

    phone_ok = FakePhone(guard=fake_guard())
    sitting_mod._guard_phone(phone_ok, spec, tmp_path / "inc", lambda _e: None, battery=Battery(80, 34.0, "2"))
    assert not any("dumpsys battery" in c for c in phone_ok.commands)

    phone_low = FakePhone(guard=fake_guard())
    with pytest.raises(NonRecoverableStop) as low_exc:
        sitting_mod._guard_phone(phone_low, spec, tmp_path / "inc", lambda _e: None, battery=Battery(10, 34.0, "2"))
    assert low_exc.value.kind == "battery"
    assert not any("dumpsys battery" in c for c in phone_low.commands)

    phone_hot = FakePhone(guard=fake_guard())
    with pytest.raises(NonRecoverableStop) as hot_exc:
        sitting_mod._guard_phone(phone_hot, spec, tmp_path / "inc", lambda _e: None, battery=Battery(80, 48.0, "2"))
    assert hot_exc.value.kind == "heat"


def test_instagram_skip_engage_skips_when_url_known_but_retries_when_url_missing(tmp_path: Path, monkeypatch) -> None:
    from robotapp.post import instagram as ig_mod

    engage_calls = [0]
    monkeypatch.setattr(ig_mod, "engage", lambda *a, **kw: engage_calls.__setitem__(0, engage_calls[0] + 1) or 5.0)

    def _run_ig(first_url: str | None, retry_url: str | None, skip_engage: bool, tag: str) -> PostResult:
        j = Journal(tmp_path / f"{tag}.db")
        j.start_job(tag, "post")
        phone = FakePhone(guard=fake_guard())
        screen = FakeScreen([
            _el("For you"),
            _el("Your story"),
            _el("Gallery"),
            _el("Write a caption"),
            _el("Share"),
        ])

        class _StubIG(InstagramPoster):
            def __init__(self) -> None:
                super().__init__(phone, screen, j, tag, user=10, skip_engage=skip_engage)
                self.reads = 0

            def _open(self) -> None: ...
            def _handle(self) -> str:
                return "@brand"
            def _open_reel_camera(self) -> None: ...
            def _pick(self, spec) -> None: ...
            def _editor_to_caption(self, spec) -> None: ...
            def _write_caption(self, spec) -> None: ...
            def _find_share(self) -> Element:
                return _el("Share")
            def _wait_shared(self, timeout_s=None, video=None) -> None: ...
            def _back_to_feed(self) -> None: ...
            def _read_new_link(self, pressed_at: float, tries: int = 4, wait_s: float = 30.0):
                self.reads += 1
                if self.reads == 1:
                    return first_url, None if first_url else "still uploading"
                return retry_url, None

        res = _StubIG().post(PostSpec(upload_id=f"u-{tag}", platform="instagram", video=Path("v.mp4"), length_s=30.0))
        j.close()
        return res

    # URL already known + skip_engage=True -> skips redundant poster engage().
    r_skip = _run_ig("https://www.instagram.com/reel/KNOWN1/", None, True, "ig-skip")
    assert r_skip.outcome == POSTED and r_skip.url == "https://www.instagram.com/reel/KNOWN1/"
    assert engage_calls[0] == 0

    # URL already known + skip_engage=False (default) -> runs poster engage().
    r_def = _run_ig("https://www.instagram.com/reel/KNOWN2/", None, False, "ig-def")
    assert r_def.outcome == POSTED and r_def.url == "https://www.instagram.com/reel/KNOWN2/"
    assert engage_calls[0] == 1

    # URL missing (still uploading) + skip_engage=True -> still runs engage() so link retry succeeds!
    r_retry = _run_ig(None, "https://www.instagram.com/reel/RETRY3/", True, "ig-retry")
    assert r_retry.outcome == POSTED and r_retry.url == "https://www.instagram.com/reel/RETRY3/"
    assert engage_calls[0] == 2


def test_touch_synthesizer_shares_cached_dataset_indices() -> None:
    s1 = TouchSynthesizer(seed=1, hardware_profile="infinix_mtk")
    s2 = TouchSynthesizer(seed=2, hardware_profile="infinix_mtk")
    assert s1._indices is s2._indices
    st1 = s1.tap(540, 1200)
    st2 = s2.tap(540, 1200)
    assert len(st1.samples) >= 2 and len(st2.samples) >= 2

"""2026-12-01 lessons: re-check the space's VPN between posts, and hold the space until every post is live."""

from pathlib import Path

from robotapp import sitting as sm
from robotapp.post.base import POSTED, PostResult
from robotapp.sitting import Sitting


def _sitting(tmp_path, posts=("instagram", "tiktok", "youtube"), hold=True):
    body = {"proto": 1, "job_id": "j1", "brand": "b", "user": 12,
            "posts": [{"upload_id": f"u{i}", "platform": p, "video": str(tmp_path / "missing.mp4")}
                      for i, p in enumerate(posts, 1)]}
    if hold:
        body["hold"] = {"release_file": str(tmp_path / "release"), "max_minutes": 1}
    return Sitting.from_json(body)


class _Journal:
    def start_job(self, *a, **k): pass
    def set_state(self, *a, **k): pass


class _Poster:
    made = []

    def __init__(self, phone, screen, journal, job_id, package=None, user=None, emit=None, shots_dir=None,
                 incidents_dir=None, ensure_vpn=None, reconnect_screen=None, **kw):
        pass

    def post(self, spec, dry_run=False):
        _Poster.made.append(spec.upload_id)
        return PostResult(spec.upload_id, spec.platform, "dry_run" if dry_run else POSTED, url="x")


class _Phone:
    def shell(self, *a, **k): return ""


def _patch(monkeypatch):
    _Poster.made = []
    for name in ("InstagramPoster", "TikTokPoster", "YouTubePoster"):
        monkeypatch.setattr(sm, name, _Poster)
    monkeypatch.setattr(sm, "post_allowed", lambda: True)
    monkeypatch.setattr(sm, "tiktok_package", lambda user: "tt")
    monkeypatch.setattr(sm, "hold", lambda *a, **k: "off")


def test_the_hold_contract_is_read(tmp_path):
    s = _sitting(tmp_path)
    assert s.release_file.endswith("release") and s.hold_minutes == 1


def test_vpn_is_checked_before_every_post_after_the_first(tmp_path, monkeypatch):
    _patch(monkeypatch)
    checks = []
    events = []
    results = sm.run(_sitting(tmp_path), _Phone(), None, _Journal(), None, events.append,
                     vpn_ok=lambda: checks.append(1) or True)
    assert len(checks) == 2 and [r.outcome for r in results] == [POSTED] * 3


def test_a_dropped_vpn_stops_the_rest_before_any_press(tmp_path, monkeypatch):
    _patch(monkeypatch)
    answers = iter([False, False])
    results = sm.run(_sitting(tmp_path), _Phone(), None, _Journal(), None, lambda e: None,
                     vpn_ok=lambda: next(answers))
    assert _Poster.made == ["u1"]
    assert [r.outcome for r in results] == [POSTED, "failed_before_post", "failed_before_post"]
    assert "VPN" in results[1].reason


class _Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t
    def sleep(self, s): self.t += s


def test_hold_waits_for_the_release_file_and_checks_the_vpn(tmp_path):
    s = _sitting(tmp_path)
    s.hold_minutes = 10
    clock, events, vpn = _Clock(), [], []

    def sleep(sec):
        clock.sleep(sec)
        if clock.t >= 150:
            Path(s.release_file).write_text("ok")
    out = sm.hold(s, events.append, vpn_ok=lambda: vpn.append(clock.t) or True, clock=clock, sleep=sleep)
    assert out == "released"
    assert len(vpn) == 2              # at 60 s and 120 s
    assert any(e.get("name") == "holding" for e in events)


def test_hold_gives_up_at_its_limit(tmp_path):
    s = _sitting(tmp_path)
    clock, events = _Clock(), []
    assert sm.hold(s, events.append, clock=clock, sleep=clock.sleep) == "timeout"
    assert events[-1]["name"] == "hold timeout"


def test_no_hold_asked_for_is_off(tmp_path):
    assert sm.hold(_sitting(tmp_path, hold=False), lambda e: None) == "off"


class _UriPoster(_Poster):
    """Records the media URI each post was handed (the share intent needs it)."""

    uris: list = []

    def post(self, spec, dry_run=False):
        _UriPoster.uris.append(spec.media_uri)
        return super().post(spec, dry_run=dry_run)


def _clip(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"video")
    return path


def _sitting_with(tmp_path, videos):
    body = {"proto": 1, "job_id": "j1", "brand": "b", "user": 12,
            "posts": [{"upload_id": f"u{i}", "platform": p, "video": str(path)}
                      for i, (p, path) in enumerate(zip(("instagram", "tiktok", "youtube"), videos), 1)]}
    return Sitting.from_json(body)


def _push_stub(monkeypatch):
    _UriPoster.uris = []
    pushed: list[str] = []

    def push(phone, local, user, name=None):
        pushed.append(local.name)
        return f"/storage/emulated/{user}/Download/{local.name}"

    monkeypatch.setattr(sm, "push_video", push)
    monkeypatch.setattr(sm, "find_media_uri", lambda phone, user, remote: f"content://media/{remote.rsplit('/', 1)[1]}")
    for name in ("InstagramPoster", "TikTokPoster", "YouTubePoster"):
        monkeypatch.setattr(sm, name, _UriPoster)
    monkeypatch.setattr(sm, "post_allowed", lambda: True)
    monkeypatch.setattr(sm, "tiktok_package", lambda user: "tt")
    monkeypatch.setattr(sm, "hold", lambda *a, **k: "off")
    return pushed


def test_one_push_serves_every_post_of_the_same_clip(tmp_path, monkeypatch):
    """2026-12-03: the second and third posts got no media URI at all, so TikTok fell back to the camera."""
    pushed = _push_stub(monkeypatch)
    clip = _clip(tmp_path, "same.mp4")
    results = sm.run(_sitting_with(tmp_path, [clip, clip, clip]), _Phone(), None, _Journal(), None, lambda e: None)
    assert pushed == ["same.mp4"]
    assert [r.outcome for r in results] == [POSTED] * 3
    assert _UriPoster.uris == ["content://media/same.mp4"] * 3


def test_a_clip_is_pushed_again_after_another_one_went_in_between(tmp_path, monkeypatch):
    """The gallery shows the clip pushed last: a repeat of an older clip must go back on top."""
    pushed = _push_stub(monkeypatch)
    first, second = _clip(tmp_path, "first.mp4"), _clip(tmp_path, "second.mp4")
    sm.run(_sitting_with(tmp_path, [first, second, first]), _Phone(), None, _Journal(), None, lambda e: None)
    assert pushed == ["first.mp4", "second.mp4", "first.mp4"]
    assert _UriPoster.uris == ["content://media/first.mp4", "content://media/second.mp4", "content://media/first.mp4"]


def test_hold_restores_app_after_vpn_check(tmp_path):
    s = _sitting(tmp_path)
    s.hold_minutes = 2
    clock, events, calls = _Clock(), [], []

    def sleep(sec):
        clock.sleep(sec)
        if clock.t >= 60:
            Path(s.release_file).write_text("ok")

    out = sm.hold(
        s, events.append,
        vpn_ok=lambda: calls.append("vpn") or True,
        clock=clock, sleep=sleep, vpn_every_s=30.0,
        restore_app=lambda: calls.append("restore"),
    )
    assert out == "released"
    assert calls == ["vpn", "restore"]


def test_heal_vpn_interval_restores_only_when_focus_left_poster(monkeypatch):
    from robotapp.post.base import heal_vpn_interval

    started: list[tuple[str, int]] = []

    class _StubPhone:
        def __init__(self, focus: str) -> None:
            self._focus = focus

        def focused_window(self) -> str:
            return self._focus

        def start_app(self, pkg: str, user: int) -> None:
            started.append((pkg, user))

    now = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    vpn_calls: list[int] = []

    # Under 30s -> skipped
    last = heal_vpn_interval(_StubPhone("io.nekohasekai.sfa"), "com.instagram.android", 10, lambda: vpn_calls.append(1), 85.0)
    assert last == 85.0 and vpn_calls == []

    # Over 30s, focus on poster -> VPN runs, no start_app needed
    now[0] = 120.0
    last = heal_vpn_interval(_StubPhone("mCurrentFocus=Window{u10 com.instagram.android/MainActivity}"), "com.instagram.android", 10, lambda: vpn_calls.append(1), 85.0)
    assert last == 120.0 and len(vpn_calls) == 1 and started == []

    # Over 30s, SFA stole focus -> poster app is brought back to front
    now[0] = 155.0
    last = heal_vpn_interval(_StubPhone("mCurrentFocus=Window{u10 io.nekohasekai.sfa/MainActivity}"), "com.instagram.android", 10, lambda: vpn_calls.append(1), 120.0)
    assert last == 155.0 and len(vpn_calls) == 2 and started == [("com.instagram.android", 10)]

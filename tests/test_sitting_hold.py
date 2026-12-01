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

    def __init__(self, phone, screen, journal, job_id, package=None, user=None, emit=None, shots_dir=None):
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

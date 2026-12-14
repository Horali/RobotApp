"""Rule 6 at the sitting level (docs/self-healing.md §6): a human wall or a hot phone ends the sitting.

The posts that were never pressed get no `done` event (ClipMaker puts them back on the line), the
press already in the journal is never re-opened, and `cmd_sitting` answers EXIT_NEEDS.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from robotapp import cli, sitting as sitting_module
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import FAILED, POSTED, UNSURE, PostResult, PostSpec
from robotapp.sitting import Sitting

WIB = timezone(timedelta(hours=7))


def _sitting(tmp_path: Path, platforms=("tiktok", "youtube"), user=10, hold=None) -> Sitting:
    posts = []
    for i, platform in enumerate(platforms):
        video = tmp_path / f"clip{i}.mp4"
        video.write_bytes(b"video")
        posts.append(PostSpec(upload_id=f"up{i}", platform=platform, video=video, length_s=30.0, caption="c"))
    return Sitting(job_id="job1", brand="Speed", posts=posts, user=user,
                   release_file=str(tmp_path / "release") if hold else "",
                   hold_minutes=hold or 0.0)


class _Poster:
    """A poster that answers from a script: a result, or an exception to raise for that upload."""

    script: dict = {}
    seen: list = []

    def __init__(self, phone, screen, journal, job_id, **kw):
        self.kw = kw
        self.journal = journal
        _Poster.seen.append({**kw, "screen": screen})

    def post(self, spec, dry_run=False):
        answer = _Poster.script[spec.upload_id]
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture
def rig(tmp_path, monkeypatch):
    _Poster.script = {}
    _Poster.seen = []
    monkeypatch.setattr(sitting_module, "TikTokPoster", _Poster)
    monkeypatch.setattr(sitting_module, "YouTubePoster", _Poster)
    monkeypatch.setattr(sitting_module, "InstagramPoster", _Poster)
    # No real push and no MediaStore poll: these tests are about the stop, not the transport.
    monkeypatch.setattr(sitting_module, "push_video", lambda phone, video, user: "/sdcard/clip.mp4")
    monkeypatch.setattr(sitting_module, "find_media_uri", lambda phone, user, remote: "content://media/1")
    journal = Journal(tmp_path / "robot.db")
    return tmp_path, journal


@pytest.fixture(autouse=True)
def inside_the_window(monkeypatch):
    """A sitting only posts inside 06:00-10:00 WIB; pin the clock to 07:00 whatever the real time is."""
    from robotapp.window import WIB as window_wib

    fixed = datetime(2026, 12, 4, 7, 0, tzinfo=window_wib)
    monkeypatch.setattr(sitting_module, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: fixed)}))
    monkeypatch.setattr(sitting_module, "post_allowed", lambda: True)


def _events(emitted):
    return [e for e in emitted if e.get("t") == "needs"]


def test_a_brand_stop_ends_the_sitting_and_leaves_the_rest_unreported(rig):
    tmp_path, journal = rig
    sitting = _sitting(tmp_path)
    _Poster.script["up0"] = NonRecoverableStop("a CAPTCHA is on screen", scope="brand", kind="captcha")
    emitted = []
    with pytest.raises(NonRecoverableStop) as caught:
        sitting_module.run(sitting, FakePhone(guard=fake_guard()), FakeScreen(), journal, None, emitted.append,
                           incidents_dir=tmp_path / "incidents")
    assert caught.value.scope == "brand"
    needs = _events(emitted)
    assert len(needs) == 1 and needs[0]["scope"] == "brand" and needs[0]["post"] == "up0"
    assert needs[0]["brand"] == "Speed"
    assert not [e for e in emitted if e.get("t") == "done"]      # up0 and up1 both stay on the line
    assert journal.job("job1")["state"] == "needs_human"
    journal.close()


def test_a_phone_stop_after_a_posted_one_keeps_the_post_and_never_holds(rig, monkeypatch):
    tmp_path, journal = rig
    sitting = _sitting(tmp_path, hold=20)
    _Poster.script["up0"] = PostResult("up0", "tiktok", POSTED, url="https://t.tiktok.com/x")
    _Poster.script["up1"] = NonRecoverableStop("phone at 47.0 C", scope="phone", kind="heat")
    held = []
    monkeypatch.setattr(sitting_module, "hold", lambda *a, **kw: held.append(1))
    emitted = []
    with pytest.raises(NonRecoverableStop) as caught:
        sitting_module.run(sitting, FakePhone(guard=fake_guard()), FakeScreen(), journal, None, emitted.append,
                           incidents_dir=tmp_path / "incidents")
    assert caught.value.scope == "phone"
    done = [e for e in emitted if e.get("t") == "done"]
    assert [e["post"] for e in done] == ["up0"]                  # up1: no done event, it waits
    assert _events(emitted)[0]["scope"] == "phone"
    assert held == []                                            # a hot phone is let go at once
    journal.close()


def test_a_pressed_post_is_reported_unsure_so_it_is_never_unclaimed(rig):
    tmp_path, journal = rig
    sitting = _sitting(tmp_path, platforms=("tiktok",))
    journal.start_job("job1", "sitting")
    journal.claim_press("job1", "up0", "tiktok")
    _Poster.script["up0"] = NeedsHuman("a code is needed", screenshot=None)
    emitted = []
    with pytest.raises(NeedsHuman):
        sitting_module.run(sitting, FakePhone(guard=fake_guard()), FakeScreen(), journal, None, emitted.append,
                           incidents_dir=tmp_path / "incidents")
    done = [e for e in emitted if e.get("t") == "done"]
    assert len(done) == 1 and done[0]["outcome"] == UNSURE and done[0]["post"] == "up0"
    assert _events(emitted)[0]["scope"] == "brand"
    journal.close()


def test_a_hot_phone_between_posts_stops_before_the_next_poster(rig):
    tmp_path, journal = rig
    sitting = _sitting(tmp_path)
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 470
    _Poster.script["up0"] = PostResult("up0", "tiktok", POSTED, url="https://t.tiktok.com/x")
    emitted = []
    with pytest.raises(NonRecoverableStop) as caught:
        sitting_module.run(sitting, phone, FakeScreen(), journal, None, emitted.append,
                           incidents_dir=tmp_path / "incidents")
    assert caught.value.scope == "phone" and caught.value.kind == "heat"
    assert [kw for kw in _Poster.seen] == []                     # no poster ever opened the app
    assert [e["post"] for e in emitted if e.get("t") == "done"] == []
    bundles = list((tmp_path / "incidents").glob("*/*/incident.json"))
    assert json.loads(bundles[0].read_text(encoding="utf-8"))["result"] == "needs_human"
    journal.close()


def test_the_space_gets_the_vpn_callback_and_the_owner_user_never_does(rig):
    tmp_path, journal = rig
    for platform in ("tiktok", "youtube"):
        _Poster.script[f"up{0 if platform == 'tiktok' else 1}"] = PostResult(
            f"up{0 if platform == 'tiktok' else 1}", platform, FAILED)
    vpn = lambda: True
    sitting_module.run(_sitting(tmp_path), FakePhone(guard=fake_guard()), FakeScreen(), journal, None, lambda e: None,
                       vpn_ok=vpn, incidents_dir=tmp_path / "incidents")
    assert all(kw["ensure_vpn"] is vpn for kw in _Poster.seen)
    assert all(kw["incidents_dir"] == tmp_path / "incidents" for kw in _Poster.seen)
    _Poster.seen.clear()
    sitting_module.run(_sitting(tmp_path, platforms=("tiktok",), user=0), FakePhone(guard=fake_guard()),
                       FakeScreen(), journal, None, lambda e: None, vpn_ok=vpn,
                       incidents_dir=tmp_path / "incidents")
    assert _Poster.seen[0]["ensure_vpn"] is None                 # never a VPN on the owner user
    journal.close()


def test_cmd_sitting_answers_exit_needs_and_never_says_it_twice(tmp_path, monkeypatch):
    body = {"proto": 1, "job_id": "job1", "brand": "Speed", "user": 10,
            "posts": [{"upload_id": "up0", "platform": "tiktok", "video": str(tmp_path / "c.mp4")}]}
    (tmp_path / "c.mp4").write_bytes(b"video")
    job = tmp_path / "job.json"
    job.write_text(json.dumps(body), encoding="utf-8")
    emitted = []
    stop = NonRecoverableStop("a CAPTCHA is on screen", scope="brand", kind="captcha")

    def fake_run(*a, **kw):
        stop._emitted = True          # the sitting already reported it
        raise stop

    monkeypatch.setattr(cli, "run_sitting", fake_run, raising=False)
    monkeypatch.setattr(sitting_module, "run", fake_run)
    monkeypatch.setattr(cli, "ensure_vpn", lambda *a, **kw: True)
    monkeypatch.setattr(cli, "build", lambda args, settings: (FakePhone(guard=fake_guard()), None))
    monkeypatch.setattr(cli, "screen_for", lambda phone, settings: FakeScreen())
    monkeypatch.setattr(cli, "enter_space", lambda phone, user: None)
    monkeypatch.setattr(cli, "leave_space", lambda phone: emitted.append({"t": "left"}))
    monkeypatch.setattr(cli, "emit", emitted.append)
    args = type("A", (), {"file": str(job), "dry_run": False})()
    settings = type("S", (), {"shots_dir": tmp_path / "shots", "data_dir": tmp_path,
                              "db_path": tmp_path / "robot.db", "chameleon_url": "", "chameleon_token": ""})()
    assert cli.cmd_sitting(args, settings) == cli.EXIT_NEEDS
    assert [e["t"] for e in emitted] == ["left"]                 # one `needs` at most, and the space left


def test_cmd_sitting_wakes_before_running_and_clears_stayon_after(tmp_path, monkeypatch):
    body = {"proto": 1, "job_id": "job1", "brand": "Speed", "user": 10,
            "posts": [{"upload_id": "up0", "platform": "tiktok", "video": str(tmp_path / "c.mp4")}]}
    (tmp_path / "c.mp4").write_bytes(b"video")
    job = tmp_path / "job.json"
    job.write_text(json.dumps(body), encoding="utf-8")
    phone = FakePhone(guard=fake_guard())
    order: list[str] = []
    orig_shell = phone.shell

    def tracked_shell(command, timeout=60):
        if "KEYCODE_WAKEUP" in command or "stayon" in command:
            order.append(command)
        return orig_shell(command, timeout)

    phone.shell = tracked_shell
    monkeypatch.setattr(cli, "build", lambda args, settings: (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda p, settings: (order.append("screen_for"), FakeScreen())[1])
    monkeypatch.setattr(cli, "enter_space", lambda p, user: order.append("enter_space"))
    monkeypatch.setattr(cli, "ensure_vpn", lambda *a, **kw: (order.append("ensure_vpn"), False)[1])
    monkeypatch.setattr(cli, "leave_space", lambda p: order.append("leave_space"))
    monkeypatch.setattr(cli, "emit", lambda e: None)
    args = type("A", (), {"file": str(job), "dry_run": False})()
    settings = type("S", (), {"shots_dir": tmp_path / "shots", "data_dir": tmp_path,
                              "db_path": tmp_path / "robot.db", "chameleon_url": "", "chameleon_token": ""})()

    assert cli.cmd_sitting(args, settings) == cli.EXIT_ERROR
    assert "input keyevent KEYCODE_WAKEUP" in order[:order.index("screen_for")]
    assert "svc power stayon true" not in order
    assert order[-2:] == ["svc power stayon false", "leave_space"]


def test_enter_space_starts_stopped_secondary_user_and_leave_space_stops_running_spaces(monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    monkeypatch.setattr(cli, "_close_popups", lambda phone: None)
    phone = FakePhone(guard=fake_guard())
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:c13} running",
        "\tUserInfo{10:Speed Clips:410} running",
        "\tUserInfo{11:US 1:410} ",
        "\tUserInfo{12:Timmy Clips:410} running",
    ]
    cli.enter_space(phone, 10)
    assert phone.current == 10
    assert "am start-user 10" in phone.commands
    assert "am switch-user 10" in phone.commands

    cli.leave_space(phone)
    assert phone.current == 0
    assert "am switch-user 0" in phone.commands
    assert "am stop-user -f 10" in phone.commands
    assert "am stop-user -f 12" in phone.commands
    assert "am stop-user -f 11" not in phone.commands
    assert "am stop-user -f 0" not in phone.commands


def test_dry_run_sitting_prunes_robot_videos_and_stops_previous_poster(rig):
    tmp_path, journal = rig
    sitting = _sitting(tmp_path, platforms=("youtube", "tiktok"))
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 410  # warm phone must not enter any mid-sitting sleep wait

    _Poster.script["up0"] = PostResult("up0", "youtube", "dry_run")
    _Poster.script["up1"] = PostResult("up1", "tiktok", "dry_run")
    emitted: list[dict] = []
    results = sitting_module.run(sitting, phone, FakeScreen(), journal, None, emitted.append,
                                 dry_run=True, incidents_dir=tmp_path / "incidents")

    assert [r.outcome for r in results] == ["dry_run", "dry_run"]
    assert not any(e.get("name") == "cooling" for e in emitted)
    assert "input keyevent KEYCODE_SLEEP" not in phone.commands
    assert any("am force-stop --user 10 com.google.android.youtube" in c for c in phone.commands)
    assert any("content delete --user 10" in c for c in phone.commands)
    journal.close()


def test_dry_run_secondary_space_cools_on_owner_user_with_space_stopped_between_warm_posts(rig, monkeypatch):
    tmp_path, journal = rig
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    monkeypatch.setattr(cli, "_close_popups", lambda phone: None)
    sitting = _sitting(tmp_path)
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 432   # [NFP] a dry run cools at the real run's 42 C now
    phone.current = 10
    phone.user_rows = [
        "Users:",
        "\tUserInfo{0:Owner:c13} running",
        "\tUserInfo{10:Speed Clips:410} running",
    ]
    screen1 = FakeScreen()
    screen2 = FakeScreen()
    _Poster.script["up0"] = PostResult("up0", "tiktok", "dry_run")
    _Poster.script["up1"] = PostResult("up1", "youtube", "dry_run")
    emitted: list[dict] = []

    results = sitting_module.run(
        sitting,
        phone,
        screen1,
        journal,
        None,
        emitted.append,
        dry_run=True,
        incidents_dir=tmp_path / "incidents",
        cool_space=lambda: cli._cool_secondary_space(
            phone, 10, lambda: screen2, emitted.append, poll_s=0.0,
            sleep=lambda s: setattr(phone, "battery_temp", 386),
        ),
    )

    assert [r.outcome for r in results] == ["dry_run", "dry_run"]
    assert phone.commands.index("am stop-user -f 10") < phone.commands.index("input keyevent KEYCODE_SLEEP")
    assert any(e.get("t") == "info" and e.get("name") == "cooling between posts" for e in emitted)
    assert "am start-user 10" in phone.commands
    assert "am switch-user 10" in phone.commands
    assert _Poster.seen[0]["screen"] is screen1
    assert _Poster.seen[1]["screen"] is screen2
    journal.close()

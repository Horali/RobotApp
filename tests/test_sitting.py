"""The sitting contract (PLAN §8.2): what ClipMaker sends, and what the robot refuses."""

import pytest

from robotapp.errors import RobotError
from robotapp.sitting import Sitting

BODY = {
    "proto": 1,
    "job_id": "job-1",
    "brand": "G2GChannel Clips",
    "user": 0,
    "time_zone": "Asia/Jakarta",
    "posts": [
        {
            "upload_id": "u1",
            "platform": "tiktok",
            "video": "C:/clips/x.mp4",
            "length_s": 61.6,
            "caption": "a caption",
            "hashtags": ["#g2g", "#shorts"],
        }
    ],
    "engage_minutes": [3, 5],
    "must_finish_by": "2026-11-18T02:00:00Z",
}


def test_a_sitting_is_read_as_the_plan_describes() -> None:
    sitting = Sitting.from_json(BODY)
    assert sitting.job_id == "job-1"
    assert sitting.user == 0
    assert sitting.time_zone == "Asia/Jakarta"
    assert sitting.engage_minutes == (3.0, 5.0)
    assert sitting.must_finish_by is not None and sitting.must_finish_by.tzinfo is not None
    post = sitting.posts[0]
    assert post.upload_id == "u1"
    assert post.platform == "tiktok"
    assert post.length_s == 61.6
    assert post.hashtags == ["#g2g", "#shorts"]


def test_a_naive_deadline_is_read_as_wib() -> None:
    sitting = Sitting.from_json({**BODY, "must_finish_by": "2026-11-18T09:55:00"})
    assert sitting.must_finish_by is not None
    assert sitting.must_finish_by.utcoffset().total_seconds() == 7 * 3600


def test_another_protocol_version_is_refused() -> None:
    with pytest.raises(RobotError):
        Sitting.from_json({**BODY, "proto": 2})


def test_a_sitting_without_a_job_id_is_refused() -> None:
    with pytest.raises(RobotError):
        Sitting.from_json({**BODY, "job_id": ""})


def test_a_sitting_without_a_user_is_refused(tmp_path, capsys) -> None:
    """Never guess the space. On 2026-11-20 a sitting with no user ran in whichever user was in front
    - the owner user, the user's own Instagram - one step from posting there."""
    import argparse
    import json

    from robotapp.cli import EXIT_ERROR, cmd_sitting
    from robotapp.config import Settings

    body = {k: v for k, v in BODY.items() if k != "user"}
    path = tmp_path / "sitting.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    args = argparse.Namespace(file=str(path), dry_run=True, fake=True, json=False)
    settings = Settings(data_dir=tmp_path / "data")
    assert cmd_sitting(args, settings) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "refusing to guess" in out


def test_sitting_emits_budget_and_defers_posts_when_budget_expires(monkeypatch, tmp_path) -> None:
    """Section 5: sitting logs/emits its budget at start and stops starting new posts once the budget ends."""
    from datetime import datetime, timedelta

    from robotapp import sitting as sitting_mod
    from robotapp.fake import FakePhone, FakeScreen, fake_guard
    from robotapp.journal import Journal
    from robotapp.post.base import FAILED, PostSpec
    from robotapp.sitting import Sitting, run
    from robotapp.window import WIB

    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    # Already-expired deadline simulates a sitting that has used up its allocated budget before post 1/2.
    past = datetime.now(WIB) - timedelta(seconds=5)
    sitting = Sitting(
        job_id="job-budget",
        brand="G2GChannel Clips",
        user=0,
        posts=[
            PostSpec(upload_id="u1", platform="youtube", video=tmp_path / "missing1.mp4"),
            PostSpec(upload_id="u2", platform="tiktok", video=tmp_path / "missing2.mp4"),
        ],
        must_finish_by=past,
        budget_minutes=45.0,
        budget_info={"brands_due": 2, "gap_reserve_min": 16.0},
    )
    events: list[dict] = []
    phone = FakePhone(guard=fake_guard())
    screen = FakeScreen()
    journal = Journal(tmp_path / "robot.db")
    try:
        results = run(sitting, phone, screen, journal, chameleon=None, emit=events.append, dry_run=True)  # type: ignore[arg-type]
    finally:
        journal.close()

    budget_events = [e for e in events if e.get("t") == "info" and e.get("name") == "sitting_budget"]
    assert len(budget_events) == 1
    assert budget_events[0]["budget_minutes"] == 45.0
    assert budget_events[0]["brands_due"] == 2
    assert len(results) == 2
    assert all(r.outcome == FAILED for r in results)
    assert all("deadline" in (r.reason or "") or "budget" in (r.reason or "") for r in results)


def test_first_post_deadline_is_read_and_checked():
    from datetime import datetime, timedelta, timezone

    from robotapp.post.base import FirstPostExpired

    deadline = datetime(2026, 12, 14, tzinfo=timezone.utc)
    post = {**BODY["posts"][0], "first_post_valid_until": deadline.isoformat()}
    spec = Sitting.from_json({**BODY, "posts": [post]}).posts[0]
    spec.check_first_post(deadline - timedelta(seconds=1))
    with pytest.raises(FirstPostExpired):
        spec.check_first_post(deadline)
    with pytest.raises(RobotError):
        Sitting.from_json({**BODY, "posts": [{**post, "first_post_valid_until": "2026-12-14T00:00:00"}]})

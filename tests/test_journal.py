"""The write-ahead journal (PLAN §6.4): Post is pressed once, and the record survives a crash."""

from pathlib import Path

from robotapp.journal import ABORTED_BEFORE_SUBMIT, FAILED, POSTED, PRESSED, UNSURE, Journal, write_status


def journal(tmp_path: Path) -> Journal:
    return Journal(tmp_path / "robot.db")


def test_post_pressed_is_written_once(tmp_path) -> None:
    j = journal(tmp_path)
    j.start_job("job-1", "post")
    assert j.mark("job-1", PRESSED, "upload-1", "tiktok") is True
    assert j.mark("job-1", PRESSED, "upload-1", "tiktok") is False  # the second tap is refused
    assert j.pressed("job-1", "upload-1") is True
    assert j.pressed("job-1", "upload-2") is False
    j.close()


def test_the_record_survives_a_restart(tmp_path) -> None:
    path = tmp_path / "robot.db"
    first = Journal(path)
    first.start_job("job-1", "post")
    first.mark("job-1", PRESSED, "upload-1", "tiktok")
    first.close()

    again = Journal(path)
    assert again.pressed("job-1", "upload-1") is True
    assert again.mark("job-1", PRESSED, "upload-1", "tiktok") is False
    again.close()


def test_outcomes(tmp_path) -> None:
    j = journal(tmp_path)
    j.start_job("job-1", "post")
    j.mark("job-1", PRESSED, "upload-1")
    j.mark("job-1", UNSURE, "upload-1", detail={"reason": "upload not confirmed"})
    assert j.outcome("job-1", "upload-1") == UNSURE
    j.mark("job-1", POSTED, "upload-1", detail={"url": "https://tiktok.com/x"})
    assert j.outcome("job-1", "upload-1") == UNSURE  # unsure wins: the robot still looks for the post
    assert [e.event for e in j.events("job-1")] == [PRESSED, UNSURE, POSTED]
    j.close()


def test_failed_before_post_is_recorded(tmp_path) -> None:
    j = journal(tmp_path)
    j.start_job("job-1", "post")
    j.mark("job-1", FAILED, "upload-1", detail={"reason": "VPN down"})
    assert j.outcome("job-1", "upload-1") == FAILED
    assert j.pressed("job-1", "upload-1") is False
    j.close()


def test_a_press_claimed_in_one_job_is_refused_by_the_next(tmp_path) -> None:
    """One upload is one post. ClipMaker starts a new job per sitting, so the guard must outlive the job.

    Measured 2026-11-22: before this, TikTok's Post was pressed at 07:52, 07:57 and again at 06:03 the
    next morning, and Instagram's Share four times — each press was a fresh job.
    """
    j = journal(tmp_path)
    j.start_job("job-1", "post")
    assert j.claim_press("job-1", "upload-1", "tiktok") == (True, None)

    j.start_job("job-2", "post")
    may_press, why = j.claim_press("job-2", "upload-1", "tiktok")
    assert may_press is False
    assert "job-1" in (why or "")          # the operator can see where the press came from
    assert j.pressed("job-2", "upload-1") is False   # nothing was claimed by job-2
    j.close()

    again = Journal(tmp_path / "robot.db")           # and it survives a restart
    assert again.claim_press("job-3", "upload-1", "tiktok")[0] is False
    again.close()


def test_a_claim_is_released_only_on_purpose(tmp_path) -> None:
    """The one way back: a human looked at the account and saw that nothing was published."""
    j = journal(tmp_path)
    j.start_job("job-1", "post")
    assert j.claim_press("job-1", "upload-1", "tiktok")[0] is True
    assert j.release_press("upload-1", "looked: the profile has no video") == 1
    j.start_job("job-2", "post")
    assert j.claim_press("job-2", "upload-1", "tiktok") == (True, None)
    assert any(e.event == "press_released" for e in j.events("release-press-1"))
    j.close()


def test_status_file_is_written_atomically(tmp_path) -> None:
    path = tmp_path / "status.json"
    write_status(path, {"job": "post", "state": "running"})
    assert '"state": "running"' in path.read_text(encoding="utf-8")
    write_status(path, {"job": "post", "state": "idle"})
    assert '"state": "idle"' in path.read_text(encoding="utf-8")
    assert not path.with_suffix(".json.tmp").exists()


def test_account_tries_today_counts_live_only_per_app_user_day(tmp_path) -> None:
    from datetime import date

    j = journal(tmp_path)
    j.start_job("j1", "account_login", payload={"user": 11, "platform": "tiktok", "dry_run": False})
    j.start_job("j2", "account_signup", payload={"user": 11, "platform": "tiktok", "dry_run": False})
    j.start_job("j3", "login", payload={"user": 11, "platform": "tiktok", "dry_run": False})
    j.start_job("j4", "account_login", payload={"user": 11, "platform": "tiktok", "dry_run": True})
    j.start_job("j5", "account_login", payload={"user": 11, "platform": "instagram", "dry_run": False})
    j.start_job("j6", "account_login", payload={"user": 10, "platform": "tiktok", "dry_run": False})
    j.start_job("j7", "account_signup", payload={"user": 11, "platform": "tiktok", "dry_run": False})
    j.mark("j7", ABORTED_BEFORE_SUBMIT, platform="tiktok")

    today = date.fromisoformat(j.job("j1")["created_at"][:10])
    assert j.account_tries_today("tiktok", 11, day=today, dry_run=False) == 3
    assert j.account_tries_today("tiktok", 11, day=today, dry_run=True) == 1
    assert j.account_tries_today("instagram", 11, day=today, dry_run=False) == 1
    assert j.account_tries_today("tiktok", 10, day=today, dry_run=False) == 1
    assert j.account_tries_today("tiktok", 11, day=date(2020, 1, 1), dry_run=False) == 0
    j.close()

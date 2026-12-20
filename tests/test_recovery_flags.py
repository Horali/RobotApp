"""Tests for S6 recovery_flags.json enforcement in RobotApp warmup and posting."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from robotapp import sitting as sitting_mod
from robotapp.fake import FakePhone, FakeScreen, fake_guard, fake_warmup_guard
from robotapp.journal import FAILED, POSTED, Journal
from robotapp.post.base import PostResult, PostSpec, RecoveryBlocked
from robotapp.post.instagram import InstagramPoster
from robotapp.post.tiktok import TikTokPoster
from robotapp.post.youtube import YouTubePoster
from robotapp.recovery_flags import RecoveryFlag, flag_file_path, read_recovery_flag, scale_cap, upload_block_reason
from robotapp.ui import Element
from robotapp.warmup import InstagramWarmup, TikTokWarmup, WarmupSessionDriver, WarmupSpec, YouTubeWarmup
from robotapp.warmup.fake_screen import FakeWarmupScreen


def _write_flags(path: Path, profiles: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "updated_at": datetime.now(timezone.utc).isoformat(), "profiles": profiles}),
        encoding="utf-8",
    )
    return path


def _warmup_spec(platform: str, flag_path: Path, profile_id: str = "prof-1", **extra) -> WarmupSpec:
    body = {
        "proto": 1,
        "job_id": f"rec-{platform}",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "7d8a1a48-e530-474b-8ba3-632dbf879ff9",
        "profile_id": profile_id,
        "platform": platform,
        "account_handle": "vtubersclips70" if platform == "tiktok" else ("horalixscripts8" if platform == "instagram" else "vtubersclips90"),
        "day_index": 3,
        "targets": {
            "watch_time_s": 30,
            "likes": 10,
            "saves": 3,
            "follows": 4,
            "subscribes": 4,
            "comments": 1,
        },
        "niche_keywords": ["vtuber"],
        "recovery_flag_path": str(flag_path),
        "test_mode": True,
    }
    body.update(extra)
    return WarmupSpec.from_json(body)


def test_missing_or_broken_flag_file_never_blocks_or_crashes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    target = flag_file_path()
    assert target == tmp_path / "PhoneLock" / "recovery_flags.json"
    assert read_recovery_flag("prof-1") == RecoveryFlag()
    assert upload_block_reason("prof-1") is None

    target.parent.mkdir(parents=True, exist_ok=True)
    for bad in ("{not json", "[]", json.dumps({"profiles": "bad"}), json.dumps({"profiles": {"prof-1": "bad"}})):
        target.write_text(bad, encoding="utf-8")
        assert read_recovery_flag("prof-1") == RecoveryFlag()
        assert upload_block_reason("prof-1") is None

    _write_flags(
        target,
        {
            "prof-1": {
                "writes_blocked_until": "not-a-date",
                "uploads_blocked_until": "also-bad",
                "cap_factor": "NaN",
                "cap_factor_until": "bad",
                "needs_human": "",
            }
        },
    )
    flag = read_recovery_flag("prof-1")
    assert flag.writes_blocked() is False
    assert flag.uploads_blocked() is False
    assert flag.factor() == 1.0
    assert flag.needs_human is None
    assert scale_cap(15, 0.5) == 7
    assert scale_cap(1, 0.5) == 0


def test_writes_blocked_until_blocks_writes_and_profile_setup_then_recovers(tmp_path: Path, monkeypatch) -> None:
    now = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
    future = (now + timedelta(hours=24)).isoformat()
    past = (now - timedelta(minutes=1)).isoformat()
    flag_path = _write_flags(
        tmp_path / "recovery_flags.json",
        {
            "prof-1": {
                "reason": "action_block",
                "writes_blocked_until": future,
                "uploads_blocked_until": future,
                "cap_factor": 0.5,
                "cap_factor_until": (now + timedelta(days=5)).isoformat(),
                "needs_human": None,
            }
        },
    )
    spec = _warmup_spec(
        "tiktok",
        flag_path,
        profile_setup={"enabled": True, "fields": ["avatar"], "avatar_path": "a.png"},
    )
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        FakeWarmupScreen(spec),
        lambda _ev: None,
        wall_clock=lambda: now,
        sleep=lambda _s: None,
    )
    driver.begin_item("niche", est_len_s=6.0)
    driver.item["watched_s"] = 6.0  # type: ignore[index]

    assert driver.effective_target("likes") == 0
    assert driver.effective_target("comments") == 0
    assert driver.remaining("likes") == 0
    for act in ("like", "save", "follow", "comment", "comment_like"):
        assert driver.can_write(act) is False
    assert driver.writes_refused.get("recovery_blocked", 0) == 5

    # Warmup runner skips profile_setup while writes_blocked is active.
    setup_called = []
    monkeypatch.setattr("robotapp.warmup.tiktok.setup_tiktok_profile", lambda *a, **kw: setup_called.append(True))
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()
    assert res.ok is True
    assert setup_called == []
    assert res.likes == 0 and res.saves == 0 and res.follows == 0 and res.comments == 0

    # Once writes_blocked_until expires (while cap_factor is still 0.5), writes reopen at 0.5 cap.
    _write_flags(
        flag_path,
        {
            "prof-1": {
                "reason": "action_block",
                "writes_blocked_until": past,
                "uploads_blocked_until": past,
                "cap_factor": 0.5,
                "cap_factor_until": (now + timedelta(days=3)).isoformat(),
                "needs_human": None,
            }
        },
    )
    driver.begin_item("niche", est_len_s=6.0)
    driver.item["watched_s"] = 6.0  # type: ignore[index]
    assert driver.effective_target("likes") == 5
    assert driver.can_write("like") is True


def test_cap_factor_scales_targets_session_and_comment_caps_then_restores(tmp_path: Path) -> None:
    now = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
    flag_path = _write_flags(
        tmp_path / "recovery_flags.json",
        {
            "prof-1": {
                "reason": "action_block",
                "writes_blocked_until": None,
                "uploads_blocked_until": None,
                "cap_factor": 0.5,
                "cap_factor_until": (now + timedelta(days=2)).isoformat(),
                "needs_human": None,
            }
        },
    )
    spec = _warmup_spec("instagram", flag_path)
    spec.targets["likes"] = 10
    spec.targets["comments"] = 1
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        FakeWarmupScreen(spec),
        lambda _ev: None,
        wall_clock=lambda: now,
        sleep=lambda _s: None,
    )
    driver.begin_item("niche", est_len_s=6.0)
    driver.item["watched_s"] = 6.0  # type: ignore[index]

    assert driver.effective_target("likes") == 5
    assert driver.effective_target("comments") == 0
    assert driver.can_write("comment") is False  # 1 * 0.5 -> 0
    driver.writes = 7
    assert driver.can_write("like") is False  # 15 * 0.5 -> 7

    # After cap_factor_until passes, full caps restore.
    _write_flags(
        flag_path,
        {
            "prof-1": {
                "reason": "action_block",
                "cap_factor": 0.5,
                "cap_factor_until": (now - timedelta(seconds=1)).isoformat(),
                "needs_human": None,
            }
        },
    )
    assert driver.effective_target("likes") == 10
    assert driver.effective_target("comments") == 1
    assert driver.can_write("like") is True
    assert driver.can_write("comment") is True


@pytest.mark.parametrize("platform,cls", [("instagram", InstagramWarmup), ("tiktok", TikTokWarmup), ("youtube", YouTubeWarmup)])
def test_needs_human_refuses_to_open_app_in_all_warmup_runners(tmp_path: Path, platform: str, cls) -> None:
    flag_path = _write_flags(
        tmp_path / "recovery_flags.json",
        {"prof-1": {"reason": "needs_human", "needs_human": "needs_human: proxy changed"}},
    )
    spec = _warmup_spec(platform, flag_path)
    driver = WarmupSessionDriver(
        spec,
        FakePhone(guard=fake_warmup_guard()),
        FakeWarmupScreen(spec),
        lambda _ev: None,
        sleep=lambda _s: None,
    )
    worker = cls(driver)
    opened = []
    worker.poster._open = lambda: opened.append(True)
    res = worker.run()
    assert res.outcome == "needs_human"
    assert res.reason_code == "needs_human"
    assert "proxy changed" in (res.reason or "")
    assert opened == []


def test_sitting_refuses_blocked_upload_and_scales_pre_browse_likes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    now = datetime.now(timezone.utc)
    future = (now + timedelta(hours=24)).isoformat()
    _write_flags(
        flag_file_path(),
        {
            "p-blocked": {
                "reason": "action_block",
                "writes_blocked_until": future,
                "uploads_blocked_until": future,
                "cap_factor": 0.5,
                "cap_factor_until": (now + timedelta(days=5)).isoformat(),
                "needs_human": None,
            },
            "p-half": {
                "reason": "action_block",
                "writes_blocked_until": None,
                "uploads_blocked_until": None,
                "cap_factor": 0.5,
                "cap_factor_until": (now + timedelta(days=5)).isoformat(),
                "needs_human": None,
            },
        },
    )
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video-bytes")
    sitting = sitting_mod.Sitting.from_json(
        {
            "proto": 1,
            "job_id": "rec-sitting",
            "brand": "vtubers Clips",
            "user": 11,
            "upload_sandwich": {
                "pre_browse_minutes": [2, 4],
                "pre_browse_max_likes": 2,
                "post_stay_minutes": [0, 0],
            },
            "posts": [
                {"upload_id": "u-block", "platform": "tiktok", "video": str(clip), "profile_id": "p-blocked"},
                {"upload_id": "u-half", "platform": "instagram", "video": str(clip), "profile_id": "p-half"},
            ],
        }
    )
    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    pushed = []
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: pushed.append(u) or "/sdcard/v.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/1")
    monkeypatch.setattr(sitting_mod, "prune_robot_videos", lambda p, u: 0)
    monkeypatch.setattr(sitting_mod, "check_network_mode_for_platforms", lambda *a, **kw: None)

    browse_likes = []
    monkeypatch.setattr(
        sitting_mod,
        "engage",
        lambda p, mins, **kw: browse_likes.append((kw.get("platform"), kw.get("max_likes"))) or 5.0,
    )
    posted_ids = []

    class _StubPoster:
        def __init__(self, *a, **kw) -> None:
            pass

        def post(self, spec, dry_run: bool = False):
            posted_ids.append(spec.upload_id)
            return PostResult(spec.upload_id, spec.platform, POSTED)

    for cls_name in ("TikTokPoster", "InstagramPoster", "YouTubePoster"):
        monkeypatch.setattr(sitting_mod, cls_name, _StubPoster)

    events: list[dict] = []
    results = sitting_mod.run(
        sitting,
        FakePhone(guard=fake_guard()),
        FakeScreen([]),
        Journal(tmp_path / "robot.db"),
        None,  # type: ignore[arg-type]
        events.append,
        dry_run=False,
        skip_poster_engage_with_post_stay=True,
        reuse_prebrowse_app=False,
    )
    assert len(results) == 2
    assert results[0].upload_id == "u-block" and results[0].outcome == FAILED
    assert "uploads" in (results[0].reason or "").lower()
    assert results[1].upload_id == "u-half" and results[1].outcome == POSTED
    assert posted_ids == ["u-half"]
    assert len(pushed) == 1  # blocked post never reached push_video
    assert browse_likes == [("instagram", 1)]  # 2 * 0.5 -> 1

    # Under writes_blocked alone (uploads allowed), pre_browse max_likes drops to 0.
    _write_flags(
        flag_file_path(),
        {
            "p-half": {
                "reason": "reverted_like",
                "writes_blocked_until": future,
                "uploads_blocked_until": None,
                "cap_factor": 0.5,
                "cap_factor_until": (now + timedelta(days=5)).isoformat(),
                "needs_human": None,
            }
        },
    )
    browse_likes.clear()
    sitting_writes = sitting_mod.Sitting.from_json(
        {
            "proto": 1,
            "job_id": "rec-sitting-writes",
            "brand": "vtubers Clips",
            "user": 11,
            "upload_sandwich": {"pre_browse_minutes": [2, 4], "pre_browse_max_likes": 2},
            "posts": [{"upload_id": "u-w", "platform": "instagram", "video": str(clip), "profile_id": "p-half"}],
        }
    )
    sitting_mod.run(
        sitting_writes,
        FakePhone(guard=fake_guard()),
        FakeScreen([]),
        Journal(tmp_path / "robot2.db"),
        None,  # type: ignore[arg-type]
        lambda _e: None,
        dry_run=False,
        skip_poster_engage_with_post_stay=True,
        reuse_prebrowse_app=False,
    )
    assert browse_likes == [("instagram", 0)]


@pytest.mark.parametrize(
    "platform,cls,btn_label",
    [
        ("tiktok", TikTokPoster, "Post"),
        ("instagram", InstagramPoster, "Share"),
        ("youtube", YouTubePoster, "Upload Short"),
    ],
)
def test_posters_refuse_before_open_and_right_before_publish_press(
    tmp_path: Path, monkeypatch, platform: str, cls, btn_label: str
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    future = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    _write_flags(
        flag_file_path(),
        {"prof-1": {"reason": "ip_change", "uploads_blocked_until": future, "needs_human": None}},
    )
    journal = Journal(tmp_path / "robot.db")
    journal.start_job("j1", "post")
    screen = FakeScreen([Element(text=btn_label, bounds=(900, 2200, 1050, 2320), clickable=True)])
    poster = cls(FakePhone(guard=fake_guard()), screen, journal, "j1")
    opened = []
    poster._open = lambda: opened.append(True)
    spec = PostSpec(upload_id="u1", platform=platform, video=Path("x.mp4"), profile_id="prof-1")

    res = poster.post(spec)
    assert res.outcome == FAILED
    assert "uploads" in (res.reason or "").lower()
    assert opened == []
    assert journal.pressed("j1", "u1") is False

    # Now clear the file before post(), then write it just before claim_and_press runs.
    flag_file_path().unlink()
    journal2 = Journal(tmp_path / "robot2.db")
    journal2.start_job("j2", "post")
    screen2 = FakeScreen([Element(text=btn_label, bounds=(900, 2200, 1050, 2320), clickable=True)])
    poster2 = cls(FakePhone(guard=fake_guard()), screen2, journal2, "j2")

    def _run_to_claim(runner, name, action, **kw):
        if name.startswith("press"):
            _write_flags(
                flag_file_path(),
                {"prof-1": {"reason": "action_block", "uploads_blocked_until": future, "needs_human": None}},
            )
            return action()
        return screen2.elements()[0] if name.startswith("find") else None

    poster2._run = _run_to_claim  # type: ignore[method-assign]
    poster2._fresh_elements = lambda: screen2.elements()  # type: ignore[method-assign]
    poster2._guard_no_prior_publish = lambda *a, **kw: None  # type: ignore[method-assign]
    poster2.handle = "@h"
    poster2.channel = "ch"
    if platform == "instagram":
        monkeypatch.setattr("robotapp.post.instagram.read_upload_notifications", lambda *a, **kw: type("S", (), {"active": False, "done": False})())
    elif platform == "tiktok":
        monkeypatch.setattr("robotapp.post.tiktok.read_upload_notifications", lambda *a, **kw: type("S", (), {"active": False, "done": False})())
    else:
        monkeypatch.setattr("robotapp.post.youtube.read_upload_notifications", lambda *a, **kw: type("S", (), {"active": False, "done": False})())

    spec2 = PostSpec(upload_id="u2", platform=platform, video=Path("x.mp4"), profile_id="prof-1")
    res2 = poster2.post(spec2)
    assert res2.outcome == FAILED
    assert "uploads" in (res2.reason or "").lower()
    assert btn_label not in screen2.taps
    assert journal2.pressed("j2", "u2") is False

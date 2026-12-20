"""Scripted flow and real-fixture tests for native Android warmup workers + `robot --fake warmup`."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from robotapp import cli
from robotapp.errors import NeedsHuman
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element, parse_hierarchy_xml
from robotapp.warmup import (
    InstagramWarmup,
    TikTokWarmup,
    WarmupSessionDriver,
    WarmupSpec,
    YouTubeWarmup,
)
from robotapp.warmup.base import FORBIDDEN_PRESS_LABELS, is_safe_warmup_target
from robotapp.warmup.fake_screen import FakeWarmupScreen
from robotapp.window import WIB

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "screens"


def _spec(platform: str, **overrides) -> WarmupSpec:
    body = {
        "proto": 1,
        "job_id": f"test-{platform}",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "7d8a1a48-e530-474b-8ba3-632dbf879ff9",
        "profile_id": f"prof-{platform}",
        "platform": platform,
        "account_handle": "vtubersclips70" if platform == "tiktok" else ("horalixscripts8" if platform == "instagram" else "vtubersclips90"),
        "day_index": 1,
        "targets": {
            "watch_time_s": 40,
            # S2: saves <= floor(likes done * 0.35), so 1 save needs 3 likes first.
            "likes": 3,
            "saves": 1 if platform in ("tiktok", "instagram") else 0,
            "follows": 1 if platform == "tiktok" else 0,
            "subscribes": 1 if platform == "youtube" else 0,
            "comments": 1,
        },
        "search_queries": ["vtuber clips"],
        "anchor_query": "vtubers",
        "niche_keywords": ["vtuber", "vtubers", "clutch"],
        "own_handles": ["owncreator"],
        "canned_comments": ["that clutch ending caught me off guard"],
        "test_mode": True,
    }
    body.update(overrides)
    return WarmupSpec.from_json(body)


def test_real_feed_fixtures_extract_meta_and_block_posting_buttons() -> None:
    tt_data = json.loads((FIXTURES / "tiktok-feed.json").read_text(encoding="utf-8"))
    tt_els = [Element(**{**e, "bounds": tuple(e["bounds"])}) for e in tt_data["elements"]]
    ig_data = json.loads((FIXTURES / "instagram-home.json").read_text(encoding="utf-8"))
    ig_els = [Element(**{**e, "bounds": tuple(e["bounds"])}) for e in ig_data["elements"]]

    spec = _spec("tiktok")
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _ev: None, sleep=lambda _s: None)
    tt = TikTokWarmup(driver)
    creator, caption = tt._extract_meta(tt_els)
    assert "Timnas Indonesia" in creator
    assert "Shayne" in caption
    like_btn = tt._find_rail_button(tt_els, 1080, ("like video",))
    fav_btn = tt._find_rail_button(tt_els, 1080, ("favorites",))
    assert like_btn is not None and is_safe_warmup_target(like_btn)
    assert fav_btn is not None and is_safe_warmup_target(fav_btn)

    ig = InstagramWarmup(driver)
    assert any(e.says("Reels") for e in ig_els)
    for bad in FORBIDDEN_PRESS_LABELS:
        assert not is_safe_warmup_target(Element(text=bad.title(), bounds=(0, 0, 100, 100), clickable=True))


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
def test_scripted_warmup_flows_complete_with_engagements(platform: str) -> None:
    spec = _spec(platform)
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)

    cls = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[platform]
    worker = cls(driver)
    worker.poster._open = lambda: None
    res = worker.run()

    assert res.ok is True
    assert res.outcome == "done"
    assert res.watch_s >= 10
    assert res.videos_seen >= 2
    assert res.likes >= 1
    assert res.comments >= 1
    if platform in ("tiktok", "instagram"):
        assert res.saves >= 1
    if platform == "tiktok":
        assert res.follows >= 1
    if platform == "youtube":
        assert res.subscribes >= 1
    assert len(screen.swipe_plans) >= 1, "must swipe using Humanizer Bezier SwipePlan"
    assert any(ev.get("t") == "search" for ev in events)
    assert any(ev.get("t") == "engagement" for ev in events)


def test_thermal_45c_stops_partial_cleanly() -> None:
    spec = _spec("tiktok", targets={"watch_time_s": 300, "likes": 0, "saves": 0, "follows": 0, "comments": 0})
    phone = FakePhone(guard=fake_warmup_guard())
    phone.battery_temp = 452  # 45.2 °C >= MAX_TEMP_C (45.0 °C)
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _ev: None, sleep=lambda _s: None)
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()
    assert res.outcome == "partial"
    assert res.reason_code == "thermal_pause"
    assert res.battery_temp_c == pytest.approx(45.2)
    assert "45" in (res.reason or "")


def test_own_account_is_never_engaged() -> None:
    spec = _spec(
        "tiktok",
        own_handles=[f"creator{i}" for i in range(90)],
        targets={"watch_time_s": 8, "likes": 1},
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()
    assert res.likes == 0
    assert not any(ev.get("t") == "engagement" for ev in events)


def test_captcha_raises_needs_human() -> None:
    spec = _spec("instagram")
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _ev: None, sleep=lambda _s: None)
    with pytest.raises(NeedsHuman) as caught:
        driver.check_environment([Element(text="Verify you are human", bounds=(100, 500, 900, 700))])
    assert caught.value.kind == "captcha"


def test_instagram_challenge_activity_raises_needs_human(monkeypatch) -> None:
    spec = _spec("instagram")
    phone = FakePhone(guard=fake_warmup_guard())
    phone.focus = "Window{u11 com.instagram.android/com.instagram.challenge.activity.ChallengeActivity}"
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _ev: None, sleep=lambda _s: None)
    with pytest.raises(NeedsHuman) as caught:
        driver.check_environment([])
    assert getattr(caught.value, "kind", "") == "captcha"

    monkeypatch.setattr("robotapp.post.instagram.time.sleep", lambda _s: None)
    worker = InstagramWarmup(driver)
    with pytest.raises(NeedsHuman) as open_caught:
        worker.run()
    assert getattr(open_caught.value, "kind", "") == "captcha"


def test_cli_fake_warmup_end_to_end_and_cleanup(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("ROBOTAPP_BUILD_MODE", "1")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr("robotapp.config.Settings.load", classmethod(lambda cls: cls(data_dir=tmp_path / "data")))
    spec_path = tmp_path / "w.json"
    spec_path.write_text(
        json.dumps(
            {
                "proto": 1,
                "job_id": "cli-w1",
                "brand": "vtubers Clips",
                "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
                "user": 11,
                "profile_id": "p1",
                "platform": "tiktok",
                "account_handle": "vtubersclips70",
                "day_index": 1,
                "targets": {"watch_time_s": 10, "likes": 1, "saves": 1, "follows": 0, "comments": 0},
                "search_queries": ["vtuber clips"],
                "test_mode": True,
            }
        ),
        encoding="utf-8",
    )
    code = cli.main(["--fake", "warmup", "--file", str(spec_path), "--test-mode"])
    assert code == 0
    out_lines = [json.loads(ln) for ln in capsys.readouterr().out.splitlines() if ln.strip().startswith("{")]
    done = next(ev for ev in out_lines if ev.get("t") == "warmup_done")
    assert done["outcome"] == "done"
    assert done["likes"] >= 1
    assert cli.PhoneLock(fallback=tmp_path / "data" / "phone.lock").read() is None


@pytest.mark.parametrize("platform", ["tiktok", "instagram", "youtube"])
@pytest.mark.parametrize("dry_run", [True, False])
def test_profile_setup_dry_run_and_live_plus_comment_likes(tmp_path: Path, platform: str, dry_run: bool) -> None:
    avatar = tmp_path / "avatar.png"
    avatar.write_bytes(b"fake png")
    spec = _spec(
        platform,
        targets={
            "watch_time_s": 12,
            "likes": 1,
            "saves": 1 if platform == "instagram" else 0,
            "follows": 0,
            "subscribes": 0,
            "comments": 0,
        },
        profile_setup={
            "enabled": True,
            "dry_run": dry_run,
            "display_name": "Marcus",
            "bio": "lurking in chat for chaos and snacks",
            "avatar_path": str(avatar),
        },
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)

    cls = {"tiktok": TikTokWarmup, "instagram": InstagramWarmup, "youtube": YouTubeWarmup}[platform]
    worker = cls(driver)
    worker.poster._open = lambda: None
    res = worker.run()

    assert res.ok is True
    assert res.profile_setup_ok is True
    setup_events = [ev for ev in events if ev.get("t") == "profile_setup"]
    assert len(setup_events) == 1
    assert setup_events[0]["ok"] is True
    assert setup_events[0]["dry_run"] is dry_run
    if dry_run:
        assert screen.profile_saved == {}
    else:
        assert screen.profile_saved.get("name") == "Marcus"
        assert screen.profile_saved.get("bio")
        assert screen.profile_saved.get("avatar") == "saved"
    assert res.comments_liked >= 1
    if platform == "instagram":
        assert screen.tapped_like_count is False


def test_cli_infra_exits_emit_reason_codes(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    monkeypatch.setattr("robotapp.config.Settings.load", classmethod(lambda cls: cls(data_dir=tmp_path / "data")))

    def _fail_window(_mode="post"):
        raise cli.OutsideWindow("outside window")

    monkeypatch.setattr(cli, "require_window", _fail_window)
    assert cli.main(["--fake", "warmup", "--file", str(tmp_path / "missing.json")]) == cli.EXIT_OUTSIDE
    out_ev = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out_ev["reason_code"] == "outside_window"

    monkeypatch.setattr(cli, "require_window", lambda _m="post": None)
    monkeypatch.setattr(cli.PhoneLock, "acquire", lambda *_a, **_kw: (_ for _ in ()).throw(cli.LockHeld("held")))
    assert cli.main(["--fake", "warmup", "--file", str(tmp_path / "missing.json")]) == cli.EXIT_LOCKED
    lock_ev = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert lock_ev["reason_code"] == "lock_held"


def test_stop_file_triggers_clean_partial_exit(tmp_path: Path) -> None:
    stop_file = tmp_path / "job.stop"
    spec = _spec("tiktok", stop_file=str(stop_file), targets={"watch_time_s": 120, "likes": 0, "saves": 0, "follows": 0, "comments": 0})
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    events: list[dict] = []

    def _sleep(sec: float) -> None:
        _ = sec
        if driver.watch_s >= 5.0 and not stop_file.exists():
            stop_file.write_text("stop", encoding="utf-8")

    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=_sleep)
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()

    assert res.outcome == "partial"
    assert res.reason_code == "stopped"
    assert 0 < res.watch_s < 120


def test_profile_setup_per_field_cooldown_and_retry(monkeypatch, tmp_path: Path) -> None:
    from robotapp.warmup import profile_setup as ps
    from robotapp.warmup.profile_setup import setup_tiktok_profile

    avatar = tmp_path / "avatar.png"
    avatar.write_bytes(b"fake png")
    spec = _spec(
        "tiktok",
        targets={"watch_time_s": 0, "likes": 0, "saves": 0, "follows": 0, "comments": 0},
        profile_setup={
            "enabled": True,
            "display_name": "Marcus",
            "bio": "chill viewer",
            "avatar_path": str(avatar),
        },
    )

    mono_now = [0.0]
    monkeypatch.setattr(ps.time, "monotonic", lambda: mono_now[0])

    def _fast_sleep(_s: float) -> None:
        mono_now[0] += 5.0

    class _CooldownAvatarFailScreen(FakeWarmupScreen):
        def __init__(self, s: WarmupSpec) -> None:
            super().__init__(s)
            self.fail_avatar = True

        def _build(self) -> list[Element]:
            if self.state == "photo_picker" and self.fail_avatar:
                return []
            if self.state == "edit_name":
                return [
                    Element(text="You can change your nickname once every 7 days", bounds=(48, 300, 1000, 420)),
                ]
            return super()._build()

    phone = FakePhone(guard=fake_warmup_guard())
    screen = _CooldownAvatarFailScreen(spec)
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=_fast_sleep)
    worker = TikTokWarmup(driver)

    # Avatar failed + name on cooldown + bio ok -> ok=False, name_retry_after recorded
    ok1 = setup_tiktok_profile(driver, worker.poster)
    assert ok1 is False
    ev1 = events[-1]
    assert ev1["t"] == "profile_setup"
    assert ev1["verified"]["bio"] is True
    assert ev1["verified"]["name"] == "cooldown"
    assert "name_retry_after" in ev1["verified"]
    assert "avatar" in ev1["error"]

    # Retry only ["avatar"] when avatar now succeeds -> ok=True without touching name/bio
    screen.fail_avatar = False
    spec.profile_setup = {**spec.profile_setup, "fields": ["avatar"]}
    ok2 = setup_tiktok_profile(driver, worker.poster)
    assert ok2 is True
    ev2 = events[-1]
    assert ev2["verified"] == {"avatar": True}


def test_youtube_extract_handle_ignores_email_and_separates_channel_name() -> None:
    from robotapp.warmup.youtube import extract_youtube_handle

    els = [
        Element(text="View channel", bounds=(200, 320, 500, 385), clickable=True),
        Element(text="marcus@gmail.com", bounds=(200, 390, 620, 430)),
        Element(text="Marcus", bounds=(200, 440, 550, 490)),
    ]
    assert extract_youtube_handle(els) is None

    els_with_handle = els + [Element(text="@HoraliCript", bounds=(200, 495, 550, 540))]
    assert extract_youtube_handle(els_with_handle) == "@HoraliCript"

    spec = _spec(
        "youtube",
        brand="TestYT",
        brand_id="",
        account_handle="HoraliCript",
        targets={"watch_time_s": 0, "likes": 0, "saves": 0, "subscribes": 0, "comments": 0},
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = FakeWarmupScreen(spec)
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)
    worker = YouTubeWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()
    assert res.handle == "@HoraliCript"
    assert res.channel_name == "HoraliCript"


def test_already_liked_backfills_without_tapping_and_empty_caption_skips_comment() -> None:
    # TikTok: already-selected Like button triggers backfill=True without tapping; empty caption skips comment
    spec_tt = _spec("tiktok", targets={"watch_time_s": 8, "likes": 1, "saves": 0, "follows": 0, "comments": 1})
    phone = FakePhone(guard=fake_warmup_guard())

    class _PreLikedEmptyCapTTScreen(FakeWarmupScreen):
        def _build(self) -> list[Element]:
            els = super()._build()
            if self.state == "home":
                out: list[Element] = []
                for e in els:
                    if e.desc == "Like video":
                        out.append(Element(desc="Like video", bounds=e.bounds, clickable=True, selected=True))
                    elif e.resource_id.endswith(":id/desc"):
                        continue
                    else:
                        out.append(e)
                return out
            return els

    events_tt: list[dict] = []
    screen_tt = _PreLikedEmptyCapTTScreen(spec_tt)
    driver_tt = WarmupSessionDriver(spec_tt, phone, screen_tt, events_tt.append, sleep=lambda _s: None)
    req_calls: list[str] = []
    driver_tt.request_comment = lambda title, creator="", description="": req_calls.append(title) or "cool"  # type: ignore[method-assign]
    TikTokWarmup(driver_tt)._maybe_engage(screen_tt.elements(), "tt:creator0:abc", "creator0", "", 2.0)

    like_evs = [e for e in events_tt if e.get("t") == "engagement" and e.get("action_type") == "like"]
    assert len(like_evs) == 1 and like_evs[0]["backfill"] is True
    assert driver_tt.likes == 0
    assert not any("like video" in t.lower() for t in screen_tt.taps)
    assert req_calls == []

    # YouTube: desc="Remove like" triggers backfill=True without tapping
    spec_yt = _spec("youtube", targets={"watch_time_s": 8, "likes": 1, "saves": 0, "subscribes": 0, "comments": 0})
    events_yt: list[dict] = []
    screen_yt = FakeWarmupScreen(spec_yt)
    driver_yt = WarmupSessionDriver(spec_yt, phone, screen_yt, events_yt.append, sleep=lambda _s: None)
    els_yt = [
        Element(desc="Remove like", bounds=(900, 1300, 1060, 1450), clickable=True),
    ]
    YouTubeWarmup(driver_yt)._like_if_due(els_yt, "yt:creator0:def", "creator0", "Clip title", 2.0)
    assert driver_yt.likes == 0
    assert events_yt == [{
        "t": "engagement", "job": spec_yt.job_id, "profile_id": spec_yt.profile_id,
        "platform": "youtube", "day_index": 1, "action_type": "like", "target_id": "yt:creator0:def",
        "target_kind": "video", "author_handle": "creator0", "url": "", "niche": "", "text": "", "backfill": True,
    }]
    assert screen_yt.taps == []


def test_unverified_comment_returns_false_and_ig_action_blocked_cuts_off() -> None:
    spec_tt = _spec("tiktok", canned_comments=["actually funny clip"], targets={"watch_time_s": 8, "comments": 1})
    phone = FakePhone(guard=fake_warmup_guard())

    class _DropCommentScreen(FakeWarmupScreen):
        def tap(self, element: Element) -> None:
            label = (element.text or element.desc or "").strip().lower()
            if self.state == "comments" and label in ("send", "post"):
                # Simulate silently dropped comment (never renders in comment list)
                return
            super().tap(element)

    screen = _DropCommentScreen(spec_tt)
    driver = WarmupSessionDriver(spec_tt, phone, screen, lambda _e: None, sleep=lambda _s: None)
    assert TikTokWarmup(driver)._post_comment(screen.elements(), 1080, "actually funny clip") is False

    # Instagram action_blocked raises SessionCutoff("action_blocked") -> outcome="partial", reason_code="action_blocked"
    spec_ig = _spec("instagram", targets={"watch_time_s": 12, "likes": 1})

    class _BlockedIGScreen(FakeWarmupScreen):
        def _build(self) -> list[Element]:
            return super()._build() + [Element(text="Try Again Later: We limit how often you do certain things", bounds=(80, 900, 1000, 1100))]

    ig_screen = _BlockedIGScreen(spec_ig)
    ig_driver = WarmupSessionDriver(spec_ig, phone, ig_screen, lambda _e: None, sleep=lambda _s: None)
    ig = InstagramWarmup(ig_driver)
    ig.poster._open = lambda: None
    res = ig.run()
    assert res.outcome == "partial"
    assert res.reason_code == "action_blocked"


def test_tiktok_tap_nav_skips_systemui_and_yt_cards_accept_action_menu_and_long_shorts_title() -> None:
    from robotapp.fake import FakeScreen
    from robotapp.post.tiktok import TikTokPoster

    # SystemUI Home sits in bottom nav (y >= 0.85 * height) and must be ignored
    sys_only = FakeScreen([
        Element(desc="Home", resource_id="com.android.systemui:id/home", bounds=(420, 2240, 660, 2340), clickable=True),
    ])
    poster = TikTokPoster.__new__(TikTokPoster)
    poster.screen = sys_only
    assert poster._tap_nav("Home") is False
    assert sys_only.taps == []

    tapped_ids: list[str] = []

    class _TrackingScreen(FakeScreen):
        def tap(self, element: Element) -> None:
            tapped_ids.append(element.resource_id)
            super().tap(element)

    screen = _TrackingScreen([
        Element(desc="Home", resource_id="com.android.systemui:id/home", bounds=(420, 2240, 660, 2340), clickable=True),
        Element(text="Home", resource_id="com.zhiliaoapp.musically:id/tab_home", bounds=(0, 2100, 216, 2220), clickable=True),
    ])
    poster.screen = screen
    assert poster._tap_nav("Home") is True
    assert tapped_ids == ["com.zhiliaoapp.musically:id/tab_home"]

    # YouTube _video_cards: long video with "Shorts" in title + child "Action menu" passes, while 0:45 Short fails
    spec_yt = _spec("youtube")
    yt_screen = FakeWarmupScreen(spec_yt)
    yt_driver = WarmupSessionDriver(spec_yt, FakePhone(guard=fake_warmup_guard()), yt_screen, lambda _e: None, sleep=lambda _s: None)
    yt = YouTubeWarmup(yt_driver)
    els = [
        Element(text="Best VTuber Shorts Moments 12:34", bounds=(40, 500, 1040, 1150), clickable=True),
        Element(desc="Action menu", bounds=(950, 980, 1030, 1080), clickable=True),
        Element(text="Quick clip 0:45", bounds=(40, 1200, 1040, 1800), clickable=True),
    ]
    cards = yt._video_cards(els, 1080, 2400)
    assert len(cards) == 1
    assert "Best VTuber Shorts Moments" in cards[0].text


@pytest.mark.parametrize(
    ("stamp", "use_override", "value", "expected"),
    [
        (None, False, None, False),
        ("", False, None, False),
        ("1", False, None, True),
        ("1", True, False, False),
        (None, True, True, False),
    ],
)
def test_seed_and_steer_defaults_to_stamped_plans(stamp, use_override, value, expected) -> None:
    body = {
        "proto": 1, "job_id": "job", "user": 11, "profile_id": "profile",
        "platform": "youtube", "plan_version": stamp,
    }
    if use_override:
        body["seed_and_steer"] = value
    assert WarmupSpec.from_json(body).seed_and_steer is expected


def test_off_niche_streak_five_triggers_mid_session_research() -> None:
    spec = _spec(
        "tiktok",
        search_queries=["vtuber clips", "hololive funny moments"],
        anchor_query="",
        targets={"watch_time_s": 40, "likes": 0, "saves": 0, "follows": 0, "comments": 0},
    )

    class _OffNicheFeedScreen(FakeWarmupScreen):
        def _build(self) -> list[Element]:
            els = super()._build()
            if self.state == "home":
                out: list[Element] = []
                for e in els:
                    if e.resource_id.endswith(":id/desc"):
                        out.append(Element(text="cooking pasta recipe #fyp", resource_id=e.resource_id, bounds=e.bounds))
                    else:
                        out.append(e)
                return out
            return els

    phone = FakePhone(guard=fake_warmup_guard())
    screen = _OffNicheFeedScreen(spec)
    events: list[dict] = []
    driver = WarmupSessionDriver(spec, phone, screen, events.append, sleep=lambda _s: None)
    worker = TikTokWarmup(driver)
    worker.poster._open = lambda: None
    res = worker.run()

    assert res.ok is True
    searches = [ev for ev in events if ev.get("t") == "search" and not ev.get("off_niche")]
    # Initial search ("vtuber clips") + mid-session re-search after 5 off-niche items.
    # Per RT-056 & search-plan-contract.md (>=60% core share on every prefix), search #2 on a
    # 1-core/1-side plan stays core ("vtuber clips") instead of dropping to 50% core share.
    assert len(searches) >= 2
    assert searches[0]["query"] == "vtuber clips"
    assert searches[1]["query"] == "vtuber clips"

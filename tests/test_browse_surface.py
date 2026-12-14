"""Warmup fix S5: the posting browse starts on the short-video surface and watches like a niche fan.

Covers `robotapp/browse_surface.py` (switches, tab check, fallback), `robotapp/browse_niche.py` (skip, like gate)
and the sitting wiring (default = the old behavior; env switch = the new surface; browse in a dry run only by hook).
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone as dt_tz
from types import SimpleNamespace

from robotapp import browse_niche, browse_surface as bs, engage as engage_mod, sitting as sitting_mod
from robotapp.browse_niche import NicheBrowse
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.human import Humanizer
from robotapp.journal import Journal
from robotapp.post.base import POSTED, PostResult
from robotapp.ui import Element
from robotapp.warmup import rules


def _el(text="", desc="", y=0, selected=False, rid="") -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=(0, y, 200, y + 100), selected=selected, clickable=True)


# --- switches -----------------------------------------------------------------------------------------------------
def test_defaults_are_the_new_browse() -> None:
    # Flipped after the S7 live proof (2026-12-14). The dry-run hook stays OFF (the NFP bench relies on it).
    cfg = bs.BrowseConfig.resolve({}, env={})
    assert cfg.surfaces == {"instagram": "reels", "tiktok": "foryou", "youtube": "shorts"}
    assert cfg.niche_skip is True
    assert cfg.in_dry_run is False


def test_json_switch_string_and_dict() -> None:
    new = bs.BrowseConfig.resolve({"browse_surface": "new", "browse_niche_skip": True}, env={})
    assert new.surfaces == {"instagram": "reels", "tiktok": "foryou", "youtube": "shorts"}
    assert new.niche_skip is True
    one = bs.BrowseConfig.resolve({"browse_surface": {"instagram": "reels", "youtube": "home"}}, env={})
    assert one.surfaces == {"instagram": "reels", "tiktok": "foryou", "youtube": "home"}
    old = bs.BrowseConfig.resolve({"browse_surface": "old", "browse_niche_skip": False}, env={})
    assert set(old.surfaces.values()) == {"home"} and old.niche_skip is False


def test_env_wins_over_json_and_a_bad_word_keeps_the_old_browse() -> None:
    cfg = bs.BrowseConfig.resolve(
        {"browse_surface": "new"},
        env={bs.ENV_SURFACE: "instagram=home,youtube=nonsense", bs.ENV_NICHE: "1", bs.ENV_DRY: "1"},
    )
    assert cfg.surfaces == {"instagram": "home", "tiktok": "foryou", "youtube": "shorts"}
    assert cfg.niche_skip is True and cfg.in_dry_run is True
    off = bs.BrowseConfig.resolve({"browse_surface": "new"}, env={bs.ENV_SURFACE: "old"})
    assert set(off.surfaces.values()) == {"home"}


# --- the surface check ------------------------------------------------------------------------------------------------
class _TapScreen(FakeScreen):
    """A FakeScreen where tapping a named element swaps the screen, like the real app does."""

    def __init__(self, elements, after_tap: dict[str, list[Element]] | None = None) -> None:
        super().__init__(elements)
        self.after_tap = after_tap or {}

    def tap(self, element) -> None:
        super().tap(element)
        key = element.text or element.desc
        if key in self.after_tap:
            self.current = self.after_tap[key]


class _Poster:
    def __init__(self) -> None:
        self.feed_calls = 0

    def _back_to_feed(self, *a, **kw):
        self.feed_calls += 1
        return None


def _ig_home(reels_selected=False) -> list[Element]:
    return [
        _el(desc="Home Feed", y=300), _el(text="For you", y=200),
        _el(desc="Home", y=2300, selected=not reels_selected),
        _el(desc="Reels", y=2300, selected=reels_selected),
        _el(desc="Search and explore", y=2300),
    ]


def test_instagram_taps_the_reels_tab_and_proves_it_selected() -> None:
    reels = [_el(desc="Home", y=2300), _el(desc="Reels", y=2300, selected=True), _el(text="Original audio", y=2000)]
    screen = _TapScreen(_ig_home(), {"Reels": reels})
    poster, events = _Poster(), []
    res = bs.start_browse(
        poster, screen, "instagram", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
        phase="pre_browse", emit=events.append, sleep=lambda s: None,
    )
    assert (res.wanted, res.reached, res.proof, res.fallback) == ("reels", "reels", "selected", False)
    assert screen.taps == ["Reels"]
    assert poster.feed_calls == 1  # the poster's own feed return runs first
    assert events and events[0]["name"] == "browse_surface" and events[0]["phase"] == "pre_browse"


def test_instagram_already_on_reels_is_not_tapped_again() -> None:
    screen = _TapScreen(_ig_home(reels_selected=True))
    res = bs.start_browse(_Poster(), screen, "instagram", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="post_stay", sleep=lambda s: None)
    assert res.reached == "reels" and screen.taps == []


def test_instagram_label_proof_needs_the_home_feed_gone() -> None:
    # A backend that never reports `selected`: the tap must make the Home signature disappear.
    plain_home = [_el(desc="Home Feed", y=300), _el(desc="Reels", y=2300)]
    plain_reels = [_el(desc="Reels", y=2300), _el(text="Original audio", y=2000)]
    ok = _TapScreen(plain_home, {"Reels": plain_reels})
    res = bs.start_browse(_Poster(), ok, "instagram", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="pre_browse", sleep=lambda s: None)
    assert (res.reached, res.proof, res.fallback) == ("reels", "label_home_gone", False)
    stuck = _TapScreen(plain_home)  # the tap does nothing
    clock = iter(range(0, 100))
    res2 = bs.start_browse(_Poster(), stuck, "instagram", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                           phase="pre_browse", sleep=lambda s: None)
    assert res2.fallback is True and res2.reached == "home"
    del clock


def test_missing_tab_falls_back_to_the_old_feed_and_the_browse_still_runs() -> None:
    poster, events = _Poster(), []
    screen = _TapScreen([_el(desc="Home Feed", y=300)])
    res = bs.start_browse(poster, screen, "instagram", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="pre_browse", emit=events.append, sleep=lambda s: None)
    assert res.fallback is True and res.reached == "home" and "Reels" in res.detail
    assert poster.feed_calls == 2  # first return, then the fallback return
    assert events[0]["fallback"] is True


def test_a_crashing_surface_step_never_raises() -> None:
    class _Boom(FakeScreen):
        def elements(self):
            raise RuntimeError("dump failed")

    poster = _Poster()
    res = bs.start_browse(poster, _Boom(), "youtube", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="pre_browse", sleep=lambda s: None)
    assert res.fallback is True and poster.feed_calls == 2


def _tt(for_you_selected: bool, following_selected: bool, known=True) -> list[Element]:
    return [
        _el(text="Following", y=150, selected=following_selected),
        _el(text="For You", y=150, selected=for_you_selected),
        _el(text="Home", y=2300, selected=known),
    ]


def test_tiktok_for_you_selected_is_proven_without_a_tap() -> None:
    screen = _TapScreen(_tt(True, False))
    res = bs.start_browse(_Poster(), screen, "tiktok", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="pre_browse", sleep=lambda s: None)
    assert (res.reached, res.proof) == ("foryou", "selected") and screen.taps == []


def test_tiktok_on_following_taps_for_you() -> None:
    screen = _TapScreen(_tt(False, True), {"For You": _tt(True, False)})
    res = bs.start_browse(_Poster(), screen, "tiktok", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="pre_browse", sleep=lambda s: None)
    assert (res.reached, res.proof, res.fallback) == ("foryou", "selected", False)
    assert screen.taps == ["For You"]


def test_tiktok_backend_without_selected_flag_accepts_the_label_and_never_taps() -> None:
    plain = [_el(text="Following", y=150), _el(text="For You", y=150), _el(text="Home", y=2300)]
    screen = _TapScreen(plain)
    res = bs.start_browse(_Poster(), screen, "tiktok", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="pre_browse", sleep=lambda s: None)
    assert res.proof == "label" and screen.taps == []


def test_youtube_taps_the_shorts_tab() -> None:
    home = [_el(desc="Home", y=2300, selected=True), _el(desc="Shorts", y=2300), _el(desc="You", y=2300)]
    shorts = [_el(desc="Home", y=2300), _el(desc="Shorts", y=2300, selected=True), _el(desc="You", y=2300)]
    screen = _TapScreen(home, {"Shorts": shorts})
    res = bs.start_browse(_Poster(), screen, "youtube", bs.BrowseConfig.resolve({"browse_surface": "new"}, env={}),
                          phase="post_stay", sleep=lambda s: None)
    assert (res.reached, res.proof) == ("shorts", "selected") and screen.taps == ["Shorts"]


def test_old_setting_runs_only_the_posters_feed_return() -> None:
    poster, events = _Poster(), []
    screen = _TapScreen(_ig_home())
    old_cfg = bs.BrowseConfig.resolve({"browse_surface": "old", "browse_niche_skip": False}, env={})
    res = bs.start_browse(poster, screen, "instagram", old_cfg, phase="pre_browse", emit=events.append)
    assert res.reached == "home" and res.proof == "old"
    assert poster.feed_calls == 1 and screen.taps == [] and events == []


# --- niche watching --------------------------------------------------------------------------------------------------
NICHE_TEXT = "hololive vtuber debut clip highlights"
OFF_TEXT = "random cooking recipe with pasta tonight"


def test_classify_niche_off_unknown() -> None:
    nb = NicheBrowse(brand="vtubers", platform="tiktok")
    assert nb.classify(NICHE_TEXT) == "niche"
    assert nb.classify(OFF_TEXT) == "off"
    assert nb.classify("") == "unknown"
    assert nb.classify("ab cd") == "unknown"  # too thin to call off-niche
    assert NicheBrowse(brand="not a known brand", platform="tiktok").classify(OFF_TEXT) == "unknown"


def test_make_niche_browse_needs_the_switch_and_a_known_brand() -> None:
    assert browse_niche.make_niche_browse("vtubers", "tiktok", False) is None
    assert browse_niche.make_niche_browse("some new brand", "tiktok", True) is None
    assert browse_niche.make_niche_browse("vtubers", "tiktok", True) is not None


def test_off_niche_skip_rate_is_near_the_research_and_niche_clips_are_not_skipped() -> None:
    rng = random.Random(7)
    nb = NicheBrowse(brand="vtubers", platform="instagram")
    off_plans = [nb.plan(OFF_TEXT, rng) for _ in range(1000)]
    skip_rate = sum(p.is_skip for p in off_plans) / len(off_plans)
    assert 0.25 <= skip_rate <= 0.40  # research 30-40%; the 3-in-a-row cap lowers the raw 35% a little
    nb2 = NicheBrowse(brand="vtubers", platform="instagram")
    assert not any(nb2.plan(NICHE_TEXT, rng).is_skip for _ in range(300))
    nb3 = NicheBrowse(brand="vtubers", platform="instagram")
    assert not any(nb3.plan("", rng).is_skip for _ in range(300))  # unreadable = a normal watch


def test_never_more_than_three_skips_in_a_row() -> None:
    rng = random.Random(3)
    nb = NicheBrowse(brand="vtubers", platform="tiktok")
    streak = worst = 0
    for _ in range(2000):
        if nb.plan(OFF_TEXT, rng).is_skip:
            streak += 1
            worst = max(worst, streak)
        else:
            streak = 0
    assert worst <= int(rules.rule("max_quick_skip_streak"))


def test_like_is_only_allowed_after_the_watched_percent_gate() -> None:
    rng = random.Random(11)
    for platform in ("instagram", "tiktok", "youtube"):
        nb = NicheBrowse(brand="vtubers", platform=platform)
        need = rules.per_platform("min_watch_pct_before_write", platform)
        seen = 0
        for _ in range(400):
            plan = nb.plan(NICHE_TEXT, rng)
            at = nb.like_after_s(plan)
            if plan.mode in ("full", "rewatch"):
                assert at is not None and at >= plan.est_len_s * need and at <= plan.watch_s
                seen += 1
            else:
                assert at is None  # a partial watch never likes
        assert seen > 100
    off = NicheBrowse(brand="vtubers", platform="tiktok")
    assert off.like_after_s(off.plan(OFF_TEXT, rng)) is None  # an off-niche clip never likes


def test_like_gap_and_session_cap() -> None:
    rng = random.Random(5)
    nb = NicheBrowse(brand="vtubers", platform="tiktok")
    assert nb.can_like(40.0)
    nb.note_like(40.0, rng)
    assert not nb.can_like(41.0)  # TikTok likes are at least 60 s apart
    nb.note_watch(200.0)
    assert nb.can_like(1.0)
    nb.writes = int(rules.rule("max_writes_per_session"))
    assert not nb.can_like(1.0)


# --- engage with the niche browse -------------------------------------------------------------------------------------
class _SpyDriver:
    def __init__(self) -> None:
        self.taps: list[tuple[int, int]] = []
        self.swipes = 0

    def feed_swipe(self, w: int, h: int) -> None:
        self.swipes += 1

    def swipe_points(self, pts, duration_s: float = 0.25) -> None:
        self.swipes += 1

    def long_press(self, x: int, y: int, duration_ms: int = 1500, width: int = 1080, height: int = 2400) -> None:
        pass

    def tap(self, x: int, y: int, width: int = 1080, height: int = 2400) -> None:
        self.taps.append((x, y))


def _fake_clock(monkeypatch, hour: int = 7) -> list[float]:
    wib = dt_tz(timedelta(hours=7))
    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0],
        time=lambda: 1765080000.0 + now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + max(0.0, float(s))),
    )
    fixed_dt = SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 7, hour, 0, tzinfo=wib) + timedelta(seconds=now[0]))
    monkeypatch.setattr(engage_mod, "time", clock)
    monkeypatch.setattr(engage_mod, "datetime", fixed_dt)
    return now


def _probe_with_captions(texts: list[str]):
    state = {"n": 0}

    def probe():
        state["n"] += 1
        n = state["n"]
        # A different caption per clip (letters only, like the OCR), or the loop guard sees "the same video".
        text = f"{texts[n % len(texts)]} {chr(97 + n % 26)}{chr(97 + (n // 26) % 26)}{chr(97 + (n // 676) % 26)}"
        # A new dHash on every probe so the stuck-swipe guard never fires.
        return ((state["n"] * 0x9E3779B97F4A7C15) & ((1 << 64) - 1), text, "", False)

    return probe


def test_engage_with_niche_browse_quick_skips_off_niche_and_logs_kinds(monkeypatch) -> None:
    now = _fake_clock(monkeypatch)
    phone = FakePhone(guard=fake_guard())
    skips = off = niche = instant = 0
    for salt in range(12):
        now[0] = 0.0
        nb = NicheBrowse(brand="vtubers", platform="tiktok")
        h = Humanizer.for_account("vtubers:tiktok:niche", session_salt=f"n{salt}")
        stats = engage_mod.engage_detailed(
            phone, minutes=(3.0, 5.0), human=h, input_driver=_SpyDriver(), allow_comment_drawer=False,
            max_likes=2, screen_probe=_probe_with_captions([OFF_TEXT, OFF_TEXT, NICHE_TEXT]), platform="tiktok", niche=nb,
        )
        assert 180.0 <= stats.seconds <= 310.0  # the 3-5 min browse time is kept
        skips += stats.niche_kinds["quick_skips"]
        off += stats.niche_kinds["off"]
        niche += stats.niche_kinds["niche"]
        instant += stats.regimes["instant_skip"]
    assert skips >= 3 and off > skips and niche >= 1
    assert instant == skips


def test_engage_likes_only_on_niche_clips_after_the_gate(monkeypatch) -> None:
    now = _fake_clock(monkeypatch)
    phone = FakePhone(guard=fake_guard())
    like_times: list[float] = []

    class _Spy(_SpyDriver):
        def tap(self, x, y, width=1080, height=2400) -> None:
            super().tap(x, y)
            like_times.append(now[0])

    liked_somewhere = 0
    for salt in range(10):
        now[0] = 0.0
        like_times.clear()
        nb = NicheBrowse(brand="vtubers", platform="instagram")
        h = Humanizer.for_account("vtubers:instagram:gate", session_salt=f"g{salt}")
        stats = engage_mod.engage_detailed(
            phone, minutes=(4.0, 5.0), human=h, input_driver=_Spy(), allow_comment_drawer=False, max_likes=2,
            screen_probe=_probe_with_captions([NICHE_TEXT]), platform="instagram", niche=nb,
        )
        liked_somewhere += stats.likes
        assert stats.likes <= 2
        assert nb.writes == stats.likes
    assert liked_somewhere >= 1


def test_engage_off_niche_only_feed_never_likes(monkeypatch) -> None:
    _fake_clock(monkeypatch)
    nb = NicheBrowse(brand="vtubers", platform="instagram")
    h = Humanizer.for_account("vtubers:instagram:off", session_salt="o1")
    stats = engage_mod.engage_detailed(
        FakePhone(guard=fake_guard()), minutes=(3.0, 4.0), human=h, input_driver=_SpyDriver(),
        allow_comment_drawer=False, max_likes=2, screen_probe=_probe_with_captions([OFF_TEXT]),
        platform="instagram", niche=nb,
    )
    assert stats.likes == 0


def test_engage_without_niche_is_unchanged(monkeypatch) -> None:
    _fake_clock(monkeypatch)
    h = Humanizer.for_account("vtubers:tiktok:plain", session_salt="p1")
    stats = engage_mod.engage_detailed(
        FakePhone(guard=fake_guard()), minutes=(3.0, 4.0), human=h, input_driver=_SpyDriver(),
        allow_comment_drawer=False, screen_probe=_probe_with_captions([OFF_TEXT]),
    )
    assert stats.niche_kinds == {} and stats.seconds >= 180.0


# --- the sitting -------------------------------------------------------------------------------------------------------
def _sitting_setup(tmp_path, monkeypatch):
    phone = FakePhone(guard=fake_guard())
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video-bytes")
    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/external/video/media/1")
    return phone, journal, clip


def _run_two_post_sitting(tmp_path, monkeypatch, sandwich_extra=None, dry_run=False):
    phone, journal, clip = _sitting_setup(tmp_path, monkeypatch)
    calls: list[dict] = []
    monkeypatch.setattr(sitting_mod, "engage", lambda p, mins, **kw: calls.append({"minutes": mins, **kw}) or 10.0)
    feed_returns: list[str] = []

    class _Poster2:
        platform = ""

        def __init__(self, *a, **kw) -> None:
            pass

        def post(self, spec, dry_run=False):
            return PostResult(spec.upload_id, spec.platform, POSTED, url=f"https://www.tiktok.com/@a/video/{spec.upload_id}")

        def _back_to_feed(self, *a, **kw) -> None:
            feed_returns.append("feed")

    monkeypatch.setattr(sitting_mod, "TikTokPoster", _Poster2)
    sandwich = {
        "first_pre_browse_minutes": [3.0, 5.0], "pre_browse_minutes": [2.0, 4.0], "post_stay_minutes": [3.0, 5.0],
        "pre_browse_max_likes": 2, "post_stay_wait_upload": False, **(sandwich_extra or {}),
    }
    body = {
        "proto": 1, "job_id": "s5-1", "brand": "vtubers", "user": 11,
        "upload_sandwich": sandwich,
        "posts": [{"upload_id": "up1", "platform": "tiktok", "video": str(clip), "profile_id": "tt1"}],
    }
    events: list[dict] = []
    sitting = sitting_mod.Sitting.from_json(body)
    sitting_mod.run(sitting, phone, FakeScreen(), journal, chameleon=None, emit=events.append, dry_run=dry_run)
    return calls, events, feed_returns


def test_default_sitting_uses_the_new_browse(tmp_path, monkeypatch) -> None:
    for name in (bs.ENV_SURFACE, bs.ENV_NICHE, bs.ENV_DRY):
        monkeypatch.delenv(name, raising=False)
    calls, events, feed_returns = _run_two_post_sitting(tmp_path, monkeypatch)
    assert len(calls) == 2  # pre-browse + post-stay
    assert all(isinstance(c.get("niche"), NicheBrowse) for c in calls)
    assert [e["phase"] for e in events if e.get("name") == "browse_surface"] == ["pre_browse", "post_stay"]
    assert feed_returns  # the poster's own feed return still ran


def test_old_switch_in_json_keeps_the_old_browse(tmp_path, monkeypatch) -> None:
    for name in (bs.ENV_SURFACE, bs.ENV_NICHE, bs.ENV_DRY):
        monkeypatch.delenv(name, raising=False)
    calls, events, feed_returns = _run_two_post_sitting(
        tmp_path, monkeypatch, {"browse_surface": "old", "browse_niche_skip": False},
    )
    assert len(calls) == 2
    assert all("niche" not in c for c in calls)
    assert feed_returns == ["feed", "feed"]
    assert not any(e.get("name") == "browse_surface" for e in events)


def test_sitting_switch_in_json_turns_on_the_surface_and_niche(tmp_path, monkeypatch) -> None:
    for name in (bs.ENV_SURFACE, bs.ENV_NICHE, bs.ENV_DRY):
        monkeypatch.delenv(name, raising=False)
    calls, events, feed_returns = _run_two_post_sitting(
        tmp_path, monkeypatch, {"browse_surface": "new", "browse_niche_skip": True},
    )
    assert len(calls) == 2
    assert all(isinstance(c.get("niche"), NicheBrowse) for c in calls)
    surf = [e for e in events if e.get("name") == "browse_surface"]
    assert [e["phase"] for e in surf] == ["pre_browse", "post_stay"]
    # FakeScreen shows no TikTok tabs: the check cannot prove For You, so it reports "unverified" and the browse still runs.
    assert all(e["reached"] in ("home", "foryou") for e in surf)
    assert feed_returns  # the poster's own feed return still ran


def test_env_switch_beats_json_and_off_means_old(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(bs.ENV_NICHE, "0")
    monkeypatch.setenv(bs.ENV_SURFACE, "old")
    calls, events, _ = _run_two_post_sitting(tmp_path, monkeypatch, {"browse_surface": "new", "browse_niche_skip": True})
    assert all("niche" not in c for c in calls)
    assert not any(e.get("name") == "browse_surface" for e in events)


def test_a_dry_run_has_no_browse_unless_the_hook_is_on(tmp_path, monkeypatch) -> None:
    for name in (bs.ENV_SURFACE, bs.ENV_NICHE, bs.ENV_DRY):
        monkeypatch.delenv(name, raising=False)
    calls, _, _ = _run_two_post_sitting(tmp_path, monkeypatch, dry_run=True)
    assert calls == []


def test_dry_run_hook_runs_pre_browse_and_post_stay(tmp_path, monkeypatch) -> None:
    for name in (bs.ENV_SURFACE, bs.ENV_NICHE):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(bs.ENV_DRY, "1")
    calls, _, _ = _run_two_post_sitting(tmp_path, monkeypatch, dry_run=True)
    assert len(calls) == 2

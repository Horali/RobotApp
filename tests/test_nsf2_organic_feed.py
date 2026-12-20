"""Offline red->green tests for passive nightly vtubers organic feed measurement ([NSF2])."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from robotapp import cli, warmup
from robotapp.config import Settings
from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone
from robotapp.ui import Element
from robotapp.warmup import first_post
from robotapp.warmup.base import WarmupSessionDriver, WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB

VTUBERS_BRAND_ID = "a3fbbea9b9fb493bb1473577aa94ad95"
OTHER_BRAND_ID = "a271b3cb111122223333444455556666"
EXPECTED_HANDLES = {
    "instagram": "horalixscripts8",
    "tiktok": "vtubersclips70",
    "youtube": "vtubersclips90",
}


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Phone:
    def __init__(self, user: int = 11) -> None:
        self.user = user
        self.calls: list[tuple] = []

    def shell(self, command: str, timeout: float = 20) -> str:
        self.calls.append(("shell", command))
        if "/proc/meminfo" in command:
            return "MemTotal: 7938048 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
        if "/proc/loadavg" in command:
            return "1.20 1.10 1.00 1/500 1234\n"
        if "dumpsys battery" in command:
            return "temperature: 340\nlevel: 82\nstatus: 2\n"
        return ""

    def battery(self):
        from robotapp.adb import Battery
        return Battery(82, 34.0, "2")

    def current_user(self) -> int:
        return self.user

    def fore_app(self) -> tuple[str, int]:
        return ("", self.user)

    def start_app(self, package: str, user: int) -> None:
        self.calls.append(("start", package, user))

    def force_stop(self, package: str, user: int) -> None:
        self.calls.append(("force_stop", package, user))


class _ScriptedFeedScreen:
    """Fake screen serving one element snapshot per swipe and counting every read/tap/swipe."""

    def __init__(self, frames: list[list[Element]]) -> None:
        self._frames = frames or [[]]
        self.idx = 0
        self.elements_calls = 0
        self.taps: list[tuple[str, str]] = []
        self.swipes = 0
        self.backs = 0

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        self.elements_calls += 1
        return list(self._frames[min(self.idx, len(self._frames) - 1)])

    def tap(self, el: Element) -> None:
        self.taps.append((el.text, el.desc))

    def swipe_curve(self, _plan) -> None:
        self.swipes += 1
        if self.idx + 1 < len(self._frames):
            self.idx += 1

    def press_back(self) -> None:
        self.backs += 1


def _ig_reel(
    creator: str,
    caption: str,
    *,
    reels_selected: bool = True,
    home_selected: bool = False,
    back_btn: bool = False,
    extra: list[Element] | None = None,
) -> list[Element]:
    els = [
        Element(
            resource_id="com.instagram.android:id/clips_viewer_container",
            desc=f"Reel by {creator.lstrip('@')}. Double tap to play or pause.",
            bounds=(0, 0, 1080, 2150),
        ),
        Element(
            resource_id="com.instagram.android:id/clips_author_username",
            text=creator.lstrip("@"),
            bounds=(48, 1780, 480, 1840),
        ),
        Element(
            resource_id="com.instagram.android:id/clips_caption_text",
            text=caption,
            bounds=(48, 1860, 780, 1960),
        ),
        Element(
            resource_id="com.instagram.android:id/like_button",
            desc="Like",
            bounds=(920, 1400, 1040, 1520),
            clickable=True,
        ),
        Element(
            desc="Home",
            bounds=(20, 2240, 200, 2380),
            clickable=True,
            selected=home_selected,
        ),
        Element(
            desc="Reels",
            bounds=(640, 2240, 820, 2380),
            clickable=True,
            selected=reels_selected,
        ),
    ]
    if back_btn:
        els.append(Element(desc="Back", bounds=(20, 90, 120, 190), clickable=True))
    if extra:
        els.extend(extra)
    return els


def _tt_foryou(
    creator: str,
    caption: str,
    *,
    for_you: bool = True,
    for_you_selected: bool = True,
    following_selected: bool = False,
    back_btn: bool = False,
    extra: list[Element] | None = None,
) -> list[Element]:
    els = [
        Element(
            resource_id="com.ss.android.ugc.trill:id/player_view",
            desc="Video",
            bounds=(0, 0, 1080, 2150),
        ),
        Element(
            resource_id="com.ss.android.ugc.trill:id/title",
            text=creator,
            bounds=(48, 1720, 520, 1790),
        ),
        Element(
            resource_id="com.ss.android.ugc.trill:id/desc",
            text=caption,
            bounds=(48, 1800, 820, 1920),
        ),
        Element(
            desc="Like video. 120 likes",
            bounds=(920, 1300, 1040, 1420),
            clickable=True,
        ),
        Element(
            desc="Read or add comments. 10 comments",
            bounds=(920, 1460, 1040, 1580),
            clickable=True,
        ),
        Element(
            text="Following",
            bounds=(260, 110, 440, 190),
            clickable=True,
            selected=following_selected,
        ),
    ]
    if for_you:
        els.append(
            Element(
                text="For You",
                bounds=(480, 110, 680, 190),
                clickable=True,
                selected=for_you_selected,
            )
        )
    if back_btn:
        els.append(Element(desc="Back", bounds=(20, 90, 120, 190), clickable=True))
    if extra:
        els.extend(extra)
    return els


def _yt_short(
    creator: str,
    title: str,
    *,
    shorts_selected: bool = True,
    home_selected: bool = False,
    back_btn: bool = False,
    extra: list[Element] | None = None,
) -> list[Element]:
    handle = creator if creator.startswith("@") else f"@{creator}"
    els = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_player", bounds=(0, 0, 1080, 2150)),
        Element(resource_id="com.google.android.youtube:id/reel_player_overlay_root", bounds=(0, 0, 1080, 2150)),
        Element(resource_id="com.google.android.youtube:id/reel_time_bar", bounds=(0, 2130, 1080, 2150)),
        Element(
            resource_id="com.google.android.youtube:id/reel_play_pause_button",
            desc="Pause video",
            bounds=(460, 980, 620, 1140),
            clickable=True,
        ),
        Element(desc="like this video along with 42 other people", bounds=(920, 1300, 1040, 1420), clickable=True),
        Element(desc=f"Go to channel {handle}", text=handle, bounds=(48, 1740, 540, 1810), clickable=True),
        Element(text=title, bounds=(48, 1830, 780, 1940)),
        Element(text="Home", bounds=(20, 2240, 200, 2380), clickable=True, selected=home_selected),
        Element(text="Shorts", bounds=(240, 2240, 420, 2380), clickable=True, selected=shorts_selected),
    ]
    if back_btn:
        els.append(Element(desc="Navigate up", bounds=(20, 90, 120, 190), clickable=True))
    if extra:
        els.extend(extra)
    return els


def _spec(
    platform: str,
    *,
    brand_id: str = VTUBERS_BRAND_ID,
    brand: str = "vtubers",
    user: int = 11,
    day_index: int = 3,
    watch_time_s: int = 180,
    test_mode: bool = False,
    account_handle: str | None = None,
    own_handles: list[str] | None = None,
    first_post_checks: dict | None = None,
    include_day_index: bool = True,
) -> dict:
    body = {
        "proto": 1,
        "job_id": f"nsf2-organic-{platform}",
        "brand": brand,
        "brand_id": brand_id,
        "user": user,
        "proxy_id": "stored",
        "profile_id": f"prof-{platform}",
        "platform": platform,
        "account_handle": EXPECTED_HANDLES[platform] if account_handle is None else account_handle,
        "targets": {"watch_time_s": watch_time_s, "likes": 0, "saves": 0, "follows": 0, "subscribes": 0, "comments": 0, "off_niche": 0, "niche_searches": 0},
        "plan_version": "v2",
        "niche_keywords": ["hololive", "vtuber"],
        "own_handles": own_handles if own_handles is not None else list(EXPECTED_HANDLES.values()),
        "test_mode": test_mode,
        "seed_and_steer": False,
    }
    if include_day_index:
        body["day_index"] = day_index
    if first_post_checks is not None:
        body["first_post_checks"] = first_post_checks
    return body


def _make_driver(body: dict, screen: _ScriptedFeedScreen, events: list[dict], *, wall_dt: datetime | None = None):
    clock = _Clock()
    phone = _Phone(user=body["user"])
    spec = WarmupSpec.from_json(body)
    dt = wall_dt or datetime(2026, 12, 15, 2, 15, tzinfo=WIB)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        events.append,
        ensure_vpn=lambda: True,
        clock=clock,
        sleep=clock.sleep,
        wall_clock=lambda: dt,
    )
    driver.handle = f"@{EXPECTED_HANDLES[spec.platform]}"
    return driver, phone, clock


def test_organic_feed_module_rejects_negatives_and_caps_first_20_distinct_without_selection_bias():
    from robotapp.warmup.organic_feed import (
        OrganicFeedCollector,
        build_passive_feed_niche,
    )

    body = _spec("instagram", day_index=4)
    events: list[dict] = []
    driver, _, _ = _make_driver(body, _ScriptedFeedScreen([]), events)
    collector = OrganicFeedCollector(driver.spec, driver.brand_ref(), own_handles=driver.spec.own_handles)

    # Negatives that must NEVER be counted:
    negatives = [
        # Ad
        _ig_reel("hololive_ad", "hololive sponsor deal", extra=[Element(text="Sponsored", bounds=(48, 1700, 260, 1750))]),
        # Live
        _ig_reel("kureijiollie", "hololive stream now", extra=[Element(text="Tap to watch LIVE", bounds=(48, 1680, 360, 1740))]),
        # Photo / carousel
        _ig_reel("kureijiollie", "hololive cosplay photos", extra=[Element(desc="Photo carousel", bounds=(48, 1680, 360, 1740))]),
        # Own account
        _ig_reel("horalixscripts8", "hololive clip upload"),
        # Chrome-only caption
        _ig_reel("kureijiollie", "See more"),
        # Empty caption
        _ig_reel("kureijiollie", ""),
        # Lost/ambiguous context: Back button (pushed from search/profile/related)
        _ig_reel("kureijiollie", "hololive from search", reels_selected=False, back_btn=True),
        # Wrong tab selected
        _ig_reel("kureijiollie", "hololive on home", reels_selected=False, home_selected=True),
        # Not a real video player (no player surface)
        [Element(text="kureijiollie", bounds=(48, 1780, 480, 1840)), Element(text="hololive clip", bounds=(48, 1860, 780, 1960))],
    ]
    for idx, els in enumerate(negatives):
        assert collector.observe(els, creator="kureijiollie" if idx != 3 else "horalixscripts8", caption="hololive clip", screen_size=(1080, 2400)) is False
    assert collector.total == 0

    # Feed 25 valid distinct items: first 20 contain 7 niche + 13 non-niche; items 21-25 are all niche.
    # Also include duplicates of item 0 and item 1.
    for i in range(25):
        if i < 7 or i >= 20:
            creator, caption = f"holo_clipper_{i}", f"hololive moment number {i}"
        else:
            creator, caption = f"chef_creator_{i}", f"quick pasta recipe number {i}"
        els = _ig_reel(creator, caption)
        accepted = collector.observe(els, creator=creator, caption=caption, screen_size=(1080, 2400))
        assert accepted is (i < 20)
        if i in (0, 1):
            # Duplicate must not be counted twice.
            assert collector.observe(els, creator=creator, caption=caption, screen_size=(1080, 2400)) is False

    summary = build_passive_feed_niche(collector, spec=driver.spec, driver=driver, day_index_provided=True)
    assert summary == {
        "hits": 7,
        "total": 20,
        "pct": 35.0,
        "status": "ok",
        "observed_wib_date": "2026-12-15",
        "source": "instagram_reels_organic",
        "day_index": 4,
    }


@pytest.mark.parametrize("platform,expected_source", [
    ("instagram", "instagram_reels_organic"),
    ("tiktok", "tiktok_foryou_organic"),
    ("youtube", "youtube_shorts_organic"),
])
def test_all_three_organic_feed_loops_collect_passively_with_zero_extra_taps_or_reads(platform, expected_source, monkeypatch):
    from robotapp.warmup.organic_feed import build_passive_feed_niche, get_organic_feed_collector

    if platform == "instagram":
        frames = [
            _ig_reel("kureijiollie", "hololive zombie laugh clip"),
            _ig_reel("kureijiollie", "hololive zombie laugh clip"),  # duplicate
            _ig_reel("pasta_chef", "homemade carbonara recipe"),
            _ig_reel("ad_brand", "hololive sale", extra=[Element(text="Sponsored", bounds=(48, 1700, 260, 1750))]),
            _ig_reel("horalixscripts8", "hololive own post"),  # own account
            _ig_reel("moricalliope_official", "new hololive EN song teaser"),
        ]
    elif platform == "tiktok":
        frames = [
            _tt_foryou("@kobokanaeru", "hololive ID rain shaman clip"),
            _tt_foryou("@kobokanaeru", "hololive ID rain shaman clip"),  # duplicate
            _tt_foryou("@streetchef", "crispy fried rice tutorial"),
            _tt_foryou("@livehost", "hololive stream", extra=[Element(text="Tap to watch LIVE", bounds=(48, 1680, 360, 1740))]),
            _tt_foryou("@vtubersclips70", "hololive own upload"),  # own account
            _tt_foryou("@gawrgura", "hololive shark gaming highlight"),
        ]
    else:
        frames = [
            _yt_short("@FUWAMOCOch", "hololive EN bau bau moment"),
            _yt_short("@FUWAMOCOch", "hololive EN bau bau moment"),  # duplicate
            _yt_short("@dailycooking", "five minute omelet trick"),
            _yt_short("@livechannel", "hololive live", extra=[Element(resource_id="com.google.android.youtube:id/immersive_live_preview_player", bounds=(0, 0, 1080, 2150))]),
            _yt_short("@vtubersclips90", "hololive own short"),  # own account
            _yt_short("@KosekiBijou", "hololive rock gem clip"),
        ]

    # Run with vtubers exact brand & User 11 (engage_after_s above watch_time_s keeps engagement out of the loop).
    screen = _ScriptedFeedScreen(frames)
    events: list[dict] = []
    body = _spec(platform, watch_time_s=175, day_index=2)
    driver, _, _ = _make_driver(body, screen, events)
    monkeypatch.setattr("robotapp.warmup.organic_feed.build_mode", lambda: False)

    # Compare read/tap count against an identical non-vtubers brand run to prove ZERO extra UI reads or taps!
    other_screen = _ScriptedFeedScreen(frames)
    other_events: list[dict] = []
    other_body = _spec(platform, brand_id=OTHER_BRAND_ID, brand="speed", watch_time_s=175, day_index=2)
    other_driver, _, _ = _make_driver(other_body, other_screen, other_events)

    driver.spec.engage_after_s = 999.0
    other_driver.spec.engage_after_s = 999.0
    # Deterministic RNG so both runs make identical watch-time decisions.
    driver.rng.seed(12345)
    other_driver.rng.seed(12345)

    for drv in (driver, other_driver):
        if platform == "instagram":
            worker = InstagramWarmup(drv)
            worker._reels_loop()
        elif platform == "tiktok":
            worker = TikTokWarmup(drv)
            worker._feed_loop()
        else:
            worker = YouTubeWarmup(drv)
            monkeypatch.setattr(worker, "_open_shorts_tab", lambda: True)
            worker._shorts_loop(float(drv.spec.targets["watch_time_s"]))

    assert screen.taps == []
    assert screen.taps == other_screen.taps
    assert screen.elements_calls == other_screen.elements_calls
    assert screen.swipes == other_screen.swipes
    assert get_organic_feed_collector(other_driver) is None

    collector = get_organic_feed_collector(driver)
    assert collector is not None
    summary = build_passive_feed_niche(collector, spec=driver.spec, driver=driver, day_index_provided=True)
    assert summary["status"] == "ok"
    assert summary["hits"] == 2
    assert summary["total"] == 3
    assert summary["pct"] == 66.7
    assert summary["observed_wib_date"] == "2026-12-15"
    assert summary["source"] == expected_source
    assert summary["day_index"] == 2


def test_default_clipmaker_cmd_warmup_emits_passive_feed_niche_and_unavailable_when_empty(tmp_path, monkeypatch):
    from robotapp.warmup.organic_feed import observe_organic_feed_item

    for mode in ("sampled", "empty_unavailable", "no_day_index"):
        events: list[dict] = []
        phone = _Phone(user=11)
        gate_reader_calls: list[bool] = []

        class Worker:
            package = "com.instagram.android"

            def __init__(self, driver, *, journal):
                self.driver = driver
                self.poster = SimpleNamespace(_open=lambda: None)

            def run(self):
                self.driver.handle = "@horalixscripts8"
                if mode in ("sampled", "no_day_index"):
                    observe_organic_feed_item(
                        self.driver,
                        platform="instagram",
                        elements=_ig_reel("kureijiollie", "hololive funny clip"),
                        creator="kureijiollie",
                        caption="hololive funny clip",
                        screen_size=(1080, 2400),
                    )
                    observe_organic_feed_item(
                        self.driver,
                        platform="instagram",
                        elements=_ig_reel("chef_bob", "easy garlic pasta"),
                        creator="chef_bob",
                        caption="easy garlic pasta",
                        screen_size=(1080, 2400),
                    )
                else:
                    # Only lost-context / ad items -> unavailable
                    observe_organic_feed_item(
                        self.driver,
                        platform="instagram",
                        elements=_ig_reel("kureijiollie", "hololive clip", reels_selected=False, back_btn=True),
                        creator="kureijiollie",
                        caption="hololive clip",
                        screen_size=(1080, 2400),
                    )
                return self.driver.build_result("done")

        monkeypatch.setattr(warmup, "InstagramWarmup", Worker)
        monkeypatch.setattr(first_post, "PhoneGateReader", lambda _w: SimpleNamespace(feed=lambda: gate_reader_calls.append(True) or []))
        for name in ("_wake_screen", "enter_space", "restore_stock_ime", "_cleanup_space"):
            monkeypatch.setattr(cli, name, lambda *_a, **_kw: None)
        monkeypatch.setattr(cli.timezone, "to_us", lambda *_a: None)
        monkeypatch.setattr(cli, "build", lambda *_a, **_kw: (phone, None))
        monkeypatch.setattr(cli, "screen_for", lambda *_a: SimpleNamespace())
        monkeypatch.setattr(cli, "ensure_vpn", lambda *_a, **_kw: True)
        monkeypatch.setattr(cli, "build_mode", lambda: False)
        monkeypatch.setattr(cli, "emit", events.append)

        body = _spec("instagram", day_index=4, include_day_index=(mode != "no_day_index"))
        spec_file = tmp_path / f"spec_{mode}.json"
        spec_file.write_text(json.dumps(body), encoding="utf-8")

        # Default ClipMaker invocation: NO --sample-feed-niche flag!
        code = cli.cmd_warmup(SimpleNamespace(file=spec_file, sample_feed_niche=False), Settings(data_dir=tmp_path))
        assert code == cli.EXIT_OK
        assert gate_reader_calls == []

        done = next(e for e in events if e["t"] == "warmup_done")
        feed_events = [e for e in events if e["t"] == "feed_niche"]
        assert len(feed_events) == 1
        assert "first_post_evidence" not in done

        fn = done["feed_niche"]
        assert feed_events[0] == {"t": "feed_niche", "app": "instagram", "profile_id": "prof-instagram", **fn}
        assert fn["source"] == "instagram_reels_organic"
        assert len(fn["observed_wib_date"]) == 10
        if mode == "empty_unavailable":
            assert fn["hits"] == 0
            assert fn["total"] == 0
            assert fn["pct"] is None
            assert fn["status"] == "unavailable"
            assert fn["day_index"] == 4
        else:
            assert fn["hits"] == 1
            assert fn["total"] == 2
            assert fn["pct"] == 50.0
            assert fn["status"] == "ok"
            assert fn["day_index"] == (None if mode == "no_day_index" else 4)


@pytest.mark.parametrize("case", [
    "other_brand",
    "prefix_brand_only",
    "other_user",
    "unverified_handle",
    "wrong_handle",
    "build_mode",
    "test_mode",
    "fake_phone",
    "partial_outcome",
    "failed_outcome",
    "needs_human",
])
def test_passive_feed_niche_refuses_ineligible_and_non_pass_runs(tmp_path, monkeypatch, case):
    from robotapp.warmup.organic_feed import observe_organic_feed_item

    events: list[dict] = []
    phone = FakePhone() if case == "fake_phone" else _Phone(user=10 if case == "other_user" else 11)

    class Worker:
        package = "com.ss.android.ugc.trill"

        def __init__(self, driver, *, journal):
            self.driver = driver
            self.poster = SimpleNamespace(_open=lambda: None)

        def run(self):
            if case == "needs_human":
                raise NonRecoverableStop("captcha", scope="brand", kind="captcha")
            if case == "unverified_handle":
                self.driver.handle = None
            elif case == "wrong_handle":
                self.driver.handle = "@someotheracct"
            else:
                self.driver.handle = "@vtubersclips70"
            observe_organic_feed_item(
                self.driver,
                platform="tiktok",
                elements=_tt_foryou("@kobokanaeru", "hololive clip"),
                creator="@kobokanaeru",
                caption="hololive clip",
                screen_size=(1080, 2400),
            )
            if case == "partial_outcome":
                return self.driver.build_result("partial", reason_code="window_cutoff")
            if case == "failed_outcome":
                return self.driver.build_result("failed", reason="boom")
            return self.driver.build_result("done")

    monkeypatch.setattr(warmup, "TikTokWarmup", Worker)
    for name in ("_wake_screen", "enter_space", "restore_stock_ime", "_cleanup_space"):
        monkeypatch.setattr(cli, name, lambda *_a, **_kw: None)
    monkeypatch.setattr(cli.timezone, "to_us", lambda *_a: None)
    monkeypatch.setattr(cli, "build", lambda *_a, **_kw: (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda *_a: SimpleNamespace())
    monkeypatch.setattr(cli, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(cli, "build_mode", lambda: case == "build_mode")
    monkeypatch.setattr(cli, "emit", events.append)

    brand_id = OTHER_BRAND_ID if case == "other_brand" else ("a3fbbea9" if case == "prefix_brand_only" else VTUBERS_BRAND_ID)
    body = _spec(
        "tiktok",
        brand_id=brand_id,
        user=10 if case == "other_user" else 11,
        test_mode=(case == "test_mode"),
    )
    spec_file = tmp_path / f"spec_{case}.json"
    spec_file.write_text(json.dumps(body), encoding="utf-8")

    code = cli.cmd_warmup(SimpleNamespace(file=spec_file, sample_feed_niche=False), Settings(data_dir=tmp_path))
    assert [e for e in events if e["t"] == "feed_niche"] == []
    if case == "needs_human":
        assert code == cli.EXIT_NEEDS
        assert [e for e in events if e["t"] == "warmup_done"] == []
    else:
        done = next(e for e in events if e["t"] == "warmup_done")
        assert done["feed_niche"] is None


@pytest.mark.parametrize("legacy_mode", ["opt_in_sample", "first_post"])
def test_preserves_legacy_opt_in_sample_and_first_post_gate_evidence(tmp_path, monkeypatch, legacy_mode):
    from robotapp.warmup.organic_feed import observe_organic_feed_item

    events: list[dict] = []
    phone = _Phone(user=11)
    gate_feed = [{"text": "@kureijiollie hololive gate item"}, {"text": "@chef pasta"}]
    gate_calls: list[str] = []

    class Worker:
        package = "com.google.android.youtube"

        def __init__(self, driver, *, journal):
            self.driver = driver
            self.poster = SimpleNamespace(_open=lambda: None)

        def run(self):
            self.driver.handle = "@vtubersclips90"
            # Passive item observed during session must NOT override legacy --sample-feed-niche or first_post!
            observe_organic_feed_item(
                self.driver,
                platform="youtube",
                elements=_yt_short("@FUWAMOCOch", "hololive passive short"),
                creator="@FUWAMOCOch",
                caption="hololive passive short",
                screen_size=(1080, 2400),
            )
            return self.driver.build_result("done")

    monkeypatch.setattr(warmup, "YouTubeWarmup", Worker)
    monkeypatch.setattr(
        first_post,
        "PhoneGateReader",
        lambda _w: SimpleNamespace(feed=lambda: gate_calls.append("sample") or gate_feed),
    )
    monkeypatch.setattr(
        first_post,
        "collect",
        lambda _w, _likes: gate_calls.append("first_post") or {"feed": {"value": gate_feed}},
    )
    for name in ("_wake_screen", "enter_space", "restore_stock_ime", "_cleanup_space"):
        monkeypatch.setattr(cli, name, lambda *_a, **_kw: None)
    monkeypatch.setattr(cli.timezone, "to_us", lambda *_a: None)
    monkeypatch.setattr(cli, "build", lambda *_a, **_kw: (phone, None))
    monkeypatch.setattr(cli, "screen_for", lambda *_a: SimpleNamespace())
    monkeypatch.setattr(cli, "ensure_vpn", lambda *_a, **_kw: True)
    monkeypatch.setattr(cli, "build_mode", lambda: False)
    monkeypatch.setattr(cli, "emit", events.append)

    body = _spec(
        "youtube",
        first_post_checks={"expected_likes": []} if legacy_mode == "first_post" else None,
    )
    spec_file = tmp_path / f"spec_{legacy_mode}.json"
    spec_file.write_text(json.dumps(body), encoding="utf-8")

    code = cli.cmd_warmup(
        SimpleNamespace(file=spec_file, sample_feed_niche=(legacy_mode == "opt_in_sample")),
        Settings(data_dir=tmp_path),
    )
    assert code == cli.EXIT_OK
    assert gate_calls == ["sample" if legacy_mode == "opt_in_sample" else "first_post"]
    done = next(e for e in events if e["t"] == "warmup_done")
    feed_events = [e for e in events if e["t"] == "feed_niche"]
    # Legacy exact {hits, total, pct} contract preserved!
    assert done["feed_niche"] == {"hits": 1, "total": 2, "pct": 50.0}
    assert feed_events == [{"t": "feed_niche", "app": "youtube", "profile_id": "prof-youtube", "hits": 1, "total": 2, "pct": 50.0}]
    if legacy_mode == "first_post":
        assert done["first_post_evidence"] == {"feed": {"value": gate_feed}}
    else:
        assert "first_post_evidence" not in done


def test_tiktok_and_youtube_context_and_negative_guards():
    from robotapp.warmup.organic_feed import OrganicFeedCollector

    tt_body = _spec("tiktok", day_index=3)
    tt_driver, _, _ = _make_driver(tt_body, _ScriptedFeedScreen([]), [])
    tt_collector = OrganicFeedCollector(tt_driver.spec, tt_driver.brand_ref(), own_handles=tt_driver.spec.own_handles)

    # TikTok negatives: Following tab selected, Back button (pushed), Photo mode, missing For You, chrome caption
    assert tt_collector.observe(
        _tt_foryou("@kobokanaeru", "hololive clip", for_you_selected=False, following_selected=True),
        creator="@kobokanaeru", caption="hololive clip", screen_size=(1080, 2400),
    ) is False
    assert tt_collector.observe(
        _tt_foryou("@kobokanaeru", "hololive clip", back_btn=True),
        creator="@kobokanaeru", caption="hololive clip", screen_size=(1080, 2400),
    ) is False
    assert tt_collector.observe(
        _tt_foryou("@kobokanaeru", "hololive clip", extra=[Element(text="Photo mode", bounds=(40, 1650, 260, 1710))]),
        creator="@kobokanaeru", caption="hololive clip", screen_size=(1080, 2400),
    ) is False
    assert tt_collector.observe(
        _tt_foryou("@kobokanaeru", "hololive clip", for_you=False),
        creator="@kobokanaeru", caption="hololive clip", screen_size=(1080, 2400),
    ) is False
    assert tt_collector.observe(
        _tt_foryou("@kobokanaeru", "Original sound"),
        creator="@kobokanaeru", caption="Original sound", screen_size=(1080, 2400),
    ) is False
    # Valid CJK/Japanese caption on For You IS accepted
    assert tt_collector.observe(
        _tt_foryou("@suisei_hosimati_hololive", "ホロライブ切り抜き"),
        creator="@suisei_hosimati_hololive", caption="ホロライブ切り抜き", screen_size=(1080, 2400),
    ) is True
    assert (tt_collector.hits, tt_collector.total) == (1, 1)

    yt_body = _spec("youtube", day_index=3)
    yt_driver, _, _ = _make_driver(yt_body, _ScriptedFeedScreen([]), [])
    yt_collector = OrganicFeedCollector(yt_driver.spec, yt_driver.brand_ref(), own_handles=yt_driver.spec.own_handles)

    # YouTube negatives: Navigate up (pushed from channel/search), Home selected, search_query, channel Videos tab, image attachment
    assert yt_collector.observe(
        _yt_short("@FUWAMOCOch", "hololive short", shorts_selected=False, back_btn=True),
        creator="@FUWAMOCOch", caption="hololive short", screen_size=(1080, 2400),
    ) is False
    assert yt_collector.observe(
        _yt_short("@FUWAMOCOch", "hololive short", shorts_selected=False, home_selected=True),
        creator="@FUWAMOCOch", caption="hololive short", screen_size=(1080, 2400),
    ) is False
    assert yt_collector.observe(
        _yt_short("@FUWAMOCOch", "hololive short", extra=[Element(resource_id="com.google.android.youtube:id/search_query", text="hololive", bounds=(120, 90, 900, 170))]),
        creator="@FUWAMOCOch", caption="hololive short", screen_size=(1080, 2400),
    ) is False
    assert yt_collector.observe(
        _yt_short("@FUWAMOCOch", "hololive short", extra=[Element(text="Videos", bounds=(220, 620, 420, 700))]),
        creator="@FUWAMOCOch", caption="hololive short", screen_size=(1080, 2400),
    ) is False
    assert yt_collector.observe(
        _yt_short("@FUWAMOCOch", "hololive short", extra=[Element(desc="Image attachment", bounds=(100, 800, 900, 1400))]),
        creator="@FUWAMOCOch", caption="hololive short", screen_size=(1080, 2400),
    ) is False
    assert yt_collector.total == 0

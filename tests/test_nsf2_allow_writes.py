"""Unit tests for vtubers --allow-writes likes, follows, GuardedScreen, and non-vtubers cap preservation."""

from __future__ import annotations

import random

import robotapp.warmup.nichebench as bench
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.human import Humanizer
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.niche_writes import maybe_follow_inline_niche_creator, maybe_like_current_niche_item
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.window import BUILD_MODE_ENV


class _WriteScreen:
    def __init__(self, initial: list[Element], after: list[Element] | None = None) -> None:
        self.initial = list(initial)
        self.after = list(after) if after is not None else list(initial)
        self.tapped: list[Element] = []
        self.human = Humanizer()
        self.current: list[Element] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        tapped_bounds = {e.bounds for e in self.tapped}
        return [
            self.after[i] if self.initial[i].bounds in tapped_bounds else self.initial[i]
            for i in range(len(self.initial))
        ]

    def tap_xy(self, x: int, y: int, **_kw) -> None:
        hit = next(
            (
                e for e in self.elements()
                if e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]
            ),
            None,
        )
        if hit is not None:
            self.tapped.append(hit)

    def press_back(self) -> None:
        pass


def _make_vtubers_phone(app: str = "instagram", handle: str = "horalixscripts8") -> FakePhone:
    phone = FakePhone(guard=fake_warmup_guard())
    phone.expected_model = "Infinix_X6815D"
    phone._vtubers_build_probe = {
        "build_probe": True,
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "app": app,
        "handle": handle,
    }
    return phone


def test_is_vtubers_test_brand_lifts_only_session_cap_for_verified_vtubers(monkeypatch) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    clock = SimClock(start=500.0)
    phone = _make_vtubers_phone()
    spec = build_vtubers_spec("instagram", watch_time_s=600)
    spec.targets["likes"] = 30
    driver = WarmupSessionDriver(spec, phone, _WriteScreen([]), lambda _ev: None, clock=clock.now, sleep=clock.sleep)
    assert driver.is_vtubers_test_brand() is True

    # Before reaching 70% watch pct -> still blocked by min_watch_pct_before_write
    driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    driver.item["watched_s"] = 5.0
    assert driver.can_write("like") is False
    assert driver.writes_refused.get("watch_pct", 0) >= 1

    # Past 70% watch pct -> allowed even above 15 session writes
    driver.item["watched_s"] = 16.0
    driver.writes = 20
    assert driver.can_write("like") is True

    # Another brand keeps the 15 session cap even on the same phone
    other_spec = build_vtubers_spec("instagram", watch_time_s=600)
    other_spec.brand_id = "other_brand"
    other_driver = WarmupSessionDriver(other_spec, phone, _WriteScreen([]), lambda _ev: None, clock=clock.now, sleep=clock.sleep)
    other_driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    other_driver.item["watched_s"] = 16.0
    other_driver.writes = 20
    assert other_driver.is_vtubers_test_brand() is False
    assert other_driver.can_write("like") is False
    assert other_driver.writes_refused.get("session_cap", 0) >= 1


def test_guarded_like_and_inline_follow_instagram_with_allow_writes(monkeypatch) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    events: list[dict] = []
    clock = SimClock(start=100.0)
    phone = _make_vtubers_phone()
    reel_root = Element(
        desc="Reel by hololiveproduction_en. Double tap to play or pause.",
        resource_id="com.instagram.android:id/clips_media_component",
        bounds=(0, 0, 1080, 2460),
    )
    author_el = Element(text="hololiveproduction_en", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1890, 520, 1960))
    like_el = Element(desc="Like", resource_id="com.instagram.android:id/like_button", bounds=(924, 940, 1056, 1072), clickable=True)
    follow_el = Element(text="Follow", desc="Follow hololive (English)", resource_id="com.instagram.android:id/inline_follow_button", bounds=(665, 1901, 868, 1987), clickable=True)
    liked_el = Element(desc="Liked", resource_id="com.instagram.android:id/like_button", bounds=(924, 940, 1056, 1072), clickable=True, selected=True)
    following_el = Element(text="Following", desc="Following hololive (English)", resource_id="com.instagram.android:id/inline_follow_button", bounds=(665, 1901, 868, 1987), clickable=True)
    raw = _WriteScreen([like_el, follow_el, author_el, reel_root], [liked_el, following_el, author_el, reel_root])
    guarded = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_k: None, allow_writes=True)

    spec = build_vtubers_spec("instagram", watch_time_s=600)
    spec.targets["likes"] = 10
    spec.targets["follows"] = 3
    driver = bench.ProbeDriver(
        spec,
        phone,
        guarded,
        events.append,
        verify=lambda: None,
        allow_writes=True,
        clock=clock.now,
        sleep=clock.sleep,
        rng=random.Random(1),
    )
    guarded.permit_write = driver.can_write

    class _IgStubWorker:
        def __init__(self) -> None:
            self.driver = driver
            self.screen = guarded
            self.spec = spec

        def _action_blocked(self, _els) -> bool:
            return False

        def _find_rail(self, els, width, keys):
            for e in els:
                if e.bounds[0] >= width * 0.72 and e.resource_id.endswith(":id/like_button"):
                    lbl = (e.desc or "").lower()
                    if any(lbl == k for k in keys):
                        return e
            return None

    worker = _IgStubWorker()
    driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    driver.item["watched_s"] = 16.0
    driver.watch_s = 16.0

    assert maybe_like_current_niche_item(worker, [], target_id="in:holo:1", author_handle="hololiveproduction_en", caption="#vtuber") is True
    assert driver.likes == 1
    assert maybe_follow_inline_niche_creator(worker, [], author_handle="hololiveproduction_en") is True
    assert driver.follows == 1

    # When allow_writes=False, GuardedScreen / ProbeDriver refuse both
    blocked_screen = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_k: None, allow_writes=False)
    blocked_driver = bench.ProbeDriver(
        spec,
        phone,
        blocked_screen,
        events.append,
        verify=lambda: None,
        allow_writes=False,
        clock=clock.now,
        sleep=clock.sleep,
    )
    blocked_screen.permit_write = blocked_driver.can_write
    worker.driver = blocked_driver
    worker.screen = blocked_screen
    blocked_driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    blocked_driver.item["watched_s"] = 16.0
    assert maybe_like_current_niche_item(worker, [], target_id="in:holo:2", author_handle="hololiveproduction_en", caption="#vtuber") is False
    assert blocked_driver.likes == 0


def test_tiktok_like_never_picks_share_with_same_ggb_id(monkeypatch) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    events: list[dict] = []
    clock = SimClock(start=200.0)
    phone = _make_vtubers_phone("tiktok", "vtubersclips70")
    title_el = Element(text="hololive_official", resource_id="com.zhiliaoapp.musically:id/title", bounds=(36, 1793, 380, 1859))
    share_el = Element(desc="Share video. 1,195 shares", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(888, 1719, 1080, 1899), clickable=True)
    like_el = Element(desc="Like video. 4,845 likes", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(888, 1179, 1080, 1359), clickable=True)
    follow_el = Element(desc="Follow hololive", resource_id="com.zhiliaoapp.musically:id/j40", bounds=(899, 1076, 1080, 1179), clickable=True)
    raw = _WriteScreen([title_el, share_el, like_el, follow_el])
    guarded = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    spec = build_vtubers_spec("tiktok", watch_time_s=600)
    spec.targets["likes"] = 10
    spec.targets["follows"] = 3
    driver = bench.ProbeDriver(
        spec,
        phone,
        guarded,
        events.append,
        verify=lambda: None,
        allow_writes=True,
        clock=clock.now,
        sleep=clock.sleep,
    )
    guarded.permit_write = driver.can_write

    class _TtStubWorker:
        def __init__(self) -> None:
            self.driver = driver
            self.screen = guarded
            self.spec = spec

    worker = _TtStubWorker()
    driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    driver.item["watched_s"] = 17.0
    driver.watch_s = 200.0
    assert maybe_like_current_niche_item(worker, [], target_id="tt:holo:1", author_handle="hololive_official", caption="#vtuber") is True
    assert raw.tapped[0].bounds == like_el.bounds
    assert maybe_follow_inline_niche_creator(worker, [], author_handle="hololive_official") is True
    assert raw.tapped[1].bounds == follow_el.bounds


class _YtLithoScreen:
    def __init__(self, plain: list[Element], ocr: list[Element]) -> None:
        self.plain = list(plain)
        self.ocr = list(ocr)
        self.tapped_xy: list[tuple[int, int]] = []
        self.human = Humanizer()

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        return list(self.plain) + (list(self.ocr) if force_ocr else [])

    def tap_xy(self, x: int, y: int, **_kw) -> None:
        self.tapped_xy.append((x, y))

    def press_back(self) -> None:
        pass


def test_youtube_post_watch_writes_skip_when_live_creator_drifted(monkeypatch) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    events: list[dict] = []
    clock = SimClock(start=300.0)
    phone = FakePhone(guard=fake_warmup_guard())
    plain = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
    ]
    stale_suisei = plain + [
        Element(text="Like", desc="Like", resource_id="vision:ocr", bounds=(947, 1218, 1023, 1258), clickable=True),
        Element(text="@HoshimachiSuisei", desc="@HoshimachiSuisei", resource_id="vision:ocr", bounds=(171, 1892, 550, 1940), clickable=True),
        Element(text="Subscribe", desc="Subscribe", resource_id="vision:ocr", bounds=(653, 1895, 819, 1932), clickable=True),
    ]
    live_bunny_ocr = [
        Element(text="6.1K", desc="6.1K", resource_id="vision:ocr", bounds=(944, 1218, 1027, 1258), clickable=True),
        Element(text="@moca_bunny", desc="@moca_bunny", resource_id="vision:ocr", bounds=(171, 1896, 447, 1941), clickable=True),
        Element(text="Subscribe", desc="Subscribe", resource_id="vision:ocr", bounds=(503, 1895, 670, 1932), clickable=True),
    ]
    raw = _YtLithoScreen(plain, live_bunny_ocr)
    guarded = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    spec = build_vtubers_spec("youtube", watch_time_s=600)
    spec.targets["likes"] = 10
    spec.targets["subscribes"] = 3
    driver = bench.ProbeDriver(
        spec,
        phone,
        guarded,
        events.append,
        verify=lambda: None,
        allow_writes=True,
        clock=clock.now,
        sleep=clock.sleep,
    )
    guarded.permit_write = driver.can_write

    class _YtStubWorker:
        def __init__(self) -> None:
            self.driver = driver
            self.screen = guarded
            self.spec = spec

        def _extract_shorts_meta(self, els: list[Element]) -> tuple[str, str]:
            creator = next((e.text for e in els if (e.text or "").startswith("@")), "")
            return creator, "caption"

    worker = _YtStubWorker()
    driver.begin_item("niche", est_len_s=37.0, len_src="ui")
    driver.item["watched_s"] = 35.0
    driver.watch_s = 200.0
    assert maybe_like_current_niche_item(
        worker, stale_suisei, target_id="yo:hoshimachisuisei:1", author_handle="@HoshimachiSuisei", caption="Ever"
    ) is False
    assert maybe_follow_inline_niche_creator(
        worker, stale_suisei, author_handle="@HoshimachiSuisei"
    ) is False
    assert raw.tapped_xy == []
    assert driver.likes == 0
    assert driver.subscribes == 0


def test_youtube_post_watch_writes_use_fresh_ocr_when_same_creator_visible(monkeypatch) -> None:
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    events: list[dict] = []
    clock = SimClock(start=400.0)
    phone = _make_vtubers_phone("youtube", "vtubersclips90")
    plain = [
        Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 108, 1080, 2196)),
    ]
    stale_suisei = plain + [
        Element(text="Like", desc="Like", resource_id="vision:ocr", bounds=(947, 1218, 1023, 1258), clickable=True),
        Element(text="@HoshimachiSuisei", desc="@HoshimachiSuisei", resource_id="vision:ocr", bounds=(171, 1892, 550, 1940), clickable=True),
        Element(text="Subscribe", desc="Subscribe", resource_id="vision:ocr", bounds=(653, 1895, 819, 1932), clickable=True),
    ]
    live_suisei_ocr = [
        Element(text="Like", desc="Like", resource_id="vision:ocr", bounds=(947, 1218, 1023, 1258), clickable=True),
        Element(text="@HoshimachiSuisei", desc="@HoshimachiSuisei", resource_id="vision:ocr", bounds=(171, 1892, 550, 1940), clickable=True),
        Element(text="Subscribe", desc="Subscribe", resource_id="vision:ocr", bounds=(580, 1895, 740, 1932), clickable=True),
    ]
    raw = _YtLithoScreen(plain, live_suisei_ocr)
    guarded = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    spec = build_vtubers_spec("youtube", watch_time_s=600)
    spec.targets["likes"] = 10
    spec.targets["subscribes"] = 3
    driver = bench.ProbeDriver(
        spec,
        phone,
        guarded,
        events.append,
        verify=lambda: None,
        allow_writes=True,
        clock=clock.now,
        sleep=clock.sleep,
    )
    guarded.permit_write = driver.can_write

    class _YtStubWorker:
        def __init__(self) -> None:
            self.driver = driver
            self.screen = guarded
            self.spec = spec

        def _extract_shorts_meta(self, els: list[Element]) -> tuple[str, str]:
            creator = next((e.text for e in els if (e.text or "").startswith("@")), "")
            return creator, "caption"

    worker = _YtStubWorker()
    driver.begin_item("niche", est_len_s=37.0, len_src="ui")
    driver.item["watched_s"] = 35.0
    driver.watch_s = 200.0
    assert maybe_like_current_niche_item(
        worker, stale_suisei, target_id="yo:hoshimachisuisei:2", author_handle="@HoshimachiSuisei", caption="Ever"
    ) is True
    assert maybe_follow_inline_niche_creator(
        worker, stale_suisei, author_handle="@HoshimachiSuisei"
    ) is True
    assert driver.likes == 1
    assert driver.subscribes == 1
    assert len(raw.tapped_xy) == 2
    assert 580 <= raw.tapped_xy[1][0] < 740


def test_tiktok_post_watch_rail_shift_refreshes_live_bounds_before_follow(monkeypatch) -> None:
    """Reproduce fx_c10_tt_2: Search bar shifts right rail up 108px so stale Follow bounds land inside Like."""
    monkeypatch.setenv(BUILD_MODE_ENV, "1")
    events: list[dict] = []
    clock = SimClock(start=200.0)
    phone = _make_vtubers_phone("tiktok", "vtubersclips70")
    # Pre-watch screen (before TikTok hydrated bottom search bar): Follow at y=1184..1287, Like at y=1287..1467
    stale_elements = [
        Element(text="elBilly007", resource_id="com.zhiliaoapp.musically:id/title", bounds=(36, 1895, 281, 1961)),
        Element(desc="Follow elBilly007", resource_id="com.zhiliaoapp.musically:id/j40", bounds=(899, 1184, 1080, 1287), clickable=True),
        Element(desc="Like video. 3,109 likes", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(888, 1287, 1080, 1467), clickable=True),
    ]
    # Live post-watch screen (shifted up 108px): Follow at y=1076..1179, Like now occupies stale Follow's y=1179..1359!
    live_follow = Element(desc="Follow elBilly007", resource_id="com.zhiliaoapp.musically:id/j40", bounds=(899, 1076, 1080, 1179), clickable=True)
    live_like = Element(desc="Like video. 3,109 likes", resource_id="com.zhiliaoapp.musically:id/ggb", bounds=(888, 1179, 1080, 1359), clickable=True)
    live_title = Element(text="elBilly007", resource_id="com.zhiliaoapp.musically:id/title", bounds=(36, 1793, 281, 1859))
    raw = _WriteScreen([live_title, live_follow, live_like])
    guarded = bench.GuardedScreen(raw, lambda: None, lambda *_a, **_k: None, allow_writes=True)
    spec = build_vtubers_spec("tiktok", watch_time_s=600)
    spec.targets["likes"] = 10
    spec.targets["follows"] = 3
    driver = bench.ProbeDriver(
        spec, phone, guarded, events.append,
        verify=lambda: None, allow_writes=True, clock=clock.now, sleep=clock.sleep,
    )
    guarded.permit_write = driver.can_write

    class _TtLiveWorker:
        def __init__(self) -> None:
            self.driver = driver
            self.screen = guarded
            self.spec = spec

        def _extract_meta(self, els: list[Element]) -> tuple[str, str]:
            title = next((e.text for e in els if e.resource_id.endswith(":id/title")), "")
            return title, "#hololive"

    worker = _TtLiveWorker()
    driver.begin_item("niche", est_len_s=22.0, len_src="typical")
    driver.item["watched_s"] = 22.0
    driver.watch_s = 22.0
    # Pass STALE pre-watch elements; live refresh must tap live Like and live Follow with zero write_guard!
    assert maybe_like_current_niche_item(worker, stale_elements, target_id="ti:elbilly007:1", author_handle="elBilly007", caption="#hololive") is True
    assert maybe_follow_inline_niche_creator(worker, stale_elements, author_handle="elBilly007") is True
    assert len(raw.tapped) == 2
    assert raw.tapped[0].bounds == live_like.bounds
    assert raw.tapped[1].bounds == live_follow.bounds

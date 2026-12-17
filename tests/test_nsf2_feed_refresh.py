"""Unit tests for refreshing the feed tab after searches before the feed phase."""

from __future__ import annotations

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.first_post import refresh_feed_tab
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec


class _FakeNavScreen:
    def __init__(self, states: list[list[Element]]) -> None:
        self._states = list(states)
        self._idx = 0
        self.taps: list[tuple[str, str, tuple[int, int, int, int]]] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def elements(self) -> list[Element]:
        return list(self._states[min(self._idx, len(self._states) - 1)])

    def tap(self, el: Element) -> None:
        self.taps.append((el.text, el.desc, el.bounds))
        if self._idx + 1 < len(self._states):
            self._idx += 1

    def press_back(self) -> None:
        pass


class _StubPoster:
    def __init__(self) -> None:
        self.back_calls = 0

    def _back_to_feed(self) -> None:
        self.back_calls += 1


class _StubWorker:
    def __init__(self, driver: WarmupSessionDriver, platform: str) -> None:
        self.driver = driver
        self.screen = driver.screen
        self.spec = driver.spec
        self.poster = _StubPoster()
        self._platform = platform

    def _on_foryou(self, elements: list[Element]) -> bool:
        return self._platform == "tiktok" and any(e.says("For You") for e in elements)

    def _extract_meta(self, elements: list[Element]) -> tuple[str, str]:
        creator = next((e.text for e in elements if e.resource_id.endswith(":id/title")), "")
        caption = next((e.text for e in elements if e.resource_id.endswith(":id/desc")), "")
        return creator, caption

    def _extract_shorts_meta(self, elements: list[Element]) -> tuple[str, str]:
        return self._extract_meta(elements)


def _sys_home() -> Element:
    return Element(
        desc="Home",
        resource_id="com.android.systemui:id/home",
        bounds=(420, 2340, 660, 2460),
        clickable=True,
    )


def test_refresh_feed_tab_tiktok_ignores_systemui_and_retaps_home() -> None:
    events: list[dict] = []
    clock = SimClock(start=100.0)
    tt_tab = Element(text="Home", desc="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", bounds=(0, 2190, 216, 2330), clickable=True)
    fyp_top = Element(text="For You", bounds=(500, 120, 680, 190), clickable=True, selected=True)
    before = [
        _sys_home(),
        fyp_top,
        Element(text="@old_creator", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1700, 400, 1760)),
        Element(text="old off-niche clip", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1780, 700, 1850)),
        tt_tab,
    ]
    after = [
        _sys_home(),
        fyp_top,
        Element(text="@hololive_official", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1700, 400, 1760)),
        Element(text="vtuber stream #hololive", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1780, 700, 1850)),
        tt_tab,
    ]
    screen = _FakeNavScreen([before, after])
    driver = WarmupSessionDriver(
        build_vtubers_spec("tiktok", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
    )
    worker = _StubWorker(driver, "tiktok")
    assert refresh_feed_tab(worker, wait_s=1.0) is True
    assert worker.poster.back_calls == 1
    assert len(screen.taps) == 1
    assert screen.taps[0][2] == tt_tab.bounds
    assert events[-1] == {"t": "feed_refresh", "app": "tiktok", "ok": True, "changed": True}


def test_refresh_feed_tab_instagram_switches_to_reels_then_retaps() -> None:
    events: list[dict] = []
    clock = SimClock(start=200.0)
    reels_off = Element(desc="Reels", resource_id="com.instagram.android:id/clips_tab", bounds=(216, 2196, 432, 2340), clickable=True)
    reels_icon_on = Element(resource_id="com.instagram.android:id/tab_icon", bounds=(288, 2232, 360, 2304), selected=True)
    home_state = [
        Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", bounds=(0, 2196, 216, 2340), clickable=True, selected=True),
        reels_off,
    ]
    reels_1 = [
        Element(text="@other", resource_id="com.instagram.android:id/title", bounds=(40, 1700, 300, 1750)),
        Element(text="old reel", resource_id="com.instagram.android:id/desc", bounds=(40, 1780, 500, 1840)),
        reels_off,
        reels_icon_on,
    ]
    reels_2 = [
        Element(text="@hololiveproduction_en", resource_id="com.instagram.android:id/title", bounds=(40, 1700, 400, 1750)),
        Element(text="fresh niche reel #vtuber", resource_id="com.instagram.android:id/desc", bounds=(40, 1780, 700, 1840)),
        reels_off,
        reels_icon_on,
    ]
    screen = _FakeNavScreen([home_state, reels_1, reels_2])
    driver = WarmupSessionDriver(
        build_vtubers_spec("instagram", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
    )
    worker = _StubWorker(driver, "instagram")
    assert refresh_feed_tab(worker, wait_s=1.0) is True
    assert len(screen.taps) == 2
    assert all(tap[2] == reels_off.bounds for tap in screen.taps)
    assert events[-1] == {"t": "feed_refresh", "app": "instagram", "ok": True, "changed": True}


def test_refresh_feed_tab_youtube_retaps_shorts() -> None:
    events: list[dict] = []
    clock = SimClock(start=300.0)
    shorts_tab = Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=True)
    s1 = [
        Element(text="@oldch", resource_id="com.google.android.youtube:id/title", bounds=(40, 1700, 300, 1750)),
        Element(text="first short", resource_id="com.google.android.youtube:id/desc", bounds=(40, 1780, 400, 1840)),
        shorts_tab,
    ]
    s2 = [
        Element(text="@hololive", resource_id="com.google.android.youtube:id/title", bounds=(40, 1700, 300, 1750)),
        Element(text="hololive short", resource_id="com.google.android.youtube:id/desc", bounds=(40, 1780, 400, 1840)),
        shorts_tab,
    ]
    screen = _FakeNavScreen([s1, s2])
    driver = WarmupSessionDriver(
        build_vtubers_spec("youtube", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
    )
    worker = _StubWorker(driver, "youtube")
    assert refresh_feed_tab(worker, wait_s=1.0) is True
    assert len(screen.taps) == 1
    assert screen.taps[0][2] == shorts_tab.bounds
    assert events[-1] == {"t": "feed_refresh", "app": "youtube", "ok": True, "changed": True}


def test_run_live_transitions_from_seed_reserve_cutoff_to_feed_refresh(tmp_path, monkeypatch) -> None:
    from contextlib import nullcontext
    from datetime import datetime
    from types import SimpleNamespace
    import robotapp.warmup.nichebench as bench
    from robotapp.warmup.base import SessionCutoff

    start_t = datetime(2026, 12, 15, 22, 30, 0, tzinfo=bench.WIB)
    cur_t = [start_t]
    calls: list[str] = []

    class SeedReserveWorker:
        package = "com.zhiliaoapp.musically"

        def __init__(self, driver):
            self.driver = driver
            self.spec = driver.spec
            self.screen = driver.screen
            self.poster = SimpleNamespace(
                _open=lambda: None,
                _back_to_feed=lambda: calls.append("back_to_feed"),
                _handle=lambda **_kw: bench.HANDLES["tiktok"],
            )

        def _on_foryou(self, els):
            return any(e.says("For You") for e in els)

        def _extract_meta(self, els):
            return ("@hololive_official", "fresh clip #vtuber")

        def _run_seed_phase(self):
            cur_t[0] = start_t + bench.timedelta(minutes=5)
            raise SessionCutoff("window_cutoff", "warmup deadline reached")

    fake_els = [
        Element(text="For You", bounds=(500, 120, 680, 190), clickable=True, selected=True),
        Element(text="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", bounds=(0, 2190, 216, 2330), clickable=True),
        Element(text="@hololive_official", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1700, 400, 1760)),
        Element(text="fresh clip #vtuber", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1780, 700, 1850)),
    ]
    fake_screen = SimpleNamespace(
        size=lambda: (1080, 2460),
        elements=lambda **_kw: list(fake_els),
        tap=lambda _el: calls.append("tap"),
        tap_xy=lambda *_a, **_k: calls.append("tap"),
        swipe_curve=lambda *_a, **_k: calls.append("swipe"),
        detach=lambda: None,
    )
    from robotapp.human import Humanizer
    fake_screen.human = Humanizer()
    monkeypatch.setattr(bench, "frozen_checksum", lambda: "chk")
    monkeypatch.setattr(bench, "PhoneLock", lambda **_kw: SimpleNamespace(acquire=lambda **_k: True, release=lambda: True))
    monkeypatch.setattr(bench, "check_main_status_idle", lambda: None)
    monkeypatch.setattr(bench, "default_ledger_path", lambda _root: tmp_path / "ledger.json")
    monkeypatch.setattr(bench, "can_live_search", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        bench,
        "open_pinned_probe_phone",
        lambda *_a, **_k: SimpleNamespace(
            serial="usb-test",
            transport_kind="usb",
            expected_model=bench.MODEL,
            guard=SimpleNamespace(check=lambda *_a: None, cleanup=nullcontext),
            battery=lambda: SimpleNamespace(temperature_c=39.0, level=80),
            shell=lambda cmd, **_k: (
                "11"
                if "get-current-user" in cmd
                else (
                    "MemTotal: 7938048 kB\nMemFree: 612352 kB\nMemAvailable: 3891200 kB\nSwapTotal: 3145724 kB\nSwapFree: 2621440 kB\n"
                    if "/proc/meminfo" in cmd
                    else ("1.85 1.42 1.18 2/1120 14820\n" if "/proc/loadavg" in cmd else "60000")
                )
            ),
            switch_user=lambda _u: None,
            stop_user=lambda _u: None,
        ),
    )
    monkeypatch.setattr(bench, "wake_screen_stealth", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_standby_active", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "ensure_vpn", lambda *_a, **_k: True)
    monkeypatch.setattr(bench, "vpn_state", lambda *_a, **_k: {"up": True, "sfa_alive": True})
    monkeypatch.setattr(bench, "vpn_ready", lambda _s: True)
    monkeypatch.setattr(bench.U2Screen, "connect", staticmethod(lambda *_a, **_k: fake_screen))
    monkeypatch.setattr(bench, "verify_u2_binding", lambda *_a, **_k: None)
    monkeypatch.setattr(bench, "verify_probe_account", lambda *_a, **_k: bench.HANDLES["tiktok"])
    monkeypatch.setattr(bench, "recover_probe_cleanup", lambda *_a, **_k: None)
    monkeypatch.setattr(bench.timezone, "set_zone", lambda *_a, **_k: None)
    monkeypatch.setitem(bench.RUNNERS, "tiktok", SeedReserveWorker)
    monkeypatch.setattr(bench, "WatchEvidence", lambda *_a, **_k: SimpleNamespace(
        score=lambda _res: None, metric_events=[], playback_evidence=[], nsf2_metrics={"searches": 0, "niche_watches": 0}, stream_verified=set(),
    ))
    rep = bench.run_live(
        "tiktok", minutes=6.0, sample_feed=3, label="tt_res", out_dir=tmp_path / "out",
        allow_writes=False, vtubers_build_probe=True, verified_mdns=True, now=lambda: cur_t[0], sleep=lambda _s: None,
    )
    case = rep["cases"][0]
    assert case["checkpoints"].get("feed_refreshed") is True
    assert case["checkpoints"].get("feed_positions_read", 0) >= 1
    assert case["reason"] != "window_cutoff" or rep["feed_niche"]["total"] >= 1


def test_tiktok_profile_tap_retries_without_back_and_ignores_dvc_autocaption() -> None:
    from types import SimpleNamespace
    from robotapp.post.tiktok import TikTokPoster
    from robotapp.warmup.tiktok import TikTokWarmup

    class _DummyScreen:
        def __init__(self):
            self.calls = 0
            self.backs = 0
            self.taps = []

        def size(self):
            return (1080, 2460)

        def elements(self):
            self.calls += 1
            if self.calls <= 2:
                return [
                    Element(text="For You", bounds=(700, 110, 900, 280), clickable=True),
                    Element(desc="Profile", resource_id="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
                    Element(text="Profile", bounds=(864, 2284, 1080, 2323), clickable=False),
                ]
            return [
                Element(text="@vtubersclips70", bounds=(100, 300, 500, 360)),
                Element(text="Edit profile", bounds=(100, 500, 400, 580)),
            ]

        def tap(self, el):
            self.taps.append(el)

        def press_back(self):
            self.backs += 1

    screen = _DummyScreen()
    poster = TikTokPoster(FakePhone(guard=fake_warmup_guard()), screen, None, "job")
    import robotapp.post.tiktok as post_tt

    orig_wait = post_tt.wait_for
    wait_calls = [0]

    def fake_wait(scr, sig, timeout_s=10):
        wait_calls[0] += 1
        if wait_calls[0] == 1:
            raise post_tt.ScreenTimeout("first tap missed")
        return scr.elements()

    post_tt.wait_for = fake_wait
    try:
        assert poster._handle_from_tree() == "@vtubersclips70"
    finally:
        post_tt.wait_for = orig_wait
    assert screen.backs == 0
    assert len(screen.taps) == 2
    assert all(t.clickable for t in screen.taps)

    driver = WarmupSessionDriver(
        build_vtubers_spec("tiktok", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        SimpleNamespace(size=lambda: (1080, 2460)),
        lambda _ev: None,
    )
    tt = TikTokWarmup(driver)
    creator, caption = tt._extract_meta([
        Element(text="na na na na na na", resource_id="com.zhiliaoapp.musically:id/dvc", bounds=(36, 1881, 421, 1959)),
        Element(text="Suisei", resource_id="com.zhiliaoapp.musically:id/title", bounds=(36, 1983, 400, 2049)),
        Element(text="#hololive song clip", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(36, 2073, 840, 2181)),
    ])
    assert creator == "Suisei"
    assert "na na na" not in caption
    assert "#hololive song clip" in caption


def test_refresh_feed_tab_waits_for_youtube_pull_refresh_spinner() -> None:
    events: list[dict] = []
    clock = SimClock(start=500.0)
    shorts_tab = Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=True)
    spinner = Element(bounds=(480, 180, 600, 300), enabled=True, clickable=False)
    old_short = [
        Element(text="@HoshimachiSuisei", resource_id="com.google.android.youtube:id/title", bounds=(40, 1700, 400, 1750)),
        Element(text="old short", resource_id="com.google.android.youtube:id/desc", bounds=(40, 1780, 400, 1840)),
        shorts_tab,
    ]
    loading_short = old_short + [spinner]
    new_short = [
        Element(text="@hololive", resource_id="com.google.android.youtube:id/title", bounds=(40, 1700, 400, 1750)),
        Element(text="refreshed short", resource_id="com.google.android.youtube:id/desc", bounds=(40, 1780, 400, 1840)),
        shorts_tab,
    ]

    class _SpinnerScreen:
        def __init__(self) -> None:
            self.taps = 0
            self.after_reads = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self) -> list[Element]:
            if self.taps == 0:
                return list(old_short)
            self.after_reads += 1
            return list(loading_short) if self.after_reads == 1 else list(new_short)

        def tap(self, _el: Element) -> None:
            self.taps += 1

        def press_back(self) -> None:
            pass

    screen = _SpinnerScreen()
    driver = WarmupSessionDriver(
        build_vtubers_spec("youtube", watch_time_s=300),
        FakePhone(guard=fake_warmup_guard()),
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
    )
    worker = _StubWorker(driver, "youtube")
    assert refresh_feed_tab(worker, wait_s=1.0) is True
    assert screen.after_reads >= 2
    assert events[-1] == {"t": "feed_refresh", "app": "youtube", "ok": True, "changed": True}

"""Tests for Bug #9: Instagram pre-setup Reels watch classifies niche clips and caps off-niche pre-setup budget."""

from __future__ import annotations

from types import SimpleNamespace

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup


def test_instagram_presetup_caps_unclassified_watch_so_niche_budget_is_not_burned(monkeypatch) -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="ig-bug9-presetup",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-ig",
        platform="instagram",
        day_index=3,
        targets={"watch_time_s": 210, "likes": 0, "follows": 0, "saves": 0, "comments": 0, "niche_searches": 0},
        niche_searches=0,
        niche_keywords={"vtuber", "hololive"},
        account_handle="horalixscripts8",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["bio"], "max_fields": 1, "bio": "test bio"},
        seed_and_steer=True,
        test_mode=False,
    )

    class _PreSetupScreen:
        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def press_back(self) -> None:
            return None

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            return [
                Element(text="random_cooking", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1800, 420, 1860)),
                Element(text="Making pasta tonight", resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1880, 820, 1960)),
            ]

    now_t = [100.0]
    phone = FakePhone(guard=fake_warmup_guard())
    driver = WarmupSessionDriver(
        spec, phone, _PreSetupScreen(), events.append,
        clock=lambda: now_t[0],
        sleep=lambda s: now_t.__setitem__(0, now_t[0] + s),
    )
    ig = InstagramWarmup(driver)
    ig.poster = SimpleNamespace(
        _open=lambda: None,
        _handle=lambda _exp=None: "horalixscripts8",
        _tap_nav=lambda _tab: True,
        _back_to_feed=lambda: None,
    )
    monkeypatch.setattr(ig, "_open_reels_tab", lambda: True)
    monkeypatch.setattr("robotapp.warmup.instagram.setup_instagram_profile", lambda *_a, **_kw: True)
    # Seed 180s niche watch inside _run_seed_phase and skip _reels_loop
    def _fake_seed() -> bool:
        driver.begin_item("niche", est_len_s=180.0)
        driver.watch_slice_loop(180.0)
        driver.end_item()
        return True
    monkeypatch.setattr(ig, "_run_seed_phase", _fake_seed)
    monkeypatch.setattr(ig, "_reels_loop", lambda: None)

    res = ig.run()
    assert res.outcome == "done"
    stats = driver.watch_stats()
    # Unclassified/off-niche pre-setup must be capped <= ~11s (5% of 210s), NOT 37s!
    assert (stats["total_watch_s"] - stats["niche_watch_s"]) <= 12.0
    assert stats["niche_watch_share"] >= 0.90


def test_tiktok_and_youtube_presetup_cap_unclassified_watch(monkeypatch) -> None:
    from robotapp.warmup.tiktok import TikTokWarmup
    from robotapp.warmup.youtube import YouTubeWarmup

    class _OffScreen:
        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def press_back(self) -> None:
            return None

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            return [Element(text="random_cooking", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1800, 420, 1860))]

    # TikTok
    tt_now = [100.0]
    tt_spec = WarmupSpec(
        job_id="tt-bug9-presetup",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-tt",
        platform="tiktok",
        day_index=2,
        targets={"watch_time_s": 200},
        niche_keywords={"vtuber", "hololive"},
        account_handle="vtubersclips70",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["avatar"], "max_fields": 1},
        seed_and_steer=True,
        test_mode=False,
    )
    tt_driver = WarmupSessionDriver(
        tt_spec, FakePhone(guard=fake_warmup_guard()), _OffScreen(), lambda _e: None,
        clock=lambda: tt_now[0], sleep=lambda s: tt_now.__setitem__(0, tt_now[0] + s),
    )
    tt = TikTokWarmup(tt_driver)
    tt.poster = SimpleNamespace(_open=lambda: None, _handle=lambda _exp=None: "vtubersclips70", _tap_nav=lambda _t: True, _back_to_feed=lambda: None)
    monkeypatch.setattr(tt, "_return_to_foryou", lambda: None)
    monkeypatch.setattr("robotapp.warmup.tiktok.setup_tiktok_profile", lambda *_a, **_kw: True)
    monkeypatch.setattr(tt, "_run_seed_phase", lambda: False)
    monkeypatch.setattr(tt, "_feed_loop", lambda: None)
    tt_res = tt.run()
    assert tt_res.outcome == "done"
    assert 0 < tt_driver.watch_stats()["total_watch_s"] <= 12.0

    # YouTube
    yt_now = [100.0]
    yt_spec = WarmupSpec(
        job_id="yt-bug9-presetup",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=3,
        targets={"watch_time_s": 200},
        niche_keywords={"vtuber", "hololive"},
        account_handle="vtubersclips90",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["avatar"], "max_fields": 1},
        seed_and_steer=True,
        test_mode=False,
    )
    yt_driver = WarmupSessionDriver(
        yt_spec, FakePhone(guard=fake_warmup_guard()), _OffScreen(), lambda _e: None,
        clock=lambda: yt_now[0], sleep=lambda s: yt_now.__setitem__(0, yt_now[0] + s),
    )
    yt = YouTubeWarmup(yt_driver)
    yt.poster = SimpleNamespace(_open=lambda: None, _open_you=lambda: None, _back_to_feed=lambda: None)
    monkeypatch.setattr(yt, "_read_you_channel_and_handle", lambda: ("vtubersclips90", "vtubersclips90"))
    monkeypatch.setattr("robotapp.warmup.youtube.setup_youtube_profile", lambda *_a, **_kw: True)
    monkeypatch.setattr(yt, "_run_seed_phase", lambda: False)
    monkeypatch.setattr(yt, "_shorts_loop", lambda _t: None)
    yt_res = yt.run()
    assert yt_res.outcome == "done"
    assert 0 < yt_driver.watch_stats()["total_watch_s"] <= 12.0


def test_instagram_reels_loop_recovers_from_profile_and_quick_skips_unknown(monkeypatch) -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="ig-bug14-unknown-and-profile",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-ig",
        platform="instagram",
        day_index=3,
        targets={"watch_time_s": 40, "likes": 0, "follows": 0, "saves": 0, "comments": 0, "niche_searches": 0},
        niche_searches=0,
        niche_keywords={"vtuber", "hololive"},
        account_handle="horalixscripts8",
        seed_and_steer=True,
        test_mode=False,
    )

    class _ProfileThenUnknownThenNicheScreen:
        def __init__(self) -> None:
            self.on_reels = False
            self.step = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def swipe_curve(self, _plan) -> None:
            self.step += 1

        def swipe_up(self) -> None:
            self.step += 1

        def press_back(self) -> None:
            return None

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            if not self.on_reels:
                return [
                    Element(text="Edit profile", bounds=(36, 1007, 474, 1103), clickable=True),
                    Element(desc="Grid view", bounds=(0, 1889, 360, 2033), clickable=True),
                ]
            if self.step == 0:
                # Captionless/unknown Reel: must quick_skip (<= 3.0s), NOT 25s!
                return [Element(desc="Like", bounds=(920, 1400, 1040, 1520), clickable=True)]
            return [
                Element(text="hololive_clips", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1800, 420, 1860)),
                Element(text="hololive vtuber stream highlight", resource_id="com.instagram.android:id/clips_caption_text", bounds=(40, 1880, 820, 1960)),
            ]

    screen = _ProfileThenUnknownThenNicheScreen()
    now_t = [100.0]
    driver = WarmupSessionDriver(
        spec, FakePhone(guard=fake_warmup_guard()), screen, events.append,
        clock=lambda: now_t[0], sleep=lambda s: now_t.__setitem__(0, now_t[0] + s),
    )
    ig = InstagramWarmup(driver)
    opened_reels = [0]

    def _open_reels() -> bool:
        opened_reels[0] += 1
        screen.on_reels = True
        return True

    monkeypatch.setattr(ig, "_open_reels_tab", _open_reels)
    ig._reels_loop()

    assert opened_reels[0] >= 1
    watch_items = [e for e in events if e.get("t") == "watch_item"]
    unknowns = [w for w in watch_items if w.get("kind") == "unknown"]
    assert unknowns and all(w["mode"] == "quick_skip" and float(w["watched_s"]) <= 3.1 for w in unknowns)
    assert driver.niche_watch_share() >= 0.85


def test_tiktok_feed_loop_quick_skips_unknown_under_seed_and_steer() -> None:
    from robotapp.warmup.tiktok import TikTokWarmup

    events: list[dict] = []
    spec = WarmupSpec(
        job_id="tt-bug14-unknown",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-tt",
        platform="tiktok",
        day_index=3,
        targets={"watch_time_s": 35, "likes": 0, "follows": 0, "saves": 0, "comments": 0, "niche_searches": 0},
        niche_searches=0,
        niche_keywords={"vtuber", "hololive"},
        account_handle="vtubersclips70",
        seed_and_steer=True,
        test_mode=False,
    )

    class _UnknownThenNicheTikTokScreen:
        def __init__(self) -> None:
            self.step = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def swipe_curve(self, _plan) -> None:
            self.step += 1

        def swipe_up(self) -> None:
            self.step += 1

        def press_back(self) -> None:
            return None

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            base = [Element(text="For You", bounds=(713, 108, 912, 282), selected=True)]
            if self.step == 0:
                return base
            return base + [
                Element(text="hololive_en", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1800, 420, 1860)),
                Element(text="hololive vtuber clip", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 1880, 820, 1960)),
            ]

    now_t = [100.0]
    driver = WarmupSessionDriver(
        spec, FakePhone(guard=fake_warmup_guard()), _UnknownThenNicheTikTokScreen(), events.append,
        clock=lambda: now_t[0], sleep=lambda s: now_t.__setitem__(0, now_t[0] + s),
    )
    tt = TikTokWarmup(driver)
    tt._feed_loop()

    watch_items = [e for e in events if e.get("t") == "watch_item"]
    unknowns = [w for w in watch_items if w.get("kind") == "unknown"]
    assert unknowns and all(w["mode"] == "quick_skip" and float(w["watched_s"]) <= 3.1 for w in unknowns)
    assert driver.niche_watch_share() >= 0.85

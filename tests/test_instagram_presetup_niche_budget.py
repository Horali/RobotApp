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

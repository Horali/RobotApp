from collections import Counter
from types import SimpleNamespace

import pytest

from robotapp.ui import Element
from robotapp.warmup.first_post import PhoneGateReader, _tiktok_studio_state
from robotapp.warmup.nichebench import ROOT, S11_NAME, SHARED_DATA, load_dump
from robotapp.warmup.replay_screen import (
    WARMUP_SEARCH_FIXTURES, ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen,
    build_vtubers_spec, load_xml_elements,
)
from robotapp.warmup.seed_steer import SeedTarget, is_real_video_player, record_seeded_handle
from robotapp.warmup.tiktok import TikTokWarmup, _MAX_ITERS


PRIMARY = "suisei_hosimati_hololive"
RECENT = "hololive_official"
SECOND = "nekomataokayu_hololive"


def replay(*handles, screen_type=XmlReplayScreen, watch_time_s=1200):
    clock = SimClock()
    phone = ReplayPhone("tiktok", clock)
    screen = screen_type("tiktok", clock=clock, expected_seed_handles=list(handles))
    phone.screen_ref = screen
    spec = build_vtubers_spec("tiktok", queries=["hololive"], watch_time_s=watch_time_s)
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(0)
    return TikTokWarmup(driver), driver, screen


def test_authentic_tiktok_player_rejects_nonvideo_surfaces():
    home = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_foryou.xml")
    profile = load_xml_elements(WARMUP_SEARCH_FIXTURES / "tt_creator_profile_hololive_1.xml")
    assert is_real_video_player("tiktok", home)
    assert not is_real_video_player("tiktok", profile)
    for label in ("LIVE", "Photo mode", "Sponsored"):
        assert not is_real_video_player("tiktok", home + [Element(text=label)])


def test_seed_skips_profile_photo_live_and_ad_tiles():
    class InvalidTiles(XmlReplayScreen):
        tile_taps = 0

        def tap(self, element):
            if self.screen_state == "creator_profile" and element.resource_id.endswith(":id/f_g"):
                self.tile_taps += 1
                if self.tile_taps == 1:
                    return
            super().tap(element)

        def _elements_for_tiktok(self):
            elements = super()._elements_for_tiktok()
            overlays = {2: "Photo mode", 3: "LIVE", 4: "Sponsored"}
            if self.screen_state == "seed_watch" and self.tile_taps in overlays:
                elements.append(Element(text=overlays[self.tile_taps]))
            return elements

    worker, driver, screen = replay(PRIMARY, screen_type=InvalidTiles)
    assert worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=driver.clock() + 300)
    assert screen.tile_taps == 6
    assert [item["kind"] for item in driver.items_log] == ["niche", "niche"]
    assert sum(event["t"] == "seed_watch" for event in driver.events) == 2
    assert screen.screen_state == "home"


def test_seed_uses_two_allowlisted_creators_on_one_users_search(tmp_path):
    worker, driver, screen = replay(PRIMARY, RECENT, SECOND)
    driver.search_ledger_path = tmp_path / "searches.json"
    record_seeded_handle("tiktok", RECENT, ledger_path=tmp_path / "recent_seeds.json")
    assert worker._seed_creator(SeedTarget("hololive", PRIMARY), seed_deadline_t=driver.clock() + 330)
    seed_watches = Counter(event["handle"] for event in driver.events
                           if event["t"] == "seed_watch" and event["full_watch"])
    assert seed_watches == {PRIMARY: 3, SECOND: 3}
    assert screen.metrics.opened_profile_handles == [PRIMARY, SECOND]
    assert screen.metrics.expected_seed_handles == [PRIMARY, SECOND]
    assert len(screen.metrics.typed_queries) == 1
    assert sum(event["t"] == "search" for event in driver.events) == 1
    assert screen.screen_state == "home"


def test_full_session_hits_eighty_percent_niche_watch_share():
    worker, driver, _ = replay(PRIMARY, RECENT)
    assert worker.run().outcome == "done"
    stats = driver.watch_stats()
    assert stats["total_watch_s"] >= worker.spec.targets["watch_time_s"]
    assert stats["niche_watch_share"] >= 0.80
    skips = [item for item in driver.items_log if item["kind"] == "off"]
    assert skips
    assert all(item["mode"] == "quick_skip" and 1.5 <= item["watched_s"] <= 3.0 for item in skips)


def test_stalled_feed_stops_after_iteration_limit(monkeypatch):
    worker, driver, _ = replay(PRIMARY)
    monkeypatch.setattr(driver, "watch_slice_loop", lambda _duration: 0.0)
    worker._feed_loop()
    assert driver.watch_s == 0
    assert driver.videos_seen == _MAX_ITERS


def test_niche_foryou_profile_chain_uses_no_search():
    worker, driver, screen = replay(PRIMARY, watch_time_s=200)
    screen.feed_idx = 3  # Niche For You clip, played before any search.
    driver.begin_item("off")
    driver.watch_slice_loop(55)
    driver.end_item()
    worker._feed_loop()
    assert "ironmouse" in worker._chained_creators
    assert len([item for item in driver.items_log if item["kind"] == "niche"]) >= 3
    assert not screen.metrics.typed_queries
    assert screen.screen_state == "home"


def test_tiktok_studio_ocr_ready_on_truncated_s11_capture():
    folders = [data / S11_NAME / "tt-health-ocr-s11f" for data in (ROOT / "data", SHARED_DATA)]
    folder = next((folder for folder in folders if (folder / "studio-ui-1.json").is_file()), None)
    if folder is None:
        pytest.skip("S11 TikTok Studio capture unavailable")
    ui = load_dump(folder / "studio-ui-1.json")
    ocr = load_dump(folder / "studio-ocr-1.json")
    assert ui and ocr
    assert _tiktok_studio_state(ui) == "loading"
    assert _tiktok_studio_state(ui + ocr) == "ready"

    state = "profile"
    ocr_reads = 0
    swipes = 0
    profile = [Element(desc="Profile menu", bounds=(940, 132, 1050, 240), clickable=True)]
    drawer = [Element(text="TikTok Studio", bounds=(360, 940, 670, 1010), clickable=True)]

    def elements(*, force_ocr=False):
        nonlocal ocr_reads
        if force_ocr:
            ocr_reads += 1
        if state == "studio":
            return ocr if force_ocr else ui
        return profile if state == "profile" else drawer

    def tap(element):
        nonlocal state
        state = "drawer" if element.says("Profile menu") else "studio"
        return True

    def swipe():
        nonlocal swipes
        swipes += 1

    driver = SimpleNamespace(check_environment=lambda _els=None: None, safe_tap=tap,
                             pause=lambda _s: None, swipe_next_feed_item=swipe)
    screen = SimpleNamespace(elements=elements, size=lambda: (1080, 2340))
    worker = SimpleNamespace(spec=SimpleNamespace(platform="tiktok"), driver=driver, screen=screen)
    reader = PhoneGateReader(worker)
    reader.profile = lambda: True
    assert reader.health() == ""
    assert ocr_reads > 0
    assert swipes > 0  # Studio was ready, but the saved capture ends before Account Check.

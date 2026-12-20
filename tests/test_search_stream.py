"""Offline search-stream replays, using the real budget, player checks, and write gate."""

from datetime import datetime, timedelta

import pytest

from robotapp.ui import Element
from robotapp.warmup import nichebench
from robotapp.warmup.base import WarmupSpec
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.nichebench import ProbeDriver
from robotapp.warmup.replay_screen import ReplayPhone, SimClock, XmlReplayScreen, build_vtubers_spec
from robotapp.warmup.search_budget import record_live_search, summary
from robotapp.warmup.search_stream import SearchStreamDrift
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB


RUNNERS = {"youtube": YouTubeWarmup, "tiktok": TikTokWarmup, "instagram": InstagramWarmup}
TABS = {"youtube": "Shorts", "tiktok": "Videos", "instagram": "Reels"}
LIKE = {"youtube": "Like this video", "tiktok": "Like video.", "instagram": "Like"}
NOW = datetime(2026, 12, 15, 2, tzinfo=WIB)


class SearchReplay(XmlReplayScreen):
    def __init__(self, app, clock, pages, clips, *, advance_at_grid_end=False):
        super().__init__(app, clock=clock)
        self.pages = pages
        self.clips = clips
        self.advance_at_grid_end = advance_at_grid_end
        self.scene = "home"
        self.query = ""
        self.page = 0
        self.tile = ""
        self.clip = 0
        self.trace = []

    def submit_query(self, query):
        self.trace.append(("search", query))
        self.scene, self.query, self.page = "results", query, 0
        return self.elements()

    def elements(self, *, force_ocr=False):
        app = self.app
        if self.scene == "home":
            return []
        if self.scene in {"results", "grid"}:
            header = Element(text=self.query, resource_id=f"{app}:id/search_query", bounds=(160, 108, 960, 240))
            if not self.pages[self.query]:
                return [header, Element(text="Accounts", bounds=(240, 260, 450, 350), clickable=True)]
            tab = Element(text=TABS[app], bounds=(450, 260, 670, 350), clickable=True)
            if self.scene == "results":
                return [header, tab]
            return [header, tab, *[
                Element(
                    desc=key, clickable=True, resource_id=f"{app}:id/search_video_tile",
                    bounds=(i * 350, 500, i * 350 + 344, 1100),
                )
                for i, key in enumerate(self.pages[self.query][self.page])
            ]]
        author, caption = self.clips[self.tile][self.clip]
        like = Element(desc=LIKE[app], resource_id=f"{app}:id/like_button",
                       bounds=(960, 1300, 1050, 1420), clickable=True)
        if app == "instagram":
            return [
                Element(desc="Double tap to play or pause", resource_id="instagram:id/clips_media_component"),
                Element(text=author, resource_id="instagram:id/clips_author_username", bounds=(50, 1800, 480, 1870)),
                Element(text=caption, resource_id="instagram:id/clips_caption_text", bounds=(50, 1900, 760, 1950)),
                like,
            ]
        play_id = "reel_play_pause_button" if app == "youtube" else "play_pause"
        return [
            Element(desc="Pause video", resource_id=f"{app}:id/{play_id}"),
            Element(text=f"@{author}" if author and app == "youtube" else author,
                    resource_id=f"{app}:id/title", bounds=(50, 1520, 430, 1580)),
            Element(text=caption, resource_id=f"{app}:id/desc", bounds=(50, 1720, 730, 1800)),
            like,
        ]

    def tap(self, element):
        if self.scene == "results" and element.says(TABS[self.app]):
            self.trace.append(("tab", TABS[self.app]))
            self.scene = "grid"
        elif self.scene == "grid":
            self.trace.append(("tile", element.desc))
            self.scene, self.tile, self.clip = "player", element.desc, 0
        elif self.scene == "player" and element.says(LIKE[self.app]):
            self.trace.append(("like", self.tile))
        else:
            raise AssertionError(f"unexpected tap in {self.scene}: {element}")

    def press_back(self):
        assert self.scene == "player"
        self.trace.append(("back", self.query))
        self.scene = "grid"

    def swipe_curve(self, _plan):
        if self.scene == "player":
            self.clip = min(self.clip + 1, len(self.clips[self.tile]) - 1)
        elif self.scene == "grid":
            self.trace.append(("scroll", self.query))
            if self.page + 1 < len(self.pages[self.query]):
                self.page += 1
            elif self.advance_at_grid_end:
                self.clock.sleep(1200)
        else:
            raise AssertionError(f"unexpected swipe in {self.scene}")


def make_worker(app, tmp_path, monkeypatch, pages, clips, *, allow_writes=False, likes=0,
                watch_time=90, advance_at_grid_end=False):
    clock = SimClock(start=0)
    phone = ReplayPhone(app, clock)
    screen = SearchReplay(app, clock, pages, clips, advance_at_grid_end=advance_at_grid_end)
    phone.screen_ref = screen
    spec = build_vtubers_spec(app, queries=list(pages), watch_time_s=watch_time, test_mode=True)
    spec.search_stream = True
    spec.seed_and_steer = False
    spec.engage_after_s = 0
    spec.targets["likes"] = likes
    spec.recovery_flag_path = tmp_path / "recovery.json"
    events = []
    driver = ProbeDriver(
        spec, phone, screen, events.append, verify=lambda: None, allow_writes=allow_writes,
        clock=clock.now, sleep=clock.sleep, wall_clock=lambda: NOW + timedelta(seconds=clock.now()),
        search_ledger_path=tmp_path / "searches.json",
    )
    driver.rng.seed(5)
    worker = RUNNERS[app](driver)
    search_method = "_submit_results_query" if app == "youtube" else "_enter_search_and_submit"
    monkeypatch.setattr(worker, search_method, screen.submit_query)
    return worker, driver, screen, events


def stub_home(worker, monkeypatch, called):
    monkeypatch.setattr(worker.poster, "_open", lambda: None)
    monkeypatch.setattr("robotapp.warmup.first_post.refresh_feed_tab", lambda *_a, **_k: False)
    if worker.spec.platform == "youtube":
        monkeypatch.setattr(worker, "_read_you_channel_and_handle", lambda: ("Test account", f"@{worker.spec.account_handle}"))
        monkeypatch.setattr(worker, "_return_to_home", lambda: None)
        monkeypatch.setattr(worker, "_shorts_loop", lambda _target: called.append("home"))
    elif worker.spec.platform == "tiktok":
        monkeypatch.setattr(worker.poster, "_handle", lambda _expected: worker.spec.account_handle)
        monkeypatch.setattr(worker, "_dismiss_play_sheet", lambda: None)
        monkeypatch.setattr(worker, "_return_to_foryou", lambda: None)
        monkeypatch.setattr(worker, "_feed_loop", lambda: called.append("home"))
    else:
        monkeypatch.setattr(worker.poster, "_handle", lambda: worker.spec.account_handle)
        monkeypatch.setattr(worker, "_open_reels_tab", lambda: None)
        monkeypatch.setattr(worker, "_reels_loop", lambda: called.append("home"))


def test_drift_uses_three_off_items_in_a_rolling_window():
    drift = SearchStreamDrift(window_size=5, off_threshold=3)
    for kind in ("off", "niche", "unknown", "off", "niche", "off"):
        drift.record(kind)
        assert not drift.should_leave()
    drift.record("off")
    assert list(drift.window) == ["unknown", "off", "niche", "off", "off"]
    assert drift.should_leave()
    for _ in range(3):
        drift.record("niche")
    assert not drift.should_leave()


@pytest.mark.parametrize("app", RUNNERS)
def test_enabled_runner_uses_back_to_open_next_unwatched_tile(app, tmp_path, monkeypatch):
    clips = {
        "Tile A": [("racing", "Off first"), ("stage", "Hololive concert clip"),
                   ("cooking", "Off second"), ("", ""), ("news", "Off third")],
        "Tile B": [("fanclub", "VTuber debut clip")],
    }
    worker, driver, screen, events = make_worker(
        app, tmp_path, monkeypatch, {"hololive": [["Tile A", "Tile B"]], "vtuber": [["Tile C"]]}, clips,
        likes=5,
    )
    calls = []
    stub_home(worker, monkeypatch, calls)
    worker.run()

    assert screen.trace[:5] == [
        ("search", "hololive"), ("tab", TABS[app]), ("tile", "Tile A"), ("back", "hololive"), ("tile", "Tile B"),
    ]
    assert [value for action, value in screen.trace if action == "search"] == ["hololive"]
    assert calls == ["home"]
    assert driver.niche_searches_started == 1
    assert driver.writes == 0
    assert not any(action == "like" for action, _ in screen.trace)
    kinds = [event["kind"] for event in events if event["t"] == "search_stream_item"]
    assert kinds == ["off", "niche", "off", "unknown", "off", "niche"]
    drift = next(event for event in events if event["t"] == "search_stream_drift")
    assert drift == {"t": "search_stream_drift", "app": app, "off_in_window": 3, "window": kinds[:5]}
    for item in driver.items_log:
        if item["kind"] == "niche":
            assert item["est_len_s"] > 3
            assert item["watched_s"] >= item["est_len_s"] * 0.70 - 0.1
        else:
            assert 1.5 <= item["watched_s"] <= 3


@pytest.mark.parametrize("prior_searches, new_search", [(0, True), (5, False)])
def test_new_search_waits_for_grid_exhaustion_and_daily_cap(prior_searches, new_search, tmp_path, monkeypatch):
    clips = {key: [(key.lower(), "Sports highlights")] for key in ("A", "B", "C")}
    worker, driver, screen, _ = make_worker(
        "tiktok", tmp_path, monkeypatch, {"hololive": [["A"], ["B"]], "vtuber": [["C"]]}, clips,
        advance_at_grid_end=True,
    )
    # One prior core search today keeps core share >= 60% when moving from core "hololive" to side "vtuber" (2/3).
    driver.query_memory.record_used(driver.brand_ref(), "tiktok", "hololive", kind="core", now=NOW - timedelta(hours=1))
    for i in range(prior_searches):
        record_live_search("tiktok", "earlier", mode="attempt", ok=False, ledger_path=driver.search_ledger_path,
                           now=NOW - timedelta(minutes=(prior_searches - i) * 20))

    assert worker._run_search_stream()
    assert [value for action, value in screen.trace if action == "tile"] == (["A", "B", "C"] if new_search else ["A", "B"])
    assert summary(driver.search_ledger_path, driver.wall_clock())["tiktok"]["today_count"] == prior_searches + 1 + new_search


def test_swiped_grid_card_is_not_reopened(tmp_path, monkeypatch):
    clips = {
        "First tile": [("race", "First tile"), ("stage", "Hololive concert highlight"),
                       ("cook", "Off second"), ("news", "Off third")],
        "Third tile": [("fanclub", "A VTuber debut")],
    }
    worker, _, screen, _ = make_worker(
        "tiktok", tmp_path, monkeypatch,
        {"hololive": [["First tile", "Hololive concert highlight", "Third tile"]]}, clips,
    )
    assert worker._run_search_stream()
    assert [value for action, value in screen.trace if action == "tile"] == ["First tile", "Third tile"]


@pytest.mark.parametrize("allow_writes, likes, expect_like", [(False, 1, False), (True, 0, False), (True, 1, True)])
def test_like_needs_persona_and_write_permission(allow_writes, likes, expect_like, tmp_path, monkeypatch):
    worker, driver, screen, _ = make_worker(
        "tiktok", tmp_path, monkeypatch, {"hololive": [["A"]]}, {"A": [("stage", "Hololive concert clip")]},
        allow_writes=allow_writes, likes=likes,
    )
    assert worker._run_search_stream()
    assert driver.writes == int(expect_like)
    assert (("like", "A") in screen.trace) is expect_like


def test_instagram_keyword_fallback_reuses_the_accounts_results(tmp_path, monkeypatch):
    worker, _, screen, _ = make_worker("instagram", tmp_path, monkeypatch, {"hololive": []}, {})
    monkeypatch.setattr(worker, "_recent_seed_handles", set)
    calls = []

    def use_accounts(target, query, elements, *, seed_deadline_t):
        assert target.handle and query == "hololive"
        assert any(element.says("Accounts") for element in elements)
        calls.append(seed_deadline_t)
        return target.handle

    monkeypatch.setattr(worker, "_seed_account_results", use_accounts)
    assert worker._run_search_stream()
    assert calls
    assert screen.trace == [("search", "hololive")]


@pytest.mark.parametrize("app", RUNNERS)
def test_disabled_runner_keeps_the_seed_and_home_flow(app, tmp_path, monkeypatch):
    worker, driver, screen, _ = make_worker(app, tmp_path, monkeypatch, {"hololive": [["A"]]}, {})
    worker.spec.search_stream = False
    worker.spec.seed_and_steer = True
    calls = []
    stub_home(worker, monkeypatch, calls)
    monkeypatch.setattr(worker, "_run_seed_phase", lambda: calls.append("seed"))
    monkeypatch.setattr(driver, "niche_watch_share", lambda: 1)
    worker.run()
    assert calls == ["seed", "home"]
    assert screen.trace == []


def test_spec_flag_defaults_off_and_can_be_set_in_json():
    raw = {"proto": 1, "job_id": "search-stream", "platform": "tiktok", "profile_id": "test", "user": 11}
    assert WarmupSpec.from_json(raw).search_stream is False
    assert WarmupSpec.from_json({**raw, "search_stream": True}).search_stream is True
    for bad in ("false", "true", 1, "1", [], {}):
        assert WarmupSpec.from_json({**raw, "search_stream": bad}).search_stream is False


def test_nichebench_cli_passes_search_stream_to_live_probe(monkeypatch, capsys):
    calls = []

    def run_fake_live(_app, **kwargs):
        calls.append(kwargs["search_stream"])
        return {"cases": [{"passed": True}]}

    monkeypatch.setattr(nichebench, "run_live", run_fake_live)
    assert nichebench.main(["--live", "tt", "--json"]) == 0
    assert nichebench.main(["--live", "tt", "--search-stream", "--json"]) == 0
    assert calls == [False, True]
    assert capsys.readouterr().out.count('"passed": true') == 2

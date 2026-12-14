"""Offline S11 captures and deterministic Instagram seed-and-steer replays."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from robotapp.post import instagram as post_instagram
from robotapp.ui import Element, ScreenTimeout
from robotapp.warmup.creators import platform_seed_allowlist
from robotapp.warmup.instagram import InstagramWarmup, reel_metadata
from robotapp.warmup.replay_screen import ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen, build_vtubers_spec
from robotapp.warmup.seed_steer import SeedTarget, is_real_video_player, recent_seeded_handles, record_seeded_handle

ROOT = Path(__file__).resolve().parents[1]
OLLIE = "kureijiollie"
ROBOCO = "robocosan_hololive"
NENE = "momosuzunene_hololive"
LAMY = "yukihanalamy_hololive"
OWN = "horalixscripts8"


def _dump(name: str) -> list[Element]:
    for root in (ROOT, ROOT.parent / "RobotApp"):
        path = root / "data" / "s11-2026-12-14" / name
        if path.is_file():
            elements = []
            for row in json.loads(path.read_text(encoding="utf-8")):
                row["resource_id"] = row.pop("id", row.get("resource_id", ""))
                row["bounds"] = tuple(row["bounds"])
                elements.append(Element(**row))
            return elements
    pytest.skip(f"S11 capture not available: {name}")


def _el(suffix: str, bounds: tuple[int, int, int, int], **kwargs) -> Element:
    return Element(resource_id=f"com.instagram.android:id/{suffix}", bounds=bounds, **kwargs)


def _row(handle: str, y: int) -> Element:
    return _el("row_search_user_username", (220, y, 630, y + 53), text=handle, clickable=True)


def _player(handle: str, caption: str) -> list[Element]:
    return [
        _el("clips_video_container", (0, 108, 1080, 2196), desc=f"Reel by {handle}. Double tap to play or pause."),
        _el("clips_author_username", (180, 1900, 550, 1955), text=handle, clickable=True),
        _el("clips_caption_text", (48, 2000, 900, 2125), text=caption),
        _el("like_button", (960, 1300, 1050, 1420), desc="Like", clickable=True),
    ]


class SeedReplay(XmlReplayScreen):
    def __init__(self, clock: SimClock, rows: list[Element]) -> None:
        super().__init__("instagram", clock=clock, own_handle=OWN)
        self._size = 1080, 2460
        self.rows = rows
        self.account_reads = 0
        self.loading: list[Element] = []
        self.profiles: dict[str, list[Element]] = {}
        self.empty_reels: set[str] = set()
        self.profile_from_feed = False
        self.player_frame: list[Element] | None = None
        self.feed_handle = "sportsdaily"
        self.feed_caption = "Premier League football highlights"

    def _elements_for_instagram(self) -> list[Element]:
        if self.screen_state == "profile_own":
            return [_el("action_bar_title", (192, 108, 700, 276), text=OWN), Element(text="Edit profile")]
        if self.screen_state == "results_accounts":
            self.account_reads += 1
            if self.loading and self.account_reads <= 3:
                return self.loading
            return self.rows
        if self.screen_state == "creator_profile" and self.current_profile_handle in self.profiles:
            return self.profiles[self.current_profile_handle]
        if self.screen_state == "creator_reels" and self.current_profile_handle in self.empty_reels:
            return [
                replace(e, selected=e.says("Reels")) for e in self.profiles[self.current_profile_handle]
                if e.resource_id.endswith((":id/action_bar_title", ":id/profile_tab_icon_view"))
            ]
        if self.screen_state in {"seed_watch", "results_watch"}:
            if self.player_frame is not None:
                return self.player_frame
            handle = self.current_profile_handle or self.feed_handle
            return _player(handle, f"Clip {self.profile_video_idx} from {handle}")
        if self.screen_state == "reels":
            return _player(self.feed_handle, f"{self.feed_caption} {self.feed_idx}") + [
                e for e in super()._elements_for_instagram() if e.bounds[1] >= 2196
            ]
        return super()._elements_for_instagram()

    def tap(self, element: Element) -> None:
        if self.screen_state == "reels" and element.resource_id.endswith(":id/clips_author_username"):
            self.profile_from_feed = True
            self._open_creator_profile(element.text)
        elif self.screen_state == "creator_reels" and element.says("Grid view"):
            self.metrics.taps.append("Grid view")
            self.screen_state = "creator_profile"
        elif self.screen_state == "results_reels" and element.resource_id.endswith(":id/image_button"):
            self.screen_state = "results_watch"
        else:
            super().tap(element)

    def press_back(self) -> None:
        if self.screen_state == "creator_profile" and self.profile_from_feed:
            self.screen_state = "reels"
            self.profile_from_feed = False
        else:
            super().press_back()


def _warmup(rows: list[Element] | None = None, *, watch_time_s: int = 240, day_index: int = 1, follows: int = 0):
    clock = SimClock()
    phone = ReplayPhone("instagram", clock)
    screen = SeedReplay(clock, rows or [])
    phone.screen_ref = screen
    spec = build_vtubers_spec("instagram", queries=["hololive"], watch_time_s=watch_time_s, day_index=day_index)
    spec.targets["follows"] = follows
    spec.account_handle = OWN
    spec.own_handles = {OWN}
    spec.niche_searches = 1
    driver = ReplayWarmupDriver(spec, phone, screen, clock)
    driver.rng.seed(0)
    return InstagramWarmup(driver), screen, driver


def test_home_story_guard_requires_the_matching_own_story_avatar(monkeypatch):
    warmup, screen, _ = _warmup()
    home = _dump("ig-seed-s11b/pre-guard-mismatch.json")
    home = [e for e in home if not e.says("Profile") and not e.resource_id.endswith(":id/profile_tab")]
    monkeypatch.setattr(screen, "elements", lambda: home)
    assert warmup.poster._handle() == OWN
    assert not screen.metrics.taps

    # The avatar for the adjacent story must not supply the signed-in handle.
    avatar = next(e for e in home if e.resource_id.endswith(":id/avatar_image_view") and e.desc.startswith(OWN))
    other = replace(avatar, desc="neighbor's story, Unseen.", bounds=(320, 315, 537, 532))
    assert warmup.poster._own_story_handle([e for e in home if e is not avatar] + [other]) is None
    assert warmup.poster._own_story_handle([e for e in home if not e.says("Your story")]) is None
    assert warmup.poster._own_story_handle(home + [replace(avatar, desc="ambiguous's story")]) is None

    def timed_out(_screen, signature, _timeout):
        assert not signature.matches([Element(text="Following")])
        raise ScreenTimeout("Profile tab did not open")

    monkeypatch.setattr(warmup.poster, "_tap_nav", lambda _label: True)
    monkeypatch.setattr(post_instagram, "wait_for", timed_out)
    assert warmup.poster._handle() == OWN


def test_s11_page_one_can_use_any_allowlisted_row(monkeypatch):
    warmup, screen, driver = _warmup(_dump("ig1/fail_instagram_180708.json"))
    screen.screen_state = "results_accounts"
    monkeypatch.setattr(screen, "swipe_curve", lambda _plan: pytest.fail("page one already has a usable account"))
    target = SeedTarget("hololive", "hololiveproduction_en")
    allowed = set(platform_seed_allowlist("a3fbbea9", "instagram"))
    live_rows = {e.text for e in warmup._account_rows(screen.rows)}
    assert {"hololive_ero", "holocaust608"} <= live_rows
    recent = {NENE}
    skipped = {"ayunda_risu", "hololiveid_official", "hololiverecords"}
    warmup._seed_attempted.update(skipped)
    row = warmup._find_seed_account(target, allowed, recent, deadline=driver.clock() + 10)
    assert row is not None and row.text == "airani_iofifteen"
    assert row.text not in target.all_handles()


def test_s11_accounts_waits_for_skeleton_to_clear():
    warmup, screen, driver = _warmup(_dump("ig2/find_1.json"))
    screen.loading = _dump("ig2/find_0.json")
    target = SeedTarget("hololive", ROBOCO)
    screen.expected_seed_handles = [ROBOCO]
    assert warmup._seed_creator(target, seed_deadline_t=driver.clock() + 260) == ROBOCO
    assert screen.account_reads >= 4
    assert screen.metrics.opened_profile_handles == [ROBOCO]
    assert len(screen.metrics.typed_queries) == 1


def test_seed_profile_waits_for_search_results_to_disappear(monkeypatch):
    warmup, screen, driver = _warmup([_row("hololive_ero", 400), _row(ROBOCO, 600)])
    elements = screen.elements
    stale_reads = 0

    def delayed_profile(*, force_ocr=False):
        nonlocal stale_reads
        if screen.screen_state == "creator_profile" and stale_reads < 2:
            stale_reads += 1
            return screen.rows + [_el("action_bar_title", (200, 140, 760, 220), text="hololive")]
        return elements(force_ocr=force_ocr)

    monkeypatch.setattr(screen, "elements", delayed_profile)
    assert warmup._seed_creator(SeedTarget("hololive", ROBOCO), seed_deadline_t=driver.clock() + 260) == ROBOCO
    assert stale_reads == 2
    assert screen.metrics.opened_profile_handles == [ROBOCO]
    assert not any(e.get("wrong_profile") for e in driver.events)
    assert screen.metrics.seed_videos_watched_full == 3


def test_s11_empty_reels_tab_falls_back_to_grid_reel_tiles():
    warmup, screen, driver = _warmup([_row(OLLIE, 400)])
    screen.profiles[OLLIE] = _dump("ig-seed-s11c/ig-after-profile.json")
    screen.empty_reels.add(OLLIE)
    assert warmup._seed_creator(SeedTarget("hololive", OLLIE), seed_deadline_t=driver.clock() + 260) == OLLIE
    assert "Grid view" in screen.metrics.taps
    assert any(tap.startswith("Reel by Kureiji Ollie") for tap in screen.metrics.taps)
    assert driver.watch_stats()["niche_full"] == 3
    assert driver.item is None


def test_s11_photo_only_profile_uses_the_next_visible_allowlisted_account():
    warmup, screen, driver = _warmup([_row(LAMY, 400), _row(NENE, 600)])
    screen.profiles[LAMY] = _dump("ig-seed-s11d/ig-after-profile.json")
    assert warmup._seed_creator(SeedTarget("hololive", LAMY), seed_deadline_t=driver.clock() + 260) == NENE
    assert screen.metrics.opened_profile_handles == [LAMY, NENE]
    assert warmup._seed_attempted == {LAMY, NENE}
    assert len(screen.metrics.typed_queries) == 1
    assert {e["handle"] for e in driver.events if e["t"] == "seed_watch"} == {NENE}


def test_s11_playback_accepts_real_reels_and_rejects_profile_grid_and_ads():
    warmup, screen, driver = _warmup()
    player = _dump("ig-feed-s11d/read-002.json")
    assert is_real_video_player("instagram", player)
    creator, caption = reel_metadata(player)
    assert creator == "makayla4jesus" and caption

    grid = _dump("ig-seed-s11c/ig-after-profile.json")
    for frame in (grid, player + grid, player + [Element(text="Sponsored")], _player(creator, "")):
        screen.screen_state = "seed_watch"
        screen.player_frame = frame
        assert warmup._watch_creator_reels(creator, count=1, deadline=driver.clock() + 10, seed=True) == 0
        assert driver.watch_s == 0
        assert driver.item is None

    screen.player_frame = player
    assert warmup._watch_creator_reels(creator, count=1, deadline=driver.clock() + 40, seed=True) == 1
    assert driver.watch_stats()["niche_watch_share"] == 1.0


@pytest.mark.parametrize("off_niche", [False, True])
def test_search_reel_watch_has_an_explicit_kind(off_niche):
    warmup, screen, driver = _warmup()
    screen.screen_state = "results_reels"
    tile = _el("image_button", (0, 500, 360, 1000), desc="Reel by Example", clickable=True)
    assert warmup._watch_search_reels("example", [tile], off_niche=off_niche, max_reels=1)
    assert driver.item is None
    assert [item["kind"] for item in driver.items_log] == ["off" if off_niche else "niche"]


def test_full_session_seeds_two_creators_and_quick_skips_an_off_niche_feed(tmp_path):
    warmup, screen, driver = _warmup([_row("hololive_ero", 400), _row(ROBOCO, 600), _row(NENE, 800)])
    driver.search_ledger_path = tmp_path / "searches.json"
    history = tmp_path / "recent_seeds.json"
    record_seeded_handle("instagram", ROBOCO, ledger_path=history)

    result = warmup.run()

    assert result.outcome == "done", result.reason
    assert driver.watch_s >= 240
    assert screen.metrics.opened_profile_handles == [NENE, ROBOCO]
    assert len(screen.metrics.typed_queries) == driver.niche_searches_started == 1
    assert recent_seeded_handles("instagram", ledger_path=history) == {NENE, ROBOCO}
    done = next(event for event in driver.events if event["t"] == "seed_phase_done")
    assert done["seeded_handles"] == [NENE, ROBOCO]
    for handle in (NENE, ROBOCO):
        assert sum(e["handle"] == handle and e["full_watch"] for e in driver.events if e["t"] == "seed_watch") == 3
    stats = driver.watch_stats()
    assert stats["niche_watch_share"] >= 0.80
    assert stats["off_quick_skips"] == stats["off"] > stats["niche"]
    off_watches = [item["watched_s"] for item in driver.items_log if item["kind"] == "off"]
    assert all(1.5 <= duration <= 3.0 for duration in off_watches[:-1])
    assert 0 < off_watches[-1] <= 3.0


def test_day_two_follows_the_first_creator_after_three_full_reels():
    warmup, screen, driver = _warmup([_row(ROBOCO, 400), _row(NENE, 600)], day_index=2, follows=1)
    screen.allow_writes = True
    assert warmup._seed_creator(SeedTarget("hololive", ROBOCO), seed_deadline_t=driver.clock() + 300) == ROBOCO
    assert screen.followed_profiles == {ROBOCO}
    follow = next(i for i, event in enumerate(driver.events) if event.get("action_type") == "follow")
    before_follow = [e for e in driver.events[:follow] if e["t"] == "seed_watch"]
    assert [(e["handle"], e["full_watch"]) for e in before_follow] == [(ROBOCO, True)] * 3
    assert set(warmup._phase_seeded_handles) == {ROBOCO, NENE}


def test_off_niche_feed_returns_partial_when_its_watch_allowance_runs_out():
    warmup, screen, driver = _warmup([_row(ROBOCO, 400), _row(NENE, 600)], watch_time_s=420)
    result = warmup.run()
    assert result.outcome == "partial" and result.reason_code == "niche_watch_budget"
    assert 0.8 <= result.watch_stats["niche_watch_share"] < 0.82
    assert driver.watch_s < 420
    assert len(screen.metrics.typed_queries) == 1


def test_niche_feed_author_can_chain_two_reels_without_search():
    warmup, screen, driver = _warmup()
    screen.screen_state = "reels"
    screen.feed_handle = OLLIE
    screen.feed_caption = "Hololive Indonesia"
    assert warmup._chain_creator_reels(screen.elements())
    assert screen.screen_state == "reels"
    assert not warmup._chain_creator_reels(screen.elements())
    assert driver.watch_stats()["niche_full"] == 2
    assert not screen.metrics.typed_queries

"""Offline S11 captures and deterministic Instagram seed-and-steer replays."""

import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from robotapp.post import instagram as post_instagram
from robotapp.ui import Element, ScreenTimeout
from robotapp.warmup import instagram
from robotapp.warmup.creators import platform_seed_allowlist
from robotapp.warmup.instagram import InstagramWarmup, reel_metadata
from robotapp.warmup.replay_screen import ReplayPhone, ReplayWarmupDriver, SimClock, XmlReplayScreen, build_vtubers_spec
from robotapp.warmup.seed_steer import (
    SeedTarget, is_real_video_player, pick_seed_targets, recent_seeded_handles, record_seeded_handle,
)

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


def _player(handle: str, caption: str, *, author_label: str | None = None) -> list[Element]:
    return [
        _el("clips_media_component", (0, 108, 1080, 2196), desc=f"Reel by {handle}. Double tap to play or pause."),
        _el("clips_author_username", (180, 1900, 550, 1955), text=author_label or handle, clickable=True),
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
            caption = self.feed_caption if self.profile_from_feed else f"Clip from {handle}"
            return _player(handle, f"{caption} {self.profile_video_idx}")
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

    warmup.poster._cached_elements = home
    monkeypatch.setattr(screen, "elements", lambda: [])
    assert warmup.poster._handle() is None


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
    assert driver.watch_stats()["niche"] == 3 and all(i["pct"] >= 0.7 for i in driver.items_log if i["kind"] == "niche")
    assert driver.item is None


def test_s11_photo_only_profile_uses_the_next_visible_allowlisted_account():
    warmup, screen, driver = _warmup([_row(LAMY, 400), _row(NENE, 600)])
    screen.profiles[LAMY] = _dump("ig-seed-s11d/ig-after-profile.json")
    assert warmup._seed_creator(SeedTarget("hololive", LAMY), seed_deadline_t=driver.clock() + 260) == NENE
    assert screen.metrics.opened_profile_handles == [LAMY, NENE]
    assert warmup._seed_attempted == {LAMY, NENE}
    assert len(screen.metrics.typed_queries) == 1
    assert {e["handle"] for e in driver.events if e["t"] == "seed_watch"} == {NENE}


def test_photo_only_profile_without_reels_emits_search_ok_false():
    """Live 2026-12-26: opening a photo-only/wrong handle with 0 Reels must not emit search ok=True."""
    warmup, screen, driver = _warmup([_row(LAMY, 400)])
    screen.profiles[LAMY] = _dump("ig-seed-s11d/ig-after-profile.json")
    assert warmup._seed_creator(SeedTarget("hololive", LAMY), seed_deadline_t=driver.clock() + 120) is False
    search_events = [e for e in driver.events if e["t"] == "search"]
    assert search_events and all(e["ok"] is False for e in search_events)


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

    screen.screen_state = "seed_watch"
    screen.player_frame = player
    assert warmup._watch_creator_reels(creator, count=1, deadline=driver.clock() + 40, seed=True) == 1
    assert driver.watch_stats()["niche_watch_share"] == 1.0


def test_collab_reel_counts_for_the_seeded_creator():
    warmup, screen, driver = _warmup()
    screen.screen_state = "seed_watch"
    frame = _player(
        "braceyourselfgames", "A Hololive collaboration",
        author_label="braceyourselfgames and hololiveproduction_en",
    )
    screen.player_frame = frame

    assert warmup._watch_creator_reels(
        "hololiveproduction_en", count=1, deadline=driver.clock() + 60, seed=True,
    ) == 1
    assert instagram.reel_authors(frame) == ("braceyourselfgames", "hololiveproduction_en")
    assert reel_metadata(frame) == ("braceyourselfgames", "A Hololive collaboration")


@pytest.mark.parametrize(("label", "expected"), [
    ("@First and @SECOND, Verified", ("first", "second")),
    ("first, second", ("first", "second")),
    ("first, second, and third", ("first", "second", "third")),
    ("first and 2 others", ("first",)),
    ("first, second and 2 others", ("first", "second")),
])
def test_reel_author_labels_resolve_only_named_handles(label, expected):
    frame = _player("first", "A clip", author_label=label)
    assert instagram.reel_authors(frame) == expected


def test_reel_authors_require_a_player_whose_handles_match():
    frame = _player("second", "A clip", author_label="first and second")
    assert instagram.reel_authors(frame) == ("first", "second")
    assert reel_metadata(frame) == ("first", "A clip")
    assert instagram.reel_authors(frame[1:]) == ()
    assert instagram.reel_authors(frame + [Element(text="Sponsored")]) == ()
    stale_player, stale_author, *_ = _player("outside", "A clip")
    assert instagram.reel_authors(frame + [stale_player]) == ()
    assert instagram.reel_authors(frame + [stale_author]) == ()
    assert instagram.reel_authors(frame + [frame[1]]) == ("first", "second")


def test_profile_grid_prefers_solo_reels_in_grid_order():
    warmup, _, _ = _warmup()
    grid = [("collab_one", 0, 800), (ROBOCO, 360, 800), ("collab_two", 720, 800), (ROBOCO, 0, 1250)]
    tiles = [
        _el("image_button", (x, y, x + 350, y + 440), desc=f"Reel by {handle}. Clip", clickable=True)
        for handle, x, y in grid
    ]

    assert warmup._select_profile_reel_tiles(tiles[::-1], expected_handle=f"@{ROBOCO.upper()}") == [
        tiles[1], tiles[3], tiles[0], tiles[2],
    ]


@pytest.mark.parametrize("extra_bad_reel", [False, True])
def test_creator_watch_skips_at_most_four_reels(extra_bad_reel, monkeypatch):
    warmup, screen, driver = _warmup()
    screen.screen_state = "seed_watch"
    reels = [
        _player(ROBOCO, "First clip"), _player(ROBOCO, "Second clip"),
        _player("outside", "Different creator"), _player(ROBOCO, ""),
        _player(ROBOCO, "Second clip"), _player("outside", "Another creator"),
    ]
    if extra_bad_reel:
        reels.append(_player("outside", "Fifth skip candidate"))
    reels.append(_player(ROBOCO, "Third clip"))
    monkeypatch.setattr(screen, "elements", lambda: reels[screen.metrics.swipes])

    assert warmup._watch_creator_reels(ROBOCO, count=3, deadline=driver.clock() + 260, seed=True) == (
        2 if extra_bad_reel else 3
    )
    assert screen.metrics.swipes == 6


@pytest.mark.parametrize("watch_counts", [(2, 1), (1, 1, 1)])
def test_partial_seed_watches_continue_with_the_same_accounts_search(watch_counts, monkeypatch):
    handles = ["hololiveproduction_en", "moricalliope_official", ROBOCO][:len(watch_counts)]
    warmup, screen, driver = _warmup([_row(handle, 400 + 200 * i) for i, handle in enumerate(handles)])
    watched_by_handle = dict(zip(handles, watch_counts))

    def watch_creator(handle, *, count, deadline, seed, verified_state=None):
        assert screen.screen_state == "seed_watch"
        assert seed and count == 3
        return watched_by_handle[handle]

    monkeypatch.setattr(warmup, "_watch_creator_reels", watch_creator)
    assert warmup._seed_creator(SeedTarget("hololive", handles[0]), seed_deadline_t=driver.clock() + 260) == handles[0]
    assert screen.metrics.opened_profile_handles == warmup._phase_seeded_handles == handles
    assert [query["text"] for query in screen.metrics.typed_queries] == ["hololive"]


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
    assert driver.watch_stats()["niche"] == 2 and all(i["pct"] >= 0.7 for i in driver.items_log if i["kind"] == "niche")
    assert not screen.metrics.typed_queries


def test_chain_does_not_count_off_niche_reels_from_the_same_author():
    warmup, screen, driver = _warmup()
    screen.screen_state = "seed_watch"
    screen.player_frame = _player("randomcreator", "Premier League football")
    assert warmup._watch_creator_reels(
        "randomcreator", count=1, deadline=driver.clock() + 60, seed=False,
    ) == 0
    assert driver.watch_s == 0


def test_search_without_an_input_field_never_types(monkeypatch):
    warmup, screen, driver = _warmup()
    monkeypatch.setattr(warmup.poster, "_tap_nav", lambda _label: True)
    monkeypatch.setattr(screen, "elements", lambda **_options: [])
    monkeypatch.setattr(screen, "type_text", lambda *_args, **_options: pytest.fail("typed without a search field"))
    assert warmup._seed_creator(SeedTarget("hololive", OLLIE), seed_deadline_t=driver.clock() + 60) is False
    assert not screen.metrics.opened_profile_handles


@pytest.mark.parametrize(("flag", "delay", "handle", "expected_miss"), [
    (None, 60, "vestia.zetaa", False),
    ("true", 60, "vestia.zetaa", False),
    ("1", 60, "vestia.zetaa", True),
    ("1", 3, "vestia.zetaa", False),
    ("1", 60, "unrelated", False),
])
def test_r5_ig_only_rotates_after_an_opt_in_lookalike_miss(tmp_path, monkeypatch, flag, delay, handle, expected_miss):
    if flag is None:
        monkeypatch.delenv(instagram.IG_LOOKALIKE_ROTATION_ENV, raising=False)
    else:
        monkeypatch.setenv(instagram.IG_LOOKALIKE_ROTATION_ENV, flag)
    warmup, screen, driver = _warmup([_row(handle, 683), _row("zeta.vestias", 856)])
    driver.search_ledger_path = tmp_path / "search_ledger.json"
    history = tmp_path / "recent_seeds.json"
    prior = {"hololiveproduction_en", "kureijiollie", "kobokanaeru", "moonahoshinova"}
    for seeded in prior:
        record_seeded_handle("instagram", seeded, ledger_path=history)

    screen.screen_state = "results_top"
    target = SeedTarget(query="Vestia Zeta", handle="vestiazeta")
    assert warmup._seed_account_results(
        target, target.query, screen.elements(), seed_deadline_t=driver.clock() + delay,
    ) is False
    assert not any(event.get("t") in {"seed_profile", "seed_watch"} for event in driver.events)
    assert recent_seeded_handles("instagram", ledger_path=history) == prior

    recent = warmup._recent_seed_handles()
    assert ("vestiazeta" in recent) is expected_miss
    targets = pick_seed_targets("vtubers", "instagram", recent_handles=recent)
    assert (targets[0].handle != "vestiazeta") is expected_miss
    monkeypatch.delenv(instagram.IG_LOOKALIKE_ROTATION_ENV, raising=False)
    assert warmup._recent_seed_handles() == prior


@pytest.mark.parametrize(("queries", "expected", "prior_cores"), [
    (["hololive", "nijisanji", "holostars"], ["nijisanji", "holostars"], 1),
    (["hololive", "nijisanji"], ["nijisanji", "hololive"], 2),
])
def test_off_niche_reels_re_searches_rotate_queries(monkeypatch, queries, expected, prior_cores):
    warmup, screen, driver = _warmup(watch_time_s=600)
    warmup.spec.seed_and_steer = False
    warmup.spec.test_mode = True
    warmup.spec.niche_searches = 99
    warmup.spec.search_queries = list(queries)
    for idx in range(prior_cores):
        driver.query_memory.record_used(
            driver.brand_ref(),
            "instagram",
            queries[0],
            kind="core",
            now=driver.wall_clock() - timedelta(minutes=30 * (idx + 1)),
        )
    screen.screen_state = "reels"
    seen: list[str] = []

    def search(query, **_kwargs):
        seen.append(query)
        driver.search_plan.mark_query_used(query, ok=True)
        if len(seen) == 2:
            driver.watch_s = 600

    monkeypatch.setattr(warmup, "_search_steer", search)
    monkeypatch.setattr(warmup, "_open_reels_tab", lambda: None)
    warmup._reels_loop()
    assert seen == expected

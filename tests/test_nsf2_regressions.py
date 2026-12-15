"""Durable offline regression tests for the four NSF2 live-capture bugs.

Captures modeled (anonymized/minimal, zero media or generated data):
1. IG Accounts selection/miss: ``postland_ig_rot`` screens 0018-0022.
2. YT empty 2x2 Litho Shorts grid: ``postland_yt_stream`` screen-0028.
3. YT Videos-only channel: ``r3b_yt`` (``@AhoyVTuber``) screen-0036.
4. TT 5-min probe budget truncating 3rd seed watch: ``r5_tt`` timing.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from robotapp.fake import FakePhone, FakeScreen, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import WarmupSessionDriver
from robotapp.warmup.instagram import IG_LOOKALIKE_ROTATION_ENV, InstagramWarmup
from robotapp.warmup.replay_screen import SimClock, build_vtubers_spec
from robotapp.warmup.seed_steer import MAX_SEED_PHASE_S, SeedTarget, recent_seeded_handles
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup
from robotapp.window import WIB


class _OfflinePhone(FakePhone):
    """Minimal offline phone wired to a stateful screen without ADB."""

    def __init__(self, package: str, screen: Any) -> None:
        super().__init__(guard=fake_warmup_guard())
        self._package = package
        self._screen = screen

    def fore_app(self) -> tuple[str, int]:
        return (self._package, 11)

    def focused_window(self) -> str:
        return f"{self._package}/.MainActivity"

    def shell(self, command: str, timeout: int = 60) -> str:
        res = super().shell(command, timeout=timeout)
        if command.strip() == "input keyevent 66" and hasattr(self._screen, "on_submit"):
            self._screen.on_submit()
        return res


def _make_driver(
    app: str,
    screen: FakeScreen,
    clock: SimClock,
    *,
    tmp_path: Path,
    watch_time_s: int = 300,
    queries: list[str] | None = None,
    search_stream: bool = False,
    must_finish_by: datetime | None = None,
) -> tuple[WarmupSessionDriver, list[dict[str, Any]]]:
    pkg = {
        "instagram": "com.instagram.android",
        "youtube": "com.google.android.youtube",
        "tiktok": "com.zhiliaoapp.musically",
    }[app]
    phone = _OfflinePhone(pkg, screen)
    spec = build_vtubers_spec(app, queries=queries or ["hololive"], watch_time_s=watch_time_s, test_mode=False)
    spec.search_stream = search_stream
    spec.niche_searches = 1
    spec.must_finish_by = must_finish_by
    events: list[dict[str, Any]] = []
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    driver = WarmupSessionDriver(
        spec,
        phone,
        screen,
        events.append,
        clock=clock.now,
        sleep=clock.sleep,
        wall_clock=lambda: base_wall + timedelta(seconds=clock.now()),
        search_ledger_path=tmp_path / "live_search_ledger.json",
    )
    driver.rng.seed(0)
    return driver, events


# ---------------------------------------------------------------------------
# 1. IG Accounts selection / miss (postland_ig_rot screens 0018-0022)
# ---------------------------------------------------------------------------


class _BaseOfflineScreen(FakeScreen):
    """FakeScreen pinned to Infinix X6815D 1080x2460 geometry."""

    def size(self) -> tuple[int, int]:
        return (1080, 2460)


class _IgAccountsChipScreen(_BaseOfflineScreen):
    """Models Instagram's Prism chip bar where the label is non-clickable and the
    enclosing chip container [272, 275, 508, 371] must be tapped to select Accounts.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tab = "for_you"
        self.page = 0
        self.tapped_elements: list[Element] = []
        self.tapped_rows: list[str] = []

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        for_you_sel = self.tab == "for_you"
        accounts_sel = self.tab == "accounts"
        els = [
            Element(
                resource_id="com.instagram.android:id/chips_tab_bar_container",
                bounds=(0, 275, 1080, 395),
                clickable=False,
            ),
            Element(bounds=(48, 275, 248, 371), clickable=True, selected=for_you_sel),
            Element(
                text="For you",
                resource_id="com.instagram.android:id/igds_prism_chip_label",
                bounds=(84, 299, 212, 347),
                clickable=False,
                selected=for_you_sel,
            ),
            Element(bounds=(272, 275, 508, 371), clickable=True, selected=accounts_sel),
            Element(
                text="Accounts",
                resource_id="com.instagram.android:id/igds_prism_chip_label",
                bounds=(308, 299, 472, 347),
                clickable=False,
                selected=accounts_sel,
            ),
            Element(bounds=(532, 275, 755, 371), clickable=True, selected=False),
            Element(
                text="Features",
                resource_id="com.instagram.android:id/igds_prism_chip_label",
                bounds=(568, 299, 719, 347),
                clickable=False,
                selected=False,
            ),
        ]
        if self.page == 0:
            # 5 anonymized lookalike accounts matching the postland_ig_rot structure;
            # scrolling once moves past them onto page 1 with rows=[].
            lookalikes = (
                "vestia.zetaa",
                "zeta.vestias",
                "vestiazeta.id",
                "vestia.zeta_official",
                "vestiazeta.v7",
            )
            y = 646
            for handle in lookalikes:
                els.append(
                    Element(
                        resource_id="com.instagram.android:id/row_search_user_container",
                        bounds=(2, y, 1079, y + 174),
                        clickable=True,
                    )
                )
                els.append(
                    Element(
                        text=handle,
                        resource_id="com.instagram.android:id/row_search_user_username",
                        bounds=(242, y + 37, 520, y + 90),
                        clickable=False,
                    )
                )
                y += 176
        return els

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element):
            self.tapped_elements.append(target)
            if target.resource_id.endswith(":id/row_search_user_username"):
                self.tapped_rows.append(target.text)
            # Only tapping the clickable chip container switches to Accounts;
            # tapping the non-clickable igds_prism_chip_label leaves "For you" selected.
            if target.clickable and target.bounds == (272, 275, 508, 371):
                self.tab = "accounts"
                self.page = 0
            elif target.clickable and target.bounds == (48, 275, 248, 371):
                self.tab = "for_you"
                self.page = 0
        return True

    def swipe_curve(self, plan: Any) -> None:
        self.page += 1


def test_ig_open_seed_accounts_selects_clickable_chip_and_records_miss_on_short_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(IG_LOOKALIKE_ROTATION_ENV, "1")
    clock = SimClock(start=0.0)
    screen = _IgAccountsChipScreen()
    driver, _events = _make_driver("instagram", screen, clock, tmp_path=tmp_path, queries=["Vestia Zeta"])
    worker = InstagramWarmup(driver)

    initial_elements = screen.elements()
    opened = worker._open_seed_accounts(initial_elements)

    assert opened is True
    assert screen.tab == "accounts", "Accounts chip must be selected (not left on 'For you')"
    after = screen.elements()
    assert any(e.says("Accounts") and e.selected for e in after)
    assert not any(e.says("For you") and e.selected for e in after)

    target = SeedTarget(query="Vestia Zeta", handle="vestiazeta")
    candidate = worker._find_seed_account(
        target,
        allowed={"vestiazeta", "hololive_official"},
        recent=set(),
        deadline=clock.now() + 60.0,
        remember_miss=True,
    )

    assert candidate is None
    assert screen.tapped_rows == [], "Must not blindly tap lookalike accounts"
    misses = recent_seeded_handles("instagram", ledger_path=tmp_path / "instagram_seed_misses.json")
    assert "vestiazeta" in misses, "Lookalike-only miss must be recorded even when page 1 has rows=[]"


# ---------------------------------------------------------------------------
# 2. YT empty 2x2 Litho Shorts grid (postland_yt_stream screen-0028)
# ---------------------------------------------------------------------------


_LITHO_TILE_BOUNDS: tuple[tuple[int, int, int, int], ...] = (
    (0, 254, 539, 1172),
    (541, 254, 1080, 1172),
    (0, 1176, 539, 2142),
    (541, 1176, 1080, 2142),
)


class _YtEmptyLithoGridScreen(_BaseOfflineScreen):
    """Models YouTube search -> More options -> Search filters -> Type: Shorts -> Apply
    landing on the exact screen-0028 2x2 Litho grid (clickable=False, empty labels, no top chip).
    """

    def __init__(self) -> None:
        super().__init__()
        self.state = "home"
        self.short_idx = 0
        self.grid_taps: list[tuple[int, int]] = []
        self.blind_grid_taps: list[tuple[int, int]] = []
        self._shorts = (
            ("@hololiveEnglish", "Hololive EN collab clip #hololive #vtuber"),
            ("@hololive", "Hololive stage rehearsal highlight #hololive #vtuber"),
            ("@hololiveIndonesia", "Hololive ID karaoke moment #hololive #vtuber"),
        )

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "home":
            return [
                Element(desc="Search", bounds=(816, 108, 960, 252), clickable=True),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
            ]
        if self.state == "search_edit":
            return [
                Element(
                    text="Search YouTube",
                    resource_id="com.google.android.youtube:id/search_edit_text",
                    bounds=(168, 108, 960, 252),
                    clickable=True,
                ),
            ]
        if self.state == "results_all":
            return [
                Element(
                    text="hololive",
                    resource_id="com.google.android.youtube:id/search_query",
                    bounds=(168, 132, 672, 228),
                    clickable=True,
                ),
                Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
            ]
        if self.state == "more_menu":
            return [
                Element(text="Search filters", bounds=(500, 140, 1020, 240), clickable=True),
            ]
        if self.state == "filter_dialog":
            return [
                Element(
                    resource_id="com.google.android.youtube:id/filter_dialog_content",
                    bounds=(60, 400, 1020, 1800),
                    clickable=False,
                ),
                Element(text="Type", bounds=(100, 620, 320, 700), clickable=False),
                Element(text="All", bounds=(560, 620, 940, 700), clickable=True),
                Element(text="Apply", bounds=(760, 1680, 980, 1770), clickable=True),
            ]
        if self.state == "filter_type_picker":
            return [
                Element(text="All", bounds=(120, 600, 960, 700), clickable=True),
                Element(text="Shorts", bounds=(120, 720, 960, 820), clickable=True),
                Element(text="Videos", bounds=(120, 840, 960, 940), clickable=True),
            ]
        if self.state == "filter_ready":
            return [
                Element(
                    resource_id="com.google.android.youtube:id/filter_dialog_content",
                    bounds=(60, 400, 1020, 1800),
                    clickable=False,
                ),
                Element(text="Shorts", bounds=(560, 620, 940, 700), clickable=True),
                Element(text="Apply", bounds=(760, 1680, 980, 1770), clickable=True),
            ]
        if self.state == "litho_grid":
            # Exact captured screen-0028 structure: no top "Shorts" chip; 2x2 Litho grid
            # inside :id/results with clickable=False and empty text/desc/resource_id.
            els = [
                Element(desc="Navigate up", bounds=(0, 108, 168, 252), clickable=True),
                Element(
                    text="hololive",
                    resource_id="com.google.android.youtube:id/search_query",
                    bounds=(168, 132, 672, 228),
                    clickable=True,
                ),
                Element(
                    desc="Clear",
                    resource_id="com.google.android.youtube:id/search_clear",
                    bounds=(672, 108, 816, 252),
                    clickable=True,
                ),
                Element(desc="More options", bounds=(960, 108, 1080, 252), clickable=True),
                Element(
                    resource_id="com.google.android.youtube:id/results",
                    bounds=(0, 252, 1080, 2196),
                    clickable=False,
                ),
                Element(bounds=(0, 252, 1080, 1174), clickable=False),
                Element(bounds=(0, 1174, 1080, 2144), clickable=False),
            ]
            for bounds in _LITHO_TILE_BOUNDS:
                els.append(Element(bounds=bounds, clickable=False, enabled=True))
            els.extend([
                Element(
                    resource_id="com.google.android.youtube:id/pivot_bar",
                    bounds=(0, 2196, 1080, 2340),
                    clickable=False,
                ),
                Element(desc="Home", bounds=(0, 2196, 270, 2340), clickable=True, selected=True),
                Element(desc="Shorts", bounds=(270, 2196, 540, 2340), clickable=True, selected=False),
                Element(desc="You", bounds=(810, 2196, 1080, 2340), clickable=True, selected=False),
            ])
            return els
        if self.state == "shorts_player":
            creator, caption = self._shorts[self.short_idx % len(self._shorts)]
            return [
                Element(
                    desc="Pause video",
                    resource_id="com.google.android.youtube:id/reel_play_pause_button",
                    bounds=(440, 1050, 640, 1250),
                    clickable=True,
                ),
                Element(text=creator, bounds=(48, 1780, 600, 1840), clickable=True),
                Element(text=caption, bounds=(48, 1860, 780, 1960), clickable=False),
                Element(desc="like this video", bounds=(920, 1300, 1040, 1420), clickable=True),
                Element(desc="Remix", bounds=(920, 1760, 1040, 1880), clickable=True),
            ]
        return []

    def _hit_litho_tile(self, x: int, y: int) -> bool:
        self.grid_taps.append((x, y))
        for idx, (x1, y1, x2, y2) in enumerate(_LITHO_TILE_BOUNDS):
            if x1 <= x <= x2 and y1 <= y <= y2:
                self.short_idx = idx % len(self._shorts)
                self.state = "shorts_player"
                return True
        self.blind_grid_taps.append((x, y))
        return False

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element):
            if self.state == "home" and target.says("Search"):
                self.state = "search_edit"
            elif self.state == "results_all" and target.says("More options"):
                self.state = "more_menu"
            elif self.state == "more_menu" and target.says("Search filters"):
                self.state = "filter_dialog"
            elif self.state == "filter_dialog" and (target.says("All") or target.says("Type")):
                self.state = "filter_type_picker"
            elif self.state == "filter_type_picker" and target.says("Shorts"):
                self.state = "filter_ready"
            elif self.state == "filter_ready" and target.says("Apply"):
                self.state = "litho_grid"
            elif self.state == "litho_grid":
                cx, cy = target.center
                self._hit_litho_tile(cx, cy)
        return True

    def tap_xy(self, x: int, y: int) -> None:
        if self.state == "litho_grid":
            self._hit_litho_tile(x, y)

    def type_text(self, text: str, index: int = 0) -> None:
        return None

    def on_submit(self) -> None:
        if self.state == "search_edit":
            self.state = "results_all"

    def swipe_curve(self, plan: Any) -> None:
        if self.state == "shorts_player":
            self.short_idx += 1

    def press_back(self) -> None:
        if self.state == "shorts_player":
            self.state = "litho_grid"


def test_yt_search_stream_handles_empty_litho_2x2_shorts_grid(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _YtEmptyLithoGridScreen()
    driver, events = _make_driver(
        "youtube",
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=90,
        queries=["hololive"],
        search_stream=True,
    )
    worker = YouTubeWarmup(driver)

    ok = worker._run_search_stream()

    assert screen.state in ("litho_grid", "shorts_player"), "Search + Type: Shorts filter must reach the Litho grid"
    niche_items = [e for e in events if e.get("t") == "search_stream_item" and e.get("kind") == "niche"]
    assert ok is True, "YT search stream should play Shorts from the captured 2x2 Litho grid"
    assert len(niche_items) >= 1 and any(item.get("full_watch") for item in niche_items)
    assert driver.watch_s > 0
    assert any(e.get("t") == "search" and e.get("ok") is True for e in events)
    assert screen.blind_grid_taps == [], "Grid taps must stay inside the real 2x2 Litho tile bounds"


# ---------------------------------------------------------------------------
# 3. YT Videos-only channel (r3b_yt @AhoyVTuber screen-0036)
# ---------------------------------------------------------------------------


class _YtVideosOnlyChannelScreen(_BaseOfflineScreen):
    """Models a Videos-only YouTube channel (no Shorts tab) whose video cards carry
    ``- Go to channel - <Channel> - ... - play video`` in content-desc (r3b_yt screen-0036).
    """

    def __init__(self) -> None:
        super().__init__()
        self.state = "channel"
        self.forbidden_taps: list[str] = []
        self.opened_video_desc = ""

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "channel":
            return [
                Element(desc="Sample VTuber Ch.", bounds=(177, 534, 904, 648), clickable=False),
                Element(desc="@ahoyvtuber", bounds=(240, 660, 620, 714), clickable=False),
                Element(desc="Subscribe to Sample VTuber Ch..", bounds=(48, 756, 1032, 876), clickable=True),
                Element(
                    desc="Videos",
                    resource_id="com.google.android.youtube:id/tabs_bar_text_tab_view",
                    bounds=(48, 900, 196, 1044),
                    clickable=True,
                    selected=True,
                ),
                Element(
                    desc="Posts",
                    resource_id="com.google.android.youtube:id/tabs_bar_text_tab_view",
                    bounds=(196, 900, 412, 1044),
                    clickable=True,
                    selected=False,
                ),
                Element(desc="Latest", bounds=(48, 1092, 239, 1188), clickable=True),
                # Real channel video cards matching r3b_yt/screen-0036.json:
                Element(
                    desc="Hololive First Collab Moment - 1 minute, 24 seconds - Go to channel - Sample VTuber Ch. - 154 views - 8 hours ago - play video",
                    bounds=(0, 1212, 1080, 1525),
                    clickable=True,
                ),
                Element(
                    desc="Action menu",
                    bounds=(1005, 1236, 1059, 1290),
                    clickable=True,
                ),
                Element(
                    desc="Hololive Favorite Clip - 1 minute, 1 second - Go to channel - Sample VTuber Ch. - 8.6 thousand views - 1 day ago - play video",
                    bounds=(0, 1525, 1080, 1838),
                    clickable=True,
                ),
                # Safety decoys that must still be rejected:
                Element(
                    desc="Sponsored Game Ad - 2 minutes, 15 seconds - Install - play video",
                    bounds=(0, 1838, 1080, 2050),
                    clickable=True,
                ),
                Element(
                    desc="Go to channel Sample VTuber Ch.",
                    bounds=(48, 2060, 620, 2140),
                    clickable=True,
                ),
            ]
        if self.state == "long_player":
            return [
                Element(
                    desc="Pause video",
                    resource_id="com.google.android.youtube:id/play_pause_button",
                    bounds=(460, 280, 620, 440),
                    clickable=True,
                ),
                Element(text="Hololive First Collab Moment", bounds=(48, 720, 960, 820), clickable=False),
                Element(text="Sample VTuber Ch.", bounds=(48, 860, 640, 920), clickable=False),
            ]
        return []

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element) and self.state == "channel":
            low = (target.desc or target.text).casefold()
            if "sponsored" in low or low.startswith("go to channel"):
                self.forbidden_taps.append(target.desc or target.text)
                return True
            if "play video" in low and "sponsored" not in low:
                self.opened_video_desc = target.desc
                self.state = "long_player"
        return True

    def press_back(self) -> None:
        if self.state == "long_player":
            self.state = "channel"


def test_yt_videos_only_channel_returns_video_cards_and_watches_long_video(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _YtVideosOnlyChannelScreen()
    driver, events = _make_driver("youtube", screen, clock, tmp_path=tmp_path, watch_time_s=600)
    worker = YouTubeWarmup(driver)

    cards = worker._video_cards(screen.elements(), 1080, 2460)
    card_descs = [c.desc.casefold() for c in cards]
    assert len(cards) >= 1, "_video_cards must accept real Videos-only channel cards containing '- Go to channel -'"
    assert all("sponsored" not in d and not d.startswith("go to channel") for d in card_descs)

    watched = worker._watch_seed_channel("ahoyvtuber", "Sample VTuber Ch.", deadline=clock.now() + 600.0, max_long=1)

    assert watched >= 1
    assert driver.watch_s > 0
    assert any(e.get("t") == "seed_watch" and e.get("kind") == "long" for e in events)
    assert screen.forbidden_taps == [], "Must never tap sponsored cards or standalone 'Go to channel' controls"


# ---------------------------------------------------------------------------
# 4. TT 5-min probe budget cuts 3rd seed watch at ~19.4s of 38s (r5_tt)
# ---------------------------------------------------------------------------


class _TtFiveMinProbeTimingScreen(_BaseOfflineScreen):
    """Models TikTok seed flow with realistic r5_tt UI navigation latency:
    ~90 s across search/Users/profile before video 1, plus ~12 s between videos.
    """

    def __init__(self, clock: SimClock) -> None:
        super().__init__()
        self.clock = clock
        self.state = "foryou"
        self.active_tile_idx = 0
        self._nav_delay_charged = False
        self._videos = (
            ("Hololive clip one #hololive #vtuber", "1d ago", "Original sound - hololive 1"),
            ("Hololive clip two #hololive #vtuber", "2d ago", "Original sound - hololive 2"),
            ("Hololive clip three #hololive #vtuber", "3d ago", "Original sound - hololive 3"),
        )
        self._tile_bounds = (
            (0, 1250, 358, 1750),
            (361, 1250, 719, 1750),
            (722, 1250, 1080, 1750),
        )

    def elements(self, *, force_ocr: bool = False) -> list[Element]:
        if self.state == "foryou":
            return [
                Element(
                    desc="Search",
                    resource_id="com.zhiliaoapp.musically:id/kfv",
                    bounds=(940, 120, 1050, 230),
                    clickable=True,
                ),
            ]
        if self.state == "search_input":
            return [
                Element(
                    text="Search",
                    resource_id="com.zhiliaoapp.musically:id/i3_",
                    bounds=(140, 120, 820, 220),
                    clickable=True,
                ),
                Element(
                    text="Search",
                    resource_id="com.zhiliaoapp.musically:id/tv_search_textview",
                    bounds=(840, 120, 1050, 220),
                    clickable=True,
                ),
            ]
        if self.state == "results_top":
            return [
                Element(text="Top", bounds=(40, 260, 200, 340), clickable=True, selected=True),
                Element(text="Users", bounds=(220, 260, 420, 340), clickable=True, selected=False),
            ]
        if self.state == "results_users":
            return [
                Element(text="Users", bounds=(220, 260, 420, 340), clickable=True, selected=True),
                Element(
                    text="hololive_official",
                    resource_id="com.zhiliaoapp.musically:id/tv_username",
                    bounds=(220, 520, 680, 590),
                    clickable=False,
                ),
            ]
        if self.state == "profile":
            els = [
                Element(text="hololive production", bounds=(220, 340, 860, 410), clickable=False),
                Element(
                    text="@hololive_official",
                    resource_id="com.zhiliaoapp.musically:id/ta5",
                    bounds=(260, 440, 820, 500),
                    clickable=False,
                ),
                Element(text="Videos", bounds=(40, 1120, 360, 1220), clickable=True, selected=True),
            ]
            for idx, bounds in enumerate(self._tile_bounds):
                els.append(
                    Element(
                        desc=f"Video {idx + 1}",
                        resource_id="com.zhiliaoapp.musically:id/cover",
                        bounds=bounds,
                        clickable=True,
                    )
                )
            return els
        if self.state == "video":
            caption, post_time, music = self._videos[self.active_tile_idx]
            return [
                Element(
                    desc="Video",
                    resource_id="com.zhiliaoapp.musically:id/player_view",
                    bounds=(0, 0, 1080, 2200),
                    clickable=True,
                ),
                Element(
                    text="hololive production",
                    resource_id="com.zhiliaoapp.musically:id/title",
                    bounds=(40, 1780, 640, 1840),
                    clickable=False,
                ),
                Element(
                    text=caption,
                    resource_id="com.zhiliaoapp.musically:id/desc",
                    bounds=(40, 1850, 860, 1960),
                    clickable=False,
                ),
                Element(
                    text=post_time,
                    resource_id="com.zhiliaoapp.musically:id/tv_post_time",
                    bounds=(650, 1780, 820, 1840),
                    clickable=False,
                ),
                Element(
                    text=music,
                    resource_id="com.zhiliaoapp.musically:id/ptm",
                    bounds=(40, 1980, 820, 2040),
                    clickable=False,
                ),
                Element(desc="Like video.", bounds=(930, 1300, 1040, 1420), clickable=True),
            ]
        return []

    def tap(self, target: Element | str) -> bool:
        if isinstance(target, Element):
            if self.state == "foryou" and target.resource_id.endswith(":id/kfv"):
                self.state = "search_input"
            elif self.state == "search_input" and target.resource_id.endswith(":id/tv_search_textview"):
                self.state = "results_top"
            elif self.state == "results_top" and target.says("Users"):
                self.state = "results_users"
            elif self.state == "profile" and target.resource_id.endswith(":id/cover"):
                # Match r5_tt live overhead: ~90 s search+profile nav before video 1,
                # and ~12 s transition overhead before videos 2 and 3.
                if not self._nav_delay_charged:
                    self._nav_delay_charged = True
                    self.clock.sleep(79.0)
                else:
                    self.clock.sleep(9.0)
                for idx, bounds in enumerate(self._tile_bounds):
                    if target.bounds == bounds:
                        self.active_tile_idx = idx
                        break
                self.state = "video"
        return True

    def tap_xy(self, x: int, y: int) -> None:
        if self.state == "results_users" and 520 <= y <= 590:
            self.state = "profile"

    def type_text(self, text: str, index: int = 0) -> None:
        return None

    def on_submit(self) -> None:
        if self.state == "search_input":
            self.state = "results_top"

    def press_back(self) -> None:
        if self.state == "video":
            self.state = "profile"
        elif self.state == "profile":
            self.state = "results_users"


def test_tt_seed_phase_finishes_third_full_watch_under_five_minute_probe_timing(tmp_path: Path) -> None:
    clock = SimClock(start=0.0)
    screen = _TtFiveMinProbeTimingScreen(clock)
    base_wall = datetime(2026, 12, 15, 2, 0, 0, tzinfo=WIB)
    # Exact r5_tt 5-minute probe budgets: watch_time_s=210, ~275 s wall-clock left until deadline.
    driver, events = _make_driver(
        "tiktok",
        screen,
        clock,
        tmp_path=tmp_path,
        watch_time_s=210,
        queries=["hololive"],
        must_finish_by=base_wall + timedelta(seconds=275),
    )
    worker = TikTokWarmup(driver)

    ok = worker._run_seed_phase()

    seed_watches = [e for e in events if e.get("t") == "seed_watch"]
    assert ok is True
    assert len(seed_watches) == 3, "TikTok seed phase must watch 3 distinct videos"
    assert all(w.get("full_watch") is True and float(w.get("watch_s") or 0) >= 38.0 for w in seed_watches), (
        f"3rd seed watch must not be truncated by UI nav overhead: {seed_watches}"
    )
    assert 114.0 <= driver.watch_s <= 210.0
    assert clock.now() <= MAX_SEED_PHASE_S

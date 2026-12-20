"""Tests for Bug #2: YouTube Day-1 long-form priority, HUD reveal, quick-skip OCR reuse, and organic_feed OCR."""

from __future__ import annotations

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.organic_feed import get_organic_feed_collector
from robotapp.warmup.youtube import YouTubeWarmup


class _LongFormRevealScreen:
    """Simulates a YouTube channel Videos tab whose long-form video auto-hides controls until canvas tap."""

    def __init__(self) -> None:
        self.state = "channel_home"
        self.hud_revealed = False
        self.taps: list[tuple[int, int]] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        if el.says("Videos"):
            self.state = "channel_videos"
        elif "hololive" in f"{el.text} {el.desc}".lower():
            self.state = "long_playing"
            self.hud_revealed = False

    def tap_xy(self, x: int, y: int) -> None:
        self.taps.append((x, y))
        if self.state == "long_playing":
            self.hud_revealed = True

    def press_back(self) -> None:
        if self.state == "long_playing":
            self.state = "channel_videos"

    def swipe_curve(self, _plan) -> None:
        return None

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "channel_home":
            return [
                Element(text="Home", bounds=(40, 620, 220, 700), clickable=True),
                Element(text="Videos", bounds=(240, 620, 440, 700), clickable=True),
                Element(text="Shorts", bounds=(460, 620, 660, 700), clickable=True),
            ]
        if self.state == "channel_videos":
            return [
                Element(text="Home", bounds=(40, 620, 220, 700), clickable=True),
                Element(text="Videos", bounds=(240, 620, 440, 700), clickable=True, selected=True),
                Element(text="Shorts", bounds=(460, 620, 660, 700), clickable=True),
                Element(
                    desc="hololive English Full Stream Highlight 8 minutes, 20 seconds - play video",
                    bounds=(20, 820, 1060, 1060),
                    clickable=True,
                ),
            ]
        # long_playing: auto-hidden HUD initially, reveals :id/play_pause_button after canvas tap
        base = [
            Element(resource_id="com.google.android.youtube:id/watch_player", bounds=(0, 80, 1080, 690)),
            Element(text="hololive English Full Stream Highlight", bounds=(40, 740, 960, 820)),
        ]
        if self.hud_revealed:
            base.append(
                Element(
                    desc="Pause video",
                    resource_id="com.google.android.youtube:id/play_pause_button",
                    bounds=(480, 320, 600, 440),
                    clickable=True,
                )
            )
        return base


def test_youtube_day1_seed_channel_reveals_longform_hud_and_watches_long_video() -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="yt-bug2-longform",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=1,
        targets={"watch_time_s": 300, "likes": 0, "subscribes": 0, "comments": 0, "saves": 0, "off_niche": 0},
        account_handle="vtubersclips90",
        seed_and_steer=True,
        test_mode=False,
    )
    phone = FakePhone(guard=fake_warmup_guard())
    phone.serial = "test-live-serial"
    screen = _LongFormRevealScreen()
    now_t = [100.0]

    def _clock() -> float:
        return now_t[0]

    def _sleep(sec: float) -> None:
        now_t[0] += float(sec)

    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=_clock, sleep=_sleep)
    yt = YouTubeWarmup(driver)
    watched = yt._watch_seed_channel("hololiveenglish", "hololive English", deadline=now_t[0] + 600.0, max_long=1)

    assert watched >= 1
    assert screen.taps, "expected one canvas tap to reveal auto-hidden Pause video HUD"
    long_events = [e for e in events if e.get("t") == "seed_watch" and e.get("kind") == "long"]
    assert len(long_events) == 1
    assert float(long_events[0]["watch_s"]) >= 180.0


def test_youtube_shorts_loop_skips_redundant_ocr_on_quick_skip_and_records_organic_feed() -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="yt-bug2-quickskip",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=1,
        targets={"watch_time_s": 10, "likes": 0, "subscribes": 0, "comments": 0, "saves": 0, "off_niche": 0},
        account_handle="vtubersclips90",
        niche_keywords={"vtuber", "hololive"},
        seed_and_steer=True,
        test_mode=False,
    )
    phone = FakePhone(guard=fake_warmup_guard())
    phone.serial = "test-live-serial"

    class _QuickSkipShortsScreen:
        def __init__(self) -> None:
            self.ocr_calls = 0
            self.item_idx = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def tap(self, _el: Element) -> None:
            return None

        def swipe_curve(self, _plan) -> None:
            self.item_idx += 1

        def press_back(self) -> None:
            return None

        def elements(self, force_ocr: bool = False) -> list[Element]:
            base = [
                Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 0, 1080, 2260)),
                Element(resource_id="com.google.android.youtube:id/reel_watch_player", bounds=(0, 0, 1080, 2260)),
                Element(resource_id="com.google.android.youtube:id/reel_player_overlay_root", bounds=(0, 0, 1080, 2260)),
                Element(resource_id="com.google.android.youtube:id/reel_time_bar", bounds=(0, 2240, 1080, 2260)),
                Element(resource_id="com.google.android.youtube:id/reel_player_page_container", bounds=(0, 0, 1080, 2260)),
                Element(resource_id="com.google.android.youtube:id/reel_recycler", bounds=(0, 0, 1080, 2260)),
                Element(
                    desc=f"Like this video along with {100 + self.item_idx} other people",
                    bounds=(920, 1400, 1040, 1520),
                    clickable=True,
                ),
                Element(desc="Shorts", bounds=(220, 2280, 420, 2400), clickable=True, selected=True),
            ]
            if force_ocr:
                self.ocr_calls += 1
                base.extend([
                    Element(text=f"@randomcreator{self.item_idx}", resource_id="vision:ocr", bounds=(40, 1850, 420, 1910)),
                    Element(text=f"Cooking pasta recipe number {self.item_idx}", resource_id="vision:ocr", bounds=(40, 1920, 820, 1990)),
                ])
            return base

    screen = _QuickSkipShortsScreen()
    now_t = [100.0]
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: now_t[0], sleep=lambda s: now_t.__setitem__(0, now_t[0] + s))
    yt = YouTubeWarmup(driver)
    # Seed 20s niche time first so _feed_watch_left allows 2s quick-skip on off-niche Short
    driver.begin_item("niche", est_len_s=20.0, len_src="ui")
    driver.watch_slice_loop(20.0)
    driver.end_item()
    # Stop after ~2 quick-skipped Shorts (each ~2s)
    yt._shorts_loop(total_target_s=23.0)

    # Without the fix, each quick-skipped Short ran OCR twice; now at most 1 OCR per seen Short.
    assert driver.videos_seen >= 1
    assert screen.ocr_calls <= driver.videos_seen
    feed_items = [e for e in events if e.get("t") == "feed_item"]
    assert len(feed_items) >= 1


def test_youtube_longform_skips_ad_reveals_video_player_desc_and_retries_second_card() -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="yt-bug2b-preroll-fallback",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=1,
        targets={"watch_time_s": 300, "likes": 0, "subscribes": 0, "comments": 0, "saves": 0, "off_niche": 0},
        account_handle="vtubersclips90",
        seed_and_steer=True,
        test_mode=False,
    )
    phone = FakePhone(guard=fake_warmup_guard())
    phone.serial = "test-live-serial"

    class _AdAndSecondCardScreen:
        def __init__(self) -> None:
            self.state = "channel_home"
            self.ad_polls = 0
            self.hud_revealed = False

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def tap(self, el: Element) -> None:
            if el.says("Videos"):
                self.state = "channel_videos"
            elif "upcoming premiere" in f"{el.text} {el.desc}".lower():
                self.state = "dead_card"
            elif "karaoke highlight" in f"{el.text} {el.desc}".lower():
                self.state = "preroll_ad"
                self.ad_polls = 0
                self.hud_revealed = False
            elif el.says("Skip"):
                self.state = "long_playing"

        def tap_xy(self, _x: int, _y: int) -> None:
            if self.state == "long_playing":
                self.hud_revealed = True

        def press_back(self) -> None:
            if self.state in {"dead_card", "preroll_ad", "long_playing"}:
                self.state = "channel_videos"

        def swipe_curve(self, _plan) -> None:
            return None

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            if self.state == "channel_home":
                return [
                    Element(text="Home", bounds=(40, 620, 220, 700), clickable=True),
                    Element(text="Videos", bounds=(240, 620, 440, 700), clickable=True),
                ]
            if self.state == "channel_videos":
                return [
                    Element(text="Videos", bounds=(240, 620, 440, 700), clickable=True, selected=True),
                    Element(
                        desc="hololive Upcoming Premiere 5 minutes, 0 seconds - play video",
                        bounds=(20, 820, 1060, 1060),
                        clickable=True,
                    ),
                    Element(
                        desc="hololive Karaoke Highlight 9 minutes, 10 seconds - play video",
                        bounds=(20, 1120, 1060, 1360),
                        clickable=True,
                    ),
                ]
            if self.state == "dead_card":
                return [Element(text="Premiering soon", bounds=(40, 740, 800, 820))]
            if self.state == "preroll_ad":
                self.ad_polls += 1
                if self.ad_polls < 2:
                    return [Element(text="Ad · 0:05", bounds=(40, 580, 300, 640))]
                return [Element(text="Skip", bounds=(820, 560, 1040, 650), clickable=True)]
            # long_playing uses desc="Video player" (Infinix Android 13 surface) with hidden HUD until tapped
            els = [
                Element(desc="Video player", bounds=(0, 80, 1080, 690)),
                Element(text="hololive Karaoke Highlight", bounds=(40, 740, 960, 820)),
            ]
            if self.hud_revealed:
                els.append(
                    Element(
                        desc="Pause video",
                        resource_id="com.google.android.youtube:id/play_pause_button",
                        bounds=(480, 320, 600, 440),
                        clickable=True,
                    )
                )
            return els

    screen = _AdAndSecondCardScreen()
    now_t = [100.0]
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: now_t[0], sleep=lambda s: now_t.__setitem__(0, now_t[0] + s))
    yt = YouTubeWarmup(driver)
    watched = yt._watch_seed_channel("kosekibijou", "Koseki Bijou Ch. hololive-EN", deadline=now_t[0] + 600.0, max_long=1)

    assert watched >= 1
    long_events = [e for e in events if e.get("t") == "seed_watch" and e.get("kind") == "long"]
    assert len(long_events) == 1
    assert float(long_events[0]["watch_s"]) >= 180.0


def test_youtube_longform_player_control_play_pause_replay_button_strict() -> None:
    from robotapp.warmup.seed_steer import is_real_video_player

    playing = [
        Element(
            desc="Pause video",
            resource_id="com.google.android.youtube:id/player_control_play_pause_replay_button",
            bounds=(480, 320, 600, 440),
            clickable=True,
        )
    ]
    paused = [
        Element(
            desc="Play video",
            resource_id="com.google.android.youtube:id/player_control_play_pause_replay_button",
            bounds=(480, 320, 600, 440),
            clickable=True,
        )
    ]
    assert is_real_video_player("youtube", playing, long_form=True) is True
    assert is_real_video_player("youtube", paused, long_form=True) is False

    # Companion "Sponsored" card below portrait player (y=1400) must NOT reject real playing long-form video,
    # whereas an in-player "Sponsored" ad overlay (y=600) MUST still reject.
    with_below_ad = [
        Element(resource_id="com.google.android.youtube:id/watch_player", desc="Video player", bounds=(0, 108, 1080, 716)),
        *playing,
        Element(text="Sponsored", bounds=(40, 1400, 260, 1450)),
    ]
    with_inplayer_ad = [
        Element(resource_id="com.google.android.youtube:id/watch_player", desc="Video player", bounds=(0, 108, 1080, 716)),
        *playing,
        Element(text="Sponsored", bounds=(40, 600, 260, 650)),
    ]
    assert is_real_video_player("youtube", with_below_ad, long_form=True) is True
    assert is_real_video_player("youtube", with_inplayer_ad, long_form=True) is False


def test_youtube_verify_seed_channel_allows_ocr_i_l_homoglyph_with_verified_title_only() -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="yt-bug7-ocr-homoglyph",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=2,
        targets={"watch_time_s": 240},
        account_handle="vtubersclips90",
        seed_and_steer=True,
    )
    phone = FakePhone(guard=fake_warmup_guard())

    class _HomoglyphScreen:
        def __init__(self, *, ocr_handle: str, header_title: str, via_a11y: bool = False) -> None:
            self.ocr_handle = ocr_handle
            self.header_title = header_title
            self.via_a11y = via_a11y

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, force_ocr: bool = False) -> list[Element]:
            els = [
                Element(text=self.header_title, bounds=(40, 240, 720, 320)),
                Element(text="Home", bounds=(40, 620, 220, 700), clickable=True),
                Element(text="Videos", bounds=(240, 620, 440, 700), clickable=True),
            ]
            if self.via_a11y or force_ocr:
                els.append(
                    Element(
                        text=self.ocr_handle,
                        resource_id="" if self.via_a11y else "vision:ocr",
                        bounds=(40, 340, 520, 400),
                    )
                )
            return els

    # OCR-only I->l homoglyph WITH verified title "hololive Indonesia" -> accepted as expected
    s_ok = _HomoglyphScreen(ocr_handle="@hololivelndonesia", header_title="hololive Indonesia", via_a11y=False)
    d_ok = WarmupSessionDriver(spec, phone, s_ok, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    assert YouTubeWarmup(d_ok)._verify_seed_channel("hololiveindonesia", "hololive Indonesia") == "hololiveindonesia"

    # A11y mismatch (NOT OCR) MUST remain strict
    s_a11y = _HomoglyphScreen(ocr_handle="@hololivelndonesia", header_title="hololive Indonesia", via_a11y=True)
    d_a11y = WarmupSessionDriver(spec, phone, s_a11y, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    assert YouTubeWarmup(d_a11y)._verify_seed_channel("hololiveindonesia", "hololive Indonesia") == "hololivelndonesia"

    # Wrong channel title MUST reject even on OCR I->l homoglyph
    s_bad = _HomoglyphScreen(ocr_handle="@hololivelndonesia", header_title="Fake Channel", via_a11y=False)
    d_bad = WarmupSessionDriver(spec, phone, s_bad, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    assert YouTubeWarmup(d_bad)._verify_seed_channel("hololiveindonesia", "hololive Indonesia") == "hololivelndonesia"
